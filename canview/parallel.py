# -*- coding: utf-8 -*-
"""多进程解析：每个文件在子进程里读成 numpy 数组，主进程按顺序合并。

解析是纯计算，不碰界面；子进程只 import 解析器和 numpy，不 import Qt。
"""
from __future__ import annotations

import traceback

import numpy as np

from .readers import open_reader


def parse_file(job):
    """读一个文件，返回数组和统计。job = (路径, CSV 列映射)。

    返回值是普通 dict（可 pickle）：
      time/can_id/ext/channel/dlc/data  按列数据
      frames/unknown/fd/remote          统计
      start_datetime                    文件头里的起始时间
    出错时返回 {'path': ..., 'error': traceback}，由主进程决定怎么报。
    """
    path, csv_options = job
    try:
        reader = open_reader(path, csv_options=csv_options)
        chunks = list(reader)
        total = sum(len(batch.time) for batch in chunks)
        width = max((batch.data.shape[1] for batch in chunks), default=8)
        data = np.zeros((total, width), dtype=np.uint8)
        pos = 0
        for batch in chunks:
            count = len(batch.time)
            data[pos:pos + count, :batch.data.shape[1]] = batch.data
            pos += count

        def join(name, dtype):
            if not chunks:
                return np.zeros(0, dtype=dtype)
            return np.concatenate([getattr(batch, name) for batch in chunks])

        return {
            'path': path,
            'frames': reader.frames,
            'unknown': reader.unknown,
            'fd': reader.fd_frames,
            'remote': reader.remote_frames,
            'start_datetime': reader.start_datetime,
            'time': join('time', np.float64),
            'can_id': join('can_id', np.uint32),
            'ext': join('ext', np.bool_),
            'channel': join('channel', np.uint16),
            'dlc': join('dlc', np.uint8),
            'data': data,
        }
    except Exception:
        return {'path': path, 'error': traceback.format_exc()}
