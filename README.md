# AI Flight Log Analysis DB

离线飞行日志解析与知识数据库。首版面向民用航模、FPV 竞速及安全试飞的 Betaflight 日志；INAV、ArduPilot 目前只预留位置，不用 Betaflight 的逻辑假装分析。首版是**真实解码、规则统计、人工核对**，还没有接大模型，也不会自作主张调参。

## 快速试跑

需要 Python 3.11+。CSV 分析和 SQLite 不需要 pip。在项目根目录运行：

    python3 flightlog.py init
    python3 flightlog.py analyze tests/fixtures/bf-demo.csv --firmware-version 4.5.3
    python3 flightlog.py cases
    python3 -m unittest discover -s tests -v

换成自己的 CSV 路径就能输出 JSON 报告。时间列必须标注单位，例如 time (us)；如果原导出没写，先核对来源，再明确传 --csv-time-unit us。程序不会用表面采样率猜单位。只有 gyro 和 setpoint 单位相同且明确时才计算差值；电机最大值只是日志里的数，不等于推力或饱和。

报告包括采样率估计、坏行和跳时、各信号的最小/最大值和峰值时刻、各可用轴的跟踪 RMS 和峰值。峰值时刻相对于本段首个有效样本。首版没有做频谱、PID/滤波优化或自动识别 desync，不会把统计异常冒充故障根因。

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

首版只给 version、status、diff all 这类只读核对命令，不输出 set、save。要给出实质调参指令，需核对固件精确版本和型号、提供现有配置备份，再用按版本隔离的参数字典逐项校验；不能把 BF 的配置套到 INAV/AP 上。报告可复制给 AI 作为上下文，但程序目前不会自动上传或对外调用模型。

仓库存源码、无个人资料的合成测试样例、知识结构和上游来源索引。原始日志、数据库、报告、GPS 文件和下载的上游工具默认忽略。私有 GitHub 也不是客户日志备份盘。对外部下载日志，请在隔离环境用可信官方解码器处理。

## 下一步

- Betaflight：用脱敏实录核对字段，补频谱、分段统计与异常证据，再接本地知识检索／模型。
- INAV：按官方 Blackbox 工具建立独立字段字典与测试，不复用 Betaflight 的诊断结论。
- ArduPilot：区分板载 DataFlash .BIN 和地面站 MAVLink .tlog，再按 Copter / Plane / Rover 单独验证。

本项目不是飞行安全认证工具；实机操作需人工核对，并遵循适用的安全流程。
