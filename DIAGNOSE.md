# 单机诊断与安全导出

在仓库根目录使用 Python 3.11 或更高版本。Windows 可将下列 `python3` 换为 `python`。新功能由 `flightlog.py diagnose` 提供，原有工作站、批量分析和案例库仍保留。

## 从本地开始

~~~sh
python3 flightlog.py diagnose --offline --craft "翼飞暗影5" --problem "低油门洗桨，急停回弹" --out reports
python3 flightlog.py diagnose --offline --craft "BF 5寸4S花飞" --log tests/fixtures/bf-demo.csv --out reports
python3 flightlog.py diagnose --offline --craft "5寸6S死猫花飞挂GoPro11" --problem "电机发烫" --log flight.bbl --config diff.txt --segment 1 --out reports
python3 flightlog.py diagnose --offline --craft "DJI Avata 2" --problem "振动"
~~~

- 只有名称和问题时也能查本地目录及知识库。市售目录按原型拆分在 `knowledge/crafts/`，详见[离线机型库](CRAFTS.md)。名称及规格是检索线索，不能确认具体出厂批次。目录外的 DIY 飞机按构型、桨径、用途、KV、载荷等识别。可用 `--firmware bf|ap|inav|dji` 补充。DJI 图传与闭源整机分开处理。
- 典型共振搜索窗沿用本地原型库 `knowledge/airframe_models.json`。悬停比例是宽松的经验估计，挂载会调整范围。二者均不直接决定参数。声明与已知规格、日志、电压或配置冲突时仅诊断。举例而言，[Pavo20 Pro 厂商资料](https://betafpv.com/products/pavo20-pro-brushless-whoop-quadcopter)的桨径与“3 寸”描述不同。
- 使用 `--out-dir ./out` 直接写入指定目录。旧选项 `--out` 会在指定目录下新建独立子目录，保留 `report.md`、`report.json`。未指定时写入 `reports/`。重定向标准输出得到 JSON，交互终端还会列出通过审核的 BF 命令块。数据库默认位于 `data/flightlog.sqlite3`，可在子命令前传 `--db PATH`。有日志时 `diagnostic_runs` 记录日志摘要、段号、固件版本、目录名、门禁和批准参数名。

## 阶段 C 的日志实测与配置基准

~~~sh
python3 flightlog.py analyze tests/fixtures/bf-demo.csv --craft "5寸6S花飞"
python3 flightlog.py analyze flight.bbl --segment 1 --craft "BF 5寸4S" --config diff.txt
python3 flightlog.py analyze copter.BIN --craft "AP 10寸四轴" --config backup.param
python3 flightlog.py diagnose --offline --craft "AP 四轴10寸载重机" --problem "悬停Z轴震动大" --log copter.BIN --out reports
~~~

`analyze` 只读，输出 JSON 并把测量存入案例库。同一份日志可多次换用机型声明和备份，当前比较结果仅随本次输出返回。`diagnose` 可以单独读取备份，配置摘要见 `backup.settings`。BF 通过最后恢复的 profile 选择活动组。AP 接受两列文本或 QGC 五列文本，机载 PARM 与备份中重叠的参数冲突时禁止改参。未提供备份时，AP 可用日志内的调参快照作为旧值，也会按可读取的 PARM 生成合并版供比较。缺少有效日志时仅诊断。

### Betaflight · bf-log-triage@2

- CSV 时间单位需明确，缺失时传 `--csv-time-unit us|ms|s`。BBL/BFL 需要官方 `blackbox_decode`，可传 `--decoder`。INAV 使用专用 `--inav-decoder`。BF 角速度跟踪需要明确单位或已核实的固件和高分辨率倍率。缺列则跳过相应指标。机名与完整固件头仅在本机命令行 JSON 的 `header` 中展示，分享终端输出前要脱敏。
- `metrics.spectrum` 按轴优先读取滤前陀螺仪，缺失时使用滤后值。标准库 FFT 在最多 24 个连续采样窗上加 Hann 窗并平均功率，每窗最多 2048 点。列出 15 Hz 至奈奎斯特频率以内的最多五个局部峰，标记品类参考带、相对强度和最强窗口的起点。频带重合不能单独确定振动源。
- `estimated_cells` 仅依据最大有效包电压估计 1–12S，优先考虑每芯 3.7–4.4 V 的候选，没有候选时放宽至 3.3–4.4 V，多解时留空。局部日志、锂离子电池和电压标定都可能导致误判。低负载和高负载分别取油门 10% 至低于 35% 和至少 65% 的电压中位数，差值包含电池放电趋势。单芯分母见 `cells_for_sag`。电压明显冲突时，需先核对真实串数与标定。
- `hover_pct` 取三轴低指令、小误差、稳定油门窗口的中位数，并与本地机型基线对照。`quad_balance` 优先统计这些窗口的电机均值，无合适窗口时注明全段统计。电机编号从 1 开始，触顶比例按全段完整四轴数据计算，须有明确百分比单位或日志头上限。均值偏差也可能来自重心或构型。
- `wash_windows` 标记低油门低指令时的高误差窗，`bounce_windows` 标记快速回中后 200 ms 内的反向误差。时间相对首个有效样本，每类最多展示 12 个候选。复核时结合动作、视频和电机输出，不能据此直接调增益。

### ArduPilot · ap-log-triage@1

使用 `python3 -m pip install -r requirements.txt` 安装 NumPy 和可选的 pymavlink。缺依赖时 BF 标准库分析仍可用。BIN 必须具有 DataFlash FMT 头。按 [ArduPilot 日志字段定义](https://ardupilot.org/copter/docs/logmessages.html) 分开记录 RATE 的度/秒误差与 PIDR、PIDP、PIDY 的原生单位误差。单轴缺失时保留其余轴的 RMS 和峰值。

- `parameters` 保留调参相关数值白名单中最后一次 PARM 值，`changed_in_flight` 单列有变化的参数。该快照不能替代完整备份。
- `vibration` 按 IMU 列出 XYZ 均值、P95、峰值和超过 30 m/s² 的轴。结合 [ArduPilot 振动检查指引](https://ardupilot.org/copter/docs/common-measuring-vibration.html) 复核。`clipping` 兼容 Clip 和 Clip0/1/2，区分初值、末值、正增量与计数回退。
- `outputs` 按通道列出 RCOU 统计。只有已映射为电机的通道参与均衡比较，有明确上下限才计算触顶率。BAT 按电池实例记录电压跨度、峰值电流、低高电流分组压降。Copter 仅在确认解锁、BAT 与 CTUN 相差不超过 200 ms、输出接近悬停参考且至少有五个合格电流样本时估计悬停电流。有爬升率时还需排除明显升降。缺测时不填零。

## 权威源、搜索与模型

### 初始化本地配置

~~~sh
python3 flightlog.py config init
python3 flightlog.py config check
~~~

模板路径为 `~/.flightlog/config.toml`。重复初始化保留原文件。检查命令不打开数据库或连接外部服务，仅显示配置状态、服务类别与超时，不会输出密钥、模型 ID 或端点原文。不要将密钥写入命令行参数、笔记、描述或仓库。

下面是通过本机 Ollama 的 OpenAI 兼容接口分析的示例。模型名应换成本地实际安装的 ID。

~~~toml
online = false

[llm]
base_url = "http://127.0.0.1:11434/v1"
api_key = ""
model = "qwen3:8b"
timeout = 15

[search]
provider = "none"
api_key = ""
searxng_url = ""
~~~

| 环境变量 | TOML 字段 | 用途 |
| --- | --- | --- |
| FLIGHTLOG_LLM_BASE_URL | llm.base_url | OpenAI 兼容接口根地址，可含 /v1 或完整 /chat/completions |
| FLIGHTLOG_LLM_API_KEY | llm.api_key | 对应模型服务的凭据，本机无鉴权服务可留空 |
| FLIGHTLOG_LLM_MODEL | llm.model | 模型 ID |
| FLIGHTLOG_LLM_TIMEOUT | llm.timeout | 每次请求超时，默认 15 秒，可设 1–300 秒 |
| FLIGHTLOG_SEARCH_PROVIDER | search.provider | tavily、serper、brave、searxng 或 none |
| FLIGHTLOG_SEARCH_API_KEY | search.api_key | 搜索服务凭据，独立于模型密钥 |
| FLIGHTLOG_SEARXNG_URL | search.searxng_url | SearXNG 实例根地址或 /search 端点，需启用 JSON |

环境变量优先，保留旧版顶层字段及 FLIGHTLOG_BASE_URL、FLIGHTLOG_API_KEY、FLIGHTLOG_MODEL、FLIGHTLOG_SEARCH_KEY。切换服务地址或搜索厂商时请同时配置对应密钥，环境覆盖地址时不会复用另一地址绑定的文件凭据。外部端点须通过 HTTPS 验证，仅回环地址允许 HTTP。URL 禁止账户、查询串及片段。

### 手动同步公开资料

~~~sh
python3 flightlog.py sync-specs
python3 flightlog.py sync-specs --vehicle ArduCopter --vehicle ArduPlane --vehicle Rover
python3 flightlog.py sync-specs --bf-version 4.5.3 --craft "BF 5寸6S花飞"
python3 flightlog.py sync-specs --bf-version 2025.12 --craft "5寸竞速" --offline
~~~

`sync-specs` 是显式同步命令，默认只连接官方源，既不调用搜索也不调用模型。无筛选时同步三个 AP 字典及整个 BF 预设索引。传 `--craft` 后按本地识别结果选择参考文件，不上传机型描述。可用 `--refresh` 忽略现有缓存，或用 `--offline` 仅读缓存和内置精简字典。

- [BF 预设库](https://github.com/betaflight/firmware-presets/tree/master/presets)递归检索 4.4、4.5 和 2025.12 的 TUNE、FILTERS。依据文件名中的尺寸、用途等线索筛选并检查版本和分类。每类最多提取一个文件的前十条白名单参考设置，保留上游状态与链接。未展开依赖和可选分支。社区或实验预设仅供比较，`reference_cli` 不进入可执行文件。
- AP 分载具读取 [ArduCopter](https://autotest.ardupilot.org/Parameters/ArduCopter/apm.pdef.json)、[ArduPlane](https://autotest.ardupilot.org/Parameters/ArduPlane/apm.pdef.json) 和 [Rover](https://autotest.ardupilot.org/Parameters/Rover/apm.pdef.json) 当前官方字典。没有有效缓存且无法获取时，改用 [内置精简字典](knowledge/ap_core.json)辅助解释，标为 `builtin` 和 `reference_only`，不能据此放行修改。Rover 仅支持资料查询和只读诊断。历史飞行固件仍需比对机载 PARM。
- SQLite `web_cache` 存储来源类型、查询标识的散列、结构化资料及 UTC 时间。官方元数据有效期 24 小时，搜索有效期 7 天。兼容读取未过期的旧版 `public_cache`。旧 `auto` 入口只读取 AP 缓存。

### 诊断时自动检索

~~~sh
python3 flightlog.py diagnose --online --provider offline --craft "AP 四轴10寸载重机" --problem "悬停Z轴振动大、定点漂移" --log flight.BIN --config before.param --out reports
python3 flightlog.py diagnose --online --craft "BF 5寸竞速2050KV" --firmware-version 4.5.3 --problem "急停回弹" --search --out reports
python3 flightlog.py diagnose --online --provider deepseek --ai-model deepseek-chat --craft "翼飞暗影5" --log flight.bfl --config diff.txt --problem "异响" --out reports
~~~

- `diagnose` 默认离线。`--online` 或配置中的 `online = true` 开启联网，`--offline` 优先级最高。`--provider offline` 只关闭模型，`search.provider = "none"` 关闭搜索。仅使用本机模型时也要开启接口调用，此时可能同时访问公开官方源。
- 未命中整机、输入具体问题、识别到症状或传入 `--search` 时，按配置选择 [Tavily](https://docs.tavily.com/documentation/api-reference/endpoint/search)、[Serper](https://serper.dev/)、[Brave](https://api-dashboard.search.brave.com/documentation/services/web-search) 或 [SearXNG](https://docs.searxng.org/dev/search_api.html)。搜索会发送型号或机型描述前 100 字、问题前 100 字、生态与中英文关键词。最多保留五条标题、摘要和去掉查询串的链接，不自动打开结果网页。
- 模型可读取问题前 500 字、机型档案、内置知识、个人笔记主题、检索结果、数值测量与筛选过的配置。请勿在自由文本中填写地点或身份信息。可通过 `--provider` 使用已有工作站档案和厂商环境变量。需要只读时加 `--readonly-ai`。
- 模型客户端使用 Python 标准库。优先请求 [JSON Schema 结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs)，网关返回 400 或 422 时依次尝试 JSON 模式和仅提示约束。瞬时网络错误、429 或服务端错误会有限重试。所有响应均经过相同的本地字段、原因、引用和参数校验。模型输出格式错误时允许一次重答，仍失败则保留本地报告。

## 阶段 D 的诊断与导出

~~~sh
python3 flightlog.py diagnose --craft "5寸6S死猫花飞挂狗11" --firmware bf --firmware-version 4.5.3 --issue "低油门洗桨严重、急停回弹、电机微烫" --log flight.bbl --config my_diff_all.txt --online --out-dir ./out
python3 flightlog.py diagnose --craft "翼飞Pavo20 Pro" --firmware bf --firmware-version 4.5.2 --issue "室内慢飞下降晃动严重" --online
python3 flightlog.py diagnose --craft "7寸远航四轴" --firmware ap --vehicle copter --issue "悬停Z轴震动偏高且定点轻微画圈" --log 00000012.BIN --config current.param --online --out-dir ./out
~~~

`--issue` 与 `--problem` 等价。`--vehicle` 接受 copter、plane、rover 及其官方名称。可将 `--online` 换为 `--offline`。第一例中的电机微烫触发停飞检查。第二例只给排障步骤，并提示机型目录中的品牌出入。第三例需先核实控制器、振动与削波，画圈本身不足以支持改 PID。

每次生成 `report_<时间戳>.md` 和 JSON。报告按实测、资料先验及待验证假设组织，列出原值、物理影响、回滚、拦截原因和首飞复录步骤。修改文件与报告共享时间戳。连续运行时，按本次 JSON 的 `files` 读取文件，勿用旧文件判断本次门禁结果。

### 模型协议与本地复核

- [严格 JSON 协议](flightdiag/llm.py)要求 `craft_summary`、`consistency_checks`、`root_cause_analysis`、`hardware_checks_first`、`parameter_changes` 和 `verification_plan`。模型只能选取当前上下文中的证据编号。实测与先验引用错位、重复键、结构不符会触发重试，仍不合格则保留本地诊断。
- 每项必须含 `param`、`old_value`、`new_value`、`unit`、`reason`、`expected_effect`、`risk_level`、`rollback_hint`，并注明固件、配置组、阶段、原因编号和证据引用。模型文本不进入脚本。实际改动和解释由本地验证器重建。`rejected_changes` 提供被拦截项及原因。
- [BF 名称字典](flightdiag/bf_rules.py)按 [4.4.3](https://github.com/betaflight/betaflight/blob/4.4.3/src/main/cli/settings.c)、[4.5.3](https://github.com/betaflight/betaflight/blob/4.5.3/src/main/cli/settings.c) 和 [2025.12.1](https://github.com/betaflight/betaflight/blob/2025.12.1/src/main/cli/settings.c) 分组，覆盖 PID、简化滑块、滤波、动态陷波、RPM、积分释放、反重力、前馈与 Blackbox 调试。实际可导出的子集还要求日志与活动配置备份可交叉验证。构建选项不明、联动关系未验证的项保留人工复核。
- 默认 `conservative` 单次只放行一项。D 或主倍率增幅超过 10% 或 5 个单位即拒绝，其他增益还受原有步长和上下限约束。简化 PID 开启或状态不明时不手改 PID，不自动关闭滑块。主倍率只检查范围和联动，不从未知滑块状态生成改值。
- 默认拦截底盘项。`--allow-hardware-params` 仅开放可核对的 `motor_poles` 复核。必须已按实物确认并在机型描述写明唯一磁极数，例如“14磁极”，且日志和备份原值相同、有双向 DShot 记录。未核实的陀螺仪方向、串口、资源映射与失控保护仍需在实机核对。
- AP 字典按载具独立缓存。核对 Type（如提供）、数值、Range、枚举、位掩码、ReadOnly 与 QGC 类型。当前官方字典可能与旧版本存在差异，缺少同机原值和适用版本证据时不会生成补丁。

## 如何阅读导出结果

- `HARDWARE_STOP` 要先停飞排查。发烫、失控、削波增长等不会生成修改。`DIAGNOSTIC_ONLY` 表示缺证据、生态或配置未通过等。即使门禁开放，也要有通过逐项校验的提案才有 TXT。每轮最多放行一项。程序不连接或写入飞控。
- BF 需足够的稳定窗口、日志头、同板同版本的 `diff all` 或 `dump all`、活动 profile 恢复行、明确关闭简化 PID 的证据。稀疏 diff 缺失的参数不能成为改值目标。按 [Betaflight CLI 参考](https://github.com/betaflight/betaflight.com/blob/master/docs/wiki/guides/current/Cli.md) 区分旧版 d_min 和新版 d_max。修改与回滚分别在 `bf_tune_*.cli.txt`、`bf_rollback_*.cli.txt`。两块均默认以注释 `# save` 结束，核对读回值后再手动保存。传 `--include-save` 才启用末尾的 `save`。切勿一起粘贴。
- AP 仅开放已核验的 Copter 和 Plane 4.4–4.6 正式版控制器子集。需要同机 PARM、解锁段、振动、削波及跟踪记录。可选 `--initial` 只用于 Copter 首次配置的窄范围低通复核。核对官方存在性、Range、Values、Bitmask、ReadOnly、RebootRequired。其他校验均通过且官方标记需重启的项在报告和文件中提醒卸桨重启并读回。未分离过渡阶段的 QuadPlane 只读。
- [Mission Planner](https://github.com/ArduPilot/MissionPlanner/blob/master/ExtLibs/Utilities/ParamFile.cs) 使用逗号两列的 `ap_patch_*.txt` 与 `ap_rollback_*.txt`，有备份或 PARM 时另存 `ap_merged_*.txt`。优先使用用户备份。仅有 BIN 时，合并版使用本段记录的可导出数值 PARM，过滤敏感字段，未记录的参数无法补齐。扩展快照只用于本地合并，模型与案例库仅接收调参白名单。合并版按解析出的全部参数重建，保留未改项原数值，不保留原注释。请优先预览增量差异。拒绝重复、混合、无法完整解析的备份。
- [QGroundControl](https://github.com/mavlink/qgroundcontrol/blob/master/src/FactSystem/ParameterManager.cc) 使用文件名含 `_qgc_` 的五列制表符版本。默认系统号 1，可指定 `--sysid`，组件为 1。QGC 备份沿用原系统号和参数类型，此时才额外生成 QGC 合并版。普通两列备份没有完整类型信息。两种格式的修改都附带独立 # 注释。导入前确认固件、系统号、组件号、单位和新旧值，保留原始备份。
- 检查报告末尾的卸桨、温升和复飞记录清单。所有步长与门禁都是保守的软件筛选，实际飞行安全仍需现场确认。

## 验证

~~~powershell
$env:PYTHONUTF8 = "1"
$env:FLIGHTLOG_TEST_DECODER = (Resolve-Path .tools/blackbox_decode.exe).Path
python -m unittest discover -s tests -v
~~~

未指定解码器时跳过相关集成测试。测试使用合成帧、本机回环 HTTP 和模拟外部数据，无需付费 API。
