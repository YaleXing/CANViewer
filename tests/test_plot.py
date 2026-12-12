# -*- coding: utf-8 -*-
"""曲线区回归：时间断档断开、断档阴影、分屏布局（需要 Qt）。"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5 import QtWidgets

from canview.ui_plot import GAP_FACTOR, PlotPanel


def make_curve_data():
    # 0~1 秒一段，10~11 秒一段，中间断 9 秒
    t = np.concatenate((np.arange(0, 1.001, 0.01), np.arange(10, 11.001, 0.01)))
    v = np.concatenate((np.sin(np.arange(0, 1.001, 0.01) * 6),
                        np.cos(np.arange(0, 1.001, 0.01) * 3)))
    return t, v


def test_plot():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    panel = PlotPanel()
    panel.resize(900, 600)
    panel.show()
    app.processEvents()

    t, v = make_curve_data()
    assert panel.add_curve(('a', 'A'), 'A', t, v, 'V')
    assert panel.add_curve(('b', 'B'), 'B', t, v * 1000 + 500, 'mV')

    curve_a = panel.curves[('a', 'A')]
    curve_b = panel.curves[('b', 'B')]
    print('breaks A', curve_a.breaks, 'B', curve_b.breaks)
    assert len(curve_a.breaks) == 1 and curve_a.breaks[0] == len(t) // 2
    assert len(curve_b.breaks) == 1

    # 单图模式：一个坐标系、共用 Y 轴
    assert len(panel.plots) == 1
    panel.plots[0].setXRange(0, 12, padding=0)
    panel._refresh_visible()
    app.processEvents()

    xs, ys = curve_a.item.getData()
    print('single: points', len(xs), 'nan', int(np.isnan(ys).sum()),
          'gap marks', len(panel._gap_items))
    assert np.isnan(ys).sum() >= 1          # 断档处插了 NaN
    assert len(panel._gap_items) == 1       # 两段之间一块灰条
    # 两条曲线共用同一个 Y 轴
    assert curve_a.item.getViewBox() is curve_b.item.getViewBox()

    # 分屏：每个信号一行，各有一根 Y 轴，X 轴联动
    panel.chk_stack.setChecked(True)
    panel._refresh_visible()
    app.processEvents()
    print('stacked plots', len(panel.plots))
    assert len(panel.plots) == 2
    assert curve_a.item.getViewBox() is not curve_b.item.getViewBox()
    # 第二行的 X 轴和第一行联动
    panel.plots[0].setXRange(2, 5, padding=0)
    app.processEvents()
    x0, x1 = panel.plots[1].viewRange()[0]
    print('linked x', round(x0, 3), round(x1, 3))
    assert abs(x0 - 2) < 0.2 and abs(x1 - 5) < 0.2
    xs, ys = curve_a.item.getData()
    print('stacked A: nan', int(np.isnan(ys).sum()), 'range',
          float(np.nanmin(ys)), float(np.nanmax(ys)))
    assert np.isnan(ys).sum() >= 1

    # 关掉断档标记：不再断开、不再画灰条
    panel.plots[0].setXRange(0, 12, padding=0)
    panel.chk_gaps.setChecked(False)
    panel._refresh_visible()
    app.processEvents()
    _, ys = curve_a.item.getData()
    ys = np.asarray(ys, dtype=np.float64)
    print('no gaps: nan', int(np.isnan(ys).sum()), 'marks', len(panel._gap_items))
    assert np.isnan(ys).sum() == 0
    assert len(panel._gap_items) == 0

    # 阈值调大：9 秒的断档（约 900 个周期）不算断档
    panel.chk_gaps.setChecked(True)
    panel.spin_gap.setValue(1000)
    app.processEvents()
    _, ys = curve_a.item.getData()
    ys = np.asarray(ys, dtype=np.float64)
    print('factor 1000: nan', int(np.isnan(ys).sum()))
    assert np.isnan(ys).sum() == 0
    panel.spin_gap.setValue(3)
    app.processEvents()
    _, ys = curve_a.item.getData()
    assert np.isnan(np.asarray(ys, dtype=np.float64)).sum() >= 1

    # 回到单图
    panel.chk_stack.setChecked(False)
    app.processEvents()
    assert len(panel.plots) == 1

    print('GAP_FACTOR', GAP_FACTOR)
    panel.close()


if __name__ == '__main__':
    test_plot()
    print('PLOT OK')
