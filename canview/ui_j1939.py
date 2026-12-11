# -*- coding: utf-8 -*-
"""J1939 报文浏览：按 PGN 汇总，选中一组看明细和解码结果。"""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets

from .j1939 import collect, summarize
from .utils import format_time


class J1939Dialog(QtWidgets.QDialog):
    def __init__(self, store, db, parent=None):
        super().__init__(parent)
        self.setWindowTitle('J1939 报文')
        self.resize(1020, 660)
        self.store = store
        self.db = db
        self.groups = []

        self.lbl_info = QtWidgets.QLabel('')
        self.lbl_info.setStyleSheet('color:#666;')
        self.table = QtWidgets.QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ['PGN', '名称', '源地址', '目标地址', '类型', '条数', '周期(ms)', '时间范围'])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(7, QtWidgets.QHeaderView.ResizeToContents)
        for col in (0, 2, 3, 4, 5, 6):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeToContents)

        self.detail = QtWidgets.QTableWidget(0, 3)
        self.detail.setHorizontalHeaderLabels(['时间', '数据', '解码'])
        self.detail.verticalHeader().setVisible(False)
        self.detail.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.detail.setAlternatingRowColors(True)
        self.detail.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.detail.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        self.detail.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setText('关闭')
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.lbl_info)
        layout.addWidget(self.table, 3)
        layout.addWidget(QtWidgets.QLabel('选中 PGN 的明细：'))
        layout.addWidget(self.detail, 2)
        layout.addWidget(buttons)

        self.table.currentCellChanged.connect(self._on_group_selected)
        self._populate()

    def _populate(self):
        self.groups = summarize(self.store, self.db)
        self.table.setRowCount(len(self.groups))
        for row, group in enumerate(self.groups):
            period = group.period_ms
            cells = [
                '0x%05X' % group.pgn,
                group.name,
                '%d' % group.source,
                '全局' if group.destination == 0xFF else '%d' % group.destination,
                group.kind,
                '%d' % group.count,
                '%.1f' % period if period else '—',
                '%s → %s' % (format_time(group.first, 2), format_time(group.last, 2)),
            ]
            for col, text in enumerate(cells):
                item = QtWidgets.QTableWidgetItem(text)
                if col in (0, 2, 3, 5, 6):
                    item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                self.table.setItem(row, col, item)
        self.lbl_info.setText('扩展帧共 %d 组 (PGN, 源, 目标, 类型)；多帧报文已按 TP 重组'
                              % len(self.groups))
        if self.groups:
            self.table.selectRow(0)
        else:
            self.detail.setRowCount(0)

    def _on_group_selected(self, row, *args):
        if row < 0 or row >= len(self.groups):
            return
        group = self.groups[row]
        entries = collect(self.store, self.db, group.pgn, group.source,
                          group.destination, group.kind)
        self.detail.setRowCount(len(entries))
        for r, (t, data, text) in enumerate(entries):
            self.detail.setItem(r, 0, QtWidgets.QTableWidgetItem(format_time(t, 3)))
            self.detail.setItem(r, 1, QtWidgets.QTableWidgetItem(
                ' '.join('%02X' % b for b in data)))
            self.detail.setItem(r, 2, QtWidgets.QTableWidgetItem(text))
