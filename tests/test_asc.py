# -*- coding: utf-8 -*-
"""ASC 解析回归：经典帧、FD、远程帧、BOM、0x 前缀 ID、12 小时制、分段对齐。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview.asc import AscReader, parse_date_line
from canview.loader import Loader
from canview.store import FrameStore

TMP = tempfile.mkdtemp(prefix='canview_asc_')


def read(path):
    reader = AscReader(path)
    store = FrameStore()
    for batch in reader:
        store.add_batch(batch)
    store.finalize()
    return reader, store


def write(name, text, bom=False):
    path = os.path.join(TMP, name)
    raw = text.encode('ascii')
    if bom:
        raw = b'\xef\xbb\xbf' + raw
    with open(path, 'wb') as fh:
        fh.write(raw)
    return path


def test_fd_remote():
    path = write('fd_test.asc', '''date Mon Dec 08 10:00:00 2026
base hex  timestamps absolute
0.000000 CANFD 1 Rx 18FEF100x 1 0 9 12 00 11 22 33 44 55 66 77 88 99 aa bb
0.001000 CANFD 2 Tx 123 1 0 8 8 01 02 03 04 05 06 07 08
0.002000 1 100 Rx d 8 01 02 03 04 05 06 07 08
0.003000 1 101 Rx r 8
0.004000 1 102 Rx d 0
''')
    reader, store = read(path)
    print('FD test: frames', reader.frames, 'fd', reader.fd_frames,
          'remote', reader.remote_frames, 'keys', store.keys())
    assert reader.frames == 3 and reader.fd_frames == 2 and reader.remote_frames == 2
    assert store.count((1, True, 0x18FEF100)) == 1
    assert store.data((1, True, 0x18FEF100)).shape[1] == 12
    assert store.data((1, True, 0x18FEF100))[0, 11] == 0xbb
    assert store.count((2, False, 0x123)) == 1


def test_bom_0x_date():
    path = write('bom_0x.asc', '''date Fri Feb 21 12:38:00 PM 2025
base hex timestamps absolute
0.000000 1 0x12345678x Rx d 8 00 F9 00 00 00 00 00 00 \r
0.001110 1 0x123x Rx d 8 01 F9 00 00 00 00 00 00 \r
0.002000 2 678 Rx d 8 02 F9 00 00 00 00 00 00 \r
''', bom=True)
    reader, store = read(path)
    print('bom/0x frames', reader.frames, 'date', reader.start_datetime,
          'ext', sorted(set(k[1] for k in store.keys())))
    assert reader.frames == 3
    assert reader.start_datetime.hour == 12
    assert store.count((1, True, 0x12345678)) == 1
    assert store.count((1, True, 0x123)) == 1
    assert store.count((2, False, 0x678)) == 1

    # 12:xx AM -> 0 点，PM -> +12
    assert parse_date_line(b'date Fri Feb 21 12:05:00 AM 2025').hour == 0
    assert parse_date_line(b'date Fri Feb 21 01:05:00 PM 2025').hour == 13
    assert parse_date_line(b'date Fri Feb 21 12:05:00 PM 2025').hour == 12


def test_fd_0x_id():
    path = write('fd_0x.asc', '''date Mon Dec 08 10:00:00 2026
base hex  timestamps absolute
0.000000 CANFD 1 Rx 0x18FEF100x 1 0 9 12 00 11 22 33 44 55 66 77 88 99 aa bb
0.001000 1 0x100 Rx r 8
''')
    reader, store = read(path)
    print('fd/0x frames', reader.frames, 'fd', reader.fd_frames,
          'remote', reader.remote_frames)
    assert reader.frames == 1 and reader.fd_frames == 1 and reader.remote_frames == 1
    data = store.data((1, True, 0x18FEF100))
    assert data.shape[1] == 12 and data[0, 11] == 0xbb


def test_segments_by_date():
    a = write('seg_a.asc', 'date Mon Dec 08 09:00:00 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 01 00 00 00 00 00 00 00\n2.0 1 100 Rx d 8 02 00 00 00 00 00 00 00\n')
    b = write('seg_b.asc', 'date Mon Dec 08 09:00:10 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 03 00 00 00 00 00 00 00\n2.0 1 100 Rx d 8 04 00 00 00 00 00 00 00\n')
    store = FrameStore()
    Loader([b, a], store)._run()
    print('seg times', store.times((1, False, 0x100)))
    assert list(store.times((1, False, 0x100))) == [0.0, 2.0, 10.0, 12.0]


def test_segments_same_date():
    a = write('seg_c.asc', 'date Mon Dec 08 00:00:00 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 01 00 00 00 00 00 00 00\n5.0 1 100 Rx d 8 02 00 00 00 00 00 00 00\n')
    b = write('seg_d.asc', 'date Mon Dec 08 00:00:00 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 03 00 00 00 00 00 00 00\n5.0 1 100 Rx d 8 04 00 00 00 00 00 00 00\n')
    store = FrameStore()
    Loader([a, b], store)._run()
    print('seg same-date', store.times((1, False, 0x100)))
    assert list(store.times((1, False, 0x100))) == [0.0, 5.0, 5.0, 10.0]


def test_segments_parallel():
    """多进程解析和顺序解析结果一致。"""
    a = write('par_a.asc', 'date Mon Dec 08 09:00:00 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 01 00 00 00 00 00 00 00\n2.0 1 100 Rx d 8 02 00 00 00 00 00 00 00\n')
    b = write('par_b.asc', 'date Mon Dec 08 09:00:10 2026\nbase hex  timestamps absolute\n'
              '0.0 1 100 Rx d 8 03 00 00 00 00 00 00 00\n2.0 1 100 Rx d 8 04 00 00 00 00 00 00 00\n')
    store = FrameStore()
    Loader([a, b], store, parallel=True)._run()
    print('parallel seg times', store.times((1, False, 0x100)))
    assert list(store.times((1, False, 0x100))) == [0.0, 2.0, 10.0, 12.0]
    assert store.frame_count == 4


if __name__ == '__main__':
    test_fd_remote()
    test_bom_0x_date()
    test_fd_0x_id()
    test_segments_by_date()
    test_segments_same_date()
    test_segments_parallel()
    print('ASC OK')
