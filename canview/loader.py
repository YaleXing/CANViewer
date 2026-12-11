# -*- coding: utf-8 -*-
"""后台读文件。GUI 只负责显示进度，不参与解析。"""
from __future__ import annotations

import os
import traceback

from PyQt5 import QtCore

from .asc import AscReader, parse_date_line
from .blf import BlfReader, parse_file_header
from .csv_log import CsvOptions, CsvReader, sniff_csv
from .store import FileInfo, FrameStore
from .trc import TrcReader, start_datetime_from_header
from .utils import natural_key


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
    return AscReader(path, progress=progress, cancel=cancel)


def sort_recordings(paths: list[str]) -> list[tuple[str, object]]:
    """按文件头日期排序；没有日期的按文件名自然排序。"""
    items = [(path, probe_start_datetime(path)) for path in paths]
    if items and all(dt is not None for _, dt in items):
        items.sort(key=lambda item: (item[1], natural_key(os.path.basename(item[0]))))
    else:
        items.sort(key=lambda item: natural_key(os.path.basename(item[0])))
    return items


class Loader(QtCore.QThread):
    progress = QtCore.pyqtSignal(int, int, str)  # 已完成字节, 总字节, 说明
    done = QtCore.pyqtSignal(object, bool)       # store, 是否被取消
    failed = QtCore.pyqtSignal(str)

    def __init__(self, paths: list[str], store: FrameStore | None = None, parent=None,
                 csv_options: CsvOptions | None = None):
        super().__init__(parent)
        self.paths = list(paths)
        self.store = store if store is not None else FrameStore()
        self.csv_options = csv_options
        self._cancel = False
        self.new_frames = 0
        self.new_unknown = 0
        self.new_fd = 0
        self.new_remote = 0

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            self.store.finalize()
            self.failed.emit(traceback.format_exc())

    def _run(self) -> None:
        store = self.store
        files = sort_recordings(self.paths)
        if not files:
            self.done.emit(store, True)
            return

        sizes = [os.path.getsize(path) for path, _ in files]
        total = sum(sizes)
        done_base = 0

        # 有 date 的文件用绝对时间对齐，没有的接在上一份后面
        dated = [dt for _, dt in files if dt is not None]
        if store.base_datetime is None and dated:
            store.base_datetime = min(dated)
        base = store.base_datetime
        prev_end = store.t_max if store.frame_count else 0.0

        for index, ((path, dt), size) in enumerate(zip(files, sizes)):
            if self._cancel:
                break
            name = os.path.basename(path)
            offset = None
            if dt is not None and base is not None:
                offset = (dt - base).total_seconds()
            if offset is None or offset < prev_end:
                offset = prev_end

            def on_progress(lines, frames, pos, _base=done_base, _idx=index, _name=name):
                text = '读取 %d/%d：%s · 已解析 %s 帧' % (
                    _idx + 1, len(files), _name, format(frames, ','))
                self.progress.emit(_base + pos, total, text)

            reader = open_reader(path, progress=on_progress,
                                 cancel=lambda: self._cancel,
                                 csv_options=self.csv_options)
            first_t = None
            last_t = None
            for batch in reader:
                if first_t is None:
                    first_t = float(batch.time[0]) + offset
                last_t = float(batch.time[-1]) + offset
                store.add_batch(batch, offset)

            end = last_t if last_t is not None else prev_end
            self.new_frames += reader.frames
            self.new_unknown += reader.unknown
            self.new_fd += reader.fd_frames
            self.new_remote += reader.remote_frames
            store.files.append(FileInfo(
                path=path,
                frames=reader.frames,
                t_start=first_t if first_t is not None else prev_end,
                t_end=end,
                size=size,
                start_datetime=reader.start_datetime,
            ))
            prev_end = end
            done_base += size
            self.progress.emit(done_base, total, '读取 %d/%d：%s · 完成' % (
                index + 1, len(files), name))
            if self._cancel:
                break

        store.finalize()
        self.done.emit(store, self._cancel)
