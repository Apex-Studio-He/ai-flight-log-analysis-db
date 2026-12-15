# 解析器与官方参考

本项目分析民用飞行、航模、竞速或研究试飞日志。以下是首版接入与后续扩充的数据来源，不把不同固件的字段、单位、参数名混用。

| 固件 | 官方解析器 | 锁定版本 | 当前状态 |
| --- | --- | --- | --- |
| Betaflight | [blackbox-tools](https://github.com/betaflight/blackbox-tools/tree/49e18cac31e657f9bdb1ecccc32bd401803f66f6)（GPL-3.0） | `49e18cac31e657f9bdb1ecccc32bd401803f66f6` | 以独立进程解析 Blackbox，可编译并用于合成帧回归；Windows 打包与验证是独立步骤 |
| INAV | [blackbox-tools](https://github.com/iNavFlight/blackbox-tools/tree/cf74006cba156b0589fb948643759be88bf2f6e7)（GPL-3.0） | `cf74006cba156b0589fb948643759be88bf2f6e7` | 可独立安装并编译；INAV 自动诊断规则没有启用 |
| ArduPilot | [pymavlink](https://github.com/ArduPilot/pymavlink)（[PyPI 2.4.50](https://pypi.org/project/pymavlink/2.4.50/)） | `2.4.50`（LGPL-3.0-or-later，见上游 COPYING） | DataFlash BIN 分析；Copter 支持 RATE/ATT 跟踪及 VIBE 削波，不支持 MAVLink tlog |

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
