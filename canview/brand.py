# -*- coding: utf-8 -*-
"""构建时的品牌和功能开关。

入口脚本（run.py / run_trial.py / run_canx.py）在导入界面前可以改这里的值，
界面模块导入时读到的是改过之后的。
"""
from __future__ import annotations

# 窗口标题和关于框里的软件名
APP_NAME = 'CAN 信号分析仪'
# 隐藏断档标记（灰条、断线、阈值框），对外发的版本用
HIDE_GAP_MARKING = False
