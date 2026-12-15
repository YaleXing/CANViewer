# -*- coding: utf-8 -*-
"""试用版入口：到期时间写进 exe，打包用 CANViewerTrial.spec。"""
import datetime
import sys

from canview import trial

# 2026-12-15 发出，给 30 天试用
trial.DEADLINE = datetime.datetime(2027, 1, 15, 23, 59, 59)

from canview.app import main  # noqa: E402  必须在设置 DEADLINE 之后导入

if __name__ == '__main__':
    sys.exit(main())
