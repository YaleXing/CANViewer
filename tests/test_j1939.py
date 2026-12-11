# -*- coding: utf-8 -*-
"""J1939 回归：ID 拆解、TP 重组（BAM / RTS-CTS）、PGN 汇总、DBC 解码。"""
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview.asc import Batch
from canview.dbc import Database
from canview.j1939 import (PGN_TP_CM, PGN_TP_DT, TransportReassembler, can_id_for_pgn,
                           collect, find_message, parse_can_id, summarize)
from canview.store import FrameStore

TMP = tempfile.mkdtemp(prefix='canview_j1939_')


def test_parse_id():
    info = parse_can_id(0x18FEF100)
    print('0x18FEF100 ->', info)
    assert info.priority == 6 and info.pgn == 0xFEF1
    assert info.source == 0x00 and info.destination == 0xFF and not info.pdu1

    info = parse_can_id(0x18EA1234)
    print('0x18EA1234 ->', info)
    assert info.pgn == 0xEA00 and info.destination == 0x12 and info.source == 0x34
    assert info.pdu1

    for pgn, dst in ((0xFEE3, 0xFF), (0xEA00, 0x12)):
        can_id = can_id_for_pgn(pgn, priority=6, source=0x0B, destination=dst)
        back = parse_can_id(can_id)
        assert back.pgn == pgn and back.source == 0x0B and back.destination == dst


def _tp_cm(control, size, packets, pgn, source=0x0B, destination=0xFF):
    data = bytes([control, size & 0xFF, size >> 8, packets, 0xFF,
                  pgn & 0xFF, (pgn >> 8) & 0xFF, (pgn >> 16) & 0xFF])
    return can_id_for_pgn(PGN_TP_CM, source=source, destination=destination), data


def _tp_dt(seq, payload, source=0x0B, destination=0xFF):
    return can_id_for_pgn(PGN_TP_DT, source=source, destination=destination), bytes([seq]) + payload


def test_bam_reassembly():
    reassembler = TransportReassembler()
    can_id, data = _tp_cm(0x20, 10, 2, 0xFEE3)
    assert reassembler.feed(1, can_id, data, 0.0) is None
    can_id, data = _tp_dt(1, b'\x11\x22\x33\x44\x55\x66\x77')
    assert reassembler.feed(1, can_id, data, 0.01) is None
    can_id, data = _tp_dt(2, b'\x88\x99')
    done = reassembler.feed(1, can_id, data, 0.02)
    print('BAM ->', done)
    assert done is not None and done.pgn == 0xFEE3
    assert done.data == b'\x11\x22\x33\x44\x55\x66\x77\x88\x99'
    assert abs(done.time - 0.0) < 1e-9


def test_rts_cts_reassembly():
    reassembler = TransportReassembler()
    can_id, data = _tp_cm(0x10, 9, 2, 0xFEE4, source=0x0B, destination=0x21)
    assert reassembler.feed(1, can_id, data, 0.0) is None
    # 接收方回 CTS，只是握手
    cts_id = can_id_for_pgn(PGN_TP_CM, source=0x21, destination=0x0B)
    reassembler.feed(1, cts_id, bytes([0x11, 2, 2, 0, 0xFF, 0xE4, 0xFE, 0x00]), 0.005)
    can_id, data = _tp_dt(1, b'\x01\x02\x03\x04\x05\x06\x07', source=0x0B, destination=0x21)
    assert reassembler.feed(1, can_id, data, 0.01) is None
    can_id, data = _tp_dt(2, b'\x08\x09', source=0x0B, destination=0x21)
    done = reassembler.feed(1, can_id, data, 0.02)
    print('RTS/CTS ->', done)
    assert done is not None and done.pgn == 0xFEE4 and done.destination == 0x21
    assert done.data == bytes(range(1, 10))


def make_store(frames):
    """frames: [(t, can_id, data bytes)]，全部按扩展帧存。"""
    store = FrameStore()
    width = max(len(f[2]) for f in frames)
    data = np.zeros((len(frames), width), dtype=np.uint8)
    for i, (_, _, payload) in enumerate(frames):
        data[i, :len(payload)] = np.frombuffer(payload, dtype=np.uint8)
    batch = Batch(
        time=np.array([f[0] for f in frames], dtype=np.float64),
        can_id=np.array([f[1] for f in frames], dtype=np.uint32),
        ext=np.ones(len(frames), dtype=np.bool_),
        channel=np.ones(len(frames), dtype=np.uint16),
        dlc=np.array([len(f[2]) for f in frames], dtype=np.uint8),
        data=data,
    )
    store.add_batch(batch)
    store.finalize()
    return store


def test_summary_and_decode():
    db_path = os.path.join(TMP, 'j1939.dbc')
    with open(db_path, 'w', encoding='utf-8') as fh:
        fh.write('VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: VCU\n\n'
                 'BO_ 0x18FEE300 TP_Test: 8 VCU\n'
                 ' SG_ TestSig : 0|16@1+ (0.1,0) [0|1000] "V" VCU\n')
    db = Database()
    db.add_file(db_path)
    assert find_message(db, 0xFEE3).name == 'TP_Test'

    frames = []
    can_id, data = _tp_cm(0x20, 10, 2, 0xFEE3)
    frames.append((0.0, can_id, data))
    can_id, data = _tp_dt(1, b'\x11\x22\x33\x44\x55\x66\x77')
    frames.append((0.01, can_id, data))
    can_id, data = _tp_dt(2, b'\x88\x99')
    frames.append((0.02, can_id, data))
    frames.append((0.03, can_id_for_pgn(0xFEE3, source=0x0B), b'\x11\x22\x00\x00\x00\x00\x00\x00'))
    store = make_store(frames)

    groups = summarize(store, db)
    for group in groups:
        print('  group', hex(group.pgn), group.name, group.kind, group.count,
              'period', group.period_ms)
    tp = [g for g in groups if g.pgn == 0xFEE3 and g.kind == '传输']
    single = [g for g in groups if g.pgn == 0xFEE3 and g.kind == '单帧']
    assert len(tp) == 1 and tp[0].count == 1
    assert len(single) == 1 and single[0].count == 1
    assert any(g.pgn == PGN_TP_CM for g in groups)
    assert any(g.pgn == PGN_TP_DT for g in groups)

    entries = collect(store, db, 0xFEE3, 0x0B, 0xFF, '传输')
    print('  collect', entries)
    assert len(entries) == 1
    t, payload, text = entries[0]
    assert payload == b'\x11\x22\x33\x44\x55\x66\x77\x88\x99'
    assert 'TestSig=872.1' in text
    assert single[0].name == 'TP_Test'


if __name__ == '__main__':
    test_parse_id()
    test_bam_reassembly()
    test_rts_cts_reassembly()
    test_summary_and_decode()
    print('J1939 OK')
