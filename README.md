# AI Flight Log Analysis DB

> **本地优先的 FPV / 无人机全品类机型识别、黑匣子与 DataFlash 日志深度分析、可选联网检索与大模型辅助诊断平台**  
> 面向民用航模、FPV 花飞/竞速/航拍/远航及 ArduPilot 多旋翼与固定翼试飞复盘。支持 **Betaflight**、**ArduPilot（Copter / Plane / QuadPlane）**、**INAV** 日志解析与安全隔离，默认离线运行，不直连或自动写入飞控。

---

## 核心特性

- **全品类穿越机离线识别（[详细说明](CRAFTS.md)）**
  - 内置 **11 大无人机/穿越机原型分类**与 **58 款市售代表整机/机架**，支持中英文品牌俗称、错别字纠偏（如 `翼飞暗影5`、`格普马5`、`Pavo20 Pro`、`fpfv 五寸6S死猫花飞挂GoPro11`）。
  - 目录外 DIY 装机自动按「尺寸 × 用途 × 构型 × 电芯 × KV × 载荷」合成基线，并支持 `craft-add` 持久化录入自有机型。
  - 准确识别 **DJI Avata / Avata 2 / DJI FPV / Neo** 等闭源整机并严格隔离，绝不误套 Betaflight 或 ArduPilot 参数规则。
- **多生态深度日志解析（[详细说明](DIAGNOSE.md#阶段-c-的日志实测与配置基准)）**
  - **Betaflight（`bf-log-triage@2`）**：支持 `.bbl` / `.bfl` / `.txt` / `.log`（独立官方 `blackbox_decode`）与 CSV。提供纯 Python 标准库 FFT 频谱峰值、电芯串数估算与单芯压降（Sag）、悬停油门估计、四轴电机均衡度与触顶占比、洗桨（Propwash）与回弹候选窗口，以及机型声明与日志实测的一致性冲突检查。
  - **ArduPilot（`ap-log-triage@1`）**：支持板载 DataFlash `.BIN`（可选 `pymavlink`）。解析 `PARM` 参数快照、`VIBE` 三轴振动与加速度计 `Clip` 削波、`RATE` / `PIDR` / `PIDP` / `PIDY` 跟踪误差、`RCOU` 电机输出均衡与触顶、`BAT` 压降与悬停电流估算、`ISBH/ISBD` IMU 批次数据。
  - **INAV**：支持独立 `inav_blackbox_decode` 日志解码、头索引、跟踪统计与只读分析，不混用 Betaflight 调参结论。
- **可选联网权威源 + 大模型 API 融合诊断（[详细说明](DIAGNOSE.md#权威源搜索与模型)）**
  - **官方公开源同步（`sync-specs`）**：自动拉取并缓存 ArduPilot 官方 `apm.pdef.json`（Copter / Plane / Rover）与 Betaflight 官方 `firmware-presets`（4.4 / 4.5 / 2025.12）参考片段。
  - **多厂商模型与搜索接入**：基于 Python 标准库支持任意 OpenAI 兼容接口（DeepSeek / OpenAI / OpenRouter / 本机 Ollama 等）及 Tavily / Serper / Brave / SearXNG 联网搜索；强制严格 JSON 诊断协议，网络异常或模型格式不合规时自动降级保留离线分析结果。
- **防炸机安全门禁与可回滚产物导出（[详细说明](DIAGNOSE.md#阶段-d-的诊断与导出)）**
  - **模型原始文本绝不直接写入飞控脚本**，所有参数修改必须经过本地确定性校验器（版本参数字典、简化 PID 冲突检查、保守步长与上下限、高危底盘项拦截、AP 官方 `Range`/`Type`/`Values`/`Bitmask`/`ReadOnly`/`RebootRequired` 校验）。
  - 检测到电机发烫、削波增长、高振动、失步、机型或配置冲突时触发停飞/只读门禁（`HARDWARE_STOP` / `DIAGNOSTIC_ONLY`）。
  - 通过校验后自动生成 **BF 修改 CLI + 独立回滚 CLI**（默认 `# save` 注释态）或 **ArduPilot Mission Planner 增量/合并/回滚 `.txt` 与 QGroundControl 五列参数文件**，并附带完整中文原理说明的 Markdown 诊断报告。
- **桌面工作站与多机复飞案例库**
  - 提供 Windows 桌面入口（`FlightReview.pyw` / 本地构建 `FlightReview.exe`）、`auto` 批量分析与孤立森林异常片段检测、多轮复飞对比（`--compare`）、SQLite 本地知识库与案例时间线管理（`history-import` / `overview`）。

---

## 工作流程

```mermaid
flowchart LR
    A["输入: 机型描述 + 症状<br/>可选: 日志 (.bbl/.csv/.BIN) + 配置备份"] --> B["离线识别引擎<br/>11 类原型 + 58 款目录 + DIY 槽位"]
    B --> C["本地日志实证分析<br/>FFT / 压降 / 悬停 / 电机均衡 / 振动削波"]
    C --> D{"是否开启联网 / API?"}
    D -- "否 (默认离线)" --> F["本地规则与知识库诊断"]
    D -- "是 (--online)" --> E["官方字典同步 + 联网搜索 + LLM API<br/>(严格 6 字段 JSON 协议)"]
    E --> F
    F --> G["本地安全门禁与参数校验器<br/>版本白名单 / 步长限制 / apm.pdef.json"]
    G --> H["导出结果<br/>Markdown 报告 / BF CLI & 回滚 / AP 补丁 & 合并 TXT"]
```

---

## 快速开始

### 1. 环境准备

- 需要 **Python 3.11+**。离线机型识别、CSV 分析、SQLite 知识库与 OpenAI 兼容 API 客户端仅依赖 Python 标准库。
- 如需分析 ArduPilot `.BIN` 日志或启用 NumPy 加速，安装可选依赖：

```powershell
python -m pip install -r requirements.txt
```

### 2. 离线机型识别（无需 API / 日志）

```powershell
python flightlog.py identify "5寸6S死猫花飞挂GoPro11"
python flightlog.py identify "格普马5 6S O4"
python flightlog.py identify "AP四轴10寸载重机"
python flightlog.py craft-list --classes
python flightlog.py craft-list --brand 翼飞
```

### 3. 配置模型 API 与联网搜索（可选）

```powershell
python flightlog.py config init     # 在 ~/.flightlog/config.toml 生成配置模板
python flightlog.py config check    # 离线核对配置状态（脱敏，不输出密钥）
python flightlog.py sync-specs      # 同步 AP 官方参数字典与 BF 官方预设索引
```

支持通过环境变量（`FLIGHTLOG_LLM_BASE_URL`、`FLIGHTLOG_LLM_API_KEY`、`FLIGHTLOG_LLM_MODEL`、`FLIGHTLOG_SEARCH_PROVIDER`、`FLIGHTLOG_SEARCH_API_KEY`）或本地 `~/.flightlog/config.toml` 配置，密钥绝不写入仓库或导出报告。

### 4. 单机诊断与安全导出（`diagnose`）

```powershell
# 离线快速诊断（仅凭机型 + 现象）
python flightlog.py diagnose --offline --craft "翼飞暗影5" --issue "低油门洗桨严重、急停回弹" --out-dir ./out

# Betaflight 完整闭环（日志 + diff all 备份 + 联网与模型）
python flightlog.py diagnose `
  --craft "5寸6S死猫花飞挂GoPro11" `
  --firmware bf `
  --firmware-version 4.5.3 `
  --issue "低油门洗桨严重、急停回弹" `
  --log flight.bbl `
  --config my_diff_all.txt `
  --online `
  --out-dir ./out

# ArduPilot 完整闭环（DataFlash .BIN + 原参数备份 -> 直接导出修改 TXT）
python flightlog.py diagnose `
  --craft "7寸远航四轴" `
  --firmware ap `
  --vehicle copter `
  --issue "悬停Z轴震动偏高且定点轻微画圈" `
  --log 00000012.BIN `
  --config current.param `
  --online `
  --out-dir ./out
```

### 导出目录结构（`--out-dir ./out`）

每次运行均生成带统一时间戳的诊断报告；仅在通过全部安全门禁与参数校验后，才会输出对应的修改与回滚文件：

```text
out/
├── report_<时间戳>.md             # 完整中文诊断报告（依据、改参原因、拦截说明、首飞复核清单）
├── report_<时间戳>.json           # 结构化诊断数据与导出文件索引
├── bf_tune_<时间戳>.cli.txt       # Betaflight 修改 CLI（默认末尾注释 # save，--include-save 启用）
├── bf_rollback_<时间戳>.cli.txt   # Betaflight 独立回滚 CLI
├── ap_patch_<时间戳>.txt          # ArduPilot Mission Planner 增量修改补丁（PARAM,VALUE + # 原因注释）
├── ap_merged_<时间戳>.txt         # ArduPilot 合并原备份或 PARM 快照的完整参数文件
├── ap_rollback_<时间戳>.txt       # ArduPilot 独立回滚文件
└── ap_patch_qgc_<时间戳>.txt      # QGroundControl 五列制表符格式修改文件
```

---

## 支持生态与机型覆盖

### 内置 11 类原型目录

| 原型 ID | 涵盖类型 | 内置代表型号数 | 默认生态 |
| --- | --- | :---: | --- |
| `whoop_65_85` | 65–85 mm 室内小圈机（1S–2S） | 8 | Betaflight |
| `cinewhoop_ducted` | 1.6–3.5 寸涵道拍摄机（正置 / 倒置 Pusher，2S–6S） | 10 | Betaflight |
| `freestyle_micro_3inch` | 2.5–3.5 寸牙签与轻量花飞（2S–4S） | 5 | Betaflight |
| `longrange_4inch` | 4 寸 Sub250 轻远航（4S） | 4 | Betaflight |
| `freestyle_5inch` | 5 寸花飞（True-X / Wide-X / Deadcat，4S–6S） | 9 | Betaflight |
| `racing_5inch` | 5 寸高刚性竞速机（6S） | 4 | Betaflight |
| `longrange_6_7inch` | 6–7 寸远航与山脊冲浪（LiPo / Li-Ion） | 5 | Betaflight |
| `cinelifter_heavy` | 8–10 寸+ 大桨及 X8 共轴重载电影机 | 2 | Betaflight |
| `ap_multirotor` | ArduCopter 行业、测绘与大载重多旋翼 | 2 | ArduPilot |
| `ap_fixedwing` | ArduPlane 固定翼与垂起 VTOL | 2 | ArduPilot |
| `dji_closed_fpv` | DJI Avata / Avata 2 / DJI FPV / Neo 闭源整机 | 7 | 闭源隔离（只读） |

详细检索规则、别名匹配优先级及自定义机型导入方法见 [CRAFTS.md](CRAFTS.md)。

### 日志格式与分析范围

| 日志格式 | 支持的解析与指标 | 使用边界 |
| --- | --- | --- |
| **Betaflight** `.bbl` / `.bfl` / `.txt` / `.log` | 多段识别、头部配置提取、高分辨率角速度缩放、三轴跟踪 RMS/峰值、滤前/滤后陀螺仪与 D 项频谱、悬停与四轴均衡、电芯压降、洗桨/回弹窗、孤立森林离群窗 | 需官方 `blackbox_decode`；4.3 只读，改参仅开放经版本与备份核对的 4.4 / 4.5 / 2025.12 正式版 |
| **Betaflight CSV** | 纯标准库统计、FFT 频谱峰值、串数与压降、悬停与电机均衡、洗桨/回弹候选窗 | 时间列须明确单位或通过 `--csv-time-unit us\|ms\|s` 指定，不靠采样率猜测 |
| **ArduPilot DataFlash** `.BIN` | 识别 Copter / Plane、按解锁事件分段、`PARM` 快照、`VIBE` 与 `Clip` 削波、`RATE`/`ATT`/`PIDR`/`PIDP`/`PIDY`、`RCOU`、`BAT`、`ISBH/ISBD` IMU 批次 | 需安装 `pymavlink`；改参限定已核验的 Copter / Plane 4.4–4.6 子集，暂不解析 `.tlog`，QuadPlane 垂起过渡未分离前只读 |
| **INAV** `.bbl` / `.bfl` / `.txt` / `.log` | 独立 `inav_blackbox_decode` 解码、头索引、`axisRate`/`gyroADC` 跟踪、模式与舵机统计 | 独立生态隔离，不复用 Betaflight 诊断与改参规则 |

---

## 安全门禁与数据边界

1. **三色门禁机制**：
   - `HARDWARE_STOP`（红灯）：存在电机发烫、失步、失控、削波增长、高振动（P95 ≥ 30 m/s²）或动力持续触顶等风险时，**强制锁定改参**，优先停飞排查机械与供电。
   - `DIAGNOSTIC_ONLY`（黄灯）：缺少有效连续日志、配置备份不匹配、品牌/电压/构型冲突、或命中闭源/只读生态时，仅输出诊断报告与排障清单。
   - 放行（绿灯）：需同时满足版本、备份、日志证据与单步幅校验；默认保守模式每轮最多放行一项修改，且 `--allow-hardware-params` 仅在具备实物磁极数核对与双向 DShot 证据时开放 `motor_poles` 复核。
2. **隐私与仓库卫生**：
   - 原始飞行日志（`.bbl`/`.bfl`/`.BIN`）、GPS 轨迹（`.gpx`）、SQLite 数据库（`data/`）、本地报告（`reports/`、`out/`）、私有笔记（`private/`）、下载/编译的上游工具（`.tools/`）及密钥配置文件（`config.toml`、`llm_settings.json`、`.env*`）均已在 `.gitignore` 中忽略，**切勿提交到公开或私有 Git 仓库**。
   - Blackbox 解码产生的临时 CSV 与 GPS 附带文件仅在系统私有临时目录处理并在结束后自动清理。

---

## 桌面工作站、批量分析与复飞历史

除 `diagnose` 单机诊断外，仓库保留完整的批量分析、桌面界面与多轮复飞追踪能力：

```powershell
# 启动 Windows 图形化工作站（或本地打包后的 FlightReview.exe）
python FlightReview.pyw

# 批量自动分析（支持 BF / INAV / AP，生成离线 HTML/JSON 报告与异常片段）
python flightlog.py auto --provider offline --fleet QUAD01 .\flight.bbl
python flightlog.py auto --provider offline --compare --fleet QUAD01 .\before.bin .\after.bin

# 案例库与个人知识库管理
python flightlog.py index private/logs
python flightlog.py history-import tests/fixtures/history.jsonl
python flightlog.py history 悬停
python flightlog.py overview reports/history.html
python flightlog.py kb-add my.note "测试笔记" private/note.md --firmware bf --firmware-range 4.5.x
python flightlog.py kb-search "洗桨" --firmware bf
```

---

## 仓库结构与文档导航

```text
ai-flight-log-analysis-db/
├── flightlog.py            # 主命令行入口（22 个子命令）
├── FlightReview.pyw        # Windows 桌面工作站入口
├── flightdiag/             # 阶段 A–D 核心包（识别、配置、联网、日志指标、模型协议、校验门禁、导出）
├── knowledge/              # 机型原型、58 款市售目录（crafts/）、BF/AP/INAV 调参知识库与 AP 核心字典
├── tests/                  # 160 项单元测试与端到端验收测试（含合成样例）
├── CRAFTS.md               # 离线机型库、别名识别与自有机型录入指南
├── DIAGNOSE.md             # 单机诊断、API/搜索配置、日志指标与安全导出完整说明
└── SOURCES.md              # 上游解析器锁定版本、官方参考与核验依据
```

---

## 解码器构建、打包与回归测试

### 构建官方 Blackbox 解码器

- **Linux / macOS**：`bash install-parsers.sh`（Betaflight）或 `bash install-parsers.sh --inav`（INAV）。
- **Windows x64（Python 3.11）**：

```powershell
python -m pip install --target .tools/runtime numpy==2.2.6 pymavlink==2.4.50
python -m pip install --target .tools/compiler ziglang==0.13.0
python build_bf.py
python build_inav.py
# 可选：本地打包单文件 FlightReview.exe（未签名，仅本地自用）
python -m pip install --target .tools/packaging pyinstaller==6.16.0
./package_windows.ps1
```

### 运行全量单元测试

```powershell
$env:PYTHONUTF8 = "1"
# 如本机已编译官方解码器，可指定路径以运行真实解码集成测试：
# $env:FLIGHTLOG_TEST_DECODER = (Resolve-Path .tools/blackbox_decode.exe).Path
python -m unittest discover -s tests -v
```

---

## 免责声明

本项目不是飞行安全认证工具，亦不保证任何诊断建议或参数调整在实机上必然带来正向改善。所有改参操作前请务必**断电卸桨、完整备份原配置、人工逐项核对固件版本与物理状态**，并在合规空旷场地进行低风险复飞与温升复查。
