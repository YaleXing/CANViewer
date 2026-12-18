# -*- coding: utf-8 -*-
"""曲线显示。

两种布局：
- 单图：所有曲线画在一个坐标系里，共用一根 Y 轴；
- 分屏：每个信号一行，上下平铺，X 轴联动，每行一根自己的 Y 轴。

数据只画可见段，按像素做 min/max 抽稀，百万点也不卡。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from . import brand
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
    unit: str = ''
    breaks: np.ndarray = None  # 新一段的起始下标（时间断档之后）


# 相邻两帧间隔超过中位周期的这么多倍，就算时间断档
GAP_FACTOR = 3
# 断档阴影最多画这么多块，免得碎报文把界面拖慢
MAX_GAP_MARKS = 60


class PlotPanel(QtWidgets.QWidget):
    """曲线区 + 双游标读数。"""

    MAX_CURVES = 24
    curves_cleared = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curves: dict[object, Curve] = {}
        self._color_index = 0
        self.plots: list[pg.PlotItem] = []
        self._cursor_lines: list[tuple] = []
        self._play_lines: list = []
        self._gap_items: list = []
        self._row_labels: list = []
        self._syncing = False

        self.setWindowTitle('曲线')

        self.btn_fit = QtWidgets.QToolButton()
        self.btn_fit.setText('全部显示')
        self.btn_fit.setToolTip('缩放到所有曲线的完整时间范围')
        self.btn_clear = QtWidgets.QToolButton()
        self.btn_clear.setText('清除曲线')
        self.chk_cursor = QtWidgets.QCheckBox('游标')
        self.chk_cursor.setToolTip('拖动竖线查看各信号在 A/B 两点的值')
        self.chk_cursor.setChecked(True)
        self.chk_stack = QtWidgets.QCheckBox('分屏')
        self.chk_stack.setToolTip('每个信号一行，上下平铺，共用时间轴但各有自己的 Y 轴')
        self.chk_gaps = QtWidgets.QCheckBox('标记断档')
        self.chk_gaps.setToolTip('相邻帧间隔超过阈值时断开曲线，并用灰条标出')
        self.chk_gaps.setChecked(True)
        self.spin_gap = QtWidgets.QSpinBox()
        self.spin_gap.setRange(1, 1000)
        self.spin_gap.setValue(GAP_FACTOR)
        self.spin_gap.setSuffix(' 倍周期')
        self.spin_gap.setToolTip('断档判定阈值：相邻两帧间隔超过中位周期的多少倍')
        self._gap_factor = GAP_FACTOR
        self.lbl_info = QtWidgets.QLabel('')
        self.lbl_info.setStyleSheet('color:#666;')

        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(4, 2, 4, 2)
        bar.addWidget(self.btn_fit)
        bar.addWidget(self.btn_clear)
        bar.addWidget(self.chk_cursor)
        bar.addWidget(self.chk_stack)
        bar.addWidget(self.chk_gaps)
        bar.addWidget(self.spin_gap)
        if brand.HIDE_GAP_MARKING:
            # 对外版本不暴露断档标记
            self.chk_gaps.setChecked(False)
            self.chk_gaps.hide()
            self.spin_gap.hide()
        bar.addStretch(1)
        bar.addWidget(self.lbl_info)

        self.graphics = pg.GraphicsLayoutWidget()
        self.graphics.setBackground('w')

        # 这两个引用指向第一行的游标，读数用；_rebuild_plots 后重建
        self.cursor_a = None
        self.cursor_b = None
        self.playhead = None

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
        layout.addWidget(self.graphics, 1)
        layout.addWidget(self.lbl_cursor)
        layout.addWidget(self.cursor_table)

        self.btn_fit.clicked.connect(self.fit_all)
        self.btn_clear.clicked.connect(self.clear_curves)
        self.chk_cursor.toggled.connect(self._toggle_cursors)
        self.chk_stack.toggled.connect(self._on_stack_toggled)
        self.chk_gaps.toggled.connect(self._refresh_visible)
        self.spin_gap.valueChanged.connect(self._on_gap_factor_changed)

        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(60)
        self._refresh_timer.timeout.connect(self._refresh_visible)

        self._rebuild_plots()
        self._toggle_cursors(True)
        self._update_cursor_widgets()

    # ------------------------------------------------------------------ 布局
    def _rebuild_plots(self) -> None:
        """按“分屏”开关重建画布：单图一行，或每个信号一行。"""
        self._syncing = True
        try:
            # 先把曲线从旧坐标系里摘出来，否则不能加到新坐标系里
            for plot in self.plots:
                for curve in self.curves.values():
                    try:
                        plot.removeItem(curve.item)
                    except Exception:
                        pass
                plot.getViewBox().sigRangeChanged.disconnect(self._schedule_refresh)
            self.graphics.clear()
            self.plots = []
            self._cursor_lines = []
            self._play_lines = []
            self._gap_items = []
            self._row_labels = []

            curves = list(self.curves.values())
            stacked = self.chk_stack.isChecked()
            rows = len(curves) if stacked and curves else 1
            for row in range(rows):
                if row == rows - 1:
                    plot = pg.PlotItem(axisItems={'bottom': TimeAxis('bottom')})
                    plot.setLabel('bottom', '时间')
                else:
                    plot = pg.PlotItem()
                    plot.hideAxis('bottom')
                plot.setMenuEnabled(False)
                plot.showGrid(x=True, y=True, alpha=0.22)
                plot.setMouseEnabled(x=True, y=True)
                plot.getAxis('left').setStyle(tickFont=self.font())
                plot.getAxis('bottom').setStyle(tickFont=self.font())
                self.graphics.addItem(plot, row, 0)
                if row > 0:
                    plot.setXLink(self.plots[0])

                a = pg.InfiniteLine(angle=90, movable=True,
                                    pen=pg.mkPen('#e6a23c', width=1, style=QtCore.Qt.DashLine))
                b = pg.InfiniteLine(angle=90, movable=True,
                                    pen=pg.mkPen('#409eff', width=1, style=QtCore.Qt.DashLine))
                ph = pg.InfiniteLine(angle=90, movable=False,
                                     pen=pg.mkPen('#f56c6c', width=1.5))
                a.setZValue(100)
                b.setZValue(100)
                ph.setZValue(99)
                plot.addItem(a, ignoreBounds=True)
                plot.addItem(b, ignoreBounds=True)
                plot.addItem(ph, ignoreBounds=True)
                ph.hide()
                a.sigPositionChanged.connect(lambda line=a: self._sync_cursors(0, line.value()))
                b.sigPositionChanged.connect(lambda line=b: self._sync_cursors(1, line.value()))
                plot.getViewBox().sigRangeChanged.connect(self._schedule_refresh)
                self._cursor_lines.append((a, b))
                self._play_lines.append(ph)
                self.plots.append(plot)

            self.cursor_a, self.cursor_b = self._cursor_lines[0]
            self.playhead = self._play_lines[0]

            if stacked and curves:
                for row, curve in enumerate(curves):
                    plot = self.plots[row]
                    plot.addItem(curve.item)
                    # 名字画在图里，不用左侧轴标签（旋转的长文字会压到相邻行）
                    plot.setLabel('left', '')
                    axis = plot.getAxis('left')
                    axis.setPen(pg.mkPen(curve.color))
                    axis.setTextPen(pg.mkPen(curve.color))
                    text = pg.TextItem(color=curve.color, anchor=(0, 0))
                    text.setZValue(50)
                    plot.addItem(text, ignoreBounds=True)
                    self._row_labels.append(text)
            else:
                plot = self.plots[0]
                for curve in curves:
                    plot.addItem(curve.item)
                plot.setLabel('left', '物理值')
                if curves:
                    legend = plot.addLegend(offset=(-10, 8))
                    for curve in curves:
                        legend.addItem(curve.item, curve.name)
                else:
                    plot.setTitle('勾选下方信号查看曲线', color='#999999', size='11pt')
        finally:
            self._syncing = False
        self._update_cursor_widgets()

    def _on_stack_toggled(self, checked: bool) -> None:
        self._rebuild_plots()
        self._schedule_refresh()

    # ------------------------------------------------------------------ 曲线
    def add_curve(self, key, name: str, t: np.ndarray, v: np.ndarray,
                  unit: str = '') -> bool:
        if key in self.curves:
            return True
        if len(self.curves) >= self.MAX_CURVES:
            QtWidgets.QMessageBox.information(
                self, '曲线太多', '最多同时显示 %d 条曲线，先去掉一些吧。' % self.MAX_CURVES)
            return False
        color = COLORS[self._color_index % len(COLORS)]
        self._color_index += 1
        item = pg.PlotDataItem(pen=pg.mkPen(color, width=1.4), connect='finite', name=name)
        self.curves[key] = Curve(key=key, name=name, t=t, v=v, color=color, item=item,
                                 unit=unit, breaks=self._find_breaks(t, self._gap_factor))
        self._rebuild_plots()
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
        self._rebuild_plots()
        if not self.curves:
            self.plots[0].setXRange(0, 1, padding=0)
            self.plots[0].setYRange(0, 1, padding=0)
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
        self.plots[0].setXRange(x0, x1, padding=0.01)
        for plot in self.plots:
            plot.enableAutoRange(axis='y')
        self._place_cursors(x0, x1, force=True)
        self._refresh_visible()

    def focus_time(self, t0: float, t1: float) -> None:
        """报文列表双击时，把曲线横轴对到这段时间。"""
        if t1 <= t0:
            t1 = t0 + 1.0
        self.plots[0].setXRange(t0, t1, padding=0.01)
        self._place_cursors(t0, t1)

    def visible_range(self) -> tuple[float, float]:
        (x0, x1), _ = self.plots[0].viewRange()
        return float(x0), float(x1)

    # ------------------------------------------------------------------ 回放
    def set_playhead(self, t: float) -> None:
        """把回放竖线挪到 t 并显示（每行一根）。"""
        for line in self._play_lines:
            line.setValue(t)
            line.show()

    def hide_playhead(self) -> None:
        for line in self._play_lines:
            line.hide()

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

    def _sync_cursors(self, index: int, value: float) -> None:
        """拖动任意一行的游标，其它行跟着走。"""
        if self._syncing:
            return
        self._syncing = True
        try:
            for lines in self._cursor_lines:
                if abs(lines[index].value() - value) > 1e-12:
                    lines[index].setValue(value)
        finally:
            self._syncing = False
        self._update_cursor_readout()

    @staticmethod
    def _find_breaks(t: np.ndarray, factor: float = GAP_FACTOR) -> np.ndarray:
        """相邻点间隔超过 factor 倍中位周期的下标（新一段的起点）。"""
        if len(t) < 3:
            return np.zeros(0, dtype=np.int64)
        dt = np.diff(t)
        positive = dt[dt > 0]
        if len(positive) == 0:
            return np.zeros(0, dtype=np.int64)
        period = float(np.median(positive))
        if period <= 0:
            return np.zeros(0, dtype=np.int64)
        return (np.nonzero(dt > period * factor)[0] + 1).astype(np.int64)

    def _on_gap_factor_changed(self, value: int) -> None:
        """阈值变了，所有曲线重新找断点。"""
        self._gap_factor = float(value)
        for curve in self.curves.values():
            curve.breaks = self._find_breaks(curve.t, self._gap_factor)
        self._refresh_visible()

    @staticmethod
    def _segments(curve: Curve, i0: int, i1: int, mark_gaps: bool):
        """把可见范围按断档切成几段，返回 [(起, 止)]。"""
        if i1 <= i0:
            return []
        if not mark_gaps or curve.breaks is None or len(curve.breaks) == 0:
            return [(i0, i1)]
        inner = curve.breaks[(curve.breaks > i0) & (curve.breaks < i1)]
        if len(inner) == 0:
            return [(i0, i1)]
        edges = np.concatenate(([i0], inner, [i1]))
        return [(int(a), int(b)) for a, b in zip(edges[:-1], edges[1:]) if b > a]

    def _refresh_visible(self) -> None:
        if not self.curves:
            return
        x0, x1 = self.visible_range()
        width = max(self.graphics.width(), 200)
        budget = max(2000, width * 3)
        mark_gaps = self.chk_gaps.isChecked()
        stacked = self.chk_stack.isChecked()

        for plot, item in self._gap_items:
            plot.removeItem(item)
        self._gap_items = []
        gap_map: dict[pg.PlotItem, set] = {}

        for index, curve in enumerate(self.curves.values()):
            plot = self.plots[index] if stacked and index < len(self.plots) else self.plots[0]
            i0 = int(np.searchsorted(curve.t, x0, 'left'))
            i1 = int(np.searchsorted(curve.t, x1, 'right'))
            xs_parts = []
            ys_parts = []
            for s0, s1 in self._segments(curve, i0, i1, mark_gaps):
                xs, ys = decimate(curve.t[s0:s1], curve.v[s0:s1], x0, x1, budget)
                xs_parts.append(xs)
                ys_parts.append(ys)
                # 段之间插一个 NaN，pyqtgraph 会在那里把线断开
                xs_parts.append(np.array([np.nan]))
                ys_parts.append(np.array([np.nan]))
            if xs_parts:
                xs_parts.pop()
                ys_parts.pop()
            xs = np.concatenate(xs_parts) if xs_parts else curve.t[:0]
            ys = np.concatenate(ys_parts) if ys_parts else curve.v[:0]
            curve.item.setData(xs, ys)
            if mark_gaps and curve.breaks is not None:
                for pos in curve.breaks:
                    if i0 < pos < i1:
                        gap_map.setdefault(plot, set()).add(
                            (round(float(curve.t[pos - 1]), 3), round(float(curve.t[pos]), 3)))

        # 断档阴影：灰色竖条，不参与坐标范围计算
        gaps = set()
        for plot, positions in gap_map.items():
            for g0, g1 in sorted(positions)[:MAX_GAP_MARKS]:
                region = pg.LinearRegionItem((g0, g1), movable=False,
                                             brush=pg.mkBrush(120, 120, 120, 45),
                                             pen=pg.mkPen(None))
                region.setZValue(-10)
                plot.addItem(region, ignoreBounds=True)
                self._gap_items.append((plot, region))
            gaps.update(positions)

        # 分屏时每行左上角写信号名，跟着可见范围走
        if stacked:
            for index, curve in enumerate(self.curves.values()):
                if index >= len(self._row_labels):
                    break
                (x0v, x1v), (y0v, y1v) = self.plots[index].viewRange()
                name = curve.name + ((' [%s]' % curve.unit) if curve.unit else '')
                if len(name) > 40:
                    name = name[:38] + '…'
                label = self._row_labels[index]
                label.setText(name)
                label.setPos(x0v + (x1v - x0v) * 0.004, y1v - (y1v - y0v) * 0.03)

        text = '%d 条曲线' % len(self.curves)
        if stacked:
            text += '（分屏）'
        if mark_gaps and gaps:
            longest = max(g1 - g0 for g0, g1 in gaps)
            text += ' · 断档 %d 处（最长 %s）' % (len(gaps), format_time(longest, 1))
        self.lbl_info.setText(text)

    def _place_cursors(self, x0: float, x1: float, force: bool = False) -> None:
        span = x1 - x0
        a = self.cursor_a.value()
        b = self.cursor_b.value()
        if force or not (x0 < a < x1):
            a = x0 + span * 0.25
        if force or not (x0 < b < x1):
            b = x0 + span * 0.55
        self._syncing = True
        try:
            for lines in self._cursor_lines:
                lines[0].setValue(a)
                lines[1].setValue(b)
        finally:
            self._syncing = False
        self._update_cursor_readout()

    def _toggle_cursors(self, checked: bool) -> None:
        self._update_cursor_widgets()
        if checked and self.curves:
            self._update_cursor_readout()

    def _update_cursor_widgets(self) -> None:
        """没有曲线时不显示游标，空着两条竖线和空表格看着像出错。"""
        visible = bool(self.curves) and self.chk_cursor.isChecked()
        for lines in self._cursor_lines:
            lines[0].setVisible(visible)
            lines[1].setVisible(visible)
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
