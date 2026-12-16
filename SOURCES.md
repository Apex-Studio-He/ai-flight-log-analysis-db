# 解析器与官方参考

本项目分析民用飞行、航模、竞速或研究试飞日志。以下是首版接入与后续扩充的数据来源，不把不同固件的字段、单位、参数名混用。

| 固件 | 官方解析器 | 锁定版本 | 当前状态 |
| --- | --- | --- | --- |
| Betaflight | [blackbox-tools](https://github.com/betaflight/blackbox-tools/tree/49e18cac31e657f9bdb1ecccc32bd401803f66f6)（GPL-3.0） | `49e18cac31e657f9bdb1ecccc32bd401803f66f6` | 以独立进程解析 Blackbox，Windows 已通过真实文件及合成帧测试 |
| INAV | [blackbox-tools](https://github.com/iNavFlight/blackbox-tools/tree/cf74006cba156b0589fb948643759be88bf2f6e7)（GPL-3.0） | `cf74006cba156b0589fb948643759be88bf2f6e7` | 可独立安装并编译；INAV 自动诊断规则没有启用 |
| ArduPilot | [pymavlink](https://github.com/ArduPilot/pymavlink)（[PyPI 2.4.50](https://pypi.org/project/pymavlink/2.4.50/)） | 待适配时核验锁定 | 首版仅识别适配方向；机载 DataFlash 和地面站 MAVLink 遥测不能视作同样的数据 |

补充阅读：[Betaflight CLI](https://www.betaflight.com/docs/wiki/guides/current/cli-commands)、[INAV Blackbox 格式](https://github.com/iNavFlight/inav/blob/master/docs/development/Blackbox%20Internals.md)、[ArduPilot 日志分析](https://ardupilot.org/planner/docs/common-downloading-and-analyzing-data-logs-in-mission-planner.html)、[ArduPilot Copter 字段](https://ardupilot.org/copter/docs/logmessages.html)、[ArduPilot Plane 字段](https://ardupilot.org/plane/docs/logmessages.html)、[MAVLink 消息与单位](https://mavlink.io/en/messages/common.html)。

## 固件版本与可追溯性

- 加知识条目时记录：固件及精确版本、机型类别、必需字段和单位、适用边界、证据、来源链接及核验时间。检测规则要配测试样例，不能把论坛结论当已确认事实。
- 同一个日志有可能包含多次飞行；先按日志编号分开，不要混出一个诊断。
- 解析器由 `bash install-parsers.sh`（BF）或 `bash install-parsers.sh --inav` 下载固定版本、校验并现场编译。上游源码及许可证随安装留在本地 `.tools/`，不提交到 GitHub；工具作为独立进程执行，不把实现混入本仓库。
- 真实日志、GPS、副产物 GPX、SQLite 文件和报告保留在用户控制的私有存储。GitHub 里只有程序、公开来源索引和合成样例。数据库或报告含真实日志衍生数据时，不把它们当代码提交。


## v0.3 的核对依据

- [BF 4.4.2](https://github.com/betaflight/betaflight/blob/4.4.2/src/main/blackbox/blackbox.c)、[4.5.5](https://github.com/betaflight/betaflight/blob/4.5.5/src/main/blackbox/blackbox.c)、[2025.12.5](https://github.com/betaflight/betaflight/blob/2025.12.5/src/main/blackbox/blackbox.c)、[2026.6.2](https://github.com/betaflight/betaflight/blob/2026.6.2/src/main/blackbox/blackbox.c) 的 blackboxHighResolutionScale 和 setpoint 数据路径。使用原始旋转数值，避免旧解码器对新版固件的角速度量纲误判。
- [Copter 机载消息](https://ardupilot.org/copter/docs/logmessages.html)、[振动测量](https://ardupilot.org/copter/docs/common-measuring-vibration.html)、[DFReader](https://github.com/ArduPilot/pymavlink/blob/master/DFReader.py)。按采样消息读取 RATE 角速度、ATT 姿态、VIBE 振动、Clip 计数器及事件。
- [Methodic Configurator 的日志分析范围](https://github.com/ArduPilot/MethodicConfigurator/blob/master/GUIDE_log_analysis.md)、[UAV LogViewer](https://ardupilot.org/dev/docs/common-uavlogviewer.html)。用于对照功能范围。
- [Isolation Forest](https://doi.org/10.1109/ICDM.2008.17) 用于单段离群窗口排序。[Ollama Generate](https://docs.ollama.com/api/generate) 只用于可选的本地说明生成。

## 公开测试样本

两份 AP 文件仅供本机测试，不提交原始日志。在 .tools 下按下列名称存放。

- [tarot.bin](https://github.com/ArduPilot/MethodicConfigurator/blob/92104682799ab10f67a5ead0318c49fb1a43a7d3/ardupilot_methodic_configurator/vehicle_templates/ArduCopter/Tarot_X4/2024-08-05%2018-48-54.bin) 为 Tarot X4 模板中的 ArduCopter 4.5.5 日志。SHA-256 为 a4dc00507cc8448c0ce320279e70040de3af3439dd4c3dd5363a7fa388609108。
- [sitl.bin](https://github.com/ArduPilot/MissionPlanner/blob/a2654e2c2e207b174135269d37fbb3e2750f3cda/MissionPlannerTests/TestData/copter-sitl.bin) 为 Mission Planner 的 ArduCopter 4.7.0-dev 仿真样本。SHA-256 为 d3b363a416bd98dd36dc296e4bc3106a99103abac6275a184819edf2a20b68f5。


## 0.4 机型与调试依据

- [BF CLI 与版本区别](https://betaflight.com/docs/wiki/guides/current/Cli)、[动态 D](https://betaflight.com/docs/wiki/guides/current/Dynamic-D)、[PID 调整面板](https://betaflight.com/docs/wiki/app/pid-tuning-tab)、[转速滤波](https://betaflight.com/docs/wiki/guides/current/DSHOT-RPM-Filtering)。按版本核对动态 D 语义和参数名。
- [Copter 调参准备](https://ardupilot.org/copter/docs/setting-up-for-tuning.html)、[振动](https://ardupilot.org/copter/docs/common-measuring-vibration.html)、[谐波陷波](https://ardupilot.org/copter/docs/common-imu-notch-filtering.html)、[原始 IMU 记录](https://ardupilot.org/copter/docs/common-raw-imu-logging.html)。桨径参考只用于首次配置对照。
- [AP Filter Review](https://github.com/ArduPilot/WebTools/blob/main/FilterReview/FilterReview.js) 提供批次格式与滤前滤后标记的核对依据。频带和峰值统计是本项目自定义实现。
- [固定翼滚转俯仰](https://ardupilot.org/plane/docs/new-roll-and-pitch-tuning.html)、[QuadPlane](https://ardupilot.org/plane/docs/quadplane-vtol-tuning.html)、[传统直升机](https://ardupilot.org/copter/docs/traditional-helicopter-tuning.html)、[MAVProxy 命令](https://ardupilot.org/mavproxy/docs/getting_started/cheatsheet.html)。
- 试调门槛、5% 试探幅度、窗口阈值及窄峰检测是软件的工程假设，不能视为官方调参结论或实机保证。

## 0.5 核验记录

- 动态 D 版本边界对照 [4.5.5 CLI](https://github.com/betaflight/betaflight/blob/4.5.5/src/main/cli/settings.c)、[2025.12.5 CLI](https://github.com/betaflight/betaflight/blob/2025.12.5/src/main/cli/settings.c)、[2026.6.2 CLI](https://github.com/betaflight/betaflight/blob/2026.6.2/src/main/cli/settings.c)。[前馈初始化](https://github.com/betaflight/betaflight/blob/2025.12.5/src/main/flight/pid.c)仅代表对应版本源码默认值。
- [DShot 电气转速换算](https://github.com/betaflight/betaflight/blob/2025.12.5/src/main/drivers/dshot.c)和 [Blackbox 记录单位](https://github.com/betaflight/betaflight/blob/2025.12.5/src/main/blackbox/blackbox.c)用于核对每单位 100 eRPM 和极对数。
- [ArduPilot 陷波模式](https://ardupilot.org/copter/docs/common-imu-notch-filtering.html)、[振动参考](https://ardupilot.org/copter/docs/common-measuring-vibration.html)、[AutoTune](https://ardupilot.org/copter/docs/autotune.html)与[初配参考](https://ardupilot.org/copter/docs/setting-up-for-tuning.html)。P95、跨档峰位、20–70 Hz 动作窗、相干性与幅度限制由本项目设定。
- 内置知识条目为依据所列来源整理的工程解释，均按 heuristic 使用。模型预设来自升级需求，接口使用标准库实现。协议测试使用本地模拟，模型名称、权限、余额、推理兼容性及厂商可用性需按账户确认。

## 0.6 解码与分析依据

- [INAV 官方解码器](https://github.com/iNavFlight/blackbox-tools/tree/cf74006cba156b0589fb948643759be88bf2f6e7) 按固定提交逐个核对 Git blob SHA-1，使用项目的 Zig 编译器编译。运行 python build_inav.py，然后运行 package_windows.ps1。当前本地打包脚本只把 INAV 解码器和 LICENSE 嵌入候选 EXE，不会生成 third-party/inav-blackbox-tools 目录。对外分发前须另外准备与实际二进制匹配的对应源码、许可证及重建说明，并核对其他随包依赖的分发要求。
- [INAV 7.1.2 黑盒](https://github.com/iNavFlight/inav/blob/7.1.2/src/main/blackbox/blackbox.c)、[8.0.1 黑盒](https://github.com/iNavFlight/inav/blob/8.0.1/src/main/blackbox/blackbox.c)、[速率目标](https://github.com/iNavFlight/inav/blob/7.1.2/src/main/flight/pid.c)、[模式位](https://github.com/iNavFlight/inav/blob/7.1.2/src/main/fc/rc_modes.h)、[配置项](https://github.com/iNavFlight/inav/blob/7.1.2/src/main/fc/settings.yaml)及 [CLI](https://github.com/iNavFlight/inav/blob/7.1.2/src/main/fc/cli.c) 用于核对物理单位、BOX 掩码、ez_enabled 和 profile 恢复行。
- [BF 4.3.2 Blackbox](https://github.com/betaflight/betaflight/blob/4.3.2/src/main/blackbox/blackbox.c) 对应旧角速度写入路径。AP 参考[日志字段](https://ardupilot.org/copter/docs/logmessages.html)、[谐波跟踪模式](https://ardupilot.org/copter/docs/common-imu-notch-filtering.html)和[固定翼速率回路](https://ardupilot.org/plane/docs/new-roll-and-pitch-tuning.html)。
- 观察窗口、差异门槛与模型检索属于软件启发式。知识库中的来源说明物理机制与记录格式。没有将通用分析带宽标记为特定机型已经验证的物理范围。
