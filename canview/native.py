# -*- coding: utf-8 -*-
"""Rust 加速的 ASC 解析（native/_rust，编译后拷成 canview/_rust.pyd）。

没编译扩展时 available() 返回 False，调用方回退到纯 Python AscReader。
"""
from __future__ import annotations

import numpy as np

from .asc import BATCH_LINES, Batch, parse_date_line

try:
    from . import _rust
except ImportError:
    _rust = None


def available() -> bool:
    return _rust is not None


def parse_asc_result(path: str, progress=None, cancel=None):
    """整文件解析，返回 dict（每列是 bytes + 统计信息）。"""
    return _rust.parse_asc(path, progress, cancel)


def result_datetime(res):
    line = res.get('date_line')
    if not line:
        return None
    try:
        return parse_date_line(line.encode('ascii', 'ignore'))
    except Exception:
        return None


def result_arrays(res):
    n = int(res['frames'])
    width = int(res['width'])
    time = np.frombuffer(res['time'], dtype=np.float64)
    can_id = np.frombuffer(res['can_id'], dtype=np.uint32)
    ext = np.frombuffer(res['ext'], dtype=np.uint8).astype(np.bool_)
    channel = np.frombuffer(res['channel'], dtype=np.uint16)
    dlc = np.frombuffer(res['dlc'], dtype=np.uint8)
    data = np.frombuffer(res['data'], dtype=np.uint8).reshape(n, width)
    return time, can_id, ext, channel, dlc, data


def iter_batches(res, chunk: int = BATCH_LINES):
    """把解析结果按 20 万帧切批，和 AscReader 的输出形状一致。"""
    time, can_id, ext, channel, dlc, data = result_arrays(res)
    n = len(time)
    for s in range(0, n, chunk):
        e = min(n, s + chunk)
        yield Batch(time=time[s:e], can_id=can_id[s:e], ext=ext[s:e],
                    channel=channel[s:e], dlc=dlc[s:e], data=data[s:e])


class NativeAscReader:
    """接口与 AscReader 相同，迭代时把整个文件交给 Rust 解析。"""

    def __init__(self, path: str, progress=None, cancel=None) -> None:
        self.path = path
        self.progress = progress
        self.cancel = cancel
        self.frames = 0
        self.unknown = 0
        self.fd_frames = 0
        self.remote_frames = 0
        self.lines = 0
        self.pos = 0
        self.start_datetime = None
        self.cancelled = False
        self._result = None

    def __iter__(self):
        res = parse_asc_result(self.path, self.progress, self.cancel)
        self._result = res
        self.frames = int(res['frames'])
        self.unknown = int(res['unknown'])
        self.fd_frames = int(res['fd'])
        self.remote_frames = int(res['remote'])
        self.cancelled = bool(res['cancelled'])
        self.start_datetime = result_datetime(res)
        yield from iter_batches(res)
