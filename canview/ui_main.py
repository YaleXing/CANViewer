# -*- coding: utf-8 -*-
"""主窗口。"""
from __future__ import annotations

import os
import time
import traceback

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

from .brand import APP_NAME
from .dbc import Database, Message
from .decode import decode_signal, latest_values, mux_signal, extract_raw, to_int, to_phys, values_at
from .loader import Loader
from .store import FrameStore
from .ui_csv import CsvImportDialog
from .ui_j1939 import J1939Dialog
from .ui_plot import PlotPanel
from .utils import format_bytes, format_span, format_time, format_value

ORG = 'CANViewer'
MAX_RECENT = 10
# 信号表里有效 / 无效（复用组不匹配）值的颜色
VALID_VALUE_COLOR = QtGui.QColor('#222222')
INVALID_VALUE_COLOR = QtGui.QColor('#aaaaaa')


class SortItem(QtWidgets.QTableWidgetItem):
    """按给定 key 排序，显示文字仍可随便写。"""

    def __init__(self, text: str, sort_key):
        super().__init__(text)
        self.sort_key = sort_key

    def __lt__(self, other):
        if isinstance(other, SortItem):
            return self.sort_key < other.sort_key
        return super().__lt__(other)


class RawFrameModel(QtCore.QAbstractTableModel):
    HEADERS = ['#', '时间(s)', '时间', '通道', 'ID', 'DLC', '数据']

    def __init__(self, store: FrameStore, key, parent=None):
        super().__init__(parent)
        self.store = store
        self.key = key
        self.times = store.times(key)
        self.payload = store.data(key)
        self.dlc = store.dlc(key)

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.times)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if role == QtCore.Qt.DisplayRole and orientation == QtCore.Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid() or role != QtCore.Qt.DisplayRole:
            return None
        row, col = index.row(), index.column()
        if row >= len(self.times):
            return None
        if col == 0:
            return str(row + 1)
        if col == 1:
            return '%.6f' % self.times[row]
        if col == 2:
            return format_time(float(self.times[row]), 3)
        if col == 3:
            return str(self.key[0])
        if col == 4:
            return ('0x%08X' if self.key[1] else '0x%03X') % self.key[2]
        if col == 5:
            return str(int(self.dlc[row]))
        if col == 6:
            count = int(self.dlc[row])
            return ' '.join('%02X' % b for b in self.payload[row, :count])
        return None


class RawFrameDialog(QtWidgets.QDialog):
    def __init__(self, store, key, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle('原始帧 - %s' % title)
        self.resize(900, 600)
        self.model = RawFrameModel(store, key, self)
        view = QtWidgets.QTableView()
        view.setModel(self.model)
        view.setAlternatingRowColors(True)
        view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        view.verticalHeader().setVisible(False)
        view.horizontalHeader().setStretchLastSection(True)
        view.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        for col in (0, 1, 3, 4, 5):
            view.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeToContents)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(view)


class ExportDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('导出 CSV')
        self.setMinimumWidth(420)

        self.cmb_range = QtWidgets.QComboBox()
        self.cmb_range.addItems(['全部记录', '当前可见时间段', '自定义'])
        self.spin_from = QtWidgets.QDoubleSpinBox()
        self.spin_to = QtWidgets.QDoubleSpinBox()
        for spin in (self.spin_from, self.spin_to):
            spin.setDecimals(6)
            spin.setRange(-1e9, 1e9)
            spin.setSuffix(' s')
        self.cmb_scope = QtWidgets.QComboBox()
        self.cmb_scope.addItems(['当前报文全部信号', '已画曲线的信号'])
        self.chk_raw = QtWidgets.QCheckBox('同时导出原始值')
        self.chk_hold = QtWidgets.QCheckBox('多报文时保持上一值（方便 Excel 画图）')
        self.chk_hold.setChecked(False)
        self.cmb_encoding = QtWidgets.QComboBox()
        self.cmb_encoding.addItems(['UTF-8 带 BOM（Excel 直接打开）', 'GBK（老版 Excel）', 'UTF-8'])

        form = QtWidgets.QFormLayout()
        form.addRow('时间范围', self.cmb_range)
        form.addRow('', self.spin_from)
        form.addRow('', self.spin_to)
        form.addRow('导出内容', self.cmb_scope)
        form.addRow('', self.chk_raw)
        form.addRow('', self.chk_hold)
        form.addRow('文件编码', self.cmb_encoding)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText('选择文件并导出')
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.cmb_range.currentIndexChanged.connect(self._update_enabled)
        self._update_enabled()

    def _update_enabled(self):
        custom = self.cmb_range.currentIndex() == 2
        self.spin_from.setEnabled(custom)
        self.spin_to.setEnabled(custom)

    def encoding(self) -> str:
        return ['utf-8-sig', 'gbk', 'utf-8'][self.cmb_encoding.currentIndex()]


class CsvExporter(QtCore.QThread):
    progress = QtCore.pyqtSignal(int, str)
    finished_ok = QtCore.pyqtSignal(str, int, float)
    failed = QtCore.pyqtSignal(str)
    cancelled = QtCore.pyqtSignal()

    def __init__(self, store, groups, path, encoding, t0, t1, include_raw,
                 hold=False, parent=None):
        super().__init__(parent)
        self.store = store
        self.groups = groups  # [(key, Message, [Signal])]
        self.path = path
        self.encoding = encoding
        self.t0 = t0
        self.t1 = t1
        self.include_raw = include_raw
        self.hold = hold
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            self._run()
        except Exception:
            self._cancel_file()
            self.failed.emit(traceback.format_exc())

    def _run(self):
        import pandas as pd

        slices = []
        for key, msg, signals in self.groups:
            t = self.store.times(key)
            i0 = int(np.searchsorted(t, self.t0, 'left'))
            i1 = int(np.searchsorted(t, self.t1, 'right'))
            if i1 > i0:
                slices.append(t[i0:i1])
        if not slices:
            self.failed.emit('所选时间范围内没有数据。')
            return
        union = np.unique(np.concatenate(slices))
        total_rows = len(union)
        if total_rows == 0:
            self.failed.emit('所选时间范围内没有数据。')
            return

        frame = pd.DataFrame({'时间(s)': union})
        used_names = set()
        column_count = sum(2 * len(sigs) if self.include_raw else len(sigs)
                           for _, _, sigs in self.groups)
        done = 0
        for key, msg, signals in self.groups:
            if self._cancel:
                self._cancel_file()
                self.cancelled.emit()
                return
            t = self.store.times(key)
            i0 = int(np.searchsorted(t, self.t0, 'left'))
            i1 = int(np.searchsorted(t, self.t1, 'right'))
            if i1 <= i0:
                continue
            part_t = t[i0:i1]
            data = self.store.data(key)[i0:i1]
            if self.hold:
                pos = np.searchsorted(part_t, union, 'right') - 1
                valid = pos >= 0
                target = np.flatnonzero(valid)
                take = np.clip(pos, 0, len(part_t) - 1)[valid]
            else:
                idx = np.searchsorted(part_t, union)
                clipped = np.minimum(idx, len(part_t) - 1)
                valid = (idx < len(part_t)) & (part_t[clipped] == union)
                target = np.flatnonzero(valid)
                take = clipped[valid]

            for sig in signals:
                if self._cancel:
                    self._cancel_file()
                    self.cancelled.emit()
                    return
                base = '%s.%s' % (msg.name if msg else 'MSG', sig.name)
                if base in used_names:
                    base = '%s@0x%X.%s' % (msg.name if msg else 'MSG', key[2], sig.name)
                used_names.add(base)

                phys = to_phys(extract_raw(data, sig), sig)
                switch = mux_signal(msg) if msg else None
                if switch is not None and sig.mux_value is not None:
                    bad = extract_raw(data, switch) != sig.mux_value
                    if bad.any():
                        phys = phys.copy()
                        phys[bad] = np.nan
                column = np.full(total_rows, np.nan)
                column[target] = phys[take]
                frame[base] = column
                done += 1
                self.progress.emit(int(done * 90 / max(1, column_count)),
                                   '计算 %s' % base)

                if self.include_raw:
                    raw = to_int(extract_raw(data, sig), sig).astype(np.float64)
                    raw_col = np.full(total_rows, np.nan)
                    raw_col[target] = raw[take]
                    frame[base + '.raw'] = raw_col
                    done += 1
                    self.progress.emit(int(done * 90 / max(1, column_count)),
                                       '计算 %s.raw' % base)

        if self._cancel:
            self._cancel_file()
            self.cancelled.emit()
            return
        self.progress.emit(92, '写入文件...')
        frame.to_csv(self.path, index=False, encoding=self.encoding,
                     na_rep='', float_format='%.12g')
        self.progress.emit(100, '完成')
        self.finished_ok.emit(self.path, total_rows, time.time())

    def _cancel_file(self):
        try:
            if os.path.exists(self.path):
                os.remove(self.path)
        except OSError:
            pass


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1450, 920)

        self.store = FrameStore()
        self.db = Database()
        self.dbc_paths: list[str] = []
        self.current_key = None
        self.loader: Loader | None = None
        self.exporter: CsvExporter | None = None
        self._progress = None
        self._rebuilding = False
        self._populating_signals = False
        self._msg_search: dict[object, str] = {}
        self._msg_keys: list = []
        # 回放状态：当前时间、计时器、上次节拍的时间
        self._play_time = 0.0
        self._play_last_index = None
        self._play_timer = QtCore.QTimer(self)
        self._play_timer.setInterval(40)
        self._play_timer.timeout.connect(self._on_play_tick)
        self._play_clock = QtCore.QElapsedTimer()
        self._settings = QtCore.QSettings(ORG, 'CANViewer')
        self.auto_dbc = self._settings.value('auto_dbc', True, type=bool)
        self.last_dir = self._settings.value('last_dir', '', type=str)
        self.setAcceptDrops(True)

        self._build_actions()
        self._build_ui()
        self._restore_settings()
        self._update_status()

    # ------------------------------------------------------------------ 界面
    def _build_actions(self):
        style = self.style()
        self.act_open = QtWidgets.QAction(style.standardIcon(QtWidgets.QStyle.SP_DialogOpenButton),
                                          '打开记录...', self)
        self.act_open.setShortcut('Ctrl+O')
        self.act_open.triggered.connect(self.open_recordings)

        self.act_append = QtWidgets.QAction('追加记录...', self)
        self.act_append.triggered.connect(self.append_recordings)

        self.act_dbc = QtWidgets.QAction('加载 DBC...', self)
        self.act_dbc.setShortcut('Ctrl+D')
        self.act_dbc.triggered.connect(self.load_dbc_dialog)

        self.act_export = QtWidgets.QAction('导出 CSV...', self)
        self.act_export.setShortcut('Ctrl+E')
        self.act_export.triggered.connect(self.export_csv)

        self.act_clear = QtWidgets.QAction('清空记录', self)
        self.act_clear.triggered.connect(self.clear_all)

        self.act_auto_dbc = QtWidgets.QAction('打开记录时自动找同名 DBC', self)
        self.act_auto_dbc.setCheckable(True)
        self.act_auto_dbc.setChecked(self.auto_dbc)
        self.act_auto_dbc.toggled.connect(self._toggle_auto_dbc)

        self.act_quit = QtWidgets.QAction('退出', self)
        self.act_quit.setShortcut('Ctrl+Q')
        self.act_quit.triggered.connect(self.close)

        self.act_cursor = QtWidgets.QAction('显示游标', self)
        self.act_cursor.setCheckable(True)
        self.act_cursor.setChecked(True)
        self.act_cursor.toggled.connect(lambda on: self.plot_panel.chk_cursor.setChecked(on))

        self.act_about = QtWidgets.QAction('关于', self)
        self.act_about.triggered.connect(self._show_about)

        menubar = self.menuBar()
        m_file = menubar.addMenu('文件(&F)')
        m_file.addAction(self.act_open)
        m_file.addAction(self.act_append)
        self.menu_recent = m_file.addMenu('最近打开')
        m_file.addSeparator()
        m_file.addAction(self.act_export)
        m_file.addSeparator()
        m_file.addAction(self.act_clear)
        m_file.addAction(self.act_quit)

        m_dbc = menubar.addMenu('协议(&D)')
        m_dbc.addAction(self.act_dbc)
        m_dbc.addAction(self.act_auto_dbc)
        self.act_clear_dbc = QtWidgets.QAction('卸载全部 DBC', self)
        self.act_clear_dbc.triggered.connect(self.clear_dbc)
        m_dbc.addAction(self.act_clear_dbc)
        m_dbc.addSeparator()
        self.act_j1939 = QtWidgets.QAction('J1939 报文...', self)
        self.act_j1939.triggered.connect(self.show_j1939)
        m_dbc.addAction(self.act_j1939)

        m_view = menubar.addMenu('视图(&V)')
        m_view.addAction(self.act_cursor)
        m_help = menubar.addMenu('帮助(&H)')
        m_help.addAction(self.act_about)

        toolbar = self.addToolBar('主工具栏')
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        toolbar.addAction(self.act_open)
        toolbar.addAction(self.act_append)
        toolbar.addSeparator()
        toolbar.addAction(self.act_dbc)
        toolbar.addAction(self.act_export)

    def _build_ui(self):
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        # 左侧报文列表
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(4, 4, 2, 4)
        left_layout.setSpacing(4)
        self.edit_filter = QtWidgets.QLineEdit()
        self.edit_filter.setPlaceholderText('过滤：ID、报文名、信号名')
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.textChanged.connect(self._apply_filter)
        left_layout.addWidget(self.edit_filter)

        self.msg_table = QtWidgets.QTableWidget(0, 6)
        self.msg_table.setHorizontalHeaderLabels(['通道', 'ID', '名称', '帧数', '周期(ms)', 'DLC'])
        self.msg_table.verticalHeader().setVisible(False)
        self.msg_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.msg_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.msg_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.msg_table.setAlternatingRowColors(True)
        self.msg_table.setSortingEnabled(True)
        self.msg_table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        for col, width in ((0, 38), (1, 90), (3, 64), (4, 70), (5, 36)):
            self.msg_table.horizontalHeader().setSectionResizeMode(
                col, QtWidgets.QHeaderView.Fixed)
            self.msg_table.setColumnWidth(col, width)
        self.msg_table.currentCellChanged.connect(self._on_message_selected)
        self.msg_table.cellDoubleClicked.connect(self._on_message_double_clicked)
        left_layout.addWidget(self.msg_table, 1)
        self.lbl_left = QtWidgets.QLabel('尚未加载记录')
        self.lbl_left.setStyleSheet('color:#666;')
        left_layout.addWidget(self.lbl_left)

        # 右侧曲线 + 信号
        right = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        right.setChildrenCollapsible(False)
        self.plot_panel = PlotPanel()
        self.plot_panel.curves_cleared.connect(self._sync_signal_checks)

        # 曲线下面一条回放控制：播放/停止、倍速、时间滑条
        play_box = QtWidgets.QWidget()
        play_layout = QtWidgets.QHBoxLayout(play_box)
        play_layout.setContentsMargins(4, 0, 4, 2)
        play_layout.setSpacing(4)
        self.btn_play = QtWidgets.QToolButton()
        self.btn_play.setText('播放')
        self.btn_play.setToolTip('按时间回放记录，曲线上的红线跟着走')
        self.btn_stop = QtWidgets.QToolButton()
        self.btn_stop.setText('停止')
        self.combo_speed = QtWidgets.QComboBox()
        for text in ('0.1x', '0.5x', '1x', '2x', '5x', '10x'):
            self.combo_speed.addItem(text)
        self.combo_speed.setCurrentText('1x')
        self.combo_speed.setToolTip('回放倍速')
        self.slider_play = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_play.setRange(0, 10000)
        self.slider_play.setToolTip('拖动跳到任意时刻')
        self.lbl_play = QtWidgets.QLabel('回放 0 / 0 s')
        self.lbl_play.setStyleSheet('color:#666;')
        play_layout.addWidget(self.btn_play)
        play_layout.addWidget(self.btn_stop)
        play_layout.addWidget(self.combo_speed)
        play_layout.addWidget(self.slider_play, 1)
        play_layout.addWidget(self.lbl_play)
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_stop.clicked.connect(self._stop_play)
        self.slider_play.valueChanged.connect(self._on_play_slider)

        plot_box = QtWidgets.QWidget()
        plot_layout = QtWidgets.QVBoxLayout(plot_box)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.setSpacing(0)
        plot_layout.addWidget(self.plot_panel, 1)
        plot_layout.addWidget(play_box)
        right.addWidget(plot_box)

        signal_box = QtWidgets.QWidget()
        signal_layout = QtWidgets.QVBoxLayout(signal_box)
        signal_layout.setContentsMargins(4, 2, 4, 4)
        signal_layout.setSpacing(3)
        head = QtWidgets.QHBoxLayout()
        self.lbl_message = QtWidgets.QLabel('选择一个报文查看信号')
        self.lbl_message.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        head.addWidget(self.lbl_message, 1)
        self.btn_raw = QtWidgets.QToolButton()
        self.btn_raw.setText('原始帧')
        self.btn_raw.setToolTip('按时间查看该报文的每一帧原始字节')
        self.btn_raw.clicked.connect(self.show_raw_frames)
        head.addWidget(self.btn_raw)
        signal_layout.addLayout(head)

        self.sig_table = QtWidgets.QTableWidget(0, 7)
        self.sig_table.setHorizontalHeaderLabels(
            ['信号（勾选画曲线）', '原始值', '物理值', '单位', '范围', '类型', '注释'])
        self.sig_table.verticalHeader().setVisible(False)
        self.sig_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.sig_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.sig_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.sig_table.setAlternatingRowColors(True)
        self.sig_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Interactive)
        self.sig_table.setColumnWidth(0, 230)
        for col in (1, 2, 3, 4, 5):
            self.sig_table.horizontalHeader().setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeToContents)
        self.sig_table.horizontalHeader().setSectionResizeMode(6, QtWidgets.QHeaderView.Stretch)
        self.sig_table.itemChanged.connect(self._on_signal_item_changed)
        signal_layout.addWidget(self.sig_table, 1)
        right.addWidget(signal_box)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([520, 360])

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([440, 1010])
        self.main_splitter = splitter
        self.right_splitter = right
        self.setCentralWidget(splitter)

        self.lbl_status = QtWidgets.QLabel('')
        self.statusBar().addPermanentWidget(self.lbl_status)
        self.statusBar().showMessage('就绪')
        self._refresh_recent_menu()

    def _restore_settings(self):
        geometry = self._settings.value('geometry')
        if geometry:
            self.restoreGeometry(geometry)
        state = self._settings.value('window_state')
        if state:
            self.restoreState(state)
        for name, widget in (('main_splitter_sizes', self.main_splitter),
                             ('right_splitter_sizes', self.right_splitter)):
            sizes = self._settings.value(name)
            if isinstance(sizes, list) and len(sizes) == 2:
                try:
                    widget.setSizes([int(sizes[0]), int(sizes[1])])
                except (TypeError, ValueError):
                    pass
        paths = self._settings.value('dbc_paths', [], type=list)
        if isinstance(paths, str):
            paths = [paths]
        for path in paths:
            if isinstance(path, str) and os.path.isfile(path):
                self._load_dbc_file(path, quiet=True)

    def closeEvent(self, event):
        self._settings.setValue('geometry', self.saveGeometry())
        self._settings.setValue('window_state', self.saveState())
        self._settings.setValue('main_splitter_sizes', self.main_splitter.sizes())
        self._settings.setValue('right_splitter_sizes', self.right_splitter.sizes())
        self._settings.setValue('dbc_paths', self.dbc_paths)
        self._settings.setValue('auto_dbc', self.auto_dbc)
        self._settings.setValue('last_dir', self.last_dir)
        if self.loader is not None and self.loader.isRunning():
            self.loader.cancel()
            self.loader.wait(3000)
        super().closeEvent(event)

    # ------------------------------------------------------------------ 打开记录
    def _ask_open(self, append: bool):
        if not append and self.store.frame_count:
            answer = QtWidgets.QMessageBox.question(
                self, '打开记录', '当前记录会被清空，继续吗？',
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if answer != QtWidgets.QMessageBox.Yes:
                return
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, '选择 CAN 记录', self.last_dir,
            'CAN 记录 (*.asc *.ASC *.blf *.BLF *.trc *.TRC *.csv *.CSV *.txt *.log);;所有文件 (*.*)')
        if not files:
            return
        csv_options = self._ask_csv_options(files)
        if csv_options is False:
            return
        self.last_dir = os.path.dirname(files[0])
        self._add_recent(files[0])
        self._start_loading(files, append, csv_options)

    def _ask_csv_options(self, files):
        """选了 CSV 先弹列映射对话框。返回 CsvOptions、None（没有 CSV）或 False（取消）。"""
        csv_paths = [p for p in files if p.lower().endswith('.csv')]
        if not csv_paths:
            return None
        dialog = CsvImportDialog(csv_paths[0], self)
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return False
        return dialog.options

    def open_recordings(self):
        self._ask_open(append=False)

    def append_recordings(self):
        if not self.store.frame_count:
            self.open_recordings()
            return
        self._ask_open(append=True)

    def _start_loading(self, paths: list[str], append: bool, csv_options=None):
        if self.loader is not None and self.loader.isRunning():
            return
        store = self.store if append else FrameStore()
        if not append:
            self.plot_panel.clear_curves()
            self.current_key = None
            self.sig_table.setRowCount(0)
            self.lbl_message.setText('正在读取...')

        self.loader = Loader(paths, store, self, csv_options=csv_options)
        self.loader.progress.connect(self._on_load_progress)
        self.loader.done.connect(self._on_load_done)
        self.loader.failed.connect(self._on_load_failed)
        self._progress = QtWidgets.QProgressDialog(
            '正在读取记录...', '取消', 0, 100, self)
        self._progress.setWindowTitle('读取记录')
        self._progress.setWindowModality(QtCore.Qt.WindowModal)
        # 立刻弹出来：多进程启动要一两秒，等第一条进度信号再显示就太晚了
        self._progress.setMinimumDuration(0)
        self._progress.setValue(0)
        self._progress.show()
        self._progress.setLabelText('正在启动解析...')
        self._progress.setAutoClose(False)
        self._progress.canceled.connect(self._cancel_loading)
        self.act_open.setEnabled(False)
        self.act_append.setEnabled(False)
        self.loader.start()

    def _cancel_loading(self):
        if self.loader is not None:
            self.loader.cancel()
            if self._progress is not None:
                self._progress.setLabelText('正在停止...')

    # ------------------------------------------------------------------ 拖入文件
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        asc = [p for p in paths if p.lower().endswith(('.asc', '.blf', '.trc', '.csv'))]
        dbc = [p for p in paths if p.lower().endswith('.dbc')]
        added = 0
        for path in dbc:
            added += self._load_dbc_file(path, quiet=True)
        if added:
            self.statusBar().showMessage('已加载 %d 个 DBC' % added, 4000)
        if asc:
            if self.loader is not None and self.loader.isRunning():
                self.statusBar().showMessage('正在读文件，等读完再拖入记录', 4000)
            else:
                csv_options = self._ask_csv_options(asc)
                if csv_options is not False:
                    self._add_recent(asc[0])
                    self._start_loading(asc, append=False, csv_options=csv_options)
        elif not dbc:
            self.statusBar().showMessage('只支持拖入 .asc/.blf/.trc/.csv 记录和 .dbc 文件', 4000)
        event.acceptProposedAction()

    def _on_load_progress(self, done, total, text):
        dialog = self._progress
        if dialog is not None:
            dialog.setMaximum(max(1, total))
            dialog.setValue(min(done, total))
            dialog.setLabelText(text)
    def _on_load_done(self, store, cancelled):
        new_frames = self.loader.new_frames if self.loader is not None else 0
        unknown = self.loader.new_unknown if self.loader is not None else 0
        self.act_open.setEnabled(True)
        self.act_append.setEnabled(True)
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self.loader is not None:
            self.loader.deleteLater()
            self.loader = None
        self.store = store
        self._rebuild_message_table()
        self._update_status()
        self._update_play_range()
        if cancelled:
            self.statusBar().showMessage('读取已取消，保留已加载的部分', 6000)
        else:
            self.statusBar().showMessage('读取完成：%s 帧' % format(self.store.frame_count, ','), 8000)
        if not cancelled and new_frames == 0:
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, '没有解析到数据',
                                        '文件里没有找到可识别的 CAN 帧。', parent=self)
            box.setInformativeText(
                '确认文件是 Vector ASC（文本）或 BLF 格式。\n'
                'MDF、TRC、CSV 等其他格式目前不支持。\n\n'
                '无法识别的行：%s' % format(unknown, ','))
            box.exec_()
        if self.store.frame_count:
            self._auto_load_dbc_for(store.files[0].path if store.files else '')
            self.msg_table.selectRow(0)

    def _on_load_failed(self, text):
        self.act_open.setEnabled(True)
        self.act_append.setEnabled(True)
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self.loader is not None:
            self.loader.deleteLater()
            self.loader = None
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Critical, '读取失败',
                                    '文件读取失败，可能是格式不支持或文件被占用。', parent=self)
        box.setDetailedText(text)
        box.exec_()

    # ------------------------------------------------------------------ DBC
    def load_dbc_dialog(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, '选择 DBC 文件', self.last_dir, 'DBC 文件 (*.dbc *.DBC);;所有文件 (*.*)')
        if not paths:
            return
        self.last_dir = os.path.dirname(paths[0])
        added = 0
        for path in paths:
            added += self._load_dbc_file(path)
        if added:
            self.statusBar().showMessage('已加载 %d 个 DBC' % added, 5000)

    def _load_dbc_file(self, path: str, quiet: bool = False) -> int:
        norm = os.path.normcase(os.path.abspath(path))
        if any(os.path.normcase(os.path.abspath(p)) == norm for p in self.dbc_paths):
            return 0
        try:
            count = self.db.add_file(path)
        except Exception:
            if not quiet:
                QtWidgets.QMessageBox.critical(self, 'DBC 读取失败', traceback.format_exc())
            return 0
        self.dbc_paths.append(path)
        self._settings.setValue('dbc_paths', self.dbc_paths)
        self._rebuild_message_table()
        self._update_status()
        if not quiet and self.db.warnings:
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Warning)
            box.setWindowTitle('DBC 解析提示')
            box.setText('解析时发现 %d 处问题，已尽量跳过。' % len(self.db.warnings))
            box.setDetailedText('\n'.join(self.db.warnings[:200]))
            box.exec_()
        return 1 if count or not quiet else 0

    def _auto_load_dbc_for(self, asc_path: str):
        if not self.auto_dbc or not asc_path:
            return
        folder = os.path.dirname(asc_path)
        stem = os.path.splitext(os.path.basename(asc_path))[0]
        try:
            candidates = [os.path.join(folder, name) for name in os.listdir(folder)
                          if name.lower().endswith('.dbc')]
        except OSError:
            return
        same = [path for path in candidates
                if os.path.splitext(os.path.basename(path))[0].lower() == stem.lower()]
        if same:
            self._load_dbc_file(same[0], quiet=True)
        elif not self.dbc_paths and len(candidates) == 1:
            self._load_dbc_file(candidates[0], quiet=True)

    def clear_dbc(self):
        if not self.dbc_paths:
            return
        self.db = Database()
        self.dbc_paths = []
        self._settings.setValue('dbc_paths', [])
        self._rebuild_message_table()
        self._update_status()
        self.statusBar().showMessage('已卸载全部 DBC', 4000)

    def _toggle_auto_dbc(self, checked):
        self.auto_dbc = checked

    # ------------------------------------------------------------------ 报文表
    MAX_MESSAGE_ROWS = 2000  # 表格最多渲染这么多行，其余靠过滤框查

    def _rebuild_message_table(self):
        keys = self.store.keys()
        keys.sort(key=lambda k: (k[0], 1 if k[1] else 0, k[2]))
        self._msg_keys = keys
        # 只有 DBC 里定义过的报文需要预先拼搜索串，其余按 ID + 通道现拼
        self._msg_search = {}
        for key in keys:
            msg = self.db.get(key[2], key[1])
            if msg is None:
                continue
            parts = [msg.name, 'ch%d' % key[0], msg.comment, msg.sender,
                     ('0x%08X' if key[1] else '0x%03X') % key[2],
                     '0x%X' % key[2], '%X' % key[2]]
            for sig in msg.signals:
                parts.extend((sig.name, sig.comment, sig.unit))
            self._msg_search[key] = ' '.join(p for p in parts if p).lower()
        self._populate_message_table()

    def _haystack(self, key) -> str:
        """过滤框的搜索文本：DBC 报文用预拼的，其它用 ID + 通道。

        ID 同时给补零和不补零两种写法，输 0x1A2B、1a2b、0x00001A2B 都能搜到。
        """
        text = self._msg_search.get(key)
        if text is not None:
            return text
        id_text = ('0x%08X' if key[1] else '0x%03X') % key[2]
        return ('%s 0x%X %X ch%d' % (id_text, key[2], key[2], key[0])).lower()

    def _populate_message_table(self):
        self._rebuilding = True
        self.msg_table.setSortingEnabled(False)
        keys = self._msg_keys
        if not keys:
            self.msg_table.setRowCount(0)
            self.lbl_left.setText('尚未加载记录')
            self._rebuilding = False
            return

        text = self.edit_filter.text().strip().lower()
        matches = [k for k in keys if text in self._haystack(k)] if text else list(keys)
        total = len(matches)
        capped = total > self.MAX_MESSAGE_ROWS
        if capped:
            # 表格只渲染一部分，优先保留帧数多的报文
            matches.sort(key=lambda k: -self.store.count(k))
            matches = matches[:self.MAX_MESSAGE_ROWS]

        self.msg_table.setRowCount(len(matches))
        for row, key in enumerate(matches):
            msg = self.db.get(key[2], key[1])
            name = msg.name if msg else '—'
            id_text = ('0x%08X' if key[1] else '0x%03X') % key[2]
            count = self.store.count(key)
            period = self.store.period_ms(key)
            dlcs = self.store.dlc(key)
            dlc_text = str(int(dlcs.min())) if dlcs.min() == dlcs.max() else '%d~%d' % (
                int(dlcs.min()), int(dlcs.max()))
            if msg is not None:
                tooltip = '发送：%s' % (msg.sender or '-')
                if msg.comment:
                    tooltip += '\n%s' % msg.comment
            else:
                tooltip = 'DBC 中没有 0x%X，只能查看原始帧' % key[2]

            channel_item = SortItem(str(key[0]), (key[0], key[1], key[2]))
            channel_item.setData(QtCore.Qt.UserRole, key)
            id_item = SortItem(id_text, (1 if key[1] else 0, key[2]))
            name_item = SortItem(name, name.lower())
            count_item = SortItem(format(count, ','), count)
            period_item = SortItem('%.1f' % period if period else '—', period or 0.0)
            dlc_item = SortItem(dlc_text, int(dlcs.max()))
            for item in (channel_item, id_item, name_item, count_item, period_item, dlc_item):
                item.setToolTip(tooltip)
            if msg is None:
                name_item.setForeground(QtGui.QColor('#999999'))
            self.msg_table.setItem(row, 0, channel_item)
            self.msg_table.setItem(row, 1, id_item)
            self.msg_table.setItem(row, 2, name_item)
            self.msg_table.setItem(row, 3, count_item)
            self.msg_table.setItem(row, 4, period_item)
            self.msg_table.setItem(row, 5, dlc_item)
        self.msg_table.setSortingEnabled(True)
        if capped:
            # 截断时按帧数从多到少排，最常用的报文在最上面
            self.msg_table.sortItems(3, QtCore.Qt.DescendingOrder)
        else:
            self.msg_table.sortItems(1, QtCore.Qt.AscendingOrder)

        note = ''
        if capped:
            note = '  ·  共 %d 种，只列帧数最多的 %d 种，用过滤框找其它' % (
                total, self.MAX_MESSAGE_ROWS)
        self.lbl_left.setText('%d 种报文 / %s 帧%s' % (
            len(keys), format(self.store.frame_count, ','), note))

        # 保持原来选中的报文；没有了就选第一行
        key = self.current_key
        row = self._row_for_key(key) if key is not None else -1
        if row < 0 and self.msg_table.rowCount():
            row = 0
            key = self._key_for_row(row)
        if row >= 0:
            self.current_key = key
            self.msg_table.selectRow(row)
            self._show_signals(key)
        else:
            self.current_key = None
            self.sig_table.setRowCount(0)
            self.lbl_message.setText('选择一个报文查看信号')
        self._rebuilding = False

    def _row_for_key(self, key):
        for row in range(self.msg_table.rowCount()):
            item = self.msg_table.item(row, 0)
            if item is not None and item.data(QtCore.Qt.UserRole) == key:
                return row
        return -1

    def _key_for_row(self, row):
        item = self.msg_table.item(row, 0)
        return item.data(QtCore.Qt.UserRole) if item is not None else None

    def _apply_filter(self):
        if self._rebuilding:
            return
        self._populate_message_table()

    def _current_message_key(self):
        row = self.msg_table.currentRow()
        if row < 0:
            return None
        item = self.msg_table.item(row, 0)
        if item is None:
            return None
        return item.data(QtCore.Qt.UserRole)

    def _on_message_selected(self, row, col, prev_row, prev_col):
        if self._rebuilding:
            return
        key = self._current_message_key()
        if key is None:
            return
        self.current_key = key
        self._show_signals(key)

    def _on_message_double_clicked(self, row, col):
        key = self._current_message_key()
        if key is None:
            return
        t0, t1 = self.store.span(key)
        if t1 > t0:
            self.plot_panel.focus_time(t0, t1)

    # ------------------------------------------------------------------ J1939
    def show_j1939(self):
        if not self.store.frame_count:
            self.statusBar().showMessage('先打开记录', 4000)
            return
        dialog = J1939Dialog(self.store, self.db, self)
        dialog.exec_()

    # ------------------------------------------------------------------ 回放
    def _play_range(self):
        if self.store.frame_count == 0:
            return 0.0, 0.0
        return float(self.store.t_min), float(self.store.t_max)

    def _update_play_range(self):
        """记录变了之后重置回放：回到起点、停在暂停状态。"""
        self._play_timer.stop()
        self.btn_play.setText('播放')
        self._play_last_index = None
        t0, t1 = self._play_range()
        self._play_time = t0
        self.plot_panel.hide_playhead()
        self.slider_play.blockSignals(True)
        self.slider_play.setValue(0)
        self.slider_play.blockSignals(False)
        self.lbl_play.setText('回放 %s / %s' % (format_time(t0, 2), format_time(t1, 2)))

    def _toggle_play(self):
        if self._play_timer.isActive():
            self._play_timer.stop()
            self.btn_play.setText('播放')
            return
        t0, t1 = self._play_range()
        if t1 <= t0:
            return
        if self._play_time >= t1:
            self._play_time = t0
        self._play_clock.restart()
        self._play_timer.start()
        self.btn_play.setText('暂停')

    def _stop_play(self):
        self._play_timer.stop()
        self.btn_play.setText('播放')
        t0, _ = self._play_range()
        self._set_play_time(t0, force=True)

    def _on_play_tick(self):
        t0, t1 = self._play_range()
        if t1 <= t0:
            self._stop_play()
            return
        elapsed = self._play_clock.restart() / 1000.0
        speed = float(self.combo_speed.currentText().rstrip('x'))
        t = self._play_time + elapsed * speed
        if t >= t1:
            t = t1
            self._play_timer.stop()
            self.btn_play.setText('播放')
        self._set_play_time(t)

    def _on_play_slider(self, value):
        t0, t1 = self._play_range()
        if t1 > t0:
            self._set_play_time(t0 + (t1 - t0) * value / 10000.0)

    def _set_play_time(self, t, force=False):
        t0, t1 = self._play_range()
        if t1 <= t0:
            return
        t = min(max(t, t0), t1)
        self._play_time = t
        self.plot_panel.set_playhead(t)
        self.lbl_play.setText('回放 %s / %s' % (format_time(t, 2), format_time(t1, 2)))
        value = int(round((t - t0) / (t1 - t0) * 10000))
        self.slider_play.blockSignals(True)
        self.slider_play.setValue(value)
        self.slider_play.blockSignals(False)
        self._update_signal_values_at(t, force=force)

    def _update_signal_values_at(self, t, force=False):
        """回放时只刷新当前报文的值列，帧序号没变就不动。"""
        key = self.current_key
        if key is None:
            return
        times = self.store.times(key)
        if len(times) == 0:
            return
        index = int(np.searchsorted(times, t, 'right')) - 1
        if index < 0:
            return
        if not force and index == self._play_last_index:
            return
        self._play_last_index = index
        msg = self.db.get(key[2], key[1])
        if msg is None:
            return
        values = values_at(self.store, key, msg, t)
        for row, sig in enumerate(msg.signals):
            raw, phys, valid = values.get(sig.name, (None, None, False))
            raw_text, phys_text = self._signal_text(sig, raw, phys, valid)
            for col, text in ((1, raw_text), (2, phys_text)):
                item = self.sig_table.item(row, col)
                if item is not None:
                    item.setText(text)
                    item.setForeground(VALID_VALUE_COLOR if valid else INVALID_VALUE_COLOR)

    # ------------------------------------------------------------------ 信号表
    def _display_name(self, key, msg: Message | None, sig_name: str) -> str:
        base = '%s.%s' % (msg.name if msg else ('0x%X' % key[2]), sig_name)
        if len({k[0] for k in self.store.keys()}) > 1:
            base = 'CH%d:%s' % (key[0], base)
        return base

    @staticmethod
    def _signal_text(sig, raw, phys, valid):
        """原始值/物理值的显示文本，信号表和回放共用。"""
        raw_text = str(raw) if raw is not None and valid else '—'
        if sig.values and raw is not None and valid:
            text = sig.value_text(raw)
            phys_text = '%s（%s）' % (format_value(phys), text) if text is not None else format_value(phys)
        else:
            phys_text = format_value(phys) if valid else '—'
        return raw_text, phys_text

    def _show_signals(self, key):
        msg = self.db.get(key[2], key[1])
        self._play_last_index = None
        self._populating_signals = True
        self.sig_table.setRowCount(0)
        if msg is None:
            self.sig_table.setRowCount(0)
            actual_period = self.store.period_ms(key)
            period_text = '%.1f ms' % actual_period if actual_period else '—'
            t0, t1 = self.store.span(key)
            self.lbl_message.setText(
                '%s  CH%d  ·  %s 帧  ·  周期 %s  ·  %s → %s  ·  DBC 未定义该报文' % (
                    ('0x%08X' if key[1] else '0x%03X') % key[2], key[0],
                    format(self.store.count(key), ','), period_text,
                    format_time(t0, 2), format_time(t1, 2)))
            self.lbl_message.setToolTip('')
            self._populating_signals = False
            return

        values = latest_values(self.store, key, msg)
        actual_period = self.store.period_ms(key)
        period_text = '%.1f ms' % actual_period if actual_period else '—'
        declared = ('%d ms' % msg.cycle_time) if msg.cycle_time else '—'
        t0, t1 = self.store.span(key)
        header = '%s  CH%d  ·  %s  ·  %s 帧  ·  周期 %s（定义 %s）  ·  %s → %s' % (
            msg.name, key[0], msg.id_text, format(self.store.count(key), ','),
            period_text, declared, format_time(t0, 2), format_time(t1, 2))
        self.lbl_message.setText(header)
        if msg.comment:
            self.lbl_message.setToolTip(msg.comment)
        else:
            self.lbl_message.setToolTip('')

        self.sig_table.setRowCount(len(msg.signals))
        for row, sig in enumerate(msg.signals):
            raw, phys, valid = values.get(sig.name, (None, None, False))
            name_item = QtWidgets.QTableWidgetItem(sig.name)
            name_item.setFlags(name_item.flags() | QtCore.Qt.ItemIsUserCheckable)
            curve_key = (key, sig.name)
            name_item.setCheckState(QtCore.Qt.Checked if self.plot_panel.has_curve(curve_key)
                                    else QtCore.Qt.Unchecked)
            name_item.setData(QtCore.Qt.UserRole, sig.name)
            tip = sig.comment or ''
            if sig.mux_value is not None:
                tip = ('复用值 m%d 时有效\n' % sig.mux_value) + tip
            name_item.setToolTip(tip)
            self.sig_table.setItem(row, 0, name_item)

            raw_text, phys_text = self._signal_text(sig, raw, phys, valid)
            range_text = ''
            if sig.minimum is not None or sig.maximum is not None:
                range_text = '[%s|%s]' % (format_value(sig.minimum), format_value(sig.maximum))
            if sig.is_multiplexer:
                type_text = '复用开关'
            else:
                type_text = sig.type_text
            cells = [raw_text, phys_text, sig.unit, range_text, type_text, sig.comment]
            for col, text in enumerate(cells, start=1):
                item = QtWidgets.QTableWidgetItem(text)
                if col in (1, 2):
                    item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                else:
                    item.setTextAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
                if not valid:
                    item.setForeground(INVALID_VALUE_COLOR)
                else:
                    item.setForeground(VALID_VALUE_COLOR)
                if col == 6:
                    item.setToolTip(sig.comment)
                self.sig_table.setItem(row, col, item)
        self._populating_signals = False

    def _on_signal_item_changed(self, item):
        if self._populating_signals or item.column() != 0:
            return
        key = self.current_key
        if key is None:
            return
        sig_name = item.data(QtCore.Qt.UserRole)
        msg = self.db.get(key[2], key[1])
        if msg is None:
            return
        sig = msg.signal(sig_name)
        if sig is None:
            return
        curve_key = (key, sig_name)
        if item.checkState() == QtCore.Qt.Checked:
            if self.plot_panel.has_curve(curve_key):
                return
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            try:
                t = self.store.times(key)
                v = decode_signal(self.store, key, msg, sig)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            if not self.plot_panel.add_curve(curve_key, self._display_name(key, msg, sig_name),
                                             t, v, sig.unit):
                self._set_signal_checked(item, False)
        else:
            self.plot_panel.remove_curve(curve_key)

    def _set_signal_checked(self, item, checked):
        self._populating_signals = True
        item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
        self._populating_signals = False

    def _sync_signal_checks(self):
        key = self.current_key
        if key is None:
            return
        self._populating_signals = True
        for row in range(self.sig_table.rowCount()):
            item = self.sig_table.item(row, 0)
            if item is None:
                continue
            sig_name = item.data(QtCore.Qt.UserRole)
            item.setCheckState(QtCore.Qt.Checked if self.plot_panel.has_curve((key, sig_name))
                               else QtCore.Qt.Unchecked)
        self._populating_signals = False

    def show_raw_frames(self):
        key = self.current_key
        if key is None:
            return
        msg = self.db.get(key[2], key[1])
        title = msg.name if msg else ('0x%X' % key[2])
        RawFrameDialog(self.store, key, title, self).exec_()

    # ------------------------------------------------------------------ 导出
    def export_csv(self):
        if not self.store.frame_count:
            QtWidgets.QMessageBox.information(self, '导出 CSV', '还没有加载记录。')
            return
        dialog = ExportDialog(self)
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return

        scope = dialog.cmb_scope.currentIndex()
        groups = []
        if scope == 0:
            key = self.current_key
            msg = self.db.get(key[2], key[1]) if key else None
            if key is None or msg is None:
                QtWidgets.QMessageBox.information(
                    self, '导出 CSV', '请先选中一条 DBC 里定义过的报文。')
                return
            groups = [(key, msg, list(msg.signals))]
        else:
            by_key = {}
            for curve_key, curve in self.plot_panel.curves.items():
                key, sig_name = curve_key
                msg = self.db.get(key[2], key[1])
                if msg is None:
                    continue
                sig = msg.signal(sig_name)
                if sig is None:
                    continue
                by_key.setdefault(key, (msg, []))[1].append(sig)
            groups = [(key, msg, signals) for key, (msg, signals) in by_key.items()]
            if not groups:
                QtWidgets.QMessageBox.information(self, '导出 CSV', '当前没有已画曲线的信号。')
                return

        t0, t1 = 0.0, max(self.store.t_max, 0.0)
        mode = dialog.cmb_range.currentIndex()
        if mode == 1:
            t0, t1 = self.plot_panel.visible_range()
        elif mode == 2:
            t0 = dialog.spin_from.value()
            t1 = dialog.spin_to.value()
        if t1 <= t0:
            QtWidgets.QMessageBox.warning(self, '导出 CSV', '时间范围无效。')
            return

        estimate = 0
        for key, msg, signals in groups:
            times = self.store.times(key)
            estimate += (int(np.searchsorted(times, t1, 'right'))
                         - int(np.searchsorted(times, t0, 'left')))
        if estimate > 1048575:
            answer = QtWidgets.QMessageBox.question(
                self, '导出 CSV',
                '预计最多 %s 行，超过 Excel 单个工作表的上限（1,048,576 行）。\n'
                'Excel 打开时会被截断，建议缩小时间范围。仍然导出吗？' % format(estimate, ','),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if answer != QtWidgets.QMessageBox.Yes:
                return

        default_name = os.path.splitext(os.path.basename(self.store.files[0].path))[0] \
            if self.store.files else 'can_export'
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, '保存 CSV', os.path.join(self.last_dir, default_name + '.csv'),
            'CSV 文件 (*.csv)')
        if not path:
            return
        self.last_dir = os.path.dirname(path)

        self.exporter = CsvExporter(self.store, groups, path, dialog.encoding(),
                                    t0, t1, dialog.chk_raw.isChecked(),
                                    dialog.chk_hold.isChecked(), self)
        self._progress = QtWidgets.QProgressDialog('准备导出...', '取消', 0, 100, self)
        self._progress.setWindowTitle('导出 CSV')
        self._progress.setWindowModality(QtCore.Qt.WindowModal)
        self._progress.canceled.connect(self.exporter.cancel)
        self.exporter.progress.connect(self._on_export_progress)
        self.exporter.finished_ok.connect(self._on_export_done)
        self.exporter.failed.connect(self._on_export_failed)
        self.exporter.cancelled.connect(self._on_export_cancelled)
        self.exporter.start()

    def _on_export_progress(self, value, text):
        if self._progress is not None:
            self._progress.setValue(value)
            self._progress.setLabelText(text)

    def _on_export_done(self, path, rows, elapsed):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self.exporter is not None:
            self.exporter.deleteLater()
            self.exporter = None
        QtWidgets.QMessageBox.information(
            self, '导出完成', '已导出 %s 行到：\n%s' % (format(rows, ','), path))

    def _on_export_failed(self, text):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self.exporter is not None:
            self.exporter.deleteLater()
            self.exporter = None
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Critical, '导出失败',
                                    '导出时出错，文件可能被占用。', parent=self)
        box.setDetailedText(text)
        box.exec_()

    def _on_export_cancelled(self):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self.exporter is not None:
            self.exporter.deleteLater()
            self.exporter = None
        self.statusBar().showMessage('导出已取消', 4000)

    # ------------------------------------------------------------------ 杂项
    def clear_all(self):
        if not self.store.frame_count:
            return
        answer = QtWidgets.QMessageBox.question(
            self, '清空记录', '清空当前记录和曲线？DBC 会保留。',
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        if answer != QtWidgets.QMessageBox.Yes:
            return
        self.store = FrameStore()
        self.current_key = None
        self.plot_panel.clear_curves()
        self.sig_table.setRowCount(0)
        self.lbl_message.setText('选择一个报文查看信号')
        self._rebuild_message_table()
        self._update_status()
        self._update_play_range()

    def _update_status(self):
        parts = []
        if self.store.frame_count:
            parts.append('%s 帧' % format(self.store.frame_count, ','))
            parts.append('时长 %s' % format_span(self.store.duration()))
            parts.append('报文 %d 种' % len(self.store.keys()))
            parts.append('内存 %s' % format_bytes(self.store.memory_bytes()))
        else:
            parts.append('未加载记录')
        parts.append('DBC %d 个 / %d 条' % (len(self.dbc_paths), len(self.db)))
        self.lbl_status.setText('   ·   '.join(parts))
        name = os.path.basename(self.store.files[0].path) if self.store.files else ''
        self.setWindowTitle(APP_NAME + (' — ' + name if name else ''))

    def _add_recent(self, path):
        recent = self._settings.value('recent', [], type=list)
        if isinstance(recent, str):
            recent = [recent]
        recent = [p for p in recent if isinstance(p, str) and p != path]
        recent.insert(0, path)
        self._settings.setValue('recent', recent[:MAX_RECENT])
        self._refresh_recent_menu()

    def _refresh_recent_menu(self):
        self.menu_recent.clear()
        recent = self._settings.value('recent', [], type=list)
        if isinstance(recent, str):
            recent = [recent]
        recent = [p for p in recent if isinstance(p, str)]
        if not recent:
            self.menu_recent.addAction('（空）').setEnabled(False)
            return
        for path in recent:
            action = self.menu_recent.addAction(os.path.basename(path))
            action.setToolTip(path)
            action.triggered.connect(lambda checked=False, p=path: self._open_recent(p))

    def _open_recent(self, path):
        if not os.path.isfile(path):
            QtWidgets.QMessageBox.warning(self, '最近打开', '文件不存在：\n%s' % path)
            return
        if self.store.frame_count:
            answer = QtWidgets.QMessageBox.question(
                self, '打开记录', '当前记录会被清空，继续吗？',
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if answer != QtWidgets.QMessageBox.Yes:
                return
        self._add_recent(path)
        self._start_loading([path], append=False)

    def _show_about(self):
        QtWidgets.QMessageBox.about(
            self, '关于 %s' % APP_NAME,
            '<h3>%s</h3>'
            '<p>离线 CAN / CAN FD 记录分析工具。</p>'
            '<p>读取 ASC 记录，按 DBC 解码信号，画曲线、看游标、导出 CSV。</p>'
            '<p>纯 Python + PyQt5 + pyqtgraph + numpy，不依赖任何 CAN 硬件。</p>'
            '<p>作者：xingb　微信：Yalexb</p>'
            % APP_NAME)
