# -*- coding: utf-8 -*-
"""零碎格式化函数。"""
from __future__ import annotations

import math
import re


def natural_key(text: str):
    """文件名自然排序：TLT_2 排在 TLT_10 前面。"""
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', text)]


def format_time(seconds: float, decimals: int = 3) -> str:
    """秒数转 H:MM:SS.mmm，短记录只显示到秒。"""
    if seconds is None or not math.isfinite(seconds):
        return '—'
    sign = '-' if seconds < 0 else ''
    value = abs(seconds)
    hours = int(value // 3600)
    minutes = int(value % 3600 // 60)
    secs = value % 60
    width = decimals + 3 if decimals > 0 else 2
    if hours:
        return '%s%d:%02d:%0*.*f' % (sign, hours, minutes, width, decimals, secs)
    if minutes:
        return '%s%d:%0*.*f' % (sign, minutes, width, decimals, secs)
    return '%s%.*f' % (sign, decimals, secs)


def format_value(value) -> str:
    """物理值显示。整数不拖小数点，小数最多 6 位有效数字。"""
    if value is None:
        return '—'
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(value):
        return '—'
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return '%.6g' % value


def format_bytes(size: float) -> str:
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if abs(size) < 1024 or unit == 'TB':
            return '%.1f %s' % (size, unit) if unit != 'B' else '%d B' % size
        size /= 1024
    return '%.1f TB' % size


def format_span(seconds: float) -> str:
    """状态栏用的时长：1h 23m 45s / 2m 10s。"""
    if seconds is None:
        return '—'
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return '%dh %02dm %02ds' % (hours, minutes, secs)
    if minutes:
        return '%dm %02ds' % (minutes, secs)
    return '%ds' % secs
