# -*- coding: utf-8 -*-
"""CSV 导入回归：列名识别、列映射、绝对时间归一化、连续字节列。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview.csv_log import CsvOptions, CsvReader, sniff_csv

TMP = tempfile.mkdtemp(prefix='canview_csv_')


def write(name, text, encoding='utf-8'):
    path = os.path.join(TMP, name)
    with open(path, 'w', encoding=encoding, newline='') as fh:
        fh.write(text)
    return path


def collect(path, options, limit=None):
    frames = []
    reader = CsvReader(path, options, limit=limit)
    for batch in reader:
        for i in range(len(batch.time)):
            length = int(batch.dlc[i])
            frames.append((round(float(batch.time[i]), 6), int(batch.can_id[i]),
                           bool(batch.ext[i]), int(batch.channel[i]), length,
                           bytes(batch.data[i][:length])))
    return frames


def test_sniff_and_read():
    path = write('log.csv', '''Time,Channel,ID,DLC,Data
0.1,1,18FEF100,8,01 02 03 04 05 06 07 08
0.2,2,123,2,AA BB
''')
    sniff = sniff_csv(path)
    print('sniff', sniff.delimiter, sniff.options)
    assert sniff.delimiter == ',' and sniff.options.has_header
    assert sniff.options.channel_col == 1
    assert sniff.options.id_col == 2
    assert sniff.options.dlc_col == 3
    assert sniff.options.data_col == 4

    frames = collect(path, sniff.options)
    print('frames', frames)
    assert len(frames) == 2
    assert frames[0] == (0.1, 0x18FEF100, True, 1, 8, bytes(range(1, 9)))
    assert frames[1] == (0.2, 0x123, False, 2, 2, b'\xaa\xbb')


def test_epoch_time_normalized():
    path = write('dump.csv', '''1700000000.5,1,100,8,11 22 33 44 55 66 77 88
1700000000.6,1,100,8,11 22 33 44 55 66 77 88
''')
    options = CsvOptions(has_header=False, time_col=0, id_col=2,
                         channel_col=1, dlc_col=3, data_col=4)
    frames = collect(path, options)
    print('epoch frames', frames)
    # 绝对时间戳（epoch 秒）从第一条开始归零
    assert frames[0][0] == 0.0
    assert abs(frames[1][0] - 0.1) < 1e-6


def test_byte_columns():
    path = write('bytes.csv', '''ts;id;d0;d1;d2
100;18FF10A0;AA;BB;CC
200;321;10;20;30
''')
    options = CsvOptions(delimiter=';', has_header=True, time_col=0,
                         time_scale=0.001, id_col=1, data_col=None,
                         data_first_col=2, data_count=3)
    frames = collect(path, options)
    print('byte frames', frames)
    assert frames[0] == (0.1, 0x18FF10A0, True, 1, 3, b'\xaa\xbb\xcc')
    assert frames[1] == (0.2, 0x321, False, 1, 3, b'\x10\x20\x30')


def test_gbk_csv():
    path = write('gbk.csv', '''时间,通道,ID,数据
0.5,1,18FEF100,01 02 03
''', encoding='gbk')
    sniff = sniff_csv(path)
    print('gbk sniff', sniff.encoding, sniff.options)
    assert sniff.options.time_col == 0
    assert sniff.options.id_col == 2
    frames = collect(path, sniff.options)
    assert frames == [(0.5, 0x18FEF100, True, 1, 3, b'\x01\x02\x03')]


if __name__ == '__main__':
    test_sniff_and_read()
    test_epoch_time_normalized()
    test_byte_columns()
    test_gbk_csv()
    print('CSV OK')
