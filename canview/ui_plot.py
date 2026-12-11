# -*- coding: utf-8 -*-
"""曲线显示。数据只画可见段，按像素做 min/max 抽稀，百万点也不卡。"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from .utils import format_time, format_value

# 10 种区分度够用的颜色
COLORS = ['#1f77b4', '#d62728', '#2ca02c', '#ff7f0e', '#9467bd',
          '#8c564b', '#e377c2', '#17becf', '#bcbd22', '#7f7f7f']


class TimeAxis(pg.AxisItem):
    def tickStrings(self, values, scale, spacing):
        if spacing and spacing > 0:
            decimals = max(0, min(3, int(math.ceil(-math.log10(spacing))) + 1))
        else:
            decimals = 3
        return [format_time(v, decimals) for v in values]


def decimate(t: np.ndarray, v: np.ndarray, x0: float, x1: float, max_points: int = 4000):
    """取 [x0, x1] 内的点，按桶取 min/max，保留尖峰。"""
    if len(t) == 0:
        return t, v
    i0 = int(np.searchsorted(t, x0, 'left'))
    i1 = int(np.searchsorted(t, x1, 'right'))
    if i1 <= i0:
        return t[:0], v[:0]
    ts = t[i0:i1]
    vs = v[i0:i1]
    if len(ts) <= max_points:
        return ts, vs

    step = int(math.ceil(len(ts) / max_points))
    count = len(ts) // step
    if count == 0:
        return ts, vs
    tt = ts[:count * step].reshape(count, step)
    vv = vs[:count * step].reshape(count, step)
    finite = np.isfinite(vv)
    valid = finite.any(axis=1)
    vmin = np.full(count, np.nan)
    vmax = np.full(count, np.nan)
    if valid.any():
        vmin[valid] = np.min(np.where(finite, vv, np.inf)[valid], axis=1)
        vmax[valid] = np.max(np.where(finite, vv, -np.inf)[valid], axis=1)
    tc = tt[:, step // 2]
    x = np.repeat(tc, 2)
    y = np.empty(count * 2, dtype=np.float64)
    y[0::2] = vmin
    y[1::2] = vmax
    return x, y


@dataclass
class Curve:
    key: object
    name: str
    t: np.ndarray
    v: np.ndarray
    color: str
    item: pg.PlotDataItem


class PlotPanel(QtWidgets.QWidget):
    """曲线区 + 双游标读数。"""

    MAX_CURVES = 24
    curves_cleared = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curves: dict[object, Curve] = {}
        self._color_index = 0

        self.setWindowTitle('曲线')

        self.btn_fit = QtWidgets.QToolButton()
        self.btn_fit.setText('全部显示')
        self.btn_fit.setToolTip('缩放到所有曲线的完整时间范围')
        self.btn_clear = QtWidgets.QToolButton()
        self.btn_clear.setText('清除曲线')
        self.chk_cursor = QtWidgets.QCheckBox('游标')
        self.chk_cursor.setToolTip('拖动竖线查看各信号在 A/B 两点的值')
        self.chk_cursor.setChecked(True)
        self.lbl_info = QtWidgets.QLabel('')
        self.lbl_info.setStyleSheet('color:#666;')

        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(4, 2, 4, 2)
        bar.addWidget(self.btn_fit)
        bar.addWidget(self.btn_clear)
        bar.addWidget(self.chk_cursor)
        bar.addStretch(1)
        bar.addWidget(self.lbl_info)

        self.plot = pg.PlotWidget(axisItems={'bottom': TimeAxis('bottom')})
        self.plot.setBackground('w')
        self.plot.showGrid(x=True, y=True, alpha=0.22)
        self.plot.setLabel('bottom', '时间', units=None)
        self.plot.setLabel('left', '物理值')
        self.plot.getAxis('bottom').setStyle(tickFont=self.font())
        self.plot.getAxis('left').setStyle(tickFont=self.font())
        self.plot.setMouseEnabled(x=True, y=True)
        self.plot.setTitle('勾选下方信号查看曲线', color='#999999', size='11pt')
        self.legend = self.plot.addLegend(offset=(-10, 8))

        self.cursor_a = pg.InfiniteLine(angle=90, movable=True,
                                        pen=pg.mkPen('#e6a23c', width=1, style=QtCore.Qt.DashLine))
        self.cursor_b = pg.InfiniteLine(angle=90, movable=True,
                                        pen=pg.mkPen('#409eff', width=1, style=QtCore.Qt.DashLine))
        self.cursor_a.setZValue(100)
        self.cursor_b.setZValue(100)
        self.plot.addItem(self.cursor_a, ignoreBounds=True)
        self.plot.addItem(self.cursor_b, ignoreBounds=True)

        # 回放竖线：跟着播放时间走，不能拖动
        self.playhead = pg.InfiniteLine(angle=90, movable=False,
                                        pen=pg.mkPen('#f56c6c', width=1.5))
        self.playhead.setZValue(99)
        self.plot.addItem(self.playhead, ignoreBounds=True)
        self.playhead.hide()

        self.lbl_cursor = QtWidgets.QLabel('A —    B —    Δ —')
        self.lbl_cursor.setStyleSheet('padding:2px 6px; color:#333;')
        self.cursor_table = QtWidgets.QTableWidget(0, 4)
        self.cursor_table.setHorizontalHeaderLabels(['信号', 'A 值', 'B 值', 'B - A'])
        self.cursor_table.verticalHeader().setVisible(False)
        self.cursor_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cursor_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.cursor_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for col in range(1, 4):
            self.cursor_table.horizontalHeader().setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeToContents)
        self.cursor_table.setMaximumHeight(128)
        self.cursor_table.verticalHeader().setDefaultSectionSize(24)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(bar)
        layout.addWidget(self.plot, 1)
        layout.addWidget(self.lbl_cursor)
        layout.addWidget(self.cursor_table)

        self.btn_fit.clicked.connect(self.fit_all)
        self.btn_clear.clicked.connect(self.clear_curves)
        self.chk_cursor.toggled.connect(self._toggle_cursors)
        self.cursor_a.sigPositionChanged.connect(self._update_cursor_readout)
        self.cursor_b.sigPositionChanged.connect(self._update_cursor_readout)

        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(60)
        self._refresh_timer.timeout.connect(self._refresh_visible)
        self.plot.getViewBox().sigRangeChanged.connect(self._schedule_refresh)

        self._toggle_cursors(True)
        self._update_cursor_widgets()

    # ------------------------------------------------------------------ 曲线
    def add_curve(self, key, name: str, t: np.ndarray, v: np.ndarray) -> bool:
        if key in self.curves:
            return True
        if len(self.curves) >= self.MAX_CURVES:
            QtWidgets.QMessageBox.information(
                self, '曲线太多', '最多同时显示 %d 条曲线，先去掉一些吧。' % self.MAX_CURVES)
            return False
        color = COLORS[self._color_index % len(COLORS)]
        self._color_index += 1
        item = pg.PlotDataItem(pen=pg.mkPen(color, width=1.4), connect='finite', name=name)
        self.plot.addItem(item)
        self.curves[key] = Curve(key=key, name=name, t=t, v=v, color=color, item=item)
        self.plot.setTitle('')
        if len(self.curves) == 1:
            self.fit_all()
        self._schedule_refresh()
        self._update_cursor_readout()
        self._update_cursor_widgets()
        return True

    def remove_curve(self, key) -> None:
        curve = self.curves.pop(key, None)
        if curve is None:
            return
        self.plot.removeItem(curve.item)
        try:
            self.legend.removeItem(curve.name)
        except Exception:
            pass
        if not self.curves:
            self.plot.setTitle('勾选下方信号查看曲线', color='#999999', size='11pt')
            self.plot.setXRange(0, 1, padding=0)
            self.plot.setYRange(0, 1, padding=0)
        self._update_cursor_readout()
        self._update_cursor_widgets()

    def clear_curves(self) -> None:
        for key in list(self.curves):
            self.remove_curve(key)
        self._color_index = 0
        self.lbl_info.setText('')
        self._update_cursor_readout()
        self.curves_cleared.emit()

    def has_curve(self, key) -> bool:
        return key in self.curves

    def fit_all(self) -> None:
        if not self.curves:
            return
        x0 = min(float(c.t[0]) for c in self.curves.values() if len(c.t))
        x1 = max(float(c.t[-1]) for c in self.curves.values() if len(c.t))
        if x1 <= x0:
            x1 = x0 + 1.0
        self.plot.setXRange(x0, x1, padding=0.01)
        self.plot.enableAutoRange(axis='y')
        self._place_cursors(x0, x1, force=True)
        self._refresh_visible()

    def focus_time(self, t0: float, t1: float) -> None:
        """报文列表双击时，把曲线横轴对到这段时间。"""
        if t1 <= t0:
            t1 = t0 + 1.0
        self.plot.setXRange(t0, t1, padding=0.01)
        self._place_cursors(t0, t1)

    def visible_range(self) -> tuple[float, float]:
        (x0, x1), _ = self.plot.viewRange()
        return float(x0), float(x1)

    # ------------------------------------------------------------------ 回放
    def set_playhead(self, t: float) -> None:
        """把回放竖线挪到 t 并显示。"""
        self.playhead.setValue(t)
        self.playhead.show()

    def hide_playhead(self) -> None:
        self.playhead.hide()

    # ------------------------------------------------------------------ 内部
    def _schedule_refresh(self, *args) -> None:
        self._refresh_timer.start()
        if self.chk_cursor.isChecked() and self.curves:
            x0, x1 = self.visible_range()
            if x1 > x0:
                a = self.cursor_a.value()
                b = self.cursor_b.value()
                if not (x0 < a < x1) or not (x0 < b < x1):
                    self._place_cursors(x0, x1, force=True)

    def _refresh_visible(self) -> None:
        if not self.curves:
            return
        x0, x1 = self.visible_range()
        width = max(self.plot.width(), 200)
        budget = max(2000, width * 3)
        for curve in self.curves.values():
            xs, ys = decimate(curve.t, curve.v, x0, x1, budget)
            curve.item.setData(xs, ys)
        self.lbl_info.setText('%d 条曲线' % len(self.curves))

    def _place_cursors(self, x0: float, x1: float, force: bool = False) -> None:
        span = x1 - x0
        if force or not (x0 < self.cursor_a.value() < x1):
            self.cursor_a.setValue(x0 + span * 0.25)
        if force or not (x0 < self.cursor_b.value() < x1):
            self.cursor_b.setValue(x0 + span * 0.55)
        self._update_cursor_readout()

    def _toggle_cursors(self, checked: bool) -> None:
        self._update_cursor_widgets()
        if checked and self.curves:
            self._update_cursor_readout()

    def _update_cursor_widgets(self) -> None:
        """没有曲线时不显示游标，空着两条竖线和空表格看着像出错。"""
        visible = bool(self.curves) and self.chk_cursor.isChecked()
        self.cursor_a.setVisible(visible)
        self.cursor_b.setVisible(visible)
        self.lbl_cursor.setVisible(visible)
        self.cursor_table.setVisible(visible)
        if not self.curves:
            self.lbl_cursor.setText('A —    B —    Δ —')
            self.cursor_table.setRowCount(0)

    @staticmethod
    def _value_at(t: np.ndarray, v: np.ndarray, x: float):
        if len(t) == 0:
            return None
        i = int(np.searchsorted(t, x, 'left'))
        if i >= len(t):
            i = len(t) - 1
        elif i > 0 and abs(t[i - 1] - x) <= abs(t[i] - x):
            i -= 1
        value = float(v[i])
        return value if math.isfinite(value) else None

    def _update_cursor_readout(self) -> None:
        if not self.chk_cursor.isChecked():
            return
        a = float(self.cursor_a.value())
        b = float(self.cursor_b.value())
        self.lbl_cursor.setText('A %s      B %s      Δ %s' % (
            format_time(a, 3), format_time(b, 3), format_time(b - a, 3)))

        names = sorted(self.curves.values(), key=lambda c: c.name.lower())
        self.cursor_table.setRowCount(len(names))
        for row, curve in enumerate(names):
            va = self._value_at(curve.t, curve.v, a)
            vb = self._value_at(curve.t, curve.v, b)
            delta = vb - va if (va is not None and vb is not None) else None
            values = [curve.name, format_value(va), format_value(vb), format_value(delta)]
            for col, text in enumerate(values):
                item = self.cursor_table.item(row, col)
                if item is None:
                    item = QtWidgets.QTableWidgetItem()
                    if col == 0:
                        item.setTextAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
                    else:
                        item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    self.cursor_table.setItem(row, col, item)
                item.setText(text)
            self.cursor_table.item(row, 0).setForeground(pg.mkColor(curve.color))
