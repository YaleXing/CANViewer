# -*- coding: utf-8 -*-
"""BLF 解析回归：用最小 BLF 写出器造样本，覆盖压缩/未压缩容器、跨容器对象、
经典帧、扩展帧、FD、FD64、远程帧、错误帧、两种时间戳单位。"""
import os
import struct
import sys
import tempfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview import native
from canview.asc import AscReader
from canview.blf import BlfReader
from canview.loader import open_reader

TMP = tempfile.mkdtemp(prefix='canview_blf_')

TYPE_CAN_MESSAGE = 1
TYPE_LOG_CONTAINER = 10
TYPE_CAN_ERROR_EXT = 73
TYPE_CAN_FD_MESSAGE = 100
TYPE_CAN_FD_MESSAGE_64 = 101

# 时间戳单位：flags=1 是 10us，flags=2 是 ns
FLAG_TEN_MICS = 1
FLAG_ONE_NANS = 2


def _object(obj_type, payload, t, flags=FLAG_TEN_MICS):
    factor = 1e-5 if flags == FLAG_TEN_MICS else 1e-9
    stamp = int(round(t / factor))
    v1 = struct.pack('<LHHQ', flags, 0, 0, stamp)
    total = 16 + len(v1) + len(payload)
    pad = total % 4
    return (struct.pack('<4sHHLL', b'LOBJ', 32, 1, total, obj_type) + v1
            + payload + b'\x00' * pad)


def can_message(t, channel, can_id, ext, data, flags=FLAG_TEN_MICS):
    arb = can_id | 0x80000000 if ext else can_id
    payload = struct.pack('<HBBL8s', channel, 0, len(data), arb, data.ljust(8, b'\x00'))
    return _object(TYPE_CAN_MESSAGE, payload, t, flags)


def can_remote(t, channel, can_id, ext):
    arb = can_id | 0x80000000 if ext else can_id
    payload = struct.pack('<HBBL8s', channel, 0x80, 8, arb, b'\x00' * 8)
    return _object(TYPE_CAN_MESSAGE, payload, t)


def can_fd(t, channel, can_id, data):
    payload = struct.pack('<HBBLLBBB5x64s', channel, 0, len(data), can_id | 0x80000000,
                          len(data), 0, 1, len(data), data.ljust(64, b'\x00'))
    return _object(TYPE_CAN_FD_MESSAGE, payload, t)


def can_fd64(t, channel, can_id, data):
    payload = struct.pack('<BBBBLLLLLLLHBBL', channel, len(data), len(data), 0,
                          can_id | 0x80000000, len(data), 0x1000,
                          500000, 2000000, 0, 0, 0, 0, 0, 0)
    return _object(TYPE_CAN_FD_MESSAGE_64, payload + data, t)


def can_error(t, channel):
    payload = struct.pack('<HHLBBBxLLH2x8s', channel, 0, 0, 0, 0, 8, 0, 0x123, 0, b'\x00' * 8)
    return _object(TYPE_CAN_ERROR_EXT, payload, t)


def container(objs, compress=False):
    body = b''.join(objs)
    if compress:
        data = zlib.compress(body)
        method = 2
    else:
        data = body
        method = 0
    payload = struct.pack('<H6xL4x', method, len(body)) + data
    total = 16 + len(payload)
    return (struct.pack('<4sHHLL', b'LOBJ', 16, 1, total, TYPE_LOG_CONTAINER)
            + payload + b'\x00' * (total % 4))


def write_blf(path, containers):
    header = bytearray(144)
    struct.pack_into('<4sL', header, 0, b'LOGG', 144)
    # SYSTEMTIME：年、月、星期、日、时、分、秒、毫秒
    start = (2026, 12, 2, 8, 10, 0, 0, 0)
    struct.pack_into('<8H', header, 40, *start)
    struct.pack_into('<8H', header, 56, *start)
    with open(path, 'wb') as fh:
        fh.write(bytes(header) + b''.join(containers))


def test_blf_reader():
    path = os.path.join(TMP, 'mixed.blf')

    # 一个经典帧对象故意从中间切开，跨两个容器
    classic = can_message(0.01, 1, 0x123, False, bytes(range(8)))
    first = container([classic[:40]])          # 未压缩，前 40 字节
    second = container([classic[40:]] + [
        can_message(0.02, 2, 0x18FEF100, True, b'\x01\x02\x03\x04\x05\x06\x07\x08'),
        can_remote(0.03, 1, 0x200, False),
        can_error(0.035, 1),
    ], compress=True)                          # zlib
    third = container([
        can_fd(0.04, 3, 0x18FF10A0, bytes(range(12))),
        can_fd64(0.05, 1, 0x18FF20A0, b'\xaa\xbb\xcc\xdd'),
        can_message(0.06, 1, 0x321, False, b'\x10\x20', flags=FLAG_ONE_NANS),
    ])
    write_blf(path, [first, second, third])

    reader = BlfReader(path)
    frames = []
    for batch in reader:
        for i in range(len(batch.time)):
            length = int(batch.dlc[i])
            frames.append((round(float(batch.time[i]), 6), int(batch.can_id[i]),
                           bool(batch.ext[i]), int(batch.channel[i]), length,
                           bytes(batch.data[i][:length])))
    print('BLF frames:')
    for f in frames:
        print('  ', f)
    print('remote', reader.remote_frames, 'fd', reader.fd_frames, 'error', reader.error_frames,
          'start', reader.start_datetime)

    assert reader.start_datetime.year == 2026 and reader.start_datetime.hour == 10
    assert reader.remote_frames == 1
    assert reader.error_frames == 1
    assert reader.fd_frames == 2
    assert [f[1] for f in frames] == [0x123, 0x18FEF100, 0x18FF10A0, 0x18FF20A0, 0x321]
    assert [f[2] for f in frames] == [False, True, True, True, False]
    assert [f[3] for f in frames] == [1, 2, 3, 1, 1]
    assert frames[0][4] == 8 and frames[0][5] == bytes(range(8))
    assert frames[2][4] == 12 and frames[2][5] == bytes(range(12))
    assert frames[3][4] == 4 and frames[3][5] == b'\xaa\xbb\xcc\xdd'
    assert frames[4][4] == 2 and frames[4][5] == b'\x10\x20'
    for got, want in zip([f[0] for f in frames], [0.01, 0.02, 0.04, 0.05, 0.06]):
        assert abs(got - want) < 1e-5, (got, want)


def test_open_reader():
    blf_path = os.path.join(TMP, 'pick.blf')
    write_blf(blf_path, [container([can_message(0.0, 1, 0x100, False, b'\x01')])])
    asc_path = os.path.join(TMP, 'pick.asc')
    with open(asc_path, 'w', newline='\n') as fh:
        fh.write('date Mon Dec 08 09:00:00 2026\nbase hex timestamps absolute\n'
                 '0.0 1 100 Rx d 8 01 00 00 00 00 00 00 00\n')
    from canview.asc import AscReader
    reader = open_reader(asc_path)
    if native.available():
        assert not isinstance(reader, AscReader)  # 有原生扩展时走 Rust
    else:
        assert isinstance(reader, AscReader)
    assert list(reader) and reader.frames == 1
    assert isinstance(open_reader(blf_path), BlfReader)
    print('open_reader OK')


if __name__ == '__main__':
    test_blf_reader()
    test_open_reader()
    print('BLF OK')
