# -*- coding: utf-8 -*-
"""TRC 解析回归：1.1 / 1.3 / 2.1 列布局、扩展帧判断、远程帧、CAN FD。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview.trc import TrcReader

TMP = tempfile.mkdtemp(prefix='canview_trc_')


def read(path):
    reader = TrcReader(path)
    frames = []
    for batch in reader:
        for i in range(len(batch.time)):
            length = int(batch.dlc[i])
            frames.append((round(float(batch.time[i]), 6), int(batch.can_id[i]),
                           bool(batch.ext[i]), int(batch.channel[i]), length,
                           bytes(batch.data[i][:length])))
    return reader, frames


def write(name, text):
    path = os.path.join(TMP, name)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    return path


def test_v1_1():
    path = write('v11.trc', ''';$FILEVERSION=1.1
;$STARTTIME=44548.6028595139
;
     1)     17535.4  Tx     00000100  8  00 00 00 00 00 00 00 00
     2)     17540.3  Warng  FFFFFFFF  4  00 00 00 08  BUSHEAVY
     3)     19295.4  Rx     18FEF100  2  AA BB
     4)     48937.6  Rx         0704  1  RTR
''')
    reader, frames = read(path)
    print('v1.1', frames, 'remote', reader.remote_frames)
    assert [f[0] for f in frames] == [17.5354, 19.2954]
    assert [f[1] for f in frames] == [0x100, 0x18FEF100]
    # 0x100 是标准帧，0x18FEF100 超过 0x7FF 才是扩展帧
    assert [f[2] for f in frames] == [False, True]
    assert reader.remote_frames == 1
    assert frames[0][5] == bytes(8)
    assert reader.start_datetime is not None and reader.start_datetime.year == 2021


def test_v1_3():
    path = write('v13.trc', ''';$FILEVERSION=1.3
;$STARTTIME=44548.6028595139
;
     1)     17535.400 2  Tx    00000100 -  8    00 00 00 00 00 00 00 00
     2)     17876.708 1  Rx        06F9 -  8    05 0C 00 00 00 00 00 00
''')
    reader, frames = read(path)
    print('v1.3', frames)
    assert [f[3] for f in frames] == [2, 1]
    assert frames[1][1] == 0x6F9 and frames[1][5][0] == 0x05


def test_v2_1():
    path = write('v21.trc', ''';$FILEVERSION=2.1
;$STARTTIME=44548.6028595139
;$COLUMNS=N,O,T,B,I,d,R,L,D
;
      1     1000.0 DT 1  00000100 Tx -  8    00 11 22 33 44 55 66 77
      2     2000.0 FD 2  18FF10A0 Rx -  9    01 02 03 04 05 06 07 08 09 0A 0B 0C
      3     3000.0 RR 1      0704 Rx -  1
''')
    reader, frames = read(path)
    print('v2.1', frames, 'fd', reader.fd_frames, 'remote', reader.remote_frames)
    assert len(frames) == 2
    assert frames[0][3] == 1 and frames[1][3] == 2
    assert frames[0][1] == 0x100 and frames[0][2] is False
    assert frames[1][2] is True
    # FD 的 L 列是 DLC 码 9 -> 12 字节
    assert frames[1][4] == 12 and frames[1][5] == bytes(range(1, 13))
    assert reader.fd_frames == 1 and reader.remote_frames == 1


if __name__ == '__main__':
    test_v1_1()
    test_v1_3()
    test_v2_1()
    print('TRC OK')
