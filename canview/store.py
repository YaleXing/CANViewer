# -*- coding: utf-8 -*-
"""记录数据仓库。

按 (通道, 扩展帧, CAN ID) 分组，每组单独存 time / dlc / data 三列 numpy 数组。
1M 帧大约占 20MB，不会给每帧建 Python 对象。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# (channel, extended, can_id)
Key = tuple[int, bool, int]


@dataclass
class FileInfo:
    path: str
    frames: int
    t_start: float
    t_end: float
    size: int
    start_datetime: object = None

    @property
    def duration(self) -> float:
        return max(0.0, self.t_end - self.t_start)


class FrameStore:
    def __init__(self) -> None:
        self._chunks_t: dict[Key, list[np.ndarray]] = {}
        self._chunks_d: dict[Key, list[np.ndarray]] = {}
        self._chunks_l: dict[Key, list[np.ndarray]] = {}
        self._widths: dict[Key, int] = {}
        self._counts: dict[Key, int] = {}
        self._t: dict[Key, np.ndarray] = {}
        self._d: dict[Key, np.ndarray] = {}
        self._l: dict[Key, np.ndarray] = {}
        self.files: list[FileInfo] = []
        self.base_datetime = None  # 第一份记录的 date 行，用来给分段文件排时间
        self.t_min = float('inf')
        self.t_max = float('-inf')
        self.frame_count = 0
        self._finalized = False

    # ------------------------------------------------------------------ 写入
    def add_batch(self, batch, offset: float = 0.0) -> None:
        """把 AscReader 吐出来的一批帧拆到各报文下面。"""
        times = batch.time + offset
        self.t_min = min(self.t_min, float(times[0]))
        self.t_max = max(self.t_max, float(times[-1]))
        self.frame_count += len(times)

        # 通道 + 扩展位 + ID 合成一个 uint64，排序后同一报文在数组里是连续一段
        combo = (batch.can_id.astype(np.uint64)
                 | (batch.ext.astype(np.uint64) << 32)
                 | (batch.channel.astype(np.uint64) << 40))
        order = np.argsort(combo, kind='stable')
        sorted_combo = combo[order]
        if len(sorted_combo) == 0:
            return
        cuts = np.flatnonzero(sorted_combo[1:] != sorted_combo[:-1]) + 1
        starts = np.concatenate(([0], cuts))
        ends = np.concatenate((cuts, [len(sorted_combo)]))

        for start, end in zip(starts, ends):
            idx = order[start:end]
            value = int(sorted_combo[start])
            ch = (value >> 40) & 0xFF
            ext = bool((value >> 32) & 1)
            can_id = value & 0x1FFFFFFF
            key = (ch, ext, can_id)

            sub_t = times[idx]
            sub_l = batch.dlc[idx]
            width = int(sub_l.max())
            sub_d = batch.data[idx, :width]
            if key in self._widths:
                width = max(width, self._widths[key])
                if sub_d.shape[1] < width:
                    sub_d = np.pad(sub_d, ((0, 0), (0, width - sub_d.shape[1])))
            self._widths[key] = width

            self._chunks_t.setdefault(key, []).append(sub_t)
            self._chunks_d.setdefault(key, []).append(np.ascontiguousarray(sub_d))
            self._chunks_l.setdefault(key, []).append(sub_l)
            self._counts[key] = self._counts.get(key, 0) + len(sub_t)

    def finalize(self) -> None:
        """把所有分块拼起来，顺带把乱序的时间戳排一下。"""
        if self._finalized:
            return
        self._finalized = True
        for key, chunks in self._chunks_t.items():
            t = np.concatenate(chunks)
            d = np.concatenate(self._chunks_d[key])
            l = np.concatenate(self._chunks_l[key])
            if len(t) > 1 and not np.all(t[1:] >= t[:-1]):
                order = np.argsort(t, kind='stable')
                t = t[order]
                d = d[order]
                l = l[order]
            self._t[key] = t
            self._d[key] = d
            self._l[key] = l
        self._chunks_t.clear()
        self._chunks_d.clear()
        self._chunks_l.clear()

    # ------------------------------------------------------------------ 读取
    def keys(self) -> list[Key]:
        return list(self._t.keys()) if self._finalized else list(self._chunks_t.keys())

    def times(self, key: Key) -> np.ndarray:
        return self._t[key]

    def data(self, key: Key) -> np.ndarray:
        return self._d[key]

    def dlc(self, key: Key) -> np.ndarray:
        return self._l[key]

    def count(self, key: Key) -> int:
        return self._counts.get(key, 0)

    def period_ms(self, key: Key) -> float | None:
        """中位周期。用中位数是为了不被偶发的丢帧/补发带偏。"""
        t = self._t.get(key)
        if t is None or len(t) < 3:
            return None
        dt = np.diff(t)
        dt = dt[dt > 0]
        if len(dt) == 0:
            return None
        return float(np.median(dt)) * 1000.0

    def span(self, key: Key) -> tuple[float, float]:
        t = self._t.get(key)
        if t is None or len(t) == 0:
            return (0.0, 0.0)
        return (float(t[0]), float(t[-1]))

    def duration(self) -> float:
        if self.frame_count == 0:
            return 0.0
        return max(0.0, self.t_max - self.t_min)

    def memory_bytes(self) -> int:
        total = 0
        for t in self._t.values():
            total += t.nbytes
        for d in self._d.values():
            total += d.nbytes
        for l in self._l.values():
            total += l.nbytes
        return total
