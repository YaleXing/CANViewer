# -*- coding: utf-8 -*-
"""J1939 解析：29 位 ID 拆成 PGN / 源地址 / 目标地址，以及多帧传输（TP）重组。

J1939 的 ID：优先级(3) | EDP(1) | DP(1) | PF(8) | PS(8) | SA(8)
- PGN = EDP|DP|PF|PS（PDU1 时 PS 是目标地址，不算进 PGN）
- 多帧报文由 TP.CM（PGN 0xEC00）协商、TP.DT（PGN 0xEB00）分片，这里按会话拼回完整数据
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .decode import values_from_payload

PGN_TP_CM = 0xEC00
PGN_TP_DT = 0xEB00

# TP.CM 控制字节
TP_RTS = 0x10
TP_CTS = 0x11
TP_EOM_ACK = 0x13
TP_BAM = 0x20
TP_ABORT = 0xFF


@dataclass(frozen=True)
class J1939Id:
    priority: int
    pgn: int
    source: int
    destination: int

    @property
    def pdu1(self) -> bool:
        """PDU1 格式（PF < 0xF0），PS 是目标地址。"""
        return (self.pgn >> 8) & 0xFF < 0xF0


def parse_can_id(can_id: int) -> J1939Id:
    """29 位扩展 ID 拆字段。"""
    priority = (can_id >> 26) & 0x7
    edp = (can_id >> 25) & 0x1
    dp = (can_id >> 24) & 0x1
    pf = (can_id >> 16) & 0xFF
    ps = (can_id >> 8) & 0xFF
    source = can_id & 0xFF
    pgn = (edp << 17) | (dp << 16) | (pf << 8) | (ps if pf >= 0xF0 else 0)
    destination = ps if pf < 0xF0 else 0xFF
    return J1939Id(priority, pgn, source, destination)


def can_id_for_pgn(pgn: int, priority: int = 6, source: int = 0,
                   destination: int = 0xFF) -> int:
    """PGN 拼回 29 位 ID，测试和造数据用。"""
    pf = (pgn >> 8) & 0xFF
    ps = destination if pf < 0xF0 else pgn & 0xFF
    return ((priority & 0x7) << 26 | ((pgn >> 17) & 0x1) << 25
            | ((pgn >> 16) & 0x1) << 24 | pf << 16 | ps << 8 | (source & 0xFF))


@dataclass
class ReassembledMessage:
    time: float
    channel: int
    pgn: int
    source: int
    destination: int
    data: bytes


class TransportReassembler:
    """TP.CM / TP.DT 会话重组。按 (通道, 源, 目标) 区分会话。"""

    def __init__(self) -> None:
        self._sessions: dict[tuple, dict] = {}

    def feed(self, channel: int, can_id: int, data: bytes,
             t: float) -> ReassembledMessage | None:
        info = parse_can_id(can_id)
        if info.pgn == PGN_TP_CM and len(data) >= 8:
            self._on_cm(channel, info, data, t)
            return None
        if info.pgn == PGN_TP_DT and len(data) >= 2:
            return self._on_dt(channel, info, data)
        return None

    def _on_cm(self, channel: int, info: J1939Id, data: bytes, t: float) -> None:
        control = data[0]
        key = (channel, info.source, info.destination)
        if control in (TP_RTS, TP_BAM):
            size = data[1] | data[2] << 8
            self._sessions[key] = {
                'pgn': data[5] | data[6] << 8 | data[7] << 16,
                'size': size,
                'packets': data[3],
                'data': bytearray(),
                'next': 1,
                'time': t,
            }
        elif control == TP_ABORT:
            self._sessions.pop(key, None)
        # CTS / EOM_ACK 只是握手，不改数据

    def _on_dt(self, channel: int, info: J1939Id,
               data: bytes) -> ReassembledMessage | None:
        key = (channel, info.source, info.destination)
        session = self._sessions.get(key)
        if session is None:
            return None
        seq = data[0]
        if seq == session['next']:
            session['data'].extend(data[1:])
            session['next'] += 1
        elif seq < session['next']:
            return None  # 重复包
        else:
            self._sessions.pop(key, None)  # 中间丢包，整个放弃
            return None
        if session['next'] - 1 >= session['packets'] or len(session['data']) >= session['size']:
            del self._sessions[key]
            return ReassembledMessage(session['time'], channel, session['pgn'],
                                      info.source, info.destination,
                                      bytes(session['data'][:session['size']]))
        return None


def iter_extended_frames(store):
    """按时间顺序遍历所有扩展帧，产出 (时间, 通道, ID, 数据, 实际长度)。"""
    keys = [key for key in store.keys() if key[1]]
    if not keys:
        return
    times = np.concatenate([store.times(key) for key in keys])
    owners = np.concatenate([np.full(len(store.times(key)), i, dtype=np.int64)
                            for i, key in enumerate(keys)])
    rows = np.concatenate([np.arange(len(store.times(key)), dtype=np.int64)
                          for key in keys])
    order = np.argsort(times, kind='stable')
    datas = [store.data(key) for key in keys]
    lengths = [store.dlc(key) for key in keys]
    for pos in order:
        owner = int(owners[pos])
        row = int(rows[pos])
        key = keys[owner]
        yield (float(times[pos]), key[0], key[2], datas[owner][row],
               int(lengths[owner][row]))


def find_message(db, pgn: int):
    """在 DBC 里找 PGN 对应的报文（忽略优先级和源地址）。"""
    for msg in db.messages.values():
        if msg.extended and ((msg.can_id & 0x03FFFF00) >> 8) == pgn:
            return msg
    return None


@dataclass
class J1939Group:
    pgn: int
    name: str
    source: int
    destination: int
    kind: str
    count: int
    first: float
    last: float
    preview: bytes

    @property
    def period_ms(self):
        if self.count < 2 or self.last <= self.first:
            return None
        return (self.last - self.first) * 1000.0 / (self.count - 1)


def _add(groups: dict, pgn, source, destination, kind, t, data, name):
    key = (pgn, source, destination, kind)
    group = groups.get(key)
    if group is None:
        groups[key] = J1939Group(pgn, name, source, destination, kind, 1, t, t, data)
    else:
        group.count += 1
        group.first = min(group.first, t)
        group.last = max(group.last, t)


def summarize(store, db) -> list[J1939Group]:
    """扫一遍扩展帧，按 (PGN, SA, DA, 类型) 汇总；传输报文单独成组。"""
    groups: dict = {}
    reassembler = TransportReassembler()
    names: dict[int, str] = {}

    def name_of(pgn):
        if pgn not in names:
            msg = find_message(db, pgn)
            names[pgn] = msg.name if msg is not None else ''
        return names[pgn]

    for t, channel, can_id, data, length in iter_extended_frames(store):
        info = parse_can_id(can_id)
        payload = bytes(data[:length])
        if info.pgn == PGN_TP_DT:
            _add(groups, info.pgn, info.source, info.destination, '传输分段',
                 t, payload, name_of(info.pgn))
            done = reassembler.feed(channel, can_id, payload, t)
            if done is not None:
                _add(groups, done.pgn, done.source, done.destination, '传输',
                     done.time, done.data, name_of(done.pgn))
            continue
        if info.pgn == PGN_TP_CM:
            reassembler.feed(channel, can_id, payload, t)
            _add(groups, info.pgn, info.source, info.destination, '传输分段',
                 t, payload, name_of(info.pgn))
            continue
        _add(groups, info.pgn, info.source, info.destination, '单帧',
             t, payload, name_of(info.pgn))

    return sorted(groups.values(), key=lambda g: (g.pgn, g.source, g.destination, g.kind))


def collect(store, db, pgn: int, source: int, destination: int, kind: str,
            limit: int = 5000) -> list[tuple[float, bytes, str]]:
    """取某一组的明细：(时间, 数据, 解码文字)。"""
    msg = find_message(db, pgn)
    entries: list[tuple[float, bytes, str]] = []
    reassembler = TransportReassembler()
    for t, channel, can_id, data, length in iter_extended_frames(store):
        info = parse_can_id(can_id)
        payload = bytes(data[:length])
        if info.pgn in (PGN_TP_CM, PGN_TP_DT):
            done = reassembler.feed(channel, can_id, payload, t)
            if (kind == '传输' and done is not None and done.pgn == pgn
                    and done.source == source and done.destination == destination):
                entries.append((done.time, done.data, _decode_text(msg, done.data)))
            elif (kind == '传输分段' and info.pgn == pgn
                  and info.source == source and info.destination == destination):
                entries.append((t, payload, ''))
        elif (kind == '单帧' and info.pgn == pgn and info.source == source
              and info.destination == destination):
            entries.append((t, payload, _decode_text(msg, payload)))
        if len(entries) >= limit:
            break
    return entries


def _decode_text(msg, data: bytes) -> str:
    """把一帧按 DBC 解出来，拼成 '信号=值' 的短文本。"""
    if msg is None:
        return ''
    try:
        values = values_from_payload(msg, data)
    except Exception:
        return ''
    parts = []
    for sig in msg.signals:
        raw, phys, valid = values.get(sig.name, (None, None, False))
        if not valid or raw is None:
            continue
        text = sig.value_text(raw) if sig.values else None
        parts.append('%s=%s' % (sig.name, text if text is not None else '%.6g' % phys))
        if len(parts) >= 8:
            break
    return '  '.join(parts)
