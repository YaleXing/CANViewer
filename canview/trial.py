# -*- coding: utf-8 -*-
"""试用版控制。

正式版 `DEADLINE` 是 None，不限时；试用构建在入口脚本里设成到期时间。
"""
from __future__ import annotations

import datetime

# 到期时间；None 表示正式版
DEADLINE: datetime.datetime | None = None


def is_expired(moment: datetime.datetime | None = None) -> bool:
    moment = moment or datetime.datetime.now()
    return DEADLINE is not None and moment > DEADLINE


def days_left(moment: datetime.datetime | None = None) -> int:
    if DEADLINE is None:
        return -1
    moment = moment or datetime.datetime.now()
    return max(0, (DEADLINE.date() - moment.date()).days)


def summary() -> str:
    """关于框和状态栏用的一行说明。"""
    if DEADLINE is None:
        return ''
    return '试用版：%s 到期，剩余 %d 天' % (DEADLINE.strftime('%Y-%m-%d'), days_left())
