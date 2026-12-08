# -*- coding: utf-8 -*-
"""生成两份演示记录，用来快速看效果。

1. bms_demo.asc / bms_demo.dbc      新能源电池包充电过程（扩展帧 + 复用）
2. machine_demo.asc / machine_demo.dbc  打药机整车总线（标准帧 + 扩展帧 + Motorola）

ASC 里的字节由这里独立打包，不经过 canview 的解码代码，方便验证。
"""
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def set_intel(buf, start, length, value):
    """按 DBC 的 Intel（@1）位序写一个整数，负数按补码截断。"""
    value &= (1 << length) - 1
    for i in range(length):
        pos = start + i
        if (value >> i) & 1:
            buf[pos >> 3] |= 1 << (pos & 7)


def set_motorola(buf, start, length, value):
    """按 DBC 的 Motorola（@0）位序写，start 是最高位所在的位号。"""
    value &= (1 << length) - 1
    pos = start
    for i in range(length - 1, -1, -1):
        if (value >> i) & 1:
            buf[pos >> 3] |= 1 << (pos & 7)
        pos = pos + 15 if pos & 7 == 0 else pos - 1


def hex_bytes(buf, count=8):
    return ' '.join('%02x' % b for b in buf[:count])


def write_asc(path, start_text, events):
    events.sort(key=lambda item: item[0])
    lines = ['date %s' % start_text,
             'base hex  timestamps absolute',
             '// version 8.1.0',
             'Begin Triggerblock %s' % start_text]
    for t, channel, can_id, ext, buf in events:
        fmt = '%.6f %d %08Xx Rx d %d %s' if ext else '%.6f %d %03X Rx d %d %s'
        lines.append(fmt % (t, channel, can_id, len(buf), hex_bytes(buf)))
    lines.append('End TriggerBlock')
    open(path, 'w', encoding='ascii', newline='\r\n').write('\n'.join(lines) + '\n')
    print('wrote %-18s %6d frames' % (os.path.basename(path), len(events)))


def write_dbc(path, text):
    open(path, 'w', encoding='utf-8', newline='\r\n').write(text.strip() + '\n')
    print('wrote', os.path.basename(path))


def bo(raw_id, name, dlc, sender, signals):
    return 'BO_ %d %s: %d %s\n' % (raw_id, name, dlc, sender) + '\n'.join(signals)


DBC_HEAD = '''VERSION ""

NS_ :
    NS_DESC_
    CM_
    BA_DEF_
    BA_
    VAL_
    CAT_DEF_
    CAT_
    FILTER
    BA_DEF_DEF_
    EV_DATA_
    ENVVAR_DATA_
    SGTYPE_
    SGTYPE_VAL_
    BA_DEF_SGTYPE_
    BA_SGTYPE_
    SIG_TYPE_REF_
    VAL_TABLE_
    SIG_GROUP_
    SIG_VALTYPE_
    SIGTYPE_VALTYPE_
    BO_TX_BU_
    BA_DEF_REL_
    BA_REL_
    BA_DEF_DEF_REL_
    BU_SG_REL_
    BU_EV_REL_
    BU_BO_REL_
    SG_MUL_VAL_

BS_:
'''


# ======================================================================
# 一、电池包充电
# ======================================================================
def build_bms():
    pack = 0x18FF01F4
    status = 0x18FF02F4
    cell = 0x18FF03F4
    charger = 0x0CF003F4
    unknown = 0x18FFEEF4
    duration = 180.0

    dbc = [DBC_HEAD + '\nBU_: BMS CHG VCU\n']
    dbc.append(bo(pack, 'BMS_Pack', 8, 'BMS', [
        ' SG_ PackVoltage : 0|16@1+ (0.1,0) [0|1000] "V" VCU',
        ' SG_ PackCurrent : 16|16@1- (0.1,0) [-500|500] "A" VCU',
        ' SG_ SOC : 32|8@1+ (0.4,0) [0|100] "%" VCU',
        ' SG_ SOH : 40|8@1+ (1,0) [0|100] "%" VCU',
        ' SG_ TempMax : 48|8@1+ (1,-40) [-40|125] "°C" VCU',
        ' SG_ TempMin : 56|8@1+ (1,-40) [-40|125] "°C" VCU',
    ]))
    dbc.append(bo(status, 'BMS_Status', 8, 'BMS', [
        ' SG_ ChargeState : 0|4@1+ (1,0) [0|4] "" VCU',
        ' SG_ ContactorState : 4|2@1+ (1,0) [0|2] "" VCU',
        ' SG_ FaultCode : 8|8@1+ (1,0) [0|5] "" VCU',
        ' SG_ ChargeMode : 16|2@1+ (1,0) [0|3] "" VCU',
        ' SG_ AllowedCurrent : 24|16@1+ (0.1,0) [0|500] "A" VCU',
        ' SG_ RemainMin : 40|16@1+ (1,0) [0|1440] "min" VCU',
    ]))
    cell_signals = [' SG_ CellGroup M : 0|8@1+ (1,0) [0|3] "" VCU']
    for group in range(2):
        for i in range(4):
            cell_signals.append(
                ' SG_ Cell%d m%d : %d|12@1+ (0.001,0) [0|5] "V" VCU'
                % (group * 4 + i + 1, group, 8 + i * 12))
    for i in range(4):
        cell_signals.append(
            ' SG_ Temp%d m2 : %d|8@1+ (1,-40) [-40|125] "°C" VCU' % (i + 1, 8 + i * 8))
    cell_signals.append(' SG_ BalanceMask m3 : 8|16@1+ (1,0) [0|65535] "" VCU')
    cell_signals.append(' SG_ CellDiff m3 : 24|16@1+ (0.001,0) [0|1] "V" VCU')
    dbc.append(bo(cell, 'BMS_Cell', 8, 'BMS', cell_signals))
    dbc.append(bo(charger, 'Charger', 8, 'CHG', [
        ' SG_ OutputVoltage : 0|16@1+ (0.1,0) [0|1000] "V" BMS',
        ' SG_ OutputCurrent : 16|16@1+ (0.1,0) [0|500] "A" BMS',
        ' SG_ ChargerState : 32|4@1+ (1,0) [0|4] "" BMS',
        ' SG_ ChargePower : 40|16@1+ (0.01,0) [0|200] "kW" BMS',
        ' SG_ ChargerTemp : 56|8@1+ (1,-40) [-40|125] "°C" BMS',
    ]))

    dbc.append('''
CM_ BO_ %d "电池包总览：总压、电流、SOC、SOH、温度";
CM_ SG_ %d PackVoltage "电池包总电压，0.1 V/bit";
CM_ SG_ %d PackCurrent "电池包电流，放电为负，0.1 A/bit";
CM_ SG_ %d SOC "剩余电量，0.4%%/bit";
CM_ BO_ %d "电池状态：充电阶段、接触器、故障码";
CM_ SG_ %d FaultCode "当前最高等级故障，0 表示正常";
CM_ BO_ %d "单体信息，按 CellGroup 复用：0/1 为电压组，2 为温度组，3 为均衡状态";
CM_ SG_ %d CellGroup "复用开关：0 第1组电压，1 第2组电压，2 温度，3 均衡";
CM_ BO_ %d "充电机输出数据";
CM_ SG_ %d ChargePower "充电功率，0.01 kW/bit";
''' % (pack, pack, pack, pack, status, status, cell, cell, charger, charger))

    dbc.append('''
VAL_ %d ChargeState 0 "待机" 1 "充电中" 2 "已充满" 3 "故障" 4 "放电" ;
VAL_ %d ContactorState 0 "断开" 1 "闭合" 2 "故障" ;
VAL_ %d FaultCode 0 "无故障" 1 "电池过压" 2 "电池欠压" 3 "温度过高" 4 "绝缘故障" 5 "通信超时" ;
VAL_ %d ChargeMode 0 "未充电" 1 "恒流" 2 "恒压" 3 "涓流" ;
VAL_ %d CellGroup 0 "第1组电压" 1 "第2组电压" 2 "温度组" 3 "均衡状态" ;
VAL_ %d ChargerState 0 "未连接" 1 "握手" 2 "充电中" 3 "已充满" 4 "故障" ;
''' % (status, status, status, status, cell, charger))

    dbc.append('''
BA_ "GenMsgCycleTime" BO_ %d 100;
BA_ "GenMsgCycleTime" BO_ %d 200;
BA_ "GenMsgCycleTime" BO_ %d 1000;
BA_ "GenMsgCycleTime" BO_ %d 500;
''' % (pack, status, cell, charger))

    write_dbc(os.path.join(HERE, 'bms_demo.dbc'), '\n'.join(dbc))

    def soc_at(t):
        if t < 12:
            return 25.0
        if t < 150:
            return 25.0 + 70.0 * (t - 12) / 138.0
        return 95.0

    def current_at(t):
        if t < 5:
            return 0.0
        if t < 12:
            return 20.0
        if t < 40:
            return 150.0
        if t < 148:
            return 150.0 - 130.0 * (t - 40) / 108.0
        if t < 150:
            return 20.0 - 15.0 * (t - 148) / 2.0
        return 0.0

    events = []

    # 100ms 电池包总览
    for n in range(int(duration * 10)):
        t = n / 10.0
        soc = soc_at(t)
        current = current_at(t)
        voltage = 330.0 + 0.75 * soc + 0.6 * math.sin(t / 2.0)
        temp_max = 25.0 + current * 0.09 + 0.6 * math.sin(t / 6.0)
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(voltage * 10))
        set_intel(buf, 16, 16, int(current * 10))
        set_intel(buf, 32, 8, int(round(soc / 0.4)))
        set_intel(buf, 40, 8, 98)
        set_intel(buf, 48, 8, int(round(temp_max + 40)))
        set_intel(buf, 56, 8, int(round(temp_max - 2 + 40)))
        events.append((t, 1, pack, True, buf))

    # 200ms 状态
    for n in range(int(duration * 5)):
        t = n / 5.0
        soc = soc_at(t)
        current = current_at(t)
        if t < 5:
            charge_state, contactor, mode = 0, 0, 0
        elif t < 12:
            charge_state, contactor, mode = 1, 1, 1
        elif t < 150:
            charge_state, contactor = 1, 1
            mode = 1 if current >= 149.0 else (2 if current > 0 else 3)
        else:
            charge_state, contactor, mode = 2, 1, 3
        remain = max(0, int(round((95.0 - soc) / 0.5)))
        buf = bytearray(8)
        set_intel(buf, 0, 4, charge_state)
        set_intel(buf, 4, 2, contactor)
        set_intel(buf, 8, 8, 0)
        set_intel(buf, 16, 2, mode)
        set_intel(buf, 24, 16, int((current + 10) * 10))
        set_intel(buf, 40, 16, remain)
        events.append((t, 1, status, True, buf))

    # 1s 单体信息，4 组轮流发
    for n in range(1, int(duration) + 1):
        t = float(n)
        group = n % 4
        soc = soc_at(t)
        base = 3.20 + 0.0047 * soc
        temp = 25.0 + current_at(t) * 0.09
        buf = bytearray(8)
        set_intel(buf, 0, 8, group)
        if group == 0:
            offsets = (0.000, 0.005, -0.004, 0.002)
            for i, offset in enumerate(offsets):
                set_intel(buf, 8 + i * 12, 12,
                          int(round((base + offset + 0.001 * math.sin(t + i)) * 1000)))
        elif group == 1:
            offsets = (0.008, -0.006, 0.004, -0.002)
            for i, offset in enumerate(offsets):
                set_intel(buf, 8 + i * 12, 12,
                          int(round((base + offset + 0.001 * math.cos(t + i)) * 1000)))
        elif group == 2:
            for i in range(4):
                value = temp - 6 + i * 1.5 + 0.4 * math.sin(t / 3 + i)
                set_intel(buf, 8 + i * 8, 8, int(round(value + 40)))
        else:
            set_intel(buf, 8, 16, 0x0005 if soc > 90 else 0x0000)
            set_intel(buf, 24, 16, int(round((0.012 + 0.003 * math.sin(t)) * 1000)))
        events.append((t, 1, cell, True, buf))

    # 500ms 充电机
    for n in range(int(duration * 2)):
        t = n / 2.0
        soc = soc_at(t)
        current = current_at(t)
        voltage = 330.0 + 0.75 * soc + 2.0
        if t < 5:
            state = 0
        elif t < 12:
            state = 1
        elif t < 150:
            state = 2
        else:
            state = 3
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(voltage * 10))
        set_intel(buf, 16, 16, int(current * 10))
        set_intel(buf, 32, 4, state)
        set_intel(buf, 40, 16, int(voltage * current / 10))  # 0.01 kW
        set_intel(buf, 56, 8, int(round((30 + current * 0.05 + 2 * math.sin(t / 4)) + 40)))
        events.append((t, 2, charger, True, buf))

    # 2s 一条 DBC 里没有的报文，报文表里会灰显
    for n in range(int(duration / 2) + 1):
        t = n * 2.0
        buf = bytearray([0x01, 0x02, n & 0xFF, 0x00, 0x00, 0x00, 0x00, 0x00])
        events.append((t, 1, unknown, True, buf))

    write_asc(os.path.join(HERE, 'bms_demo.asc'),
              'Tue Dec 08 09:00:00 2026', events)


# ======================================================================
# 二、打药机整车
# ======================================================================
def build_machine():
    eec1 = 0x0CF00400
    ccvs = 0x18FEF100
    trans = 0x18F00503
    sprayer = 0x18FF10A0
    gps = 0x18FF20A0
    alarm = 0x18FF30A0
    work = 0x321
    unknown = 0x7DF
    duration = 300.0

    dbc = [DBC_HEAD + '\nBU_: ECU VCU GPS SPRAY\n']
    dbc.append(bo(eec1, 'EEC1', 8, 'ECU', [
        ' SG_ EngSpeed : 0|16@1+ (0.125,0) [0|3000] "rpm" VCU',
        ' SG_ EngTorque : 16|8@1+ (1,-125) [-125|125] "%" VCU',
        ' SG_ CoolantTemp : 24|8@1+ (1,-40) [-40|150] "°C" VCU',
        ' SG_ Throttle : 32|8@1+ (0.4,0) [0|100] "%" VCU',
        ' SG_ EngineState : 40|2@1+ (1,0) [0|3] "" VCU',
        ' SG_ OilPressure : 48|8@1+ (4,0) [0|1000] "kPa" VCU',
    ]))
    dbc.append(bo(ccvs, 'CCVS', 8, 'VCU', [
        ' SG_ VehSpeed : 0|16@1+ (0.00390625,0) [0|120] "km/h" VCU',
        ' SG_ Brake : 16|2@1+ (1,0) [0|2] "" VCU',
        ' SG_ Clutch : 18|2@1+ (1,0) [0|2] "" VCU',
        ' SG_ Odometer : 32|32@1+ (0.001,0) [0|1000000] "km" VCU',
    ]))
    dbc.append(bo(trans, 'Transmission', 8, 'VCU', [
        ' SG_ Gear : 0|4@1+ (1,0) [0|5] "" VCU',
        ' SG_ OilTemp : 8|8@1+ (1,-40) [-40|150] "°C" VCU',
        ' SG_ OutputShaftSpeed : 16|16@1+ (0.125,0) [0|3000] "rpm" VCU',
        ' SG_ ClutchPressure : 32|16@1+ (0.01,0) [0|3] "MPa" VCU',
    ]))
    dbc.append(bo(sprayer, 'Sprayer', 8, 'SPRAY', [
        ' SG_ Pressure : 0|16@1+ (0.001,0) [0|2.5] "MPa" VCU',
        ' SG_ Flow : 16|16@1+ (0.1,0) [0|100] "L/min" VCU',
        ' SG_ TankLevel : 32|8@1+ (0.5,0) [0|100] "%" VCU',
        ' SG_ ValveState : 40|2@1+ (1,0) [0|3] "" VCU',
        ' SG_ NozzleCount : 48|8@1+ (1,0) [0|32] "" VCU',
        ' SG_ WindSpeed : 56|8@1+ (0.1,0) [0|20] "m/s" VCU',
    ]))
    dbc.append(bo(gps, 'GPS_Position', 8, 'GPS', [
        ' SG_ GroundSpeed : 0|16@1+ (0.01,0) [0|120] "km/h" VCU',
        ' SG_ Heading : 16|16@1+ (0.1,0) [0|360] "°" VCU',
        ' SG_ Altitude : 32|16@1+ (0.1,0) [-500|5000] "m" VCU',
        ' SG_ Satellites : 48|5@1+ (1,0) [0|32] "" VCU',
        ' SG_ FixType : 53|3@1+ (1,0) [0|3] "" VCU',
        ' SG_ HDOP : 56|8@1+ (0.1,0) [0|10] "" VCU',
    ]))
    dbc.append(bo(alarm, 'Alarm', 8, 'VCU', [
        ' SG_ Level : 0|2@1+ (1,0) [0|3] "" VCU',
        ' SG_ Code : 8|8@1+ (1,0) [0|4] "" VCU',
        ' SG_ ActiveCount : 16|8@1+ (1,0) [0|20] "" VCU',
    ]))
    dbc.append(bo(work, 'WorkMode', 8, 'VCU', [
        ' SG_ Mode : 7|4@0+ (1,0) [0|4] "" VCU',
        ' SG_ TargetSpeed : 15|8@0+ (0.1,0) [0|30] "km/h" VCU',
        ' SG_ AreaCovered : 23|32@0+ (0.1,0) [0|100000] "m2" VCU',
        ' SG_ BatteryVoltage : 55|8@0+ (0.1,0) [0|40] "V" VCU',
        ' SG_ WorkHours : 63|8@0+ (0.01,0) [0|1000] "h" VCU',
    ]))

    dbc.append('''
CM_ BO_ %d "发动机转速、负荷、水温";
CM_ SG_ %d EngSpeed "曲轴转速，0.125 rpm/bit，J1939 常用写法";
CM_ BO_ %d "车速、制动、离合、里程";
CM_ SG_ %d VehSpeed "车速，1/256 km/h 每 bit";
CM_ BO_ %d "变速箱挡位、油温、输出轴转速、离合压力";
CM_ BO_ %d "喷洒系统：压力、流量、药箱液位、阀门状态";
CM_ BO_ %d "GPS 定位：地速、航向、海拔、卫星数、定位质量";
CM_ BO_ %d "声光报警：等级和故障码";
CM_ BO_ %d "整车工作模式，Motorola 字节序";
''' % (eec1, eec1, ccvs, ccvs, trans, sprayer, gps, alarm, work))

    dbc.append('''
VAL_ %d EngineState 0 "停机" 1 "怠速" 2 "运行" 3 "故障" ;
VAL_ %d Brake 0 "松开" 1 "踩下" 2 "故障" ;
VAL_ %d Clutch 0 "松开" 1 "踩下" 2 "故障" ;
VAL_ %d Gear 0 "空挡" 1 "一挡" 2 "二挡" 3 "三挡" 4 "四挡" 5 "倒挡" ;
VAL_ %d ValveState 0 "关闭" 1 "喷洒" 2 "清洗" 3 "故障" ;
VAL_ %d FixType 0 "无定位" 1 "2D" 2 "3D" 3 "RTK" ;
VAL_ %d Level 0 "正常" 1 "提示" 2 "警告" 3 "严重" ;
VAL_ %d Code 0 "无" 1 "药箱液位低" 2 "喷洒压力异常" 3 "发动机水温高" 4 "GPS丢星" ;
VAL_ %d Mode 0 "待机" 1 "行走" 2 "喷洒" 3 "清洗" 4 "故障" ;
''' % (eec1, ccvs, ccvs, trans, sprayer, gps, alarm, alarm, work))

    dbc.append('''
BA_ "GenMsgCycleTime" BO_ %d 50;
BA_ "GenMsgCycleTime" BO_ %d 100;
BA_ "GenMsgCycleTime" BO_ %d 100;
BA_ "GenMsgCycleTime" BO_ %d 200;
BA_ "GenMsgCycleTime" BO_ %d 1000;
BA_ "GenMsgCycleTime" BO_ %d 1000;
BA_ "GenMsgCycleTime" BO_ %d 500;
''' % (eec1, ccvs, trans, sprayer, gps, alarm, work))

    write_dbc(os.path.join(HERE, 'machine_demo.dbc'), '\n'.join(dbc))

    def speed_at(t):
        if t < 5:
            return 0.0
        if t < 20:
            return 14.0 * (t - 5) / 15.0
        if t < 280:
            return 11.0 + 3.0 * math.sin((t - 20) / 23.0)
        if t < 290:
            v = 11.0 + 3.0 * math.sin((280 - 20) / 23.0)
            return v * (1.0 - (t - 280) / 10.0)
        return 0.0

    def gear_at(t, speed):
        if speed < 0.5:
            return 0
        if t < 40:
            return 1
        if t < 80:
            return 2
        if t < 130:
            return 3
        if t < 280:
            return 4
        if t < 292:
            return 2
        return 0

    def valve_at(t):
        if t < 10:
            return 0
        if t < 250:
            return 1
        if t < 255:
            return 2
        return 0

    def tank_at(t):
        level = 100.0
        level -= 0.36 * max(0.0, min(t, 250.0) - 10.0)
        level -= 0.50 * max(0.0, min(t, 255.0) - 250.0)
        return max(10.0, level)

    events = []

    # 50ms 发动机
    for n in range(int(duration * 20)):
        t = n / 20.0
        speed = speed_at(t)
        rpm = 800 + speed * 95 + 60 * math.sin(t / 7.0) if speed > 0.1 else 800.0
        throttle = max(0.0, min(100.0, (rpm - 800) / 14.0))
        torque = 35 + 25 * math.sin(t / 9.0)
        coolant = min(88.0, 25.0 + t * 0.25)
        state = 0 if t < 1 else (1 if speed < 0.5 else 2)
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(rpm / 0.125))
        set_intel(buf, 16, 8, int(torque + 125))
        set_intel(buf, 24, 8, int(coolant + 40))
        set_intel(buf, 32, 8, int(throttle / 0.4))
        set_intel(buf, 40, 2, state)
        set_intel(buf, 48, 8, int((250 + rpm * 0.25) / 4))
        events.append((t, 1, eec1, True, buf))

    # 100ms 车速
    for n in range(int(duration * 10)):
        t = n / 10.0
        speed = speed_at(t)
        brake = 1 if 280 <= t < 295 else (2 if t >= 295 else 0)
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(speed / 0.00390625))
        set_intel(buf, 16, 2, brake)
        set_intel(buf, 18, 2, 1 if t < 10 else 0)
        set_intel(buf, 32, 32, int(t * 0.9 * 1000))  # 0.001 km
        events.append((t, 1, ccvs, True, buf))

    # 100ms 变速箱
    for n in range(int(duration * 10)):
        t = n / 10.0
        speed = speed_at(t)
        rpm = 800 + speed * 95
        buf = bytearray(8)
        set_intel(buf, 0, 4, gear_at(t, speed))
        set_intel(buf, 8, 8, int(min(95.0, 35 + t * 0.18) + 40))
        set_intel(buf, 16, 16, int(rpm * 0.32 / 0.125))
        set_intel(buf, 32, 16, int((0.9 + 0.3 * math.sin(t / 5.0)) / 0.01))
        events.append((t, 1, trans, True, buf))

    # 200ms 喷洒
    for n in range(int(duration * 5)):
        t = n / 5.0
        valve = valve_at(t)
        if valve == 1:
            pressure = 0.45 + 0.08 * math.sin(t / 8.0)
            flow = 18.0 + 4.0 * math.sin(t / 11.0)
        elif valve == 2:
            pressure, flow = 0.20, 5.0
        else:
            pressure, flow = 0.02, 0.0
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(pressure / 0.001))
        set_intel(buf, 16, 16, int(flow / 0.1))
        set_intel(buf, 32, 8, int(tank_at(t) / 0.5))
        set_intel(buf, 40, 2, valve)
        set_intel(buf, 48, 8, 12)
        set_intel(buf, 56, 8, int((1.2 + 0.8 * math.sin(t / 13.0)) / 0.1))
        events.append((t, 1, sprayer, True, buf))

    # 1s GPS
    for n in range(int(duration)):
        t = float(n)
        speed = speed_at(t)
        buf = bytearray(8)
        set_intel(buf, 0, 16, int(speed * 1.02 / 0.01))
        set_intel(buf, 16, 16, int((t * 1.5) % 360 / 0.1))
        set_intel(buf, 32, 16, int((45 + 3 * math.sin(t / 30.0)) / 0.1))
        set_intel(buf, 48, 5, 14 + int(2 * math.sin(t / 17.0)))
        set_intel(buf, 53, 3, 3)
        set_intel(buf, 56, 8, int((0.7 + 0.1 * math.sin(t / 9.0)) / 0.1))
        events.append((t, 2, gps, True, buf))

    # 1s 报警
    for n in range(int(duration)):
        t = float(n)
        if 150 <= t < 156:
            level, code, count = 2, 2, 1
        elif t >= 260:
            level, code, count = 1, 1, 1
        else:
            level, code, count = 0, 0, 0
        buf = bytearray(8)
        set_intel(buf, 0, 2, level)
        set_intel(buf, 8, 8, code)
        set_intel(buf, 16, 8, count)
        events.append((t, 1, alarm, True, buf))

    # 500ms 工作模式（Motorola）
    for n in range(int(duration * 2)):
        t = n / 2.0
        if t < 5:
            mode = 0
        elif t < 10:
            mode = 1
        elif t < 250:
            mode = 2
        elif t < 255:
            mode = 3
        elif t < 292:
            mode = 1
        else:
            mode = 0
        area = max(0.0, min(t, 250.0) - 10.0) * 4.5
        buf = bytearray(8)
        set_motorola(buf, 7, 4, mode)
        set_motorola(buf, 15, 8, 120)
        set_motorola(buf, 23, 32, int(area / 0.1))
        set_motorola(buf, 55, 8, 240)
        set_motorola(buf, 63, 8, int(t / 3600.0 / 0.01))
        events.append((t, 1, work, False, buf))

    # 1s 一条未知的 OBD 广播，报文表里灰显
    for n in range(int(duration)):
        t = float(n)
        buf = bytearray([0x02, 0x01, 0x0C, 0x00, 0x00, 0x00, 0x00, 0x00])
        events.append((t, 1, unknown, False, buf))

    write_asc(os.path.join(HERE, 'machine_demo.asc'),
              'Tue Dec 08 14:30:00 2026', events)


if __name__ == '__main__':
    build_bms()
    build_machine()
