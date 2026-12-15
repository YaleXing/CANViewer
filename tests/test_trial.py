# -*- coding: utf-8 -*-
"""试用版到期判断的回归。"""
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview import trial


def test_trial():
    old = trial.DEADLINE
    try:
        # 正式版：不限期
        trial.DEADLINE = None
        assert not trial.is_expired(datetime.datetime(2099, 1, 1))
        assert trial.days_left() == -1
        assert trial.summary() == ''

        trial.DEADLINE = datetime.datetime(2027, 1, 15, 23, 59, 59)
        assert not trial.is_expired(datetime.datetime(2026, 12, 15))
        assert trial.is_expired(datetime.datetime(2027, 1, 16))
        assert trial.is_expired(datetime.datetime(2030, 1, 1))
        assert trial.days_left(datetime.datetime(2026, 12, 15)) == 31
        assert trial.days_left(datetime.datetime(2027, 1, 16)) == 0
        print('trial summary:', trial.summary().encode('utf-8'))
    finally:
        trial.DEADLINE = old


if __name__ == '__main__':
    test_trial()
    print('TRIAL OK')
