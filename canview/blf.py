# -*- coding: utf-8 -*-
"""Vector BLF 二进制日志解析。

文件由 144 字节文件头（LOGG 签名 + 起止时间）和一串 LOBJ 对象组成，
CAN 报文一般包在 zlib 压缩的 LOG_CONTAINER 里。
只取时间、通道、ID、方向、DLC、数据；错误帧、统计对象跳过。
"""
from __future__ import annotations

import datetime
import struct
import zlib

import numpy as np

from .asc import BATCH_LINES, Batch

# 文件头：LOGG、头长度、版本信息、文件大小、对象数、起止 SYSTEMTIME(8H)
_FILE_HEADER = struct.Struct('<4sLBBBBBBBBQQLL8H8H')
FILE_HEADER_SIZE = 144

# LOBJ + 头长度/头版本 + 对象长度/对象类型
_OBJ_HEADER = struct.Struct('<4sHHLL')
# 对象头扩展：版本 1（flags/客户端/对象版本/时间戳）、版本 2（多一个原始时间戳）
_OBJ_HEADER_V1 = struct.Struct('<LHHQ')
_OBJ_HEADER_V2 = struct.Struct('<LBxHQ8x')
# 压缩容器：压缩方式 + 解压后长度
_CONTAINER = struct.Struct('<H6xL4x')

# 各对象类型的载荷结构
_CAN_MSG = struct.Struct('<HBBL8s')
_CAN_FD_MSG = struct.Struct('<HBBLLBBB5x64s')
_CAN_FD_MSG_64 = struct.Struct('<BBBBLLLLLLLHBBL')
_CAN_ERROR_EXT = struct.Struct('<HHLBBBxLLH2x8s')

_TYPE_CAN_MESSAGE = 1
_TYPE_LOG_CONTAINER = 10
_TYPE_CAN_ERROR_EXT = 73
_TYPE_CAN_MESSAGE2 = 86
_TYPE_CAN_FD_MESSAGE = 100
_TYPE_CAN_FD_MESSAGE_64 = 101

_COMPRESSION_NONE = 0
_COMPRESSION_ZLIB = 2

_ID_EXTENDED = 0x80000000
_FLAG_REMOTE = 0x80

# CAN FD 的 DLC 码对应的实际字节数
_FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


def parse_file_header(data: bytes):
    """解析文件头，返回 (头长度, 起始 datetime 或 None)。"""
    if len(data) < _FILE_HEADER.size:
        return FILE_HEADER_SIZE, None
    values = _FILE_HEADER.unpack_from(data)
    if values[0] != b'LOGG':
        return FILE_HEADER_SIZE, None
    return values[1], _systemtime_to_datetime(values[14:22])


def _systemtime_to_datetime(st):
    """SYSTEMTIME：年、月、星期、日、时、分、秒、毫秒。"""
    try:
        return datetime.datetime(int(st[0]), int(st[1]), int(st[3]), int(st[4]),
                                 int(st[5]), int(st[6]), int(st[7]) * 1000)
    except ValueError:
        return None


class BlfReader:
    """迭代读取 BLF。接口与 AscReader 一致，每 BATCH_LINES 帧吐一批。"""

    def __init__(self, path: str, progress=None, cancel=None) -> None:
        self.path = path
        self.progress = progress
        self.cancel = cancel
        self.objects = 0
        self.frames = 0
        self.unknown = 0
        self.fd_frames = 0
        self.remote_frames = 0
        self.error_frames = 0
        self.pos = 0  # 已读字节数，给进度条用
        self.start_datetime = None

    def __iter__(self):
        t_buf: list[float] = []
        id_buf: list[int] = []
        ext_buf: list[bool] = []
        ch_buf: list[int] = []
        dlc_buf: list[int] = []
        data_buf: list[bytes] = []
        width = 8

        def flush():
            nonlocal t_buf, id_buf, ext_buf, ch_buf, dlc_buf, data_buf, width
            if not t_buf:
                return None
            n = len(t_buf)
            arr = np.zeros((n, width), dtype=np.uint8)
            for i, payload in enumerate(data_buf):
                if payload:
                    arr[i, :len(payload)] = np.frombuffer(payload, dtype=np.uint8)
            batch = Batch(
                time=np.array(t_buf, dtype=np.float64),
                can_id=np.array(id_buf, dtype=np.uint32),
                ext=np.array(ext_buf, dtype=np.bool_),
                channel=np.array(ch_buf, dtype=np.uint16),
                dlc=np.array(dlc_buf, dtype=np.uint8),
                data=arr,
            )
            t_buf, id_buf, ext_buf, ch_buf, dlc_buf, data_buf = [], [], [], [], [], []
            width = 8
            return batch

        def emit(t, can_id, ext, channel, dlc, payload):
            nonlocal width
            width = max(width, len(payload))
            t_buf.append(t)
            id_buf.append(can_id)
            ext_buf.append(ext)
            ch_buf.append(channel)
            dlc_buf.append(dlc)
            data_buf.append(payload)
            self.frames += 1

        with open(self.path, 'rb', buffering=4 * 1024 * 1024) as fh:
            header = fh.read(FILE_HEADER_SIZE)
            header_size, self.start_datetime = parse_file_header(header)
            fh.seek(header_size)
            self.pos = header_size
            tail = b''
            while True:
                if self.cancel is not None and self.cancel():
                    return
                base = fh.read(_OBJ_HEADER.size)
                if len(base) < _OBJ_HEADER.size:
                    break
                signature, _, _, obj_size, obj_type = _OBJ_HEADER.unpack(base)
                if signature != b'LOBJ' or obj_size < _OBJ_HEADER.size:
                    # 文件损坏或不是 BLF，能读多少算多少
                    self.unknown += 1
                    break
                payload = fh.read(obj_size - _OBJ_HEADER.size)
                pad = obj_size % 4
                if pad:
                    fh.read(pad)
                self.pos += obj_size + pad
                self.objects += 1
                if self.progress is not None and self.objects % 2000 == 0:
                    self.progress(self.objects, self.frames, self.pos)

                if obj_type == _TYPE_LOG_CONTAINER:
                    if len(payload) < _CONTAINER.size:
                        continue
                    method, _ = _CONTAINER.unpack_from(payload)
                    body = payload[_CONTAINER.size:]
                    if method == _COMPRESSION_ZLIB:
                        try:
                            body = zlib.decompressobj().decompress(body)
                        except zlib.error:
                            self.unknown += 1
                            continue
                    elif method != _COMPRESSION_NONE:
                        self.unknown += 1
                        continue
                    tail = self._parse_objects(tail + body, emit, flush, fh.tell())
                else:
                    # 少数文件把对象直接放在文件里，不套容器
                    tail = self._parse_objects(base + payload, emit, flush, fh.tell())

                if len(data_buf) >= BATCH_LINES:
                    batch = flush()
                    if batch is not None:
                        yield batch

        batch = flush()
        if batch is not None:
            yield batch

    def _parse_objects(self, data: bytes, emit, flush, file_pos):
        """解析一段连续对象，返回末尾不完整的残余字节。"""
        pos = 0
        size = len(data)
        while pos + _OBJ_HEADER.size <= size:
            if data[pos:pos + 4] != b'LOBJ':
                # 对象按 4 字节对齐，最多往前找 3 字节
                found = -1
                for step in range(1, 4):
                    if data[pos + step:pos + step + 4] == b'LOBJ':
                        found = pos + step
                        break
                if found < 0:
                    return b''
                pos = found
                if pos + _OBJ_HEADER.size > size:
                    break
            signature, header_size, header_version, obj_size, obj_type = \
                _OBJ_HEADER.unpack_from(data, pos)
            if obj_size < _OBJ_HEADER.size or pos + obj_size > size:
                # 对象跨容器，留给下一段
                return data[pos:]
            body = pos + _OBJ_HEADER.size
            if header_version == 1:
                flags, _, _, timestamp = _OBJ_HEADER_V1.unpack_from(data, body)
                body += _OBJ_HEADER_V1.size
            elif header_version == 2:
                flags, _, _, timestamp = _OBJ_HEADER_V2.unpack_from(data, body)
                body += _OBJ_HEADER_V2.size
            else:
                pos += obj_size
                continue

            # 时间戳单位：flags 最低位为 10us，否则按 ns
            factor = 1e-5 if flags == 1 else 1e-9
            t = timestamp * factor

            if obj_type in (_TYPE_CAN_MESSAGE, _TYPE_CAN_MESSAGE2):
                channel, msg_flags, dlc, can_id, raw = _CAN_MSG.unpack_from(data, body)
                if msg_flags & _FLAG_REMOTE:
                    self.remote_frames += 1
                else:
                    emit(t, can_id & 0x1FFFFFFF, bool(can_id & _ID_EXTENDED),
                         channel, min(dlc, 8), raw[:min(dlc, 8)])
            elif obj_type == _TYPE_CAN_FD_MESSAGE:
                channel, msg_flags, dlc, can_id, _, _, fd_flags, valid, raw = \
                    _CAN_FD_MSG.unpack_from(data, body)
                if msg_flags & _FLAG_REMOTE:
                    self.remote_frames += 1
                else:
                    length = _FD_LENGTHS[dlc] if dlc < 16 else 64
                    length = min(length, valid, 64)
                    emit(t, can_id & 0x1FFFFFFF, bool(can_id & _ID_EXTENDED),
                         channel, length, raw[:length])
                    self.fd_frames += 1
            elif obj_type == _TYPE_CAN_FD_MESSAGE_64:
                (channel, dlc, valid, _, can_id, _, fd_flags, _, _, _, _,
                 _, _, ext_offset, _) = _CAN_FD_MSG_64.unpack_from(data, body)
                if fd_flags & 0x0010:
                    self.remote_frames += 1
                else:
                    length = _FD_LENGTHS[dlc] if dlc < 16 else 64
                    # 有效字节可能比实际数据多，缺的补 0（和 CANoe 一致）
                    available = (ext_offset or obj_size) - header_size - _CAN_FD_MSG_64.size
                    keep = max(0, min(valid, available, 64))
                    raw = data[body + _CAN_FD_MSG_64.size:body + _CAN_FD_MSG_64.size + keep]
                    if len(raw) < min(valid, 64):
                        raw = raw.ljust(min(valid, 64), b'\x00')
                    emit(t, can_id & 0x1FFFFFFF, bool(can_id & _ID_EXTENDED),
                         channel, min(length, len(raw)), raw)
                    self.fd_frames += 1
            elif obj_type == _TYPE_CAN_ERROR_EXT:
                self.error_frames += 1
            else:
                # 统计、标记等其它对象
                pass
            pos += obj_size
        return data[pos:]
