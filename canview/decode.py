# -*- coding: utf-8 -*-
"""信号解码：把 (N, 字节) 的原始数据按 DBC 位定义拆成物理值。

全部走 numpy，一次算一整列，不给单帧写循环。
"""
from __future__ import annotations

import numpy as np

from .dbc import Message, Signal


def extract_raw(data: np.ndarray, sig: Signal) -> np.ndarray:
    """取信号原始值（未乘 factor/offset）。data 形状 (N, 字节数)。"""
    n = data.shape[0]
    if n == 0:
        return np.zeros(0, dtype=np.uint64)
    need = (sig.start + sig.length + 7) // 8
    if data.shape[1] < need:
        # 实际帧比 DBC 定义短（DLC 变小），缺的字节补 0
        pad = np.zeros((n, need - data.shape[1]), dtype=np.uint8)
        data = np.hstack((data, pad))

    if sig.little_endian:
        return _extract_intel(data, sig)
    return _extract_motorola(data, sig)


def _mask(length: int) -> np.uint64:
    if length >= 64:
        return np.uint64(0xFFFFFFFFFFFFFFFF)
    return np.uint64((1 << length) - 1)


def _extract_intel(data: np.ndarray, sig: Signal) -> np.ndarray:
    """Intel：start 是最低位，位号按 byte*8+bit 递增。"""
    start, length = sig.start, sig.length
    byte, bit = start >> 3, start & 7

    # 常见对齐情况直接读整字节，少跑几十次移位
    if bit == 0 and length in (8, 16, 32):
        width = length // 8
        chunk = np.ascontiguousarray(data[:, byte:byte + width])
        dtype = {8: '<u1', 16: '<u2', 32: '<u4'}[length]
        return chunk.view(dtype)[:, 0].astype(np.uint64)
    if bit == 0 and length == 64:
        chunk = np.ascontiguousarray(data[:, byte:byte + 8])
        return chunk.view('<u8')[:, 0]

    # 把覆盖到的字节按小端拼进 uint64，再右移、截位
    count = (bit + length + 7) // 8
    if count <= 8:
        acc = np.zeros(data.shape[0], dtype=np.uint64)
        for i in range(count):
            acc |= data[:, byte + i].astype(np.uint64) << np.uint64(8 * i)
        return (acc >> np.uint64(bit)) & _mask(length)

    # 64 位且不对齐，跨 9 字节，拆成两段算
    lo_bits = 64 - bit
    hi_bits = length - lo_bits
    lo = _extract_intel(data[:, :byte + 8], Signal('', start, lo_bits, True, False))
    hi = _extract_intel(data[:, byte + 8:], Signal('', 0, hi_bits, True, False))
    return lo | (hi << np.uint64(lo_bits))


def _extract_motorola(data: np.ndarray, sig: Signal) -> np.ndarray:
    """Motorola：start 是最高位，字节内从高到低，跨字节时跳到下一字节的 bit7。"""
    start, length = sig.start, sig.length

    # 整字节对齐（start 落在字节最后一位）的老套路，先拼字节再截位
    if start & 7 == 7 and length % 8 == 0:
        first = start >> 3
        width = length // 8
        chunk = data[:, first:first + width]
        acc = np.zeros(data.shape[0], dtype=np.uint64)
        for i in range(width):
            acc = (acc << np.uint64(8)) | chunk[:, i].astype(np.uint64)
        return acc

    bits = []
    pos = start
    for _ in range(length):
        bits.append(pos)
        pos = pos + 15 if pos & 7 == 0 else pos - 1

    acc = np.zeros(data.shape[0], dtype=np.uint64)
    for pos in bits:
        acc = (acc << np.uint64(1)) | ((data[:, pos >> 3] >> np.uint8(pos & 7)) & np.uint8(1)).astype(np.uint64)
    return acc


def to_int(raw: np.ndarray, sig: Signal) -> np.ndarray:
    """无符号原始值转有符号整数。"""
    if sig.float_type:
        return raw
    if not sig.signed:
        return raw
    if sig.length >= 64:
        return raw.astype(np.int64)
    out = raw.astype(np.int64)
    sign_bit = np.uint64(1) << np.uint64(sig.length - 1)
    out[(raw & sign_bit) != 0] -= (1 << sig.length)
    return out


def to_phys(raw: np.ndarray, sig: Signal) -> np.ndarray:
    """原始值 → 物理值。浮点信号直接按 IEEE754 解释。"""
    if sig.float_type == 1:
        values = raw.astype(np.uint32).view(np.float32).astype(np.float64)
    elif sig.float_type == 2:
        values = raw.view(np.float64)
    else:
        values = to_int(raw, sig).astype(np.float64)
    if sig.factor != 1.0:
        values = values * sig.factor
    if sig.offset != 0.0:
        values = values + sig.offset
    return values


def mux_signal(msg: Message) -> Signal | None:
    """报文里的多路复用开关信号（M，不带 mX）。"""
    for sig in msg.signals:
        if sig.is_multiplexer and sig.mux_value is None:
            return sig
    return None


def decode_message(store, key, msg: Message) -> dict[str, np.ndarray]:
    """整条报文全解，返回 信号名 → 物理值数组（多路复用无效处为 NaN）。"""
    data = store.data(key)
    switch_sig = mux_signal(msg)
    has_mux = switch_sig is not None and any(s.mux_value is not None for s in msg.signals)
    switch_raw = extract_raw(data, switch_sig) if has_mux else None

    result: dict[str, np.ndarray] = {}
    for sig in msg.signals:
        raw = extract_raw(data, sig)
        phys = to_phys(raw, sig)
        if has_mux and sig.mux_value is not None and switch_raw is not None:
            invalid = switch_raw != sig.mux_value
            if invalid.any():
                phys = phys.copy()
                phys[invalid] = np.nan
        result[sig.name] = phys
    return result


def decode_signal(store, key, msg: Message, sig: Signal) -> np.ndarray:
    """只解一个信号，画曲线时用。"""
    data = store.data(key)
    phys = to_phys(extract_raw(data, sig), sig)
    switch_sig = mux_signal(msg)
    if switch_sig is not None and sig.mux_value is not None:
        switch_raw = extract_raw(data, switch_sig)
        invalid = switch_raw != sig.mux_value
        if invalid.any():
            phys = phys.copy()
            phys[invalid] = np.nan
    return phys


def _values_from_row(row: np.ndarray, msg: Message) -> dict[str, tuple[int, float, bool]]:
    """解一行数据的全部信号，返回 名字 → (原始值, 物理值, 是否有效)。"""
    switch_sig = mux_signal(msg)
    switch_raw = int(extract_raw(row, switch_sig)[0]) if switch_sig is not None else None

    result = {}
    for sig in msg.signals:
        raw = int(extract_raw(row, sig)[0])
        valid = True
        if switch_sig is not None and sig.mux_value is not None:
            valid = switch_raw == sig.mux_value
        phys = float(to_phys(np.array([raw], dtype=np.uint64), sig)[0])
        result[sig.name] = (raw, phys, valid)
    return result


def latest_values(store, key, msg: Message) -> dict[str, tuple[int, float, bool]]:
    """只解最后一帧，给信号表显示当前值。返回 名字 → (原始值, 物理值, 是否有效)。"""
    data = store.data(key)
    if len(data) == 0:
        return {}
    return _values_from_row(data[-1:], msg)


def values_at(store, key, msg: Message, t: float) -> dict[str, tuple[int, float, bool]]:
    """解 t 时刻之前最近一帧，回放时信号表用。t 之前的帧不存在时返回空。"""
    times = store.times(key)
    if len(times) == 0:
        return {}
    index = int(np.searchsorted(times, t, 'right')) - 1
    if index < 0:
        return {}
    return _values_from_row(store.data(key)[index:index + 1], msg)


def values_from_payload(msg: Message, data: bytes) -> dict[str, tuple[int, float, bool]]:
    """一帧原始字节按报文定义解码，J1939 重组报文和 CSV 预览都用。"""
    row = np.frombuffer(bytes(data), dtype=np.uint8).reshape(1, -1)
    return _values_from_row(row, msg)
