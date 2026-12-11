# -*- coding: utf-8 -*-
"""依次运行 tests 目录下的全部回归脚本，汇总结果。"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    files = sorted(glob.glob(os.path.join(HERE, 'test_*.py')))
    failed = []
    for path in files:
        name = os.path.basename(path)
        print('=' * 60)
        print('==', name)
        result = subprocess.run([sys.executable, path])
        if result.returncode != 0:
            failed.append(name)
    print('=' * 60)
    if failed:
        print('失败：', ', '.join(failed))
        return 1
    print('全部通过（%d 个测试文件）' % len(files))
    return 0


if __name__ == '__main__':
    sys.exit(main())
