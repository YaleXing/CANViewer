# -*- coding: utf-8 -*-
"""带到期时间的入口：到期时间写进 exe，打包用 CANViewer26.spec。

改到期时间就改下面这一行，然后重新跑 build_26.bat。
"""
import datetime
import sys

from canview import trial

# 2026-12-15 发出，给 30 天
trial.DEADLINE = datetime.datetime(2027, 1, 15, 23, 59, 59)

from canview.app import main  # noqa: E402  必须在设置 DEADLINE 之后导入

if __name__ == '__main__':
    sys.exit(main())
