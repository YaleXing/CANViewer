# -*- coding: utf-8 -*-
"""DBC 文件解析。

只覆盖离线分析要用的部分：BO_ / SG_ / VAL_ / CM_ / BA_(GenMsgCycleTime) / SIG_VALTYPE_。
SG_MUL_VAL_ 扩展多路复用、环境变量、BU_ 网络拓扑不处理。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 报文 ID 一般是十进制，也有工具导出 0x 开头的十六进制，两种都认
_ID_PATTERN = r'(?:0[xX][0-9A-Fa-f]+|\d+)'

# BO_ 2283795542 CEM: 8 OBC
_RE_BO = re.compile(r'^BO_\s+(' + _ID_PATTERN + r')\s+(\w+)\s*:\s*(\d+)\s*(\S*)')

# SG_ Name [M|m0|m0M] : start|len@order sign (factor,offset) [min|max] "unit" nodes
_RE_SG = re.compile(
    r'^SG_\s+(\w+)\s*(M|m\d+M?)?\s*:\s*(\d+)\|(\d+)@([01])([+-])\s*'
    r'\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)\s*\[\s*([^|]*?)\s*\|\s*([^\]]*?)\s*\]\s*'
    r'"([^"]*)"\s*(.*)$')

# VAL_ 2283795542 SigName 0 "Off" 1 "On" ;
_RE_VAL_HEAD = re.compile(r'^VAL_\s+(' + _ID_PATTERN + r')\s+(\w+)\s+(.*?);?\s*$')
_RE_VAL_PAIR = re.compile(r'(-?\d+)\s+"((?:[^"\\]|\\.)*)"')

# CM_ 后面可能跟 BO_/SG_/BU_/EV_ 和 ID、名字
_RE_CM_BODY = re.compile(
    r'^(BO_|SG_|BU_|EV_)?\s*(' + _ID_PATTERN + r')?\s*(\w+)?\s*"((?:[^"\\]|\\.)*)"\s*;?\s*$',
    re.S)
_RE_BA_CYCLE = re.compile(
    r'^BA_\s+"GenMsgCycleTime"\s+BO_\s+(' + _ID_PATTERN + r')\s+(-?\d+)\s*;')
_RE_VALTYPE = re.compile(r'^SIG_VALTYPE_\s+(' + _ID_PATTERN + r')\s+(\w+)\s*:\s*(\d+)\s*;')

_TEXT_ENCODINGS = ('utf-8-sig', 'gbk', 'cp1252', 'latin-1')


def _to_id(text: str) -> int:
    """DBC 里的 ID 可能是十进制，也可能是 0x 前缀的十六进制。"""
    text = text.strip()
    if text[:2].lower() == '0x':
        return int(text, 16)
    return int(text)


def _to_float(text: str, default: float = 0.0) -> float:
    """DBC 里的数值可能是 1 / 0.1 / 1E-3 / 空串，统一兜住。"""
    text = text.strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _to_opt_float(text: str):
    text = text.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


@dataclass
class Signal:
    """一个信号。start/length 保留 DBC 原始位定义，解码时按大小端展开。"""

    name: str
    start: int
    length: int
    little_endian: bool
    signed: bool
    factor: float = 1.0
    offset: float = 0.0
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ''
    receivers: str = ''
    comment: str = ''
    values: dict[int, str] = field(default_factory=dict)
    is_multiplexer: bool = False
    mux_value: int | None = None  # m0 -> 0，M 本身没有值
    float_type: int = 0  # 0 整数，1 IEEE float32，2 IEEE float64

    @property
    def order_text(self) -> str:
        return 'Intel' if self.little_endian else 'Motorola'

    @property
    def type_text(self) -> str:
        if self.float_type:
            return '浮点'
        if self.values:
            return '枚举'
        return '有符号' if self.signed else '无符号'

    def value_text(self, raw: int) -> str | None:
        """枚举信号转文字，普通信号返回 None。"""
        if not self.values:
            return None
        return self.values.get(int(raw))


@dataclass
class Message:
    raw_id: int
    can_id: int
    extended: bool
    name: str
    dlc: int
    sender: str
    signals: list[Signal] = field(default_factory=list)
    comment: str = ''
    cycle_time: int | None = None

    @property
    def key(self) -> tuple[bool, int]:
        return (self.extended, self.can_id)

    @property
    def id_text(self) -> str:
        return ('0x%08X' if self.extended else '0x%03X') % self.can_id

    def signal(self, name: str) -> Signal | None:
        for sig in self.signals:
            if sig.name == name:
                return sig
        return None


class Database:
    """一个工程里的协议集合。可以持续 add_file，把多个 DBC 合并成一张索引。"""

    def __init__(self) -> None:
        self.messages: dict[tuple[bool, int], Message] = {}
        self.warnings: list[str] = []
        self._by_raw: dict[int, Message] = {}

    def __len__(self) -> int:
        return len(self.messages)

    def signal_count(self) -> int:
        return sum(len(m.signals) for m in self.messages.values())

    def get(self, can_id: int, extended: bool) -> Message | None:
        return self.messages.get((extended, can_id))

    # ------------------------------------------------------------------ 读取
    def add_file(self, path: str) -> int:
        """加载一个 DBC，返回新增的报文数。同 ID 已存在时保留先加载的那个。"""
        text = _read_text(path)
        before = len(self.messages)
        msg: Message | None = None
        pending_cm: str | None = None

        for raw_line in text.splitlines():
            line = raw_line.strip()

            # CM_ 可能跨行（注释里带换行），攒到分号再处理
            if pending_cm is not None:
                pending_cm += '\n' + raw_line
                if pending_cm.rstrip().endswith(';'):
                    self._apply_cm(pending_cm)
                    pending_cm = None
                continue

            if not line:
                continue

            if line.startswith('BO_ '):
                msg = self._parse_bo(line)
                if msg is not None:
                    if msg.key in self.messages:
                        self.warnings.append(
                            '报文 %s (%s) 重复，保留先加载的定义' % (msg.id_text, msg.name))
                    else:
                        self.messages[msg.key] = msg
                        self._by_raw[msg.raw_id] = msg
                continue

            if line.startswith('SG_ '):
                if msg is not None:
                    sig = self._parse_sg(line)
                    if sig is not None:
                        if sig.length <= 0 or sig.length > 64:
                            self.warnings.append(
                                '信号 %s.%s 长度 %d 位，暂不支持，已跳过'
                                % (msg.name, sig.name, sig.length))
                        else:
                            msg.signals.append(sig)
                continue

            if line.startswith('VAL_ '):
                self._parse_val(line)
            elif line.startswith('CM_ '):
                if line.rstrip().endswith(';'):
                    self._apply_cm(line)
                else:
                    pending_cm = raw_line
            elif line.startswith('BA_ '):
                m = _RE_BA_CYCLE.match(line)
                if m:
                    target = self._by_raw.get(_to_id(m.group(1)))
                    cycle = int(m.group(2))
                    if target is not None and cycle > 0:
                        target.cycle_time = cycle
            elif line.startswith('SIG_VALTYPE_'):
                m = _RE_VALTYPE.match(line)
                if m:
                    target = self._by_raw.get(_to_id(m.group(1)))
                    if target is not None:
                        sig = target.signal(m.group(2))
                        if sig is not None:
                            sig.float_type = int(m.group(3))

        return len(self.messages) - before

    # ------------------------------------------------------------------ 解析
    @staticmethod
    def _decode_id(raw: int) -> tuple[int, bool]:
        """DBC 用 bit31 表示扩展帧，其余位是 29/11 位 ID。"""
        if raw & 0x80000000:
            return raw & 0x1FFFFFFF, True
        if raw > 0x7FF:
            return raw & 0x1FFFFFFF, True
        return raw, False

    def _parse_bo(self, line: str) -> Message | None:
        m = _RE_BO.match(line)
        if not m:
            self.warnings.append('报文行无法解析: %s' % line[:80])
            return None
        raw_id = _to_id(m.group(1))
        can_id, extended = self._decode_id(raw_id)
        return Message(raw_id=raw_id, can_id=can_id, extended=extended,
                       name=m.group(2), dlc=int(m.group(3)), sender=m.group(4))

    def _parse_sg(self, line: str) -> Signal | None:
        m = _RE_SG.match(line)
        if not m:
            self.warnings.append('信号行无法解析: %s' % line[:80])
            return None
        mux = m.group(2) or ''
        sig = Signal(
            name=m.group(1),
            start=int(m.group(3)),
            length=int(m.group(4)),
            little_endian=(m.group(5) == '1'),
            signed=(m.group(6) == '-'),
            factor=_to_float(m.group(7), 1.0),
            offset=_to_float(m.group(8), 0.0),
            minimum=_to_opt_float(m.group(9)),
            maximum=_to_opt_float(m.group(10)),
            unit=m.group(11).strip(),
            receivers=m.group(12).strip(),
        )
        if mux.startswith('m'):
            digits = re.match(r'm(\d+)', mux)
            if digits:
                sig.mux_value = int(digits.group(1))
            sig.is_multiplexer = mux.endswith('M')
        elif mux == 'M':
            sig.is_multiplexer = True
        return sig

    def _parse_val(self, line: str) -> None:
        head = _RE_VAL_HEAD.match(line)
        if not head:
            return
        target = self._by_raw.get(_to_id(head.group(1)))
        if target is None:
            return
        sig = target.signal(head.group(2))
        if sig is None:
            return
        for num, text in _RE_VAL_PAIR.findall(head.group(3)):
            sig.values[int(num)] = text

    def _apply_cm(self, line: str) -> None:
        body = line[3:].strip() if line.startswith('CM_') else line
        m = _RE_CM_BODY.match(body)
        if not m:
            return
        kind, raw_id, sig_name, text = m.group(1), m.group(2), m.group(3), m.group(4)
        if not kind or not raw_id:
            return
        target = self._by_raw.get(_to_id(raw_id))
        if target is None:
            return
        if kind == 'BO_':
            target.comment = text
        elif kind == 'SG_':
            sig = target.signal(sig_name or '')
            if sig is not None:
                sig.comment = text


def _read_text(path: str) -> str:
    """DBC 常见 GBK（CANas 导出的就是），也兼容 UTF-8。"""
    raw = open(path, 'rb').read()
    for enc in _TEXT_ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('latin-1', 'replace')
