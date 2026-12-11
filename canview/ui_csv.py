# -*- coding: utf-8 -*-
"""CSV 导入对话框：选分隔符、表头和列映射，实时预览解析结果。"""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets

from .csv_log import CsvOptions, CsvReader, sniff_csv
from .utils import format_value

DELIMITERS = [('逗号 ,', ','), ('分号 ;', ';'), ('制表符', '\t')]
PREVIEW_ROWS = 8


class CsvImportDialog(QtWidgets.QDialog):
    """选好列映射再导入；options 在 Accepted 之后有效。"""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle('导入 CSV 记录')
        self.resize(860, 520)
        self.path = path
        self.options: CsvOptions | None = None
        self.sniff = sniff_csv(path)
        self._column_count = max((len(row) for row in self.sniff.rows), default=0)
        self._labels = self._column_labels()

        self.lbl_file = QtWidgets.QLabel(path)
        self.lbl_file.setStyleSheet('color:#666;')
        self.combo_delim = QtWidgets.QComboBox()
        for text, value in DELIMITERS:
            self.combo_delim.addItem(text, value)
        index = self.combo_delim.findData(self.sniff.delimiter)
        self.combo_delim.setCurrentIndex(max(0, index))
        self.chk_header = QtWidgets.QCheckBox('首行是表头')
        self.chk_header.setChecked(self.sniff.options.has_header)

        self.combo_time = self._combo()
        self.combo_time_unit = QtWidgets.QComboBox()
        self.combo_time_unit.addItem('秒', 1.0)
        self.combo_time_unit.addItem('毫秒', 0.001)
        self.combo_id = self._combo()
        self.combo_id_radix = QtWidgets.QComboBox()
        self.combo_id_radix.addItem('十六进制', 16)
        self.combo_id_radix.addItem('十进制', 10)
        self.combo_id_radix.addItem('自动', 0)
        self.combo_channel = self._combo(none_text='无（单通道）')
        self.combo_dlc = self._combo(none_text='无（按数据长度）')

        self.combo_data_mode = QtWidgets.QComboBox()
        self.combo_data_mode.addItem('单列十六进制文本', 'text')
        self.combo_data_mode.addItem('连续字节列', 'bytes')
        self.combo_data = self._combo()
        self.combo_data_first = self._combo()
        self.spin_count = QtWidgets.QSpinBox()
        self.spin_count.setRange(1, 64)
        self.spin_count.setValue(8)
        self.spin_count.setPrefix('字节数 ')

        form = QtWidgets.QGridLayout()
        form.addWidget(QtWidgets.QLabel('分隔符'), 0, 0)
        form.addWidget(self.combo_delim, 0, 1)
        form.addWidget(self.chk_header, 0, 2)
        form.addWidget(QtWidgets.QLabel('时间列'), 1, 0)
        form.addWidget(self.combo_time, 1, 1)
        form.addWidget(self.combo_time_unit, 1, 2)
        form.addWidget(QtWidgets.QLabel('ID 列'), 2, 0)
        form.addWidget(self.combo_id, 2, 1)
        form.addWidget(self.combo_id_radix, 2, 2)
        form.addWidget(QtWidgets.QLabel('通道列'), 3, 0)
        form.addWidget(self.combo_channel, 3, 1)
        form.addWidget(QtWidgets.QLabel('DLC 列'), 3, 2)
        form.addWidget(self.combo_dlc, 3, 3)
        form.addWidget(QtWidgets.QLabel('数据'), 4, 0)
        form.addWidget(self.combo_data_mode, 4, 1)
        form.addWidget(self.combo_data, 4, 2)
        form.addWidget(self.combo_data_first, 4, 3)
        form.addWidget(self.spin_count, 4, 4)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['时间(s)', 'ID', '扩展', '通道', 'DLC', '数据'])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.Stretch)
        for col in range(5):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeToContents)
        self.lbl_preview = QtWidgets.QLabel('')
        self.lbl_preview.setStyleSheet('color:#666;')

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText('导入')
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.lbl_file)
        layout.addLayout(form)
        layout.addWidget(self.lbl_preview)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

        for widget in (self.combo_delim, self.combo_data_mode):
            widget.currentIndexChanged.connect(self._on_structure_changed)
        self.chk_header.toggled.connect(self._on_structure_changed)
        for widget in (self.combo_time, self.combo_time_unit, self.combo_id,
                       self.combo_id_radix, self.combo_channel, self.combo_dlc,
                       self.combo_data, self.combo_data_first):
            widget.currentIndexChanged.connect(self._refresh_preview)
        self.spin_count.valueChanged.connect(self._refresh_preview)

        self._populate_columns()
        self._refresh_preview()

    # ------------------------------------------------------------------ 界面
    def _combo(self, none_text: str | None = None):
        combo = QtWidgets.QComboBox()
        if none_text is not None:
            combo.addItem(none_text, None)
        return combo

    def _column_labels(self) -> list[str]:
        labels = ['第 %d 列' % i for i in range(self._column_count)]
        if self.sniff.options.has_header and self.sniff.rows:
            for i, text in enumerate(self.sniff.rows[0][:self._column_count]):
                text = text.strip()
                if text:
                    labels[i] = '%d: %s' % (i, text)
        return labels

    def _populate_columns(self):
        suggest = self.sniff.options
        for combo, current in ((self.combo_time, suggest.time_col),
                               (self.combo_id, suggest.id_col),
                               (self.combo_data, suggest.data_col),
                               (self.combo_data_first, suggest.data_first_col or 0)):
            combo.blockSignals(True)
            combo.clear()
            for i, label in enumerate(self._labels):
                combo.addItem(label, i)
            index = combo.findData(current)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        for combo, current in ((self.combo_channel, suggest.channel_col),
                               (self.combo_dlc, suggest.dlc_col)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem('无', None)
            for i, label in enumerate(self._labels):
                combo.addItem(label, i)
            index = combo.findData(current) if current is not None else 0
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)

    def _on_structure_changed(self):
        self._labels = self._column_labels()
        self._populate_columns()
        self._refresh_preview()

    def _current_options(self) -> CsvOptions:
        options = CsvOptions()
        options.delimiter = self.combo_delim.currentData()
        options.has_header = self.chk_header.isChecked()
        options.time_col = self.combo_time.currentData() or 0
        options.time_scale = self.combo_time_unit.currentData()
        options.id_col = self.combo_id.currentData() or 0
        options.id_radix = self.combo_id_radix.currentData()
        options.channel_col = self.combo_channel.currentData()
        options.dlc_col = self.combo_dlc.currentData()
        if self.combo_data_mode.currentData() == 'text':
            options.data_col = self.combo_data.currentData()
            options.data_first_col = None
        else:
            options.data_col = None
            options.data_first_col = self.combo_data_first.currentData() or 0
            options.data_count = self.spin_count.value()
        return options

    def _refresh_preview(self):
        bytes_mode = self.combo_data_mode.currentData() == 'bytes'
        self.combo_data.setVisible(not bytes_mode)
        self.combo_data_first.setVisible(bytes_mode)
        self.spin_count.setVisible(bytes_mode)

        options = self._current_options()
        self.table.setRowCount(0)
        try:
            reader = CsvReader(self.path, options, limit=PREVIEW_ROWS)
            batch = next(iter(reader), None)
        except Exception as exc:  # 读不出来也要让用户继续改
            self.lbl_preview.setText('预览失败：%s' % exc)
            return
        if batch is None:
            self.lbl_preview.setText('前 %d 行里没有能解析的帧，检查列映射。' % PREVIEW_ROWS)
            return
        count = min(len(batch.time), PREVIEW_ROWS)
        self.table.setRowCount(count)
        for row in range(count):
            length = int(batch.dlc[row])
            cells = [
                '%.6f' % batch.time[row],
                ('0x%08X' if batch.ext[row] else '0x%03X') % batch.can_id[row],
                '是' if batch.ext[row] else '否',
                str(int(batch.channel[row])),
                str(length),
                ' '.join('%02X' % b for b in batch.data[row][:length]),
            ]
            for col, text in enumerate(cells):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(text))
        self.lbl_preview.setText('预览前 %d 帧' % count)

    def accept(self):
        self.options = self._current_options()
        super().accept()
