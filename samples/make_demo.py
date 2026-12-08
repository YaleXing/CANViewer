# -*- coding: utf-8 -*-
"""生成一份演示用 ASC，覆盖经典帧、扩展帧、Motorola、复用、枚举。"""
import math
import os

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'demo.asc')


def set_intel(buf, start, length, value):
    value &= (1 << length) - 1
    for i in range(length):
        pos = start + i
        if (value >> i) & 1:
            buf[pos >> 3] |= 1 << (pos & 7)


def set_motorola(buf, start, length, value):
    value &= (1 << length) - 1
    pos = start
    for i in range(length - 1, -1, -1):
        if (value >> i) & 1:
            buf[pos >> 3] |= 1 << (pos & 7)
        pos = pos + 15 if pos & 7 == 0 else pos - 1


def hex_bytes(buf, count=8):
    return ' '.join('%02x' % b for b in buf[:count])


lines = ['date Tue Dec 08 09:15:00 2026',
         'base hex  timestamps absolute',
         '// version 7.0.0',
         'Begin Triggerblock Tue Dec 08 09:15:00 2026']

events = []
duration = 30.0

# 10ms 整车报文
for n in range(int(duration * 100)):
    t = n * 0.01
    buf = bytearray(8)
    speed = 60 + 40 * math.sin(t / 5.0)
    set_intel(buf, 0, 16, int(speed * 10))
    voltage = 24 + 2 * math.sin(t)
    set_intel(buf, 16, 12, int(voltage * 100))
    temp = 30 + 20 * math.sin(t / 7.0)
    set_intel(buf, 28, 12, int((temp + 40) * 10))
    gear = int(t / 2) % 6
    set_intel(buf, 40, 4, gear)
    set_intel(buf, 44, 1, 1 if math.sin(t) > 0.7 else 0)
    mux = int(t / 3) % 2
    set_intel(buf, 45, 2, mux)
    set_intel(buf, 48, 8, int(t * 10) % 200)
    set_intel(buf, 56, 8, int(abs(math.sin(t)) * 200))
    events.append((t, '1', '100', False, buf))

# 100ms Motorola 报文
for n in range(int(duration * 10)):
    t = n * 0.1
    buf = bytearray(8)
    set_motorola(buf, 7, 16, n * 7 % 65536)
    set_motorola(buf, 23, 16, int(-2000 + 1000 * math.sin(t / 3)))
    events.append((t, '1', '200', False, buf))

# 100ms 扩展帧
for n in range(int(duration * 10)):
    t = n * 0.1
    buf = bytearray(8)
    set_intel(buf, 0, 8, n % 256)
    set_intel(buf, 8, 4, n % 16)
    set_intel(buf, 16, 8, (n * 3) % 256)
    events.append((t, '2', '18ff50e5', True, buf))

# 1s 未知报文
for n in range(int(duration)):
    events.append((float(n), '1', '7df', False, bytearray([2, 1, 0, 0, 0, 0, 0, 0])))

events.sort(key=lambda e: e[0])
for t, ch, can_id, ext, buf in events:
    lines.append('%.6f %s %s%s Rx d 8 %s' % (t, ch, can_id, 'x' if ext else '', hex_bytes(buf)))

lines.append('End TriggerBlock')
open(out, 'w', encoding='ascii', newline='\r\n').write('\n'.join(lines) + '\n')
print('wrote', out, len(events), 'frames')
