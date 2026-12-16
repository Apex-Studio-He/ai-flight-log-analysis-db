# AI Flight Log Analysis DB

用于民用航模、FPV 竞速和试飞复盘的本地软件。v0.6.0 支持 Betaflight、INAV、ArduPilot Copter、Plane 与 QuadPlane。自动分析包含信号测量、孤立森林异常检测和同版本案例检索。默认离线运行。支持可选的本机模型与云端模型。程序不连接飞控，也不会写入参数。

## 0.6 工作站

### 新增的分析入口

- 统一使用 auto 或 EXE 的 --batch。按段头分发 BF、INAV 和 AP。两个 Blackbox 解码器独立打包。INAV 7/8 接受 TXT、BBL、BFL、LOG，--inav-decoder 可覆盖专用工具路径，请使用明确可信的 inav_blackbox_decode.exe。BF 4.3 只读，缺少新高分辨率标志时采用旧版原始角速度。
- INAV 按 axisRate 与 gyroADC 测量跟踪，缺目标时只评估已确认单位的信号。模式为 BOX 标志与 navState 联合参考，导航段保留全段统计但不允许调参。舵机相对 1500 µs 及名义 1000–2000 µs 统计，须另查输出映射、实际中点和限位。MC 的 CD 和 FW 的 FF 分开处理。只在 dump all 恢复的 1 起算配置组和混控组、板型、版本、四项记录、构型与 EZ 状态相符时评估候选。INAV VTOL 只读。
- AP 总览保留地面数据，已解锁时段另列，并按最长可观察区间提取动态响应。缺解锁起点时明确显示全段。25–100 Hz 的 RATE 用目标对实测互相关估算 0–300 ms 滞后，100 Hz 及以上尝试阶跃估算，激励不足留空。整段 PID 和 IMU 批次按各自来源展示。滤前滤后只比较同传感器、轴和共同频带，无法分离单个陷波器的因果贡献。动态跟踪连续性采用正值率至少 90%、时段覆盖至少 80%、最大间隔不超过 1 秒的工程筛选。
- 机队名称可选。建议每台飞机单独一个编号。时间线保存到当前 SQLite，按分析顺序比较历史，最多将 3 次同机同版本的数值差异及当前差值用于对话，不发送机队名称或本地笔记全文。未匹配工况时不据此判断改参有效。
- 教练窗口支持自然语言追问和快捷提问，流式按已检查的语句显示。提取草案需再次请求结构化结果并交给本地校验。红灯后已导出的历史草案一律作废，请更新主界面症状重新分析。无法凭程序确认飞机可安全起飞。

~~~powershell
python flightlog.py auto --provider offline --fleet LR07 --craft "INAV 7寸远航 6S" .\LOG00001.TXT
python flightlog.py auto --provider offline --compare --fleet QUAD01 .\before.bin .\after.bin
~~~

### 模型与安全设置

- 双击 EXE，首次启动离线。切换厂商后在 API 设置中输入模型 ID 和密钥，点击测试再保存。各厂商独立保存。旧版单档案在下次保存时迁移。切换并保存离线模式不会删除已保存的密钥。模型列表是预设示例，实际可用性以账户为准。模型拉取只读首个响应页，不能拉取时可手填。
- 支持 OpenAI 兼容、Claude Messages、Gemini 原生、Ollama 原生。LM Studio 可改为 vLLM 的地址。自定义云端接口要求 HTTPS，仅回环地址允许 HTTP。设置代理或使用 HTTPS_PROXY。仅向信任的服务提供密钥。不要将密钥写入 URL、模型名、机型、笔记、文件名或追问。
- data/llm_settings.json 使用当前 Windows 用户的 DPAPI 保护密钥、自定义请求头和代理。环境变量 FLIGHTREVIEW_OPENAI_API_KEY、FLIGHTREVIEW_DEEPSEEK_API_KEY 等可以覆盖默认地址的凭据。自定义接口用 FLIGHTREVIEW_CUSTOM_API_KEY。仅 Windows 允许持久化含密钥的配置。
- 选择在线模式后，每段日志可能产生独立 API 费用。自动分析发送白名单测量、分类症状、匹配的内置知识、数值对比和核验参数。个人知识仅发送固定词表命中的主题。对话另发送你主动提交的问题和最近几轮摘要，常见路径和坐标会被拦截，无法保证自由文本匿名。未启用上传原始日志、数据库、完整配置或个人笔记的功能。
- 模型拒答、两次 JSON 不合规或网络失败均保留离线结果。结构化报告生成时仅显示接收进度，校验完成后展示证据和诊断，不显示或持久化模型的内部思考文本。模型自评置信度未校准，无法自动保证每条文字引用属实。
- 红灯锁定改参，已启用的在线模型仍可做停飞故障复盘。黄灯允许诊断，不能生成改参脚本。在线模式默认只读。即使取消只读也要通过版本、备份、信号和硬件检查，限定在原有构型范围内。绿色只代表通过本地检查。BF 4.4/4.5 和 2025.12/2026.6 分开验证。未核验的版本与传统直升机只读。AP 固定翼仅核验 RLL_RATE、PTCH_RATE 和陀螺低通，QuadPlane 仅核验垂起侧 Q_A_RAT 的横滚和俯仰。
- 白名单限 BF 横滚和俯仰的 PID、动态 D、前馈、二级静态低通、动态陷波个数，AP Copter 三轴速率增益与 FLTD/FLTT、INS_GYRO_FILTER、部分第一组陷波参数。增益单步同时限制 15% 和 8 个单位，截止频率变化不超过 20%，陷波个数 1–4 且只变动 1。模型建议只认结构化字段。每次只选择一个方案，不可叠加不同轮次。复飞前先由有经验的人员确认风险。
- 模型与知识库可导入 UTF-8 Markdown、TXT、JSON 对象或数组，单文件最大 256 KiB。JSON 示例见 knowledge/bf_tuning_kb.json 和 knowledge/airframe_models.json，使用自己的唯一 ID。个人资料参与检索，不覆盖内置安全规则。内置 17 类档案、65 条专题条目和 9 条症状路径。分析频带用于检索。没有可靠实测的机型保留计算方法和未确认状态，不提供虚构的通用 P:D 或安全下限。
- 阶跃估算优先对齐两次及以上独立指令变化。否则采用连续激励片段的正则化频域估计，对奇偶窗口交叉检查。受指令带宽、平滑和动作耦合影响，报告中的 10% 延迟包含闭环响应，不等同滤波群延迟。固定峰和谐波仅作线索，电机均衡比较采用低指令窗，不代表实际平飞推力。AP 解锁区间为事件摘要，传感器统计仍是全段，动态陷波缺少同步信息时不判断覆盖率。

### 命令行示例

~~~powershell
.\FlightReview.exe --batch --provider offline --craft "BF 5寸花飞 6S 杂音" .\flight.bbl
python flightlog.py auto --provider deepseek --ai-model deepseek-chat --ai-mode expert --readonly-ai .\flight.bbl
python flightlog.py kb-add .\my_knowledge.json
python -m unittest discover -s tests -v
~~~

--ai-mode 可选 quick、expert、compare。复飞比对同时指定 --compare 和按先后排列的两份日志。不指定厂商时读取已保存的配置。旧参数 --model 仅用于原有本机 Ollama 摘要。

## 使用顺序

1. 输入机型、桨径、用途和现象。可以先不选日志，点“生成查询 CLI”。输入“BF 3.5寸圈圈机 6S 1960KV 420g 滚转杂音”或“AP 轴距1050mm 24寸四轴 12S 悬停振动”。程序用本地规则识别描述。先核对识别结果，毫米轴距与翼展不会直接当成桨径。
2. BF 在 Betaflight CLI 中执行查询，保留完整 dump all 输出，包含版本、board_name、配置组和末尾恢复行。AP 在 MAVProxy 里查询并用 param save 保存一份新备份，防止覆盖已有同名文件。两者不要混用。配置文件不得包含后来拼接的其他机体或其他配置。
3. 选择单个日志、同一架飞机同一状态的配置文本，再开始分析。无备份也能查看信号、频谱、故障时间和查询命令。按日志顺序生成编号的查询文件，只有满足条件时才有独立试调、回退文件。
4. 修改前拆桨、保持未解锁，检查配置组、机型、参数原值和版本，另存备份。默认试调每轮一个参数，进阶模式上限三个同组参数，需要人工判断。没有证据证明任何建议必然改善。异常上冲、过热、碰撞、削波等优先检查原因。BF 的 save 会保存并重启，AP 的 param set 会直接生效。
5. 对比同机两份单段日志，先选旧日志再选新日志，必要时点“交换顺序”。勾选“同机复飞对比”。配置备份只用于第二份。改动过多时不归因，窗口不足时只核对有记录的参数。检查复飞实际参数和反馈，表现恶化时放弃方案，恢复确认过的原值。

### 命令行入口

    python flightlog.py prepare "AP 垂起固定翼 1800mm 翼展"
    python flightlog.py auto --craft "BF 五寸花飞 6S 回弹" --config private/dump.txt private/test.bbl
    python flightlog.py auto --craft "AP 24寸四轴" --config private/current.param --initial private/test.bin
    python flightlog.py auto --craft "BF 3寸圈圈机" --compare private/before.bbl private/after.bbl

Windows 版也可调用 FlightReview.exe --batch，后接 --craft、--config、--compare、--initial 和文件路径。exe 从自身目录读取相对路径。报告保存在 reports。

### 机型和参数适用范围

- 识别 Whoop、涵道圈圈机、竞速、花飞、航拍、长航程、三/四/六/八轴、传统直升机、固定翼和垂起等描述。识别用途不代表有适用的写入模板。飞机尺寸按用户描述登记，必须确认桨径含义和实际构型。电池、KV、重量用于记录背景，不能直接换算成 PID。
- BF 4.4/4.5 的 d_roll、d_pitch 是峰值，动态基础值用 d_min_*。2025.12 与 2026.6 的基础值用 d_roll、d_pitch，峰值用 d_max_*。自动试调限这些正式版的 2–7 寸四路电机多旋翼，必须能够确认精确版本、板型、选中的 PID 组、原始 PID 和动态 D、关闭简化 PID 模式以及 RPM 相关记录。离线规则只试算一个轴的基础 D 小幅下调，或动态陷波数量 1 到 2。其余保留只读分析。
- AP 多旋翼在首次配置复核模式对照官方参考，5、10、20 寸及以上对应的陀螺仪低通参考分别为 80、40、20 Hz，横滚俯仰的目标和 D 项低通参考为其一半。其他尺寸不插值。仅支持特定 4.4–4.6 正式版 Copter 多旋翼，仅当配置匹配、振动和削波复核通过、其他参考项一致、一个 D 低通比初始参考高不超过 25% 时生成单项对照草案。备份中常没有硬件标识，须人工确认来自同机。已调好的机器不要为了对齐初始值重新配置。
- AP 固定翼核对 RLL_RATE / PTCH_RATE，垂起侧核对 Q_A_RAT。按 PIDR、PIDP、PIQR、PIQP 等可用字段分别统计，并读取 RCOU 和 SERVO 功能号。固定翼 ATT 只比较横滚和俯仰。传统直升机、倾转、固定翼、垂起和未确认构型不提供多旋翼改值模板。这些专用构型的分支经过逻辑或合成测试，尚缺真实样本覆盖。

### 可复核的分析方法

- BF 分离 1 秒低指令窗，三轴目标绝对值最大值的 P95 不超过 40 °/s，归一化油门中位数 10% 至不足 80%，波幅不超过 12 个百分点。剔除时间缺口、输出触顶和起止边界。统计 2–10 Hz 慢摆、60 Hz 至有效频带上限的滤前、滤后和 D 项 RMS。回中要求先有至少 100 °/s 的较大指令，回中 35–380 ms 内检查反向误差。窗口不是地理悬停判据。
- BF 比较仅在双方同油门档各有至少两个有效窗口、频带一致且该轴目标 RMS 差不超过 10 °/s 时计算。异常筛查的门槛属于本软件的启发式条件，未经大规模验证。基础 D 试算要求至少 8 秒有效低指令数据，D 高频中位数至少 4 个原始单位、滤后高频至少 0.4 °/s、跟踪 RMS 低于 8 °/s 等。窄峰方案要求相同轴两个以上峰在至少两档油门、多窗重复出现，并核对陷波范围。模型不能直接输出飞控写入命令。
- AP 按批次头、序列号、倍率和采样率解码可用的陀螺仪 ISBH/ISBD。滤前/滤后批次不一定同步。只使用完整数据，区分不同传感器，不把低速 RATE 当高频陀螺数据。VIBE 与加速度计削波分别报告。暂未接入独立 GYR 原始日志流。复飞对比按 IMU 编号呈现全段振动 P95，不自动判断因果。
- 每份报告附查询和核对依据。tune_sessions 记录标准化机型、参考与本地计划。配置全文、原始描述不写入该表。Ollama 选项会包含标准化机型、指标和限制项，不直接接收配置文件。

## Windows 使用

1. 双击 FlightReview.exe，选择一个或多个日志。也可以把文件拖到程序图标，或选择一个独立日志文件夹。支持中文路径。文件夹将递归扫描，请避免选择含大量无关文件的目录。
2. 点击“开始分析”。默认选择离线本地。若已保存其他模式，请核对当前厂商。使用 Ollama 时请自行确认运行的模型是否依赖云端。
3. 浏览器打开离线报告。按文件名或固件筛选，先核对异常时间点、指令与实测值，再看频段、输出或振动。浏览器只读本地文件。程序同目录的 reports 保存 HTML 和 JSON，data 保存 SQLite 数据库。移动单独的 exe 到新目录会启用另一份本地库。

自动分析对每个文件限制 128 MiB。BF 每段解码输出上限 384 MiB / 200 万行，AP 每个文件限选取的 200 万条消息。仅处理可信来源日志。优先对照同一机体、固件、模式和动作。报告中计时起点和统计区间不能直接当作实际空中时长。

| 格式 | 自动分析内容 | 边界 |
| --- | --- | --- |
| BF .bbl / .bfl / Blackbox .txt 或 .log | 识别多段、配置、三轴目标与实测、低频误差、滤前和滤后陀螺仪、D 项频谱、电机指令、电气转速零值、电压 | 4.3.x 只读。另接受 4.4.x、4.5.x、2025.12.x、2026.6.x、2026.12.x 且有高分辨率标志的记录。具体字段取决于记录配置 |
| AP DataFlash .bin | 识别 Copter / Plane，解析 RATE、ATT、参数、IMU 振动与削波、PID、RCOU、ISBH/ISBD 陀螺仪批次、BAT、ARM、MODE、ERR | 每份 BIN 按一条时间轴统计，未自动拆为不同解锁周期。垂起、转换、巡航尚未自动分段。暂不分析 .tlog |
| BF CSV | 旧 analyze 命令按显式单位计算基础证据 | 无单位不猜测。INAV 原生文件使用 auto 或 analyze --firmware inav，PX4 仅人工历史 |

## 分析方法和验证

- 读 BF 时使用官方 blackbox_decode 的 raw 角速度输出。根据 blackbox_high_resolution 对 gyroADC、gyroUnfilt 和各轴 setpoint 同除以 1 或 10。外部 CSV 不自动套用该倍率。
- 频谱用约 0.4 秒 Hann 窗和 50% 重叠，连续段内按采样间隔插值。超过平均间隔 1.8 倍处断开。展示 10 至不足 60 Hz 的跟踪误差与 60 Hz 至采样频率的 45%（最高 600 Hz）的高频信号，采样不足时不输出频谱。
- 孤立森林在每段内独立拟合。使用至少 16 个有效窗口、64 棵树、固定随机种子，特征包括分轴误差、目标角速度、相邻帧变化和可用的 D 项 RMS。列出最多三个相对罕见片段。分值没有经过故障标注校准。持续异常可能因贯穿全段而不突出，需同时看全段统计。
- 只有同一生态、相同固件版本和目标标识才比较其他文件的三轴 RMS、P95 对数距离。AP 目标标识为机型，BF 为日志中的目标板或芯片标识，不保证同一机体。相似记录用于复核，不能据此移植参数。
- 硬规则单列日志记录的电机上限、低油门指令同时触顶和削波计数增量。用户反馈和历史假设不作为故障标签。复盘时先排查地面片段、回中、大幅打杆、冲击和数据缺失。

## 从源码运行与打包

Windows x64 复现当前 CI 构建请用 Python 3.14.10（含 Tcl/Tk），以下命令从仓库根目录用 PowerShell 运行。依赖只装入项目自己的 `.tools` 目录。两个解码器均从固定上游提交获取源码，核对 Git blob 后编译。

```powershell
python -m pip install --only-binary=:all: --target .tools/runtime numpy==2.5.5 pymavlink==2.4.50
python -m pip install --only-binary=:all: --target .tools/compiler ziglang==0.13.0
python build_bf.py
python build_inav.py
$env:PYTHONPATH = (Resolve-Path .tools/runtime).Path
python FlightReview.pyw
python -m pip install --only-binary=:all: --target .tools/packaging pyinstaller==6.22.3
./package_windows.ps1
```

Linux 可用 `bash install-parsers.sh` 构建 BF 工具。CLI 的 `auto` 命令也能通过 `--decoder` 指定可信的本地工具。安装与下载源码需要网络，离线分析不需要网络。上面的 Windows 脚本只生成未签名的本地候选 EXE，不生成完整的第三方分发材料，也不发布或留存 CI 附件。CI 的离线批处理验证不等于桌面窗口或交互验收。

回归测试：将 `FLIGHTLOG_TEST_DECODER` 指向 BF 解码器的绝对路径。用于跑齐测试的公开 ArduPilot 样本下载命令和 SHA-256 在 [Windows CI 工作流](.github/workflows/windows-verify.yml) 中：

```powershell
$env:FLIGHTLOG_TEST_DECODER = (Resolve-Path .tools/blackbox_decode.exe).Path
python -m unittest discover -s tests -v
```

## 从一份日志到多次复飞

同一机体可有多个待查问题。按问题建案例，按时间记录飞手反馈、参数变化、反证和复飞结果。相同文件可关联多个问题。旧版数据库首次打开会自动升级到 v2，原有报告、知识修订和来源保留。重要数据库建议先备份。

用合成案例试跑，独立测试库不会混入默认库。

    python flightlog.py --db data/demo.sqlite3 history-import tests/fixtures/history.jsonl
    python flightlog.py --db data/demo.sqlite3 history 悬停
    python flightlog.py --db data/demo.sqlite3 overview reports/demo.html

在项目根目录操作自己的库。把日志放到 private/logs，按示例在 private/project.jsonl 中每行写入一个完整案例。overview 只新建文件，更新快照时使用新文件名。

    python flightlog.py index private/logs
    python flightlog.py history-import private/project.jsonl
    python flightlog.py stats
    python flightlog.py history --firmware inav --tag 悬停 --status open
    python flightlog.py history --aircraft demo --all-revisions
    python flightlog.py similar demo.hover
    python flightlog.py compare before.bbl after.bbl --after-segment 2
    python flightlog.py overview reports/history.html

### 数据和核对方法

- **文件和飞行段**　index 递归扫描 .bbl、.bfl、.txt 和 .log，按 SHA-256 去重。每个 Blackbox 段单独保留固件、版本、目标标识和选定的数字参数。段号从 1 开始。无效文件进入 skipped。别名保存原文件名，不保存路径。头部索引不读出坐标、机名和设备序列号。文件数、段数、案例数和解码报告数可能各不相同。
- **机体和案例**　aircraft 是本地机体或待核对分组编号。description 在同一分组内保持一致。不要仅凭板型、文件名判定同机。id 标识一个问题，status 可用 open、partial、pending、resolved。tags 使用统一短词。按录入次序排列 events，每项提供 kind、origin、note。origin 写清反馈日期、图名或出处。
- **证据**　feedback 表示飞手反馈，reported_change 表示自述已改，proposal 表示建议。header 表示人工核对的日志头，必须附 log。chart、prior_analysis、hypothesis、counterevidence、unknown 分别表示图表、既往分析、推测、对照证据和未知项。程序校验引用和生态，文字结论仍由录入人负责。
- **日志引用**　事件可加 `"log":"demo.bbl","segment":1`。同名有歧义时填完整 SHA-256。history 会返回关联文件、版本和同段兼容的分析报告 ID。compare 只列出相同生态与版本的已提取参数差异。未记录的字段不能视作默认值。
- **修订和查询**　同一 ID 的完整案例内容变化时增加修订。原样重复导入不新增。同批出错全部回滚。history 默认只列当前修订，可用 --id、--tag、--offset、--limit 或正文关键词。similar 按同生态内的标签交集数量检索，显示反证和未决项。标签重合只用于找参考案例。
- **规模与隐私**　优先用固件、机体、标签索引缩小范围。正文包含查询会扫描候选文本，HTML 快照会载入全部当前案例。大库应使用分页查询。原始日志、私人 JSONL、SQLite 及离线页面只放在 private、data、reports 等忽略目录内。人工文字和文件名可能含隐私，分享前须复核。

## 原有基础统计命令

需要 Python 3.11+。CSV 分析和 SQLite 不需要 pip。在项目根目录运行：

    python3 flightlog.py init
    python3 flightlog.py analyze tests/fixtures/bf-demo.csv --firmware-version 4.5.3
    python3 flightlog.py cases
    python3 -m unittest discover -s tests -v

换成自己的 CSV 路径就能输出 JSON 报告。时间列必须标注单位，例如 time (us)；如果原导出没写，先核对来源，再明确传 --csv-time-unit us。程序不会用表面采样率猜单位。只有 gyro 和 setpoint 单位相同且明确时才计算差值；电机最大值只是日志里的数，不等于推力或饱和。

analyze 报告包括采样率估计、坏行和跳时、各信号最小与最大值、峰值时刻和同单位的跟踪 RMS。峰值时刻相对于本段首个有效样本。高级频谱和机器学习请用 auto。

## 原始 Betaflight Blackbox

可直接丢入日志，由 [官方 blackbox-tools](https://github.com/betaflight/blackbox-tools) 解码。Linux 需 Git、Make 和 C 编译器构建；其他系统也可用上游发行的兼容工具，通过 --decoder 传本机路径。

    sh install-parsers.sh
    python3 flightlog.py analyze /你的路径/飞行.bbl --decoder ./.tools/betaflight/obj/blackbox_decode --segment 1

一个文件包含多段时，可通过 --segment 指定。解码 CSV 及可能生成的 GPS 附件只留在私有临时目录，结束后自动清理。输入上限 128 MiB，CSV 上限 200 万行。已用官方编译出的解码器跑通合成 BBL，未使用你的真实飞行日志验证所有机型和固件版本。上游链接和版本见 [SOURCES.md](SOURCES.md)。

## 喂自己的资料

    python3 flightlog.py sources
    python3 flightlog.py kb-add bf.p25.notes "P25 测试笔记" private/p25.md --firmware bf --firmware-range 4.5.x
    python3 flightlog.py kb-search "电流" --firmware bf

同一条目 ID 再录入会创建新修订、保留旧内容。数据库保存知识修订、来源和脱敏分析结果；默认 data/flightlog.sqlite3，也可在子命令前用 --db 指定另一个存放位置。建议区分已证实结论与假设，记下固件版本、测试条件和原始证据的位置，不写客户身份或实际飞行坐标。首版知识检索为 SQLite 关键词查询，不是向量检索。

## CLI 输出及数据边界

基础 analyze 命令仍只给查询建议。auto 的试调命令由本地规则单独生成，人工核对后才可使用。原始文件不自动上传。

仓库存源码、无个人资料的合成测试样例、知识结构和上游来源索引。原始日志、数据库、报告、GPS 文件和下载的上游工具默认忽略。私有 GitHub 也不是客户日志备份盘。对外部下载日志，请在隔离环境用可信官方解码器处理。

## 下一步

- Betaflight：按油门、打杆和回中动作划分可对比窗口，增加跨复飞对照。
- ArduPilot：分离同一 BIN 内多次解锁，扩展 Plane 独立字段和基准样本。
- INAV：在现有日志头索引基础上接入独立的帧解码和测试。
- 案例对照：为动作片段补充起止时间、轴、模式、油门区间、指标单位与计算方法，区分量化改善与飞手主观反馈。
- ArduPilot：区分板载 DataFlash .BIN 和地面站 MAVLink .tlog，再按 Copter / Plane / Rover 单独验证。

本项目不是飞行安全认证工具；实机操作需人工核对，并遵循适用的安全流程。
