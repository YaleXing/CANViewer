# -*- coding: utf-8 -*-
"""PEAK TRC 文本日志解析。

支持 1.0 / 1.1 / 1.3 / 2.0 / 2.1 几种常见写法：
- 1.x 是固定列（版本不同列数不同）
- 2.x 由文件头的 ;$COLUMNS=N,O,T,B,I,d,R,L,D 声明列顺序
时间在文件里是毫秒偏移，加上 ;$STARTTIME 换算成起始时刻。
"""
from __future__ import annotations

import datetime
import re

import numpy as np

from .asc import BATCH_LINES, Batch

# ;$COLUMNS=N,O,T,B,I,d,R,L,D
_RE_COLUMNS = re.compile(rb'^\s*;\$COLUMNS=(.+)$')
_RE_VERSION = re.compile(rb'^\s*;\$FILEVERSION=([\d.]+)')
_RE_STARTTIME = re.compile(rb'^\s*;\$STARTTIME=([\d.]+)', re.M)

# CAN FD 的 DLC 码对应的实际字节数
_FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)

# 2.x 里算 FD 的类型
_FD_TYPES = {b'FD', b'FB', b'FE', b'BI'}


def start_datetime_from_header(data: bytes):
    """文件头里的 $STARTTIME（OLE 日期）转 datetime，给分段排序用。"""
    m = _RE_STARTTIME.search(data)
    if not m:
        return None
    try:
        days = float(m.group(1))
        return datetime.datetime(1899, 12, 30) + datetime.timedelta(days=days)
    except (ValueError, OverflowError):
        return None


class TrcReader:
    """迭代读取 TRC。接口和 AscReader 一致。"""

    def __init__(self, path: str, progress=None, cancel=None) -> None:
        self.path = path
        self.progress = progress
        self.cancel = cancel
        self.lines = 0
        self.frames = 0
        self.unknown = 0
        self.fd_frames = 0
        self.remote_frames = 0
        self.pos = 0
        self.start_datetime = None
        self.version = ''
        self.columns: dict[bytes, int] = {}

    # ------------------------------------------------------------------ 文件头
    def _parse_header(self, fh):
        """读文件头里的版本、起始时间、列定义；返回第一条数据行。"""
        first = b''
        for line in fh:
            self.lines += 1
            self.pos += len(line)
            if not line.strip():
                continue
            m = _RE_VERSION.match(line)
            if m is not None:
                self.version = m.group(1).decode('ascii')
                continue
            m = _RE_STARTTIME.match(line)
            if m is not None:
                # OLE 自动化日期：1899-12-30 起的天数
                days = float(m.group(1))
                try:
                    self.start_datetime = (
                        datetime.datetime(1899, 12, 30) + datetime.timedelta(days=days))
                except OverflowError:
                    self.start_datetime = None
                continue
            m = _RE_COLUMNS.match(line)
            if m is not None:
                names = m.group(1).split(b',')
                self.columns = {name.strip(): i for i, name in enumerate(names)}
                continue
            if line.lstrip().startswith(b';'):
                continue
            first = line
            break
        return first

    # ------------------------------------------------------------------ 逐行
    def _parse_line(self, line: bytes, emit) -> None:
        """解析一条数据行，能认出的帧交给 emit。"""
        text = line.strip()
        if not text:
            return
        fields = text.split()
        try:
            if self.columns:
                self._parse_v2(fields, emit)
            elif len(fields) > 3 and fields[0].endswith(b')'):
                self._parse_v1(fields, emit)
            else:
                self.unknown += 1
        except (ValueError, IndexError):
            self.unknown += 1

    def _parse_v1(self, fields, emit) -> None:
        """1.x：N) 时间 [总线] [方向] ID [保留] DLC 数据...，各版本列数不同。"""
        # 1.0 没有方向和总线列；1.1 有方向；1.3 方向前多一列总线，DLC 后多一列保留
        if self.version.startswith('1.3'):
            bus, direction, id_text, dlc_text, data_start = (
                fields[2], fields[3], fields[4], fields[6], 7)
        elif self.version.startswith('1.1'):
            bus, direction, id_text, dlc_text, data_start = (
                b'1', fields[2], fields[3], fields[4], 5)
        else:
            bus, direction, id_text, dlc_text, data_start = (
                b'1', b'Rx', fields[2], fields[3], 4)
        if direction not in (b'Rx', b'Tx'):
            # 状态行（Warng / 总线错误等）
            self.unknown += 1
            return
        if id_text.upper() == b'FFFFFFFF':
            # 1.0 的总线信息行
            self.unknown += 1
            return
        t = float(fields[1]) / 1000.0
        can_id = int(id_text, 16)
        # TRC 不标记扩展帧，按数值判断（和 ASC 的处理一致）
        extended = can_id > 0x7FF
        dlc = int(dlc_text)
        if len(fields) > data_start and fields[data_start] == b'RTR':
            self.remote_frames += 1
            return
        data = bytes(int(b, 16) for b in fields[data_start:data_start + min(dlc, 8)])
        emit(t, can_id, extended, int(bus), min(dlc, 8), data)

    def _parse_v2(self, fields, emit) -> None:
        """2.x：按 ;$COLUMNS 声明的列取字段。"""
        col = self.columns
        kind = fields[col[b'T']] if b'T' in col else b''
        if kind not in _FD_TYPES and kind not in (b'DT', b'RR'):
            # ST 状态、错误行等
            self.unknown += 1
            return
        t = float(fields[col[b'O']]) / 1000.0
        id_text = fields[col[b'I']]
        can_id = int(id_text, 16)
        # TRC 不标记扩展帧，按数值判断（和 ASC 的处理一致）
        extended = can_id > 0x7FF
        bus = int(fields[col[b'B']]) if b'B' in col else 1
        is_fd = kind in _FD_TYPES
        if b'l' in col:
            length = int(fields[col[b'l']])
        else:
            length = int(fields[col[b'L']])
            if is_fd and 0 <= length <= 15:
                length = _FD_LENGTHS[length]
        if kind == b'RR':
            self.remote_frames += 1
            return
        data = b''
        if b'D' in col and length:
            data = bytes.fromhex(b' '.join(fields[col[b'D']:]).decode('ascii'))
            data = data[:min(length, 64)]
        emit(t, can_id, extended, bus, min(length, 64), data)
        if is_fd:
            self.fd_frames += 1

    # ------------------------------------------------------------------ 主循环
    def __iter__(self):
        t_buf: list[float] = []
        id_buf: list[int] = []
        ext_buf: list[bool] = []
        ch_buf: list[int] = []
        dlc_buf: list[int] = []
        data_buf: list[bytes] = []
        width = 8

        def emit(t, can_id, ext, channel, dlc, payload):
            nonlocal width
            width = max(width, len(payload))
            t_buf.append(t)
            id_buf.append(can_id)
            ext_buf.append(ext)
            ch_buf.append(channel)
            dlc_buf.append(dlc)
            data_buf.append(payload)
            self.frames += 1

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

        with open(self.path, 'rb', buffering=4 * 1024 * 1024) as fh:
            first = self._parse_header(fh)
            if first:
                self._parse_line(first, emit)
            for line in fh:
                self.lines += 1
                self.pos += len(line)
                if self.cancel is not None and self.cancel():
                    return
                if self.progress is not None and self.lines % 20000 == 0:
                    self.progress(self.lines, self.frames, self.pos)
                self._parse_line(line, emit)
                if len(data_buf) >= BATCH_LINES:
                    batch = flush()
                    if batch is not None:
                        yield batch

        batch = flush()
        if batch is not None:
            yield batch
