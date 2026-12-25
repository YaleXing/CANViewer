# CAN 信号分析仪

离线看 CAN / CAN FD 记录的小工具，Python + PyQt5 写的。打开记录文件，配上 DBC，
就能按报文看信号、画曲线、量时间差、导出 CSV。不接硬件，不装驱动。

## 功能

- 记录格式：Vector ASC、Vector BLF、PEAK TRC（1.0~2.1）、通用 CSV（导入时选列映射）
- 经典帧、CAN FD、标准帧 / 扩展帧、多通道都支持，远程帧和错误帧跳过
- 可以同时加载多个 DBC，报文按 ID 自动匹配，中文注释和枚举正常显示
- 报文表：通道、ID、名称、帧数、实际周期、DLC，任意列排序
- 信号表：原始值、物理值、枚举文字、单位、范围、注释；复用报文按当前开关值显示
- 曲线：勾选信号即画，Intel / Motorola、有符号、浮点都行；可单图共用 Y 轴，也可分屏（每个信号一行、X 轴联动、各自 Y 轴）
- 断档标记：报文中断超过 N 倍周期时曲线断开并画灰条，阈值可调
- 双游标：A/B 两点的时间、各信号值和时间差
- 回放：播放/暂停、0.1x~10x 倍速、拖时间条跳转，信号表跟着显示该时刻的值
- 曲线只画可见区，按像素取 min/max，百万帧也不卡
- 导出 CSV：整段、可见区或自定义时间段，可选原始值列，UTF-8 BOM 或 GBK
- J1939：按 PGN 汇总报文（含 TP 多帧重组），选中 PGN 看明细和 DBC 解码
- 分段记录按文件头时间自动对齐，同一天的文件按文件名顺序拼接
- 文件可以拖进窗口，也可以拖到 exe 图标上；上次的 DBC、窗口布局和最近文件会记住

## 运行

需要 Python 3.10 以上：

```bat
pip install -r requirements.txt
python run.py
```

也可以双击 `run.py`，或者 `python -m canview`。

打包成 exe：

```bat
build_exe.bat
```

生成在 `dist\CANViewer\CANViewer.exe`，整个目录拷走就能跑。

试用版（带到期时间）：

```bat
build_26.bat
```

生成在 `dist\CANViewer26\CANViewer26.exe`，到期时间在 `run_trial.py` 里改：
`trial.DEADLINE = datetime.datetime(2027, 1, 15, 23, 59, 59)`，
到期后启动直接退出、不弹提示。

CANx 信号分析仪（名字和功能开关不同，限时 3 年、不显示断档标记）：

```bat
build_canx.bat
```

生成在 `dist\CANx\CANx.exe`。品牌名、到期时间在 `run_canx.py` 里改，界面开关在 `canview\brand.py`。

## 使用步骤

1. `文件 → 打开记录`，选一个或多个记录文件（分段文件可以一次全选），或者直接拖进窗口。
   支持 `.asc`、`.blf`、`.trc`、`.csv`；CSV 会先弹列映射对话框。
2. `协议 → 加载 DBC`，选对应的 `.dbc`，可以选多个。
   记录同目录下有同名 `.dbc` 的话，打开记录时会自动加载。
3. 左边点报文，下边看信号当前值；勾选信号前面的框，右边出曲线。
4. 拖动两条竖线看 A/B 两点的值，`全部显示` 回到完整时间范围。
5. `文件 → 导出 CSV` 导出当前报文或已画曲线的信号。

手头没有记录时，打开 `samples` 里的演示看效果：

- `bms_demo.asc` + `bms_demo.dbc`：电池包充电，扩展帧、复用、中文枚举，3 分钟
- `machine_demo.asc` + `machine_demo.dbc`：打药机整车，标准帧 + 扩展帧、Motorola 字节序、里程累计，5 分钟

打开 `.asc` 后到 `协议 → 加载 DBC` 选同名 `.dbc` 即可（两个文件放同一目录也会自动加载）。

## 支持范围

| 项目 | 支持 |
| --- | --- |
| 记录格式 | Vector ASC（文本）、Vector BLF（二进制）、PEAK TRC、通用 CSV（列映射） |
| 帧类型 | 经典 CAN、CAN FD、标准帧、扩展帧、多通道 |
| 时间戳 | 绝对 / 相对（`timestamps relative`），ID 基数 hex / dec |
| DBC 位序 | Intel（@1）、Motorola（@0） |
| DBC ID | 十进制、`0x` 十六进制、bit31 扩展标记 |
| 信号类型 | 无符号、有符号、枚举、IEEE float32/float64 |
| 多路复用 | 基础复用（`M` / `m0` / `m0M`）；`SG_MUL_VAL_` 扩展复用暂不支持 |
| 暂不支持 | MDF、实时采集、UDS、工程文件导入 |

打开后如果提示"没有解析到数据"，先看文件格式对不对：ASC/TRC 是文本，记事本能看到
`0.025000 1 12345678x Rx d 8 ...` 这样的行；BLF 开头是 `LOGG`；CSV 要在导入对话框里把列选对。

## 性能

- Rust 原生解析器（`native/`，PyO3 扩展）：单份 65 MB / 128 万帧 ASC 约 0.25 秒（纯 Python 约 4 秒，快 16~18 倍）
- 多文件用线程池并行（Rust 解析时释放 GIL）：6 份 362 MB 实测 1.3 秒（纯 Python 顺序 26 秒）；71 份 4 GB（7,937 万帧）约 17 秒
- 内存只存时间、DLC 和数据字节：100 万帧约 16 MB，1700 万帧约 280 MB
- 画曲线时只解码并抽稀可见时间段，不复制整份数据
- CSV 用 pandas 写，100 万行、十几列大概几秒

没编 Rust 扩展时会自动回退到纯 Python 解析（多文件仍用多进程并行）。编译方法：

```bat
build_native.bat
```

需要 Rust 工具链，产物是 `canview\_rust.pyd`（已 gitignore，不进仓库）。

## 目录

```
canview/
  asc.py       ASC 解析（字节进，numpy 列出）
  native.py    Rust 解析器封装（有 _rust.pyd 时启用）
  blf.py       BLF 二进制解析（LOBJ 对象、压缩容器）
  trc.py       PEAK TRC 解析（1.x / 2.x 列布局）
  csv_log.py   通用 CSV 列映射解析
  j1939.py     J1939 PGN 解析、TP 多帧重组
  dbc.py       DBC 解析
  decode.py    位提取和物理值换算
  store.py     按报文分列存数据
  loader.py    后台读文件、分段对齐（多文件并行）
  readers.py   按格式选解析器、读文件头时间
  parallel.py  子进程里解析单个文件
  ui_plot.py   曲线、游标、抽稀
  ui_csv.py    CSV 导入对话框（分隔符、列映射、预览）
  ui_j1939.py  J1939 报文浏览（PGN 汇总 + 明细）
  ui_main.py   主窗口、信号表、导出
  app.py       程序入口
native/
  Cargo.toml   Rust 扩展配置（PyO3）
  src/lib.rs   ASC 解析加速（与 asc.py 逐帧一致）
samples/
  demo.dbc / demo.asc                 入门演示：4 条报文、30 秒
  bms_demo.dbc / bms_demo.asc         电池包充电：扩展帧、复用、枚举、中文注释
  machine_demo.dbc / machine_demo.asc 打药机整车：标准帧+扩展帧、Motorola、里程累计
  make_demo.py                        入门演示生成脚本
  make_demos.py                       上面两套场景的生成脚本
  preview_*.png                       对应界面截图
tests/
  run_all.py   依次运行全部回归脚本
  test_*.py    ASC / BLF / TRC / CSV / J1939 / DBC / CSV 导出 / Rust 对照测试
```

## 测试

```bat
python tests\run_all.py
```

测试脚本不依赖仓库外的文件，也可以单独跑，比如 `python tests\test_blf.py`。

## 已知限制

- 曲线共用一根 Y 轴。信号量级差很多时（比如车速和计数器），小的那条会显得平
- 解码在界面线程里做。单条报文几百万帧、一次勾很多信号时，勾选瞬间会停一下
- 多路复用只按 DBC 里的 `mX` 值匹配，扩展复用（一个信号受多个开关控制）不处理
- 时间轴按秒显示，不分日期。分段文件之间如果有长时间中断，曲线会留一段空白

## 许可证

[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0)（见 `LICENSE`）：

- 个人学习、研究、试验、业余项目、教学、政府/公益机构等**非商业用途**免费使用
- **商业用途需另行授权**，请联系作者：yalexb@qq.com
- 分发时须保留版权声明和许可证条款；软件按原样提供，作者不承担担保和赔偿责任
