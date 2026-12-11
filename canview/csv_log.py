# -*- coding: utf-8 -*-
"""通用 CSV 记录导入。

CSV 没有统一格式，这里按列映射读：时间、ID 是必选列，通道/DLC 可选，
数据既可以是一列十六进制文本（"11 22 33" 或 "112233"），也可以是连续的字节列。
"""
from __future__ import annotations

import csv as _csv
from dataclasses import dataclass

import numpy as np

from .asc import BATCH_LINES, Batch


@dataclass
class CsvOptions:
    """CSV 列映射。列号从 0 开始。"""

    delimiter: str = ','
    has_header: bool = True
    time_col: int = 0
    time_scale: float = 1.0        # 毫秒文件填 0.001
    id_col: int = 1
    id_radix: int = 16            # 0 = 自动（有 0x 或字母按 16，否则 10）
    channel_col: int | None = None
    dlc_col: int | None = None
    data_col: int | None = 2       # 单列十六进制文本
    data_first_col: int | None = None  # 或连续字节列
    data_count: int = 8


@dataclass
class CsvSniff:
    delimiter: str
    rows: list[list[str]]
    options: CsvOptions
    data_start: int = 0
    encoding: str = 'utf-8-sig'


def _read_head(path: str, limit: int = 200) -> tuple[list[str], str]:
    """读文件开头，按 utf-8 / GBK 依次尝试解码，返回前 limit 行和编码。"""
    with open(path, 'rb') as fh:
        raw = fh.read(256 * 1024)
    for enc in ('utf-8-sig', 'gbk'):
        try:
            text = raw.decode(enc)
            return text.splitlines()[:limit], enc
        except UnicodeDecodeError:
            continue
    return raw.decode('latin-1', 'replace').splitlines()[:limit], 'latin-1'


def _guess_delimiter(line: str) -> str:
    counts = {d: line.count(d) for d in (',', ';', '\t')}
    best = max(counts, key=counts.get)
    return best if counts[best] else ','


def sniff_csv(path: str) -> CsvSniff:
    """猜分隔符、表头和常见列名，给导入对话框做默认值。"""
    lines, encoding = _read_head(path)
    body = [line for line in lines if line.strip() and not line.lstrip().startswith('#')]
    if not body:
        return CsvSniff(delimiter=',', rows=[], options=CsvOptions(), encoding=encoding)
    delimiter = _guess_delimiter(body[0])
    rows = [line.split(delimiter) for line in body[:30]]
    first = [cell.strip() for cell in rows[0]]

    # 第一行的时间列不是数字就当表头
    has_header = True
    try:
        float(first[0])
        has_header = False
    except (ValueError, IndexError):
        has_header = True

    options = CsvOptions(delimiter=delimiter, has_header=has_header)
    if has_header:
        names = [cell.lower() for cell in first]

        def find(*words):
            for index, name in enumerate(names):
                if any(word in name for word in words):
                    return index
            return None

        time_col = find('time', '时间', 'timestamp', 'zeit')
        id_col = find('id', 'identifier', '帧', '报文')
        channel = find('channel', 'chan', 'bus', '通道')
        dlc = find('dlc', 'len', 'length', '长度')
        data = find('data', '数据', 'payload', 'byte')
        if time_col is not None:
            options.time_col = time_col
        if id_col is not None:
            options.id_col = id_col
        options.channel_col = channel
        options.dlc_col = dlc
        if data is not None:
            options.data_col = data
    return CsvSniff(delimiter=delimiter, rows=rows, options=options,
                    data_start=1 if has_header else 0, encoding=encoding)


def _parse_id(text: str, radix: int) -> tuple[int, bool]:
    """ID 文本转数值。结尾 x 或超过 0x7FF 视为扩展帧。"""
    text = text.strip()
    extended = text.lower().endswith('x')
    if extended:
        text = text[:-1]
    base = radix
    if text.lower().startswith('0x'):
        text = text[2:]
        base = 16
    elif base == 0:
        base = 16 if any(c in 'abcdefABCDEF' for c in text) else 10
    value = int(text, base)
    return value, extended or value > 0x7FF


def _parse_data(text: str) -> bytes:
    """'11 22 33'、'112233'、'0x11,0x22' 都转成字节串。"""
    text = text.strip().replace(',', ' ').replace(':', ' ')
    parts = text.replace('0x', ' ').replace('0X', ' ').split()
    if not parts:
        return b''
    if len(parts) == 1 and len(parts[0]) > 2 and len(parts[0]) % 2 == 0:
        return bytes.fromhex(parts[0])
    return bytes(int(part, 16) for part in parts)


class CsvReader:
    """按列映射读 CSV。接口和 AscReader 一致。"""

    def __init__(self, path: str, options: CsvOptions, progress=None,
                 cancel=None, limit: int | None = None,
                 encoding: str | None = None) -> None:
        self.path = path
        self.options = options
        self.progress = progress
        self.cancel = cancel
        self.limit = limit
        self.encoding = encoding
        self.lines = 0
        self.frames = 0
        self.unknown = 0
        self.fd_frames = 0
        self.remote_frames = 0
        self.pos = 0
        self.start_datetime = None
        self._time_base: float | None = None

    def __iter__(self):
        opts = self.options
        if self.encoding is None:
            _, self.encoding = _read_head(self.path, limit=1)

        t_buf: list[float] = []
        id_buf: list[int] = []
        ext_buf: list[bool] = []
        ch_buf: list[int] = []
        dlc_buf: list[int] = []
        data_buf: list[bytes] = []
        width = 8

        def flush():
            nonlocal t_buf, id_buf, ext_buf, ch_buf, dlc_buf, data_buf, width
            if not t_buf:
                return None
            n = len(t_buf)
            arr = np.zeros((n, width), dtype=np.uint8)
            for i, payload in enumerate(data_buf):
                if payload:
                    arr[i, :len(payload)] = np.frombuffer(payload, dtype=np.uint8)
            batch = Batch(
                time=np.array(t_buf, dtype=np.float64),
                can_id=np.array(id_buf, dtype=np.uint32),
                ext=np.array(ext_buf, dtype=np.bool_),
                channel=np.array(ch_buf, dtype=np.uint16),
                dlc=np.array(dlc_buf, dtype=np.uint8),
                data=arr,
            )
            t_buf, id_buf, ext_buf, ch_buf, dlc_buf, data_buf = [], [], [], [], [], []
            width = 8
            return batch

        with open(self.path, 'r', encoding=self.encoding, errors='replace',
                  newline='') as fh:
            reader = _csv.reader(fh, delimiter=opts.delimiter)
            for row in reader:
                self.lines += 1
                if self.cancel is not None and self.cancel():
                    return
                if self.progress is not None and self.lines % 20000 == 0:
                    self.progress(self.lines, self.frames, self.lines)
                if not row or (len(row) == 1 and not row[0].strip()):
                    continue
                if opts.has_header and self.lines == 1:
                    continue
                if self.limit is not None and self.frames >= self.limit:
                    break
                try:
                    t = float(row[opts.time_col]) * opts.time_scale
                    can_id, extended = _parse_id(row[opts.id_col], opts.id_radix)
                    dlc = None
                    if opts.dlc_col is not None:
                        dlc = int(row[opts.dlc_col])
                    if opts.channel_col is not None:
                        channel = int(row[opts.channel_col])
                    else:
                        channel = 1
                    if opts.data_col is not None:
                        data = _parse_data(row[opts.data_col])
                    else:
                        first = opts.data_first_col or 0
                        count = dlc if dlc else opts.data_count
                        data = bytes(int(cell, 16) for cell in row[first:first + count])
                except (ValueError, IndexError):
                    self.unknown += 1
                    continue

                # 绝对时间戳（如 candump 的 epoch 秒）归一化到从 0 开始
                if self._time_base is None:
                    self._time_base = t if t > 1e9 else 0.0
                t -= self._time_base

                length = len(data) if dlc is None else min(dlc, len(data), 64)
                width = max(width, len(data))
                t_buf.append(t)
                id_buf.append(can_id)
                ext_buf.append(extended)
                ch_buf.append(channel)
                dlc_buf.append(min(length, 64))
                data_buf.append(data)
                self.frames += 1
                if len(data_buf) >= BATCH_LINES:
                    batch = flush()
                    if batch is not None:
                        yield batch

        batch = flush()
        if batch is not None:
            yield batch
