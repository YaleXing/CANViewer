# -*- coding: utf-8 -*-
"""CSV 导出回归（需要 Qt，接口在无显示环境下可能失败）。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5 import QtWidgets

from canview.asc import AscReader
from canview.dbc import Database
from canview.store import FrameStore
from canview.ui_main import CsvExporter

SAMPLES = os.path.join(ROOT, 'samples')


def test_export():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    db = Database()
    db.add_file(os.path.join(SAMPLES, 'demo.dbc'))
    store = FrameStore()
    for batch in AscReader(os.path.join(SAMPLES, 'demo.asc')):
        store.add_batch(batch)
    store.finalize()

    key = (1, False, 256)
    msg = db.get(256, False)
    groups = [(key, msg, [msg.signal('Speed'), msg.signal('Temperature'), msg.signal('Brake')])]
    out = os.path.join(tempfile.mkdtemp(prefix='canview_csv_'), 'export_test.csv')

    exporter = CsvExporter(store, groups, out, 'utf-8-sig', 0.0, 30.0, True)
    result = {}
    exporter.finished_ok.connect(lambda p, r, t: result.update(rows=r))
    exporter.failed.connect(lambda e: result.update(error=e))
    exporter._run()
    print('result', result, 'size', os.path.getsize(out))
    assert 'error' not in result

    with open(out, encoding='utf-8-sig') as fh:
        lines = [next(fh) for _ in range(6)]
    print('header:', lines[0].strip())
    print('row1:', lines[1].strip())
    print('row2:', lines[2].strip())
    assert '时间(s)' in lines[0] and 'DemoMsg.Speed' in lines[0] and 'DemoMsg.Speed.raw' in lines[0]
    assert result.get('rows') == 3000
    # 第 5 行 t=0.04，速度 60.3 km/h（原始 603）
    parts = lines[5].strip().split(',')
    print('t', parts[0], 'speed', parts[1], 'raw', parts[2])
    assert abs(float(parts[0]) - 0.04) < 1e-9
    assert abs(float(parts[1]) - 60.3) < 0.05
    assert int(float(parts[2])) == 603


if __name__ == '__main__':
    test_export()
    print('EXPORT OK')
