# -*- coding: utf-8 -*-
"""DBC 解析回归：GBK 中文注释/枚举、0x 十六进制 ID、扩展帧、复用、Motorola、float。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from canview.dbc import Database

TMP = tempfile.mkdtemp(prefix='canview_dbc_')

# GBK 编码的 DBC，带中文注释和枚举
TEXT = '''VERSION ""

NS_ :
    CM_
    BA_DEF_
    BA_
    VAL_
    SIG_VALTYPE_

BS_:

BU_: BMS VCU

BO_ 2283795542 CEM: 8 OBC
 SG_ CEM_Timeout : 0|2@1+ (1,0) [0|1] "" Vector__XXX
 SG_ CEM_Temp : 8|8@1+ (1,-40) [-40|125] "degC" Vector__XXX

BO_ 0x18FF01F4 BMS_Pack: 8 BMS
 SG_ PackVoltage : 0|16@1+ (0.1,0) [0|1000] "V" VCU
 SG_ PackCurrent : 16|16@1- (0.1,0) [-500|500] "A" VCU
 SG_ CellGroup M : 32|8@1+ (1,0) [0|3] "" VCU
 SG_ Cell1 m0 : 40|12@1+ (0.001,0) [0|5] "V" VCU
 SG_ Temp1 m1 : 40|8@1+ (1,-40) [-40|125] "degC" VCU
 SG_ FloatSig : 48|32@1- (1,0) [0|1] "" VCU

BO_ 321 WorkMode: 8 VCU
 SG_ Mode : 7|4@0+ (1,0) [0|4] "" VCU
 SG_ Area : 23|32@0+ (0.1,0) [0|100000] "m2" VCU

CM_ BO_ 2283795542 "电池管理系统报文";
CM_ SG_ 2283795542 CEM_Temp "电池温度，-40 偏移";
CM_ SG_ 419365364 PackVoltage "电池包总电压";

VAL_ 2283795542 CEM_Timeout 0 "正常" 1 "超时" 2 "未定义" ;
VAL_ 419365364 CellGroup 0 "第1组" 1 "第2组" ;

BA_ "GenMsgCycleTime" BO_ 2283795542 250;
BA_ "GenMsgCycleTime" BO_ 419365364 100;

SIG_VALTYPE_ 419365364 FloatSig : 1;
'''


def test_gbk_dbc():
    path = os.path.join(TMP, 'gbk.dbc')
    with open(path, 'wb') as fh:
        fh.write(TEXT.encode('gbk'))

    db = Database()
    count = db.add_file(path)
    print('messages', count, 'warnings', db.warnings)
    assert count == 3 and not db.warnings

    # 十进制 raw ID 带扩展标记
    cem = db.get(2283795542 & 0x1FFFFFFF, True)
    assert cem is not None and cem.name == 'CEM' and cem.cycle_time == 250
    sig = cem.signal('CEM_Temp')
    print('gbk comment', repr(sig.comment), 'values', cem.signal('CEM_Timeout').values)
    assert '电池温度' in sig.comment and sig.offset == -40
    assert cem.signal('CEM_Timeout').values.get(1) == '超时'

    # 0x 十六进制 ID，> 0x7FF 按扩展帧
    pack = db.get(0x18FF01F4, True)
    assert pack is not None and pack.name == 'BMS_Pack' and pack.cycle_time == 100
    assert pack.signal('PackVoltage').comment == '电池包总电压'
    assert pack.signal('PackCurrent').signed is True
    mux = pack.signal('CellGroup')
    assert mux.is_multiplexer
    assert pack.signal('Cell1').mux_value == 0
    assert pack.signal('Temp1').mux_value == 1
    assert pack.signal('FloatSig').float_type == 1

    # 标准帧 + Motorola
    work = db.get(321, False)
    assert work is not None and work.name == 'WorkMode'
    mode = work.signal('Mode')
    print('motorola mode start', mode.start, 'little', mode.little_endian)
    assert mode.start == 7 and mode.little_endian is False


if __name__ == '__main__':
    test_gbk_dbc()
    print('DBC OK')
