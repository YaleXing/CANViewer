//! CANViewer 原生加速：ASC 解析。
//!
//! 只用 PyO3，不依赖 numpy crate：解析结果按列打包成 bytes 交回 Python，
//! 那边 np.frombuffer 直接是只读数组。
//! 解析逻辑与 canview/asc.py 保持一致，tests/test_native.py 做逐帧对照。

use std::fs::File;
use std::io::{BufRead, BufReader};

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};

const PREFIXES: [&[u8]; 12] = [
    b"date", b"base", b"//", b"begin", b"end", b"internal",
    b"no ", b"statistic", b"errorframe", b"bus", b"start", b"end",
];

fn contains(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

struct Parsed {
    times: Vec<f64>,
    ids: Vec<u32>,
    exts: Vec<u8>,
    channels: Vec<u16>,
    dlcs: Vec<u8>,
    data: Vec<u8>,
    width: usize,
    frames: u64,
    unknown: u64,
    fd: u64,
    remote: u64,
    date_line: Option<Vec<u8>>,
    cancelled: bool,
}

impl Parsed {
    fn new() -> Self {
        Parsed {
            times: Vec::new(), ids: Vec::new(), exts: Vec::new(),
            channels: Vec::new(), dlcs: Vec::new(), data: Vec::new(),
            width: 8, frames: 0, unknown: 0, fd: 0, remote: 0,
            date_line: None, cancelled: false,
        }
    }

    /// 数据列宽从 8 涨到 64 时把已有行重新排一遍。
    fn grow_width(&mut self, new_width: usize) {
        if new_width <= self.width { return; }
        let rows = self.times.len();
        let mut next = vec![0u8; rows * new_width];
        for i in 0..rows {
            let off = i * self.width;
            if off + self.width <= self.data.len() {
                next[i * new_width..i * new_width + self.width]
                    .copy_from_slice(&self.data[off..off + self.width]);
            }
        }
        self.data = next;
        self.width = new_width;
    }

    fn push_frame(&mut self, t: f64, can_id: u32, ext: bool, channel: u16,
                  dlc: u8, payload: &[u8]) {
        let len = payload.len().min(64);
        if len > self.width { self.grow_width(64); }
        let base = self.times.len();
        let need = (base + 1) * self.width;
        if self.data.len() < need { self.data.resize(need, 0); }
        if len > 0 {
            let off = base * self.width;
            self.data[off..off + len].copy_from_slice(&payload[..len]);
        }
        self.times.push(t);
        self.ids.push(can_id);
        self.exts.push(if ext { 1 } else { 0 });
        self.channels.push(channel);
        self.dlcs.push(dlc);
        self.frames += 1;
    }
}

#[inline]
fn is_hex(b: u8) -> bool { b.is_ascii_hexdigit() }
#[inline]
fn hex_val(b: u8) -> u8 {
    match b {
        b'0'..=b'9' => b - b'0',
        b'a'..=b'f' => b - b'a' + 10,
        _ => b - b'A' + 10,
    }
}

/// 按 bytes.fromhex 的规则把十六进制文本转成字节；非法或奇数长度返回 0。
fn parse_hex_payload(payload: &[u8], out: &mut [u8; 64]) -> usize {
    let mut n = 0usize;
    let mut half: Option<u8> = None;
    for &b in payload {
        if b == b' ' || b == b'\t' || b == b'\r' || b == b'\n' || b == 0x0b || b == 0x0c {
            continue;
        }
        if !is_hex(b) { return 0; }
        let v = hex_val(b);
        match half {
            None => half = Some(v),
            Some(h) => {
                if n >= 64 { break; }
                out[n] = (h << 4) | v;
                n += 1;
                half = None;
            }
        }
    }
    if half.is_some() { return 0; }
    n
}

/// 返回 (can_id, has_x)。失败返回 None。
fn parse_id_bytes(text: &[u8], radix: u32) -> Option<(u32, bool)> {
    let mut s = text;
    let mut extended = false;
    if s.last() == Some(&b'x') {
        extended = true;
        s = &s[..s.len() - 1];
    }
    let (digits, base) = if s.len() >= 2 && s[0] == b'0' && (s[1] == b'x' || s[1] == b'X') {
        (&s[2..], 16u32)
    } else {
        (s, radix)
    };
    if digits.is_empty() { return None; }
    let mut value: u64 = 0;
    for &b in digits {
        let d = if base == 16 {
            if !is_hex(b) { return None; }
            hex_val(b) as u64
        } else {
            if !b.is_ascii_digit() { return None; }
            (b - b'0') as u64
        };
        value = value.checked_mul(base as u64)?.checked_add(d)?;
        if value > 0xFFFF_FFFF { return None; }
    }
    Some((value as u32, extended))
}

fn parse_time(text: &[u8]) -> Option<f64> {
    std::str::from_utf8(text).ok()?.parse::<f64>().ok()
}

fn parse_u32(text: &[u8]) -> Option<u32> {
    std::str::from_utf8(text).ok()?.parse::<u32>().ok()
}

/// 行内按空白切词。
fn split_tokens<'a>(line: &'a [u8], start: usize, n: usize,
                    ranges: &mut Vec<(usize, usize)>) {
    ranges.clear();
    let mut i = start;
    while i < n {
        while i < n && (line[i] == b' ' || line[i] == b'\t') { i += 1; }
        if i >= n { break; }
        let s = i;
        while i < n && line[i] != b' ' && line[i] != b'\t' { i += 1; }
        ranges.push((s, i));
    }
}

struct HeaderState {
    relative: bool,
    radix: u32,
    time_acc: f64,
}

fn parse_line(line: &[u8], state: &mut HeaderState, parsed: &mut Parsed,
              tok_ranges: &mut Vec<(usize, usize)>, payload_buf: &mut [u8; 64]) {
    let mut start = 0usize;
    let mut end = line.len();
    while start < end && (line[start] == b' ' || line[start] == b'\t') { start += 1; }
    while end > start && (line[end - 1] == b'\r' || line[end - 1] == b'\n') { end -= 1; }
    if start >= end { return; }
    let line = &line[..end];

    let first = line[start];
    // 非数字开头：只可能是 date/base/注释/其它头部
    if !first.is_ascii_digit() {
        let low: Vec<u8> = line[start..].iter().map(|b| b.to_ascii_lowercase()).collect();
        if low.starts_with(b"date") {
            if parsed.date_line.is_none() {
                parsed.date_line = Some(line[start..].to_vec());
            }
        } else if low.starts_with(b"base") {
            state.relative = contains(&low, b"timestamps relative");
            state.radix = if contains(&low, b"base dec") { 10 } else { 16 };
        }
        // //、注释、begin/end triggerblock 等不产生帧，也不算 unknown（与 Python 一致）
        return;
    }

    split_tokens(line, start, end, tok_ranges);
    let nt = tok_ranges.len();
    if nt < 2 { parsed.unknown += 1; return; }
    let tok = |i: usize| -> &[u8] {
        let (a, b) = tok_ranges[i];
        &line[a..b]
    };

    // ---- 经典帧：time ch id Rx|Tx d dlc data...
    if nt >= 6 && (tok(3) == b"Rx" || tok(3) == b"Tx")
        && tok(4).len() == 1 && (tok(4)[0] == b'd' || tok(4)[0] == b'D')
    {
        let t_raw = parse_time(tok(0));
        let channel = parse_u32(tok(1));
        let parsed_id = parse_id_bytes(tok(2), state.radix);
        let dlc_raw = parse_u32(tok(5));
        let (Some(t_raw), Some(channel), Some((can_id, id_x)), Some(dlc_raw)) =
            (t_raw, channel, parsed_id, dlc_raw) else {
                parsed.unknown += 1;
                return;
            };
        let payload = &line[tok_ranges[5].1..];
        let mut clean = [0u8; 256];
        let mut clen = 0usize;
        for &b in payload {
            if b == b' ' || b == b'\t' || b == b'\r' || b == b'\n' { continue; }
            if clen >= clean.len() { clen = clean.len(); break; }
            clean[clen] = b; clen += 1;
        }
        let n = parse_hex_payload(&clean[..clen], payload_buf);
        if dlc_raw == 0 || n == 0 {
            parsed.remote += 1;
            return;
        }
        let mut t = t_raw;
        if state.relative {
            state.time_acc += t;
            t = state.time_acc;
        }
        let dlc = dlc_raw.min(64) as u8;
        let ext = id_x || can_id > 0x7FF;
        let keep = n.min(64);
        parsed.push_frame(t, can_id, ext, channel as u16, dlc, &payload_buf[..keep]);
        return;
    }

    // ---- CAN FD：time CANFD ch Rx|Tx id brs esi dlccode nbytes data...
    if nt >= 9 && tok(1).eq_ignore_ascii_case(b"CANFD")
        && (tok(3) == b"Rx" || tok(3) == b"Tx")
    {
        let t_raw = parse_time(tok(0));
        let channel = parse_u32(tok(2));
        let parsed_id = parse_id_bytes(tok(4), state.radix);
        let ok_fields = parse_u32(tok(5)).is_some() && parse_u32(tok(6)).is_some()
            && parse_u32(tok(7)).is_some();
        let nbytes = parse_u32(tok(8));
        let (Some(t_raw), Some(channel), Some((can_id, id_x)), true, Some(nbytes)) =
            (t_raw, channel, parsed_id, ok_fields, nbytes) else {
                parsed.unknown += 1;
                return;
            };
        let payload = &line[tok_ranges[8].1..];
        let mut clean = [0u8; 256];
        let mut clen = 0usize;
        for &b in payload {
            if b == b' ' || b == b'\t' || b == b'\r' || b == b'\n' { continue; }
            if clen >= clean.len() { clen = clean.len(); break; }
            clean[clen] = b; clen += 1;
        }
        let n = parse_hex_payload(&clean[..clen], payload_buf);
        if nbytes == 0 || n == 0 {
            parsed.remote += 1;
            return;
        }
        let mut t = t_raw;
        if state.relative {
            state.time_acc += t;
            t = state.time_acc;
        }
        let keep = (nbytes.min(64) as usize).min(n);
        let dlc = nbytes.min(64) as u8;
        let ext = id_x || can_id > 0x7FF;
        parsed.push_frame(t, can_id, ext, channel as u16, dlc, &payload_buf[..keep]);
        parsed.fd += 1;
        return;
    }

    // ---- 远程帧：time ch id Rx|Tx r dlc
    if nt == 6 && (tok(3) == b"Rx" || tok(3) == b"Tx")
        && tok(4).len() == 1 && (tok(4)[0] == b'r' || tok(4)[0] == b'R')
        && parse_u32(tok(5)).is_some()
        && parse_time(tok(0)).is_some()
        && parse_u32(tok(1)).is_some()
        && parse_id_bytes(tok(2), state.radix).is_some()
    {
        parsed.remote += 1;
        return;
    }

    let low: Vec<u8> = line[start..].iter().map(|b| b.to_ascii_lowercase()).collect();
    if !PREFIXES.iter().any(|p| low.starts_with(p)) {
        parsed.unknown += 1;
    }
}

fn parse_asc_impl(path: &str, cancelled: &dyn Fn() -> bool,
                  progress: &dyn Fn(u64, u64, u64)) -> Result<Parsed, String> {
    let file = File::open(path).map_err(|e| e.to_string())?;
    let mut reader = BufReader::with_capacity(8 * 1024 * 1024, file);
    let mut parsed = Parsed::new();
    let mut state = HeaderState { relative: false, radix: 16, time_acc: 0.0 };
    let mut tok_ranges: Vec<(usize, usize)> = Vec::with_capacity(16);
    let mut payload_buf = [0u8; 64];
    let mut line: Vec<u8> = Vec::with_capacity(256);
    let mut lines: u64 = 0;
    let mut pos: u64 = 0;
    let mut first_line = true;
    loop {
        line.clear();
        let n = reader.read_until(b'\n', &mut line).map_err(|e| e.to_string())?;
        if n == 0 { break; }
        lines += 1;
        pos += n as u64;
        if first_line {
            first_line = false;
            if line.starts_with(&[0xEF, 0xBB, 0xBF]) {
                line.drain(..3);
            }
        }
        if lines % 32768 == 0 {
            if cancelled() {
                parsed.cancelled = true;
                break;
            }
            progress(lines, parsed.frames, pos);
        }
        parse_line(&line, &mut state, &mut parsed, &mut tok_ranges, &mut payload_buf);
    }
    Ok(parsed)
}

#[pyfunction]
#[pyo3(signature = (path, progress=None, cancel=None))]
fn parse_asc(py: Python<'_>, path: &str, progress: Option<PyObject>,
             cancel: Option<PyObject>) -> PyResult<PyObject> {
    let p = progress;
    let c = cancel;
    let result = py.allow_threads(|| {
        let cancelled = || -> bool {
            match &c {
                Some(cb) => Python::with_gil(|py| {
                    cb.call0(py).ok()
                        .and_then(|v| v.extract::<bool>(py).ok())
                        .unwrap_or(false)
                }),
                None => false,
            }
        };
        let progress_fn = |lines: u64, frames: u64, pos: u64| {
            if let Some(cb) = &p {
                Python::with_gil(|py| {
                    let _ = cb.call1(py, (lines, frames, pos));
                });
            }
        };
        parse_asc_impl(path, &cancelled, &progress_fn)
    });
    let parsed = match result {
        Ok(v) => v,
        Err(e) => return Err(pyo3::exceptions::PyIOError::new_err(e)),
    };

    let dict = PyDict::new(py);
    let f64_bytes: Vec<u8> = parsed.times.iter().flat_map(|v| v.to_le_bytes()).collect();
    let u32_bytes: Vec<u8> = parsed.ids.iter().flat_map(|v| v.to_le_bytes()).collect();
    let u16_bytes: Vec<u8> = parsed.channels.iter().flat_map(|v| v.to_le_bytes()).collect();
    dict.set_item("time", PyBytes::new(py, &f64_bytes))?;
    dict.set_item("can_id", PyBytes::new(py, &u32_bytes))?;
    dict.set_item("ext", PyBytes::new(py, &parsed.exts))?;
    dict.set_item("channel", PyBytes::new(py, &u16_bytes))?;
    dict.set_item("dlc", PyBytes::new(py, &parsed.dlcs))?;
    dict.set_item("data", PyBytes::new(py, &parsed.data))?;
    dict.set_item("width", parsed.width)?;
    dict.set_item("frames", parsed.frames)?;
    dict.set_item("unknown", parsed.unknown)?;
    dict.set_item("fd", parsed.fd)?;
    dict.set_item("remote", parsed.remote)?;
    dict.set_item("cancelled", parsed.cancelled)?;
    match parsed.date_line {
        Some(line) => {
            let s = String::from_utf8_lossy(&line).to_string();
            dict.set_item("date_line", s)?;
        }
        None => dict.set_item("date_line", py.None())?,
    }
    Ok(dict.into())
}

#[pymodule]
fn _rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(parse_asc, m)?)?;
    m.add("__version__", "0.1.0")?;
    Ok(())
}
