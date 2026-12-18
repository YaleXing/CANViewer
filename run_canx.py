# -*- coding: utf-8 -*-
"""CANx 信号分析仪入口：限时 3 年，不显示断档标记。打包用 CANx.spec。"""
import datetime
import sys

from canview import brand, trial

# 必须在导入界面之前改
brand.APP_NAME = 'CANx信号分析仪'
brand.HIDE_GAP_MARKING = True
trial.DEADLINE = datetime.datetime(2029, 12, 18, 23, 59, 59)

from canview.app import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
