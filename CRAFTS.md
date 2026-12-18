# 阶段 A · 离线机型库

在仓库根目录运行以下命令。三个入口均仅读取本地文件和 SQLite，不读取模型配置，也不发出网络请求。Windows 下可用 `python` 代替 `python3`。指定独立数据库时，将 `--db 路径` 放在子命令前。

~~~sh
python3 flightlog.py identify "fpfv 五寸6S死猫花飞挂GoPro11"
python3 flightlog.py identify "格普马5 6S O4"
python3 flightlog.py identify "AP四轴10寸载重机"
python3 flightlog.py craft-list --classes
python3 flightlog.py craft-list --class cinewhoop_ducted
python3 flightlog.py craft-list --brand 翼飞
~~~

## 如何阅读识别结果

- `match_type` 区分具体型号、品类推断和未知。先统一全半角、大小写、数字和常见错别字，再选最长的型号别名。闭源名称优先。多个独立型号、规格或固件提示冲突时查看 `conflicts`，按单机复核。
- `class_id` 对应下表，`model_id` 为目录内的唯一编号，`matched_alias` 表示命中的名称。`firmware` 为最终路由，`assumed` 表示生态来自推测。INAV 多旋翼可沿用物理原型，原型的默认生态不会覆盖 INAV。单写“死猫”表示构型，“圈机”表示品类，“小蜜蜂”只提示品牌，而“小蜜蜂35”会命中具体型号。
- `slots` 包含桨径 `prop`（英寸）、轴距 `wheelbase_mm`、串数 `cells`、电机 `kv`、构型 `layout`、护圈 `ducted`、安装方向 `orientation`、用途 `purpose`、图传或相机 `payload`、电池类型 `battery`、轻量标记 `sub250` 和固件提示 `firmware_hint`。未知数值保持为空。
- `spec_sources` 逐项区分用户声明和目录补齐。输入“3寸涵道 Pavo20 Pro”时，保留声明的 3 寸，提示与原型号规格不一致。改装、载荷和构型的影响记录在 `modifiers` 和 `tips` 中。原型参考值保留在 `airframe_class`，修正后的参考范围见顶层 `hover_prior_pct` 与 `resonance_search_hz`。
- `official_spec` 对应有来源记录的型号规格，`community_typical` 表示常见配置，`archetype_baseline` 为品类估计。目录含整机、系列及 DIY 常用机架，具体电机和电池随版本、改装而异。来源链接仅用于追溯，识别时不会访问。所有悬停与频带先验均为经验参考，不能用于确定安全参数。

| 原型 ID | 用途和识别线索 |
| --- | --- |
| whoop_65_85 | 65–85 mm 室内小圈机，1–2S |
| cinewhoop_ducted | 1.6–3.5 寸涵道，正置或倒置，2–6S |
| freestyle_micro_3inch | 2.5–3.5 寸轻花飞或牙签，2–4S |
| longrange_4inch | 4 寸轻远航，4S、Sub250 |
| freestyle_5inch | 5 寸花飞，True-X、Wide-X 或 Deadcat |
| racing_5inch | 5 寸竞速，常见 6S |
| longrange_6_7inch | 6–7 寸远航，LiPo 或 Li-Ion |
| cinelifter_heavy | 大桨或共轴 X8 电影机 |
| ap_multirotor | ArduCopter 行业、测绘与重载 |
| ap_fixedwing | ArduPlane 固定翼与 VTOL |
| dji_closed_fpv | DJI 闭源整机，图传和眼镜另行区分 |

## 添加自有机型

下面两种方式任选一种。自有记录只写入选定的 SQLite 数据库，后续的 `identify` 和 `diagnose --offline` 均可识别，重启不会丢失。

~~~sh
python3 flightlog.py craft-add --id local.star5 --brand Local --name Star5 --class freestyle_5inch --alias Star5 --alias 星号5 --alias 我的星号五 --prop 5 --cells 6 --kv 1950 --layout deadcat
python3 flightlog.py identify "星号5 带裸狗"
~~~

也可以将下面内容保存为 UTF-8 的 `my-craft.json` 后执行 `python3 flightlog.py craft-add my-craft.json`。支持单个对象或数组，文件最大 256 KiB。ID、品牌、名称、原型和 3–8 个归一化后互异的别名为必填项。默认使用品类置信度。官方规格需额外填写无查询参数或账户信息的 HTTPS `source`。

~~~json
{
  "id": "local.star5",
  "brand": "Local",
  "name": "Star5",
  "class_id": "freestyle_5inch",
  "aliases": ["Star5", "星号5", "我的星号五"],
  "prop": 5,
  "cells": 6,
  "kv": 1950,
  "wheelbase_mm": 225,
  "layout": "deadcat",
  "confidence": "archetype_baseline"
}
~~~

## 数据维护与验证

内置数据在 [knowledge/crafts](knowledge/crafts) 中。每个文件定义一个 `airframe_class` 和其下的 `models` 数组。文件名与原型 ID 一致。新增内置型号时，沿用相同的唯一 ID 和别名约束。自有条目请使用 `craft-add`。批量导入任一条失败时整批回滚。

[craft.sql](craft.sql) 为 v2 增量表结构。首次打开 v1 数据库会同时应用历史记录和机型表迁移。已有 v2 数据库自动补表。预留的 `web_cache` 表不参与离线识别。运行以下命令可验证离线识别、全目录别名、迁移失败回滚和 CLI 导入。

~~~sh
python3 -m unittest discover -s tests -p test_craft_resolver.py
python3 -m unittest discover -s tests
~~~
