# -*- coding: utf-8 -*-
"""按文件格式选解析器，以及只读文件头取起始时间。

这里不依赖 Qt，子进程里也能用。
"""
from __future__ import annotations

from . import native
from .asc import AscReader, parse_date_line
from .blf import BlfReader, parse_file_header
from .csv_log import CsvReader, sniff_csv
from .trc import TrcReader, start_datetime_from_header


def probe_start_datetime(path: str):
    """只读文件头，取出起始时间。ASC 看 date 行，BLF 看 SYSTEMTIME，TRC 看 $STARTTIME。"""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(128 * 1024)
    except OSError:
        return None
    if head[:4] == b'LOGG':
        return parse_file_header(head)[1]
    for line in head.splitlines():
        if line.startswith(b'\xef\xbb\xbf'):
            line = line[3:]
        line = line.lstrip()
        if line.startswith(b'date'):
            return parse_date_line(line)
    return start_datetime_from_header(head)


def open_reader(path: str, progress=None, cancel=None, csv_options=None):
    """按文件头和扩展名选解析器：BLF / TRC / CSV / ASCII 文本。"""
    try:
        with open(path, 'rb') as fh:
            magic = fh.read(4)
    except OSError:
        magic = b''
    lower = path.lower()
    if magic == b'LOGG':
        return BlfReader(path, progress=progress, cancel=cancel)
    if lower.endswith('.trc'):
        return TrcReader(path, progress=progress, cancel=cancel)
    if lower.endswith('.csv'):
        if csv_options is None:
            csv_options = sniff_csv(path).options
        return CsvReader(path, csv_options, progress=progress, cancel=cancel)
    if native.available():
        return native.NativeAscReader(path, progress=progress, cancel=cancel)
    return AscReader(path, progress=progress, cancel=cancel)
