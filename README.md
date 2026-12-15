# AI Flight Log Analysis DB

用于民用航模、FPV 竞速和试飞复盘的本地软件。v0.3.0 重点支持 Betaflight 和 ArduPilot Copter。自动分析包含信号测量、孤立森林异常检测和同版本案例检索。默认离线运行。可选连接本机 Ollama 生成中文说明。程序不连接飞控，也不会写入参数。

## v0.3.0 功能与架构

- **解析与信号分析**：Betaflight Blackbox 自动分段和解码，ArduPilot Copter DataFlash BIN 批量分析；三轴角速度目标与实测误差、陀螺仪滤前/滤后和 D 项频谱、BF 电机指令及转速异常线索、AP 的 IMU 振动和削波计数。
- **本地复盘**：孤立森林定位相对罕见窗口；SQLite 存历史案例、按标签和特征检索，支持日志去重、同固件版本的已记录参数对比，并输出 HTML 和 JSON。可选本机 Ollama，无模型也可分析。
- **入口**：`FlightReview.pyw` 是 Tk 桌面，`flightlog.py` 是 CLI；二者通过 `auto_analysis.py` 调用 `bf_log.py`、`ap_log.py` 和 `signal_ai.py`。报告由 `review_page.py` 渲染；`recordings.py` 处理文件及分段索引，`history.py` 管理案例和修订。

### SQLite 表结构（v2）

| 数据 | 表或视图 | 用途 |
| --- | --- | --- |
| 来源与知识 | `sources`、`knowledge` | 公开来源与版本化知识条目，从 `knowledge/builtins.json` 初始化 |
| 分析报告 | `cases` | 按文件摘要、日志段、固件版本和规则去重 |
| 日志及分段 | `recordings`、`aliases`、`segments` | SHA-256、文件别名、分段和选定参数 |
| 复飞案例 | `aircraft`、`investigations`、`symptoms`、`events`、`current_history` | 机体、修订、症状、证据和最新修订查询；扩展结构见 `history.sql` |

用 `python flightlog.py init` 初始化新库；不需要另行下载数据库。默认库和生成的报告只放在本地。仓库只提供脱敏合成样例。

## Windows 使用

1. 下载可用的 Windows 发布附件，或按下文从源码本地构建。双击 FlightReview.exe，选择一个或多个日志。也可以把文件拖到程序图标，或选择一个独立日志文件夹。支持中文路径。文件夹将递归扫描，请避免选择含大量无关文件的目录。
2. 点击“开始分析”。模型栏留空就能运行。使用已有的本地 Ollama 模型时才需填写模型名。此选项会把选取的数值摘要发送到 127.0.0.1:11434，要求用户自行确保服务和模型在本地运行。不发送原始文件、文件名、坐标或历史对话。
3. 浏览器打开离线报告。按文件名或固件筛选，先核对异常时间点、指令与实测值，再看频段、输出或振动。浏览器只读本地文件。程序同目录的 reports 保存 HTML 和 JSON，data 保存 SQLite 数据库。移动单独的 exe 到新目录会启用另一份本地库。

自动分析对每个文件限制 128 MiB。BF 每段解码输出上限 384 MiB / 200 万行，AP 每个文件限选取的 200 万条消息。仅处理可信来源日志。优先对照同一机体、固件、模式和动作。报告中计时起点和统计区间不能直接当作实际空中时长。

| 格式 | 自动分析内容 | 边界 |
| --- | --- | --- |
| BF .bbl / .bfl / Blackbox .txt 或 .log | 识别多段、配置、三轴目标与实测、低频误差、滤前和滤后陀螺仪、D 项频谱、电机指令、电气转速零值、电压 | 当前接受 4.4.x、4.5.x、2025.12.x、2026.6.x、2026.12.x 且有高分辨率标志的记录。具体字段取决于记录配置 |
| AP DataFlash .bin | 识别 Copter 版本、RATE、ATT、参数、各 IMU 的 VIBE 与削波计数变化、BAT、ARM、MODE、ERR | 每份 BIN 按一条时间轴统计，未自动拆为不同解锁周期。其他机型只显示通用观测。暂不分析 .tlog |
| BF CSV | 旧 analyze 命令按显式单位计算基础证据 | 无单位不猜测。INAV 仅支持 index 和 compare，PX4 仅人工历史 |

## 分析方法和验证

- 读 BF 时使用官方 blackbox_decode 的 raw 角速度输出。根据 blackbox_high_resolution 对 gyroADC、gyroUnfilt 和各轴 setpoint 同除以 1 或 10。外部 CSV 不自动套用该倍率。
- 频谱用约 0.4 秒 Hann 窗和 50% 重叠，连续段内按采样间隔插值。超过平均间隔 1.8 倍处断开。展示 10 至不足 60 Hz 的跟踪误差与 60 Hz 至采样频率的 45%（最高 600 Hz）的高频信号，采样不足时不输出频谱。
- 孤立森林在每段内独立拟合。使用至少 16 个有效窗口、64 棵树、固定随机种子，特征包括分轴误差、目标角速度、相邻帧变化和可用的 D 项 RMS。列出最多三个相对罕见片段。分值没有经过故障标注校准。持续异常可能因贯穿全段而不突出，需同时看全段统计。
- 只有同一生态、相同固件版本和目标标识才比较其他文件的三轴 RMS、P95 对数距离。AP 目标标识为机型，BF 为日志中的目标板或芯片标识，不保证同一机体。相似记录用于复核，不能据此移植参数。
- 硬规则单列日志记录的电机上限、低油门指令同时触顶和削波计数增量。用户反馈和历史假设不作为故障标签。复盘时先排查地面片段、回中、大幅打杆、冲击和数据缺失。

## 从源码运行与打包

Windows x64、Python 3.11，以下命令从仓库根目录运行。依赖装入项目自己的 .tools。Windows 构建脚本按固定提交下载解码器所需的上游源码，校对 Git blob 后编译。

    python -m pip install --target .tools/runtime -r requirements.txt
    python -m pip install --target .tools/compiler ziglang==0.13.0
    python build_bf.py
    python FlightReview.pyw
    python flightlog.py auto private/logs/demo.bbl private/logs/demo.bin
    python -m pip install --target .tools/packaging pyinstaller==6.16.0
    .\package_windows.ps1

macOS / Linux 上可用 Python 3.11 虚拟环境运行 CLI：

    python3.11 -m venv .venv
    . .venv/bin/activate
    python -m pip install -r requirements.txt
    bash install-parsers.sh
    python flightlog.py init
    python -m unittest discover -s tests -v

需要 Git、Make 和 C 编译器；macOS 可使用 Xcode Command Line Tools。auto 也能通过 --decoder 传入可信本地工具路径。安装时需要网络，日常分析无需互联网。单文件程序为本地自用构建，未签名，未随 Git 源码发布。公开分发前见 [Windows 发布核对](RELEASE-CHECKLIST.md)。

运行完整回归时，设置环境变量 FLIGHTLOG_TEST_DECODER 为官方解码器绝对路径，公开 AP 样本的来源和校验值见 SOURCES.md。

    python -m unittest discover -s tests -v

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

## 基础统计命令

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

首版只给 version、status、diff all 这类只读核对命令，不输出 set、save。要给出实质调参指令，需核对固件精确版本和型号、提供现有配置备份，再用按版本隔离的参数字典逐项校验；不能把 BF 的配置套到 INAV/AP 上。报告可复制给 AI 作为上下文，但程序不会自动上传；仅在你主动配置时调用本机 Ollama。

仓库存源码、无个人资料的合成测试样例、知识结构和上游来源索引。原始日志、数据库、报告、GPS 文件和下载的上游工具默认忽略。本仓库为公开源码仓库，不是客户日志备份盘。对外部下载日志，请在隔离环境用可信官方解码器处理。

## 下一步

- Betaflight：按油门、打杆和回中动作划分可对比窗口，增加跨复飞对照。
- ArduPilot：分离同一 BIN 内多次解锁，扩展 Plane 独立字段和基准样本。
- INAV：在现有日志头索引基础上接入独立的帧解码和测试。
- 案例对照：为动作片段补充起止时间、轴、模式、油门区间、指标单位与计算方法，区分量化改善与飞手主观反馈。
- ArduPilot：区分板载 DataFlash .BIN 和地面站 MAVLink .tlog，再按 Copter / Plane / Rover 单独验证。

本项目不是飞行安全认证工具；实机操作需人工核对，并遵循适用的安全流程。
