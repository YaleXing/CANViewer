# -*- coding: utf-8 -*-
"""Rust ASC 解析器与 Python AscReader 的逐帧对照（没编译原生模块时跳过）。"""
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview import native
from canview.asc import AscReader, parse_date_line

TMP = tempfile.mkdtemp(prefix='canview_native_')


def write(name, text, bom=False):
    path = os.path.join(TMP, name)
    raw = text.encode('ascii')
    if bom:
        raw = b'\xef\xbb\xbf' + raw
    with open(path, 'wb') as fh:
        fh.write(raw)
    return path


def compare(path):
    res = native.parse_asc_result(path)
    frames = int(res['frames'])
    rs_time, rs_id, rs_ext, rs_ch, rs_dlc, rs_data = native.result_arrays(res)

    reader = AscReader(path)
    py_t, py_id, py_ext, py_ch, py_dlc, py_data = [], [], [], [], [], []
    for batch in reader:
        py_t.append(batch.time)
        py_id.append(batch.can_id)
        py_ext.append(batch.ext)
        py_ch.append(batch.channel)
        py_dlc.append(batch.dlc)
        py_data.append(batch.data)

    assert frames == reader.frames
    assert res['unknown'] == reader.unknown
    assert res['fd'] == reader.fd_frames
    assert res['remote'] == reader.remote_frames
    if not frames:
        return
    assert np.array_equal(rs_time, np.concatenate(py_t))
    assert np.array_equal(rs_id, np.concatenate(py_id))
    assert np.array_equal(rs_ext, np.concatenate(py_ext))
    assert np.array_equal(rs_ch, np.concatenate(py_ch))
    assert np.array_equal(rs_dlc, np.concatenate(py_dlc))
    py_data = np.concatenate(py_data)
    aw = int(res['width'])
    assert rs_data.shape == (frames, aw)
    for i in range(frames):
        n = int(rs_dlc[i])
        assert np.array_equal(rs_data[i, :n], py_data[i, :n]), ('data row', i)
    if res['date_line'] is not None:
        assert parse_date_line(res['date_line'].encode('ascii')) == reader.start_datetime
    else:
        assert reader.start_datetime is None


def test_native_matches_python():
    if not native.available():
        print('native 扩展未编译，跳过')
        return
    cases = [
        write('fd.asc', '''date Mon Dec 08 10:00:00 2026
base hex  timestamps absolute
0.000000 CANFD 1 Rx 18FEF100x 1 0 9 12 00 11 22 33 44 55 66 77 88 99 aa bb
0.001000 CANFD 2 Tx 123 1 0 8 8 01 02 03 04 05 06 07 08
0.002000 1 100 Rx d 8 01 02 03 04 05 06 07 08
0.003000 1 101 Rx r 8
0.004000 1 102 Rx d 0
'''),
        write('bom.asc', '''date Fri Feb 21 12:38:00 PM 2025
base hex timestamps absolute
0.000000 1 0x12345678x Rx d 8 00 F9 00 00 00 00 00 00
0.001110 1 0x123x Rx d 8 01 F9 00 00 00 00 00 00
0.002000 2 678 Rx d 8 02 F9 00 00 00 00 00 00
''', bom=True),
        write('rel.asc', '''date Mon Dec 08 10:00:00 2026
base dec timestamps relative
10 1 500 Rx d 2 01 02
20 1 500 Rx d 3 03 04 05
weird line should count unknown
0.5 1 0x7FF Rx d 1 AA
'''),
        write('weird.asc', '''date Mon Dec 08 10:00:00 2026
base hex  timestamps absolute
0.1 1 18ffbf21x Rx d 8 04 00 00 00 00 00 00 00
0.2 2 321 Rx d 4 01 02 03 04
0.3 1 100 Rx d 3 ff ee
bad hex here
0.4 1 101 Rx d 8 zz zz
'''),
    ]
    for path in cases:
        compare(path)
        print('match', os.path.basename(path))


if __name__ == '__main__':
    test_native_matches_python()
    print('NATIVE OK')
