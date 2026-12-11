# CAN 信号分析仪

离线分析 CAN / CAN FD 记录文件的桌面工具，替代打不开的 CANas。不接硬件、不装驱动，
只要有 `.asc` 记录和 `.dbc` 协议文件就能用。

## 功能

- 读取 Vector ASC、Vector BLF、PEAK TRC 和通用 CSV（经典帧、CAN FD、扩展帧、多通道、远程帧/错误帧自动跳过；ASC 兼容 BOM、`0x` 前缀 ID、`base hex/dec`、相对时间戳；CSV 可自选分隔符和列映射）
- 同时加载多个 DBC，报文和信号自动匹配；DBC 里带 `0x` 前缀的十六进制 ID 也能识别
- 报文列表：通道、ID、名称、帧数、实际周期、DLC，可按任意列排序
- 信号表：原始值、物理值、枚举文字、单位、范围、注释；多路复用按当前开关值显示
- 曲线：勾选信号即画，支持 Motorola / Intel、有符号、浮点（SIG_VALTYPE_）
- 双游标：A/B 两点的时间、各信号值、差值
- 回放：播放/暂停/停止、0.1x~10x 倍速、拖动时间条跳转，曲线上的红线跟着走，信号表同步显示该时刻的值
- 曲线抽稀：只画可见时间段，按像素取 min/max，百万帧也不卡
- 导出 CSV：整个记录 / 当前可见区 / 自定义时间段，可选原始值列，UTF-8 BOM 或 GBK
- 分段记录：按文件头起始时间自动对齐，时间连续；同日期文件按文件名顺序拼接
- 直接把 `.asc` / `.blf` / `.dbc` 拖进窗口，或拖到 exe 图标上打开
- 记住上次的 DBC、窗口布局、最近打开的文件

## 运行

需要 Python 3.10 以上：

```bat
pip install -r requirements.txt
python run.py
```

或者双击 `run.py`。也可以 `python -m canview`。

打包成 exe：

```bat
build_exe.bat
```

生成在 `dist\CANViewer\CANViewer.exe`，整个目录拷走即可运行。

## 使用步骤

1. `文件 → 打开记录`，选一个或多个记录文件（分段文件可以一次全选）。也可以直接把文件拖进窗口。
   支持 `.asc`、`.blf`、`.trc`、`.csv`；CSV 会先弹列映射对话框。
2. `协议 → 加载 DBC`，选对应的 `.dbc`，可以选多个。
   如果记录同目录下有同名 `.dbc`，打开记录时会自动加载。
3. 左边点报文，下边看信号当前值；勾选信号前面的框，右边出曲线。
4. 拖动两条竖线看 A/B 两点的值，图上 `全部显示` 回到完整时间范围。
5. `文件 → 导出 CSV` 导出当前报文或已画曲线的信号。

手头没有记录时，先打开 `samples` 里的演示看效果：

- `bms_demo.asc` + `bms_demo.dbc`：电池包充电，扩展帧、复用、中文枚举，3 分钟。
- `machine_demo.asc` + `machine_demo.dbc`：打药机整车，标准帧+扩展帧、Motorola 字节序、里程累计，5 分钟。

打开 `.asc` 后切换到 `协议 → 加载 DBC` 选同名 `.dbc` 即可（两者放同一目录时也会自动加载）。

## 支持范围

| 项目 | 支持 |
| --- | --- |
| 记录格式 | Vector ASC（文本）、Vector BLF（二进制）、PEAK TRC（1.0/1.1/1.3/2.0/2.1）、通用 CSV（列映射） |
| 帧类型 | 经典 CAN、CAN FD、标准帧、扩展帧、多通道 |
| 时间戳 | 绝对 / 相对（`timestamps relative`），ID 基数 hex / dec |
| DBC 位序 | Intel（@1）、Motorola（@0） |
| DBC ID | 十进制、`0x` 十六进制、bit31 扩展标记 |
| 信号类型 | 无符号、有符号、枚举、IEEE float32/float64 |
| 多路复用 | 基础复用（`M` / `m0` / `m0M`）；`SG_MUL_VAL_` 扩展复用暂不支持 |
| 暂不支持 | MDF、CANas 工程文件、实时采集、UDS |

如果打开后提示"没有解析到数据"，先确认文件格式：ASC/TRC 是文本（记事本能看到
`0.025000 1 12345678x Rx d 8 ...` 这样的行），BLF 开头是 `LOGG`，CSV 需要在导入对话框里选对列。

## 性能

- 解析速度约 40~45 万行/秒。1 GB / 1700 万帧的 ASC 大约 50 秒。
- 内存只存时间、DLC 和数据字节：100 万帧约 16 MB，1700 万帧约 280 MB。
- 画曲线时只解码并抽稀可见时间段，不复制整份数据。
- CSV 用 pandas 写，100 万行、十几列大约几秒。

## 目录

```
canview/
  asc.py       ASC 解析（字节进，numpy 列出）
  blf.py       BLF 二进制解析（LOBJ 对象、压缩容器）
  trc.py       PEAK TRC 解析（1.x / 2.x 列布局）
  csv_log.py   通用 CSV 列映射解析
  dbc.py       DBC 解析
  decode.py    位提取和物理值换算
  store.py     按报文分列存数据
  loader.py    后台读文件、分段对齐
  ui_plot.py   曲线、游标、抽稀
  ui_csv.py    CSV 导入对话框（分隔符、列映射、预览）
  ui_main.py   主窗口、信号表、导出
  app.py       程序入口
samples/
  demo.dbc / demo.asc                 入门演示：4 条报文、30 秒
  bms_demo.dbc / bms_demo.asc         电池包充电：扩展帧、复用、枚举、中文注释
  machine_demo.dbc / machine_demo.asc 打药机整车：标准帧+扩展帧、Motorola、里程累计
  make_demo.py                        入门演示生成脚本
  make_demos.py                       上面两套场景的生成脚本
  preview_*.png                       对应界面截图
tests/
  run_all.py   依次运行全部回归脚本
  test_*.py    ASC / BLF / DBC / CSV 导出测试
```

## 测试

```bat
python tests\run_all.py
```

测试脚本自包含，不依赖仓库外的文件，也可以单独跑，比如 `python tests\test_blf.py`。

## 已知限制

- 曲线共用一根 Y 轴。信号量级差很多时（比如车速和计数器），小的那条会显得平。
- 解码在界面线程里做。单条报文几百万帧、一次勾很多信号时，勾选瞬间会停一下。
- 多路复用只按 DBC 里的 `mX` 值匹配，扩展复用（一个信号受多个开关控制）不处理。
- 时间轴按秒显示，不分日期。分段文件之间如果有长时间中断，曲线会留一段空白。

## 许可证

[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0)（见 `LICENSE`）：

- 个人学习、研究、试验、业余项目、教学、政府/公益机构等**非商业用途**免费使用；
- **商业用途需另行授权**，请联系作者：yalexb@qq.com；
- 分发时须保留版权声明和许可证条款；软件按原样提供，作者不承担担保和赔偿责任。
