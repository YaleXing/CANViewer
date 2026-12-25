# -*- coding: utf-8 -*-
"""后台读文件。GUI 只负责显示进度，不参与解析。

多个文件时默认用多进程并行解析（每个文件一个子进程），主进程按文件顺序合并；
重叠的分段仍然顺序拼接，保证同一时刻不会出现两组数据。
"""
from __future__ import annotations

import multiprocessing
import os
import traceback

import numpy as np
from PyQt5 import QtCore

from . import native
from .asc import Batch
from .csv_log import CsvOptions
from .parallel import parse_file
from .readers import open_reader, probe_start_datetime
from .store import FileInfo, FrameStore
from .utils import natural_key

# 并行时最多开这么多进程，再多内存和重复导入的开销就不划算了
MAX_WORKERS = 8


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
                 csv_options: CsvOptions | None = None, parallel: bool = True):
        super().__init__(parent)
        self.paths = list(paths)
        self.store = store if store is not None else FrameStore()
        self.csv_options = csv_options
        self.parallel = parallel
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

        # 有 date 的文件用绝对时间对齐
        dated = [dt for _, dt in files if dt is not None]
        if store.base_datetime is None and dated:
            store.base_datetime = min(dated)

        workers = min(len(files), os.cpu_count() or 1, MAX_WORKERS)
        all_asc = all(path.lower().endswith('.asc') for path, _ in files)
        if self.parallel and len(files) > 1 and workers > 1 and native.available() and all_asc:
            self._run_threaded_native(files, sizes, total, workers)
        elif self.parallel and len(files) > 1 and workers > 1:
            self._run_parallel(files, sizes, total, workers)
        else:
            self._run_sequential(files, sizes, total)
        store.finalize()
        self.done.emit(store, self._cancel)

    @staticmethod
    def _offset(dt, base, prev_end: float) -> float:
        """有日期的按绝对时间对齐；没有日期或和上一份重叠的，接在上一份后面。"""
        offset = None
        if dt is not None and base is not None:
            offset = (dt - base).total_seconds()
        if offset is None or offset < prev_end:
            offset = prev_end
        return offset

    def _record(self, path: str, size: int, frames: int, unknown: int, fd: int,
                remote: int, first_t, last_t, prev_end: float, start_datetime) -> float:
        """登记一份文件的信息，返回新的 prev_end。"""
        end = last_t if last_t is not None else prev_end
        self.new_frames += frames
        self.new_unknown += unknown
        self.new_fd += fd
        self.new_remote += remote
        self.store.files.append(FileInfo(
            path=path,
            frames=frames,
            t_start=first_t if first_t is not None else prev_end,
            t_end=end,
            size=size,
            start_datetime=start_datetime,
        ))
        return end

    # ------------------------------------------------------------------ 顺序读
    def _run_sequential(self, files, sizes, total) -> None:
        store = self.store
        base = store.base_datetime
        prev_end = store.t_max if store.frame_count else 0.0
        done_base = 0

        for index, ((path, dt), size) in enumerate(zip(files, sizes)):
            if self._cancel:
                break
            name = os.path.basename(path)
            offset = self._offset(dt, base, prev_end)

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

            prev_end = self._record(path, size, reader.frames, reader.unknown,
                                    reader.fd_frames, reader.remote_frames,
                                    first_t, last_t, prev_end, reader.start_datetime)
            done_base += size
            self.progress.emit(done_base, total, '读取 %d/%d：%s · 完成' % (
                index + 1, len(files), name))
            if self._cancel:
                break

    # ------------------------------------------------------------------ 并行读（Rust 线程）
    def _run_threaded_native(self, files, sizes, total, workers: int) -> None:
        """Rust 解析时释放 GIL，用线程池就能并行；按文件顺序合并，重叠分段顺序拼接。"""
        from concurrent.futures import ThreadPoolExecutor

        store = self.store
        base = store.base_datetime
        prev_end = store.t_max if store.frame_count else 0.0
        done_base = 0
        paths = [path for path, _ in files]
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='canview-parse')
        pending: dict[int, object] = {}
        next_submit = 0

        def submit_window(start_index: int) -> None:
            nonlocal next_submit
            limit = min(len(paths), start_index + workers)
            while next_submit < limit:
                pending[next_submit] = pool.submit(native.parse_asc_result, paths[next_submit])
                next_submit += 1

        aborted = False
        try:
            self.progress.emit(0, total, '正在启动 %d 个解析线程...' % workers)
            for index, (path, dt) in enumerate(files):
                if self._cancel:
                    aborted = True
                    break
                submit_window(index)
                res = pending.pop(index).result()
                name = os.path.basename(path)
                size = sizes[index]
                offset = self._offset(dt, base, prev_end)
                times = np.frombuffer(res['time'], dtype=np.float64)
                if len(times):
                    first_t = float(times[0]) + offset
                    last_t = float(times[-1]) + offset
                    for batch in native.iter_batches(res):
                        store.add_batch(batch, offset)
                else:
                    first_t = last_t = None
                prev_end = self._record(
                    path, size, int(res['frames']), int(res['unknown']),
                    int(res['fd']), int(res['remote']), first_t, last_t,
                    prev_end, native.result_datetime(res))
                del res
                done_base += size
                self.progress.emit(done_base, total, '读取 %d/%d：%s · 完成（%d 线程并行）' % (
                    index + 1, len(files), name, workers))
        finally:
            for fut in pending.values():
                fut.cancel()
            pool.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------------ 并行读
    def _run_parallel(self, files, sizes, total, workers: int) -> None:
        store = self.store
        base = store.base_datetime
        prev_end = store.t_max if store.frame_count else 0.0
        done_base = 0

        context = multiprocessing.get_context('spawn')
        # 先报一句，进度窗口马上有内容，不用等第一个文件读完
        self.progress.emit(0, total, '正在启动 %d 个解析进程...' % workers)
        pool = context.Pool(processes=workers)
        aborted = False
        try:
            jobs = [(path, self.csv_options) for path, _ in files]
            for index, result in enumerate(pool.imap(parse_file, jobs)):
                if self._cancel:
                    aborted = True
                    break
                if 'error' in result:
                    aborted = True
                    raise RuntimeError(result['error'])

                path, dt = files[index]
                size = sizes[index]
                name = os.path.basename(path)
                offset = self._offset(dt, base, prev_end)
                if len(result['time']):
                    batch = Batch(time=result['time'], can_id=result['can_id'],
                                  ext=result['ext'], channel=result['channel'],
                                  dlc=result['dlc'], data=result['data'])
                    store.add_batch(batch, offset)
                    first_t = float(batch.time[0]) + offset
                    last_t = float(batch.time[-1]) + offset
                else:
                    first_t = last_t = None
                prev_end = self._record(path, size, result['frames'], result['unknown'],
                                        result['fd'], result['remote'], first_t,
                                        last_t, prev_end, result['start_datetime'])
                done_base += size
                self.progress.emit(done_base, total, '读取 %d/%d：%s · 完成（%d 进程并行）' % (
                    index + 1, len(files), name, workers))
        finally:
            if aborted or self._cancel:
                pool.terminate()
            else:
                pool.close()
            pool.join()
