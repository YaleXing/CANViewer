# -*- coding: utf-8 -*-
"""程序入口。直接 python -m canview 或 python run.py。"""
from __future__ import annotations

import multiprocessing
import os
import sys

from PyQt5 import QtCore, QtWidgets

import pyqtgraph as pg

from . import trial
from .brand import APP_NAME
from .ui_main import MainWindow


def main(argv=None) -> int:
    # 打包成 exe 后，多进程解析要靠它区分主进程和子进程
    multiprocessing.freeze_support()
    argv = list(sys.argv if argv is None else argv)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)

    app = QtWidgets.QApplication(argv)
    app.setOrganizationName('CANViewer')
    app.setApplicationName('CANViewer')
    app.setApplicationDisplayName(APP_NAME)

    font = app.font()
    font.setFamily('Microsoft YaHei UI')
    font.setPointSize(9)
    app.setFont(font)

    pg.setConfigOptions(antialias=False, background='w', foreground='#222222')

    if trial.is_expired():
        # 到期后不弹任何提示，直接退出
        return 1

    window = MainWindow()
    window.show()

    files = [arg for arg in argv[1:] if os.path.isfile(arg)]
    asc = [path for path in files if path.lower().endswith(('.asc', '.blf', '.trc', '.csv'))]
    dbc = [path for path in files if path.lower().endswith('.dbc')]
    for path in dbc:
        window._load_dbc_file(path, quiet=True)
    if asc:
        QtCore.QTimer.singleShot(0, lambda: window._start_loading(asc, append=False))
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
