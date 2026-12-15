# Windows 发布核对

源码可独立构建。仓库和 Pull Request 不存放可执行文件、真实日志、SQLite 库或未脱敏报告。不能把只有 EXE 的附件视为已完成第三方分发核对。

1. 用受支持的 Windows x64 Python 运行时和项目锁定的依赖构建；检查打包清单及嵌入的 OpenSSL 等二进制版本。用干净的 Windows x64 环境验证启动、BF/AP 解析、数据库迁移、HTML/JSON 导出，再记录提交 ID、构建环境和 SHA-256。
2. 若随包提供 Betaflight blackbox_decode，在同一发布页提供对应的 pinned 源码、Windows 构建脚本、编译器版本和 GPL-3.0 许可。它由应用作为独立进程调用；不把解析器源码混入本仓库。
3. 若随包冻结 pymavlink，核对 LGPL-3.0 对应源码、替换或重建材料及 GPL/LGPL 许可；生成 MAVLink 消息部分的例外不能自动扩展到 DFReader。也可让用户自行安装可替换的 PyPI 运行时，在验证后的构建里从外部加载。
4. 随包保留 Python/Tcl/Tk、NumPy/OpenBLAS、lxml、fastcrc 以及实际打包的 OpenSSL 等组件适用的许可、版权及 NOTICE。以实际成品清单为准。
5. 静态检查无法代替 Windows 启动和回归测试。未签名的构建要如实标记，不引导用户关闭系统防护。

上游：[Betaflight Blackbox Tools](https://github.com/betaflight/blackbox-tools)、[pymavlink COPYING](https://github.com/ArduPilot/pymavlink/blob/master/COPYING)、[PyInstaller 许可例外](https://pyinstaller.org/en/stable/license.html)、[GNU GPL 3.0](https://www.gnu.org/licenses/gpl-3.0.html)、[GNU LGPL 3.0](https://www.gnu.org/licenses/lgpl-3.0.html)。
