# -*- coding: utf-8 -*-
"""Vector ASC 日志解析。

支持经典帧和 CAN FD 两种记录行，只取时间、通道、ID、方向、DLC、数据。
date/base/Begin Triggerblock/错误帧/统计行直接跳过。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

# 0.025000 1 12345678x Rx d 8 ff ff e5 ff ff ff ff ff
# ID 可能带 0x 前缀（有些工具这么导出），扩展帧后面再跟一个 x
_ID_TEXT = r'((?:0[xX])?[0-9A-Fa-f]+)(x?)'
_RE_CLASSIC = re.compile(
    rb'^\s*([\d.]+)\s+(\d+)\s+' + _ID_TEXT.encode() + rb'\s+(Rx|Tx)\s+[dD]\s+(\d+)\s*(.*)$')

# 0.002000 CANFD 1 Rx 18FEF100x 1 0 8 8 00 11 22 ...
# 字段依次是 BRS、ESI、DLC 码、实际字节数
_RE_FD = re.compile(
    rb'^\s*([\d.]+)\s+[Cc][Aa][Nn][Ff][Dd]\s+(\d+)\s+(Rx|Tx)\s+'
    + _ID_TEXT.encode() + rb'\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*(.*)$')

# 0.100000 1 123 Rx r 8
_RE_REMOTE = re.compile(
    rb'^\s*([\d.]+)\s+(\d+)\s+' + _ID_TEXT.encode() + rb'\s+(Rx|Tx)\s+[rR]\s+(\d+)\s*$')

_RE_DATE = re.compile(
    rb'^date\s+\w+\s+(\w+)\s+(\d{1,2})\s+(\d{1,2}):(\d{1,2}):(\d{1,2})(?:\.(\d+))?'
    rb'(?:\s*([AP])M)?\s+(\d{4})',
    re.I)

BATCH_LINES = 200_000

_MONTHS = {b'jan': 1, b'feb': 2, b'mar': 3, b'apr': 4, b'may': 5, b'jun': 6,
           b'jul': 7, b'aug': 8, b'sep': 9, b'oct': 10, b'nov': 11, b'dec': 12}


@dataclass
class Batch:
    """一批帧，按列存。data 宽度等于这批里最大的实际字节数。"""

    time: np.ndarray
    can_id: np.ndarray
    ext: np.ndarray
    channel: np.ndarray
    dlc: np.ndarray
    data: np.ndarray


class AscReader:
    """迭代读取 ASC。每 BATCH_LINES 行吐一批，上层直接往 FrameStore 里塞。"""

    def __init__(self, path: str, progress=None, cancel=None) -> None:
        self.path = path
        self.progress = progress
        self.cancel = cancel
        self.lines = 0
        self.frames = 0
        self.unknown = 0
        self.fd_frames = 0
        self.remote_frames = 0
        self.pos = 0  # 已读字节数，给进度条用
        self.start_datetime = None  # 文件头 date 行解析出来的起始时刻
        self.relative = False  # base ... timestamps relative 时时间戳是帧间隔
        self.radix = 16  # base hex/dec，个别工具会导出十进制 ID

    def __iter__(self):
        t_buf: list[float] = []
        id_buf: list[int] = []
        ext_buf: list[bool] = []
        ch_buf: list[int] = []
        dlc_buf: list[int] = []
        data_buf: list[bytes] = []
        width = 8
        time_acc = 0.0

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
                channel=np.array(ch_buf, dtype=np.uint8),
                dlc=np.array(dlc_buf, dtype=np.uint8),
                data=arr,
            )
            t_buf, id_buf, ext_buf, ch_buf, dlc_buf, data_buf = [], [], [], [], [], []
            width = 8
            return batch

        with open(self.path, 'rb', buffering=4 * 1024 * 1024) as fh:
            for line in fh:
                self.lines += 1
                self.pos += len(line)
                if self.cancel is not None and self.cancel():
                    return
                if self.progress is not None and self.lines % 20000 == 0:
                    self.progress(self.lines, self.frames, self.pos)

                # 常见非数据行先挡掉，省得每条都跑正则
                if not line:
                    continue
                if line.startswith(b'\xef\xbb\xbf'):
                    line = line[3:]
                if line[0] in (0x20, 0x09):
                    line = line.lstrip()
                    if not line:
                        continue
                if line[0] < 0x30 or line[0] > 0x39:
                    low = line.lower()
                    if self.start_datetime is None and low.startswith(b'date'):
                        self.start_datetime = parse_date_line(line)
                    elif low.startswith(b'base'):
                        self.relative = b'timestamps relative' in low
                        self.radix = 10 if b'base dec' in low else 16
                    continue

                m = _RE_CLASSIC.match(line)
                if m is not None:
                    payload = m.group(7).strip()
                    dlc = int(m.group(6))
                    data = _hex_bytes(payload)
                    if dlc <= 0 or not data:
                        self.remote_frames += 1
                    else:
                        data = data[:64]
                        width = max(width, len(data))
                        t = float(m.group(1))
                        if self.relative:
                            time_acc += t
                            t = time_acc
                        t_buf.append(t)
                        can_id = _parse_id(m.group(3), self.radix)
                        id_buf.append(can_id)
                        ext_buf.append(m.group(4) == b'x' or can_id > 0x7FF)
                        ch_buf.append(int(m.group(2)))
                        dlc_buf.append(min(dlc, 64))
                        data_buf.append(data)
                        self.frames += 1
                else:
                    m = _RE_FD.match(line)
                    if m is not None:
                        payload = m.group(10).strip()
                        data = _hex_bytes(payload)
                        nbytes = int(m.group(9))  # DLC 码和实际字节数可能不同
                        if nbytes <= 0 or not data:
                            self.remote_frames += 1
                        else:
                            data = data[:min(nbytes, 64)]
                            width = max(width, len(data))
                            t = float(m.group(1))
                            if self.relative:
                                time_acc += t
                                t = time_acc
                            t_buf.append(t)
                            can_id = _parse_id(m.group(4), self.radix)
                            id_buf.append(can_id)
                            ext_buf.append(m.group(5) == b'x' or can_id > 0x7FF)
                            ch_buf.append(int(m.group(2)))
                            dlc_buf.append(min(nbytes, 64))
                            data_buf.append(data)
                            self.frames += 1
                            self.fd_frames += 1
                    elif _RE_REMOTE.match(line) is not None:
                        self.remote_frames += 1
                    else:
                        lw = line.lower()
                        if not lw.startswith((b'date', b'base', b'//', b'begin', b'end',
                                              b'internal', b'no ', b'statistic', b'errorframe',
                                              b'bus', b'start', b'end')):
                            self.unknown += 1

                if len(data_buf) >= BATCH_LINES:
                    batch = flush()
                    if batch is not None:
                        yield batch

        batch = flush()
        if batch is not None:
            yield batch


def _parse_id(text: bytes, radix: int) -> int:
    """ID 可能写成 0x123，也可能是纯十六/十进制数字。"""
    if text[:2].lower() == b'0x':
        return int(text[2:], 16)
    return int(text, radix)


def _hex_bytes(payload: bytes) -> bytes:
    """把 'ff ff e5' 转成 bytes；坏行直接丢，不让整份文件读不下去。"""
    if not payload:
        return b''
    try:
        return bytes.fromhex(payload.decode('ascii'))
    except (ValueError, UnicodeDecodeError):
        return b''


def parse_date_line(line: bytes):
    """date Mon Feb 24 00:00:00 2025 / date Fri Feb 21 12:38:00 PM 2025。

    只认英文月份和 12/24 小时制，认不出返回 None。
    """
    import datetime

    m = _RE_DATE.match(line)
    if not m:
        return None
    month = _MONTHS.get(m.group(1).lower()[:3])
    if month is None:
        return None
    hour = int(m.group(3))
    ampm = m.group(7)
    if ampm:
        # 12 点算 0 点，下午再加 12
        if hour == 12:
            hour = 0
        if ampm.upper() == b'P':
            hour += 12
    sec = int(m.group(5))
    frac = m.group(6)
    micro = 0
    if frac:
        micro = int((frac + b'000000')[:6])
    try:
        return datetime.datetime(int(m.group(8)), month, int(m.group(2)),
                                 hour, int(m.group(4)), sec, micro)
    except ValueError:
        return None
