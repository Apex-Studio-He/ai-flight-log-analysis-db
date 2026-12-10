# 解析器与官方参考

本项目分析民用飞行、航模、竞速或研究试飞日志。以下是首版接入与后续扩充的数据来源，不把不同固件的字段、单位、参数名混用。

| 固件 | 官方解析器 | 锁定版本 | 首版状态 |
| --- | --- | --- | --- |
| Betaflight | [blackbox-tools](https://github.com/betaflight/blackbox-tools/tree/49e18cac31e657f9bdb1ecccc32bd401803f66f6)（GPL-3.0） | `49e18cac31e657f9bdb1ecccc32bd401803f66f6` | 可安装并以独立进程解析 BF Blackbox；云端上游事件回归已通过 |
| INAV | [blackbox-tools](https://github.com/iNavFlight/blackbox-tools/tree/cf74006cba156b0589fb948643759be88bf2f6e7)（GPL-3.0） | `cf74006cba156b0589fb948643759be88bf2f6e7` | 可独立安装并编译；INAV 自动诊断规则没有启用 |
| ArduPilot | [pymavlink](https://github.com/ArduPilot/pymavlink)（[PyPI 2.4.50](https://pypi.org/project/pymavlink/2.4.50/)） | 待适配时核验锁定 | 首版仅识别适配方向；机载 DataFlash 和地面站 MAVLink 遥测不能视作同样的数据 |

补充阅读：[Betaflight CLI](https://www.betaflight.com/docs/wiki/guides/current/cli-commands)、[INAV Blackbox 格式](https://github.com/iNavFlight/inav/blob/master/docs/development/Blackbox%20Internals.md)、[ArduPilot 日志分析](https://ardupilot.org/planner/docs/common-downloading-and-analyzing-data-logs-in-mission-planner.html)、[ArduPilot Copter 字段](https://ardupilot.org/copter/docs/logmessages.html)、[ArduPilot Plane 字段](https://ardupilot.org/plane/docs/logmessages.html)、[MAVLink 消息与单位](https://mavlink.io/en/messages/common.html)。

## 固件版本与可追溯性

- 加知识条目时记录：固件及精确版本、机型类别、必需字段和单位、适用边界、证据、来源链接及核验时间。检测规则要配测试样例，不能把论坛结论当已确认事实。
- 同一个日志有可能包含多次飞行；先按日志编号分开，不要混出一个诊断。
- 解析器由 `bash install-parsers.sh`（BF）或 `bash install-parsers.sh --inav` 下载固定版本、校验并现场编译。上游源码及许可证随安装留在本地 `.tools/`，不提交到 GitHub；工具作为独立进程执行，不把实现混入本仓库。
- 真实日志、GPS、副产物 GPX、SQLite 文件和报告保留在用户控制的私有存储。GitHub 里只有程序、公开来源索引和合成样例。数据库或报告含真实日志衍生数据时，不把它们当代码提交。
