---
name: eda-persona-layout
description: 用 BoardFit AI 和嘉立创 EDA 专业版 .eprj3 工程按既定面板设计新 PCB，或保留原有外壳升级电路。核对开孔、限高和替代器件，比较布局布线、检查引脚连接并复验工程副本。
---

# BoardFit AI 面板设计与原壳改版

在安装了 `eda-persona-layout` 的 Python 3.11+ 环境中调用 `eda-persona`。工程目录指包含同名 .eprj3 索引的文件夹。根据输入选择入口。

| 用户已有的输入与目标 | 命令 |
| --- | --- |
| 自然语言需求，生成电路与板壳交接物 | `eda-persona wish "USB-C 供电的 555 呼吸灯" --out outputs/wish`。默认使用 Mock，已配置供应商可加 `--provider active`。 |
| 确定面板，设计新板 | `eda-persona ui --case A` 拖动八灯环，或用 `eda-persona boardfit --case A --out outputs/ring` 核对八颗 LED 的偏差。 |
| 保留原壳，升级电路 | `eda-persona ui --case B` 比较局部与整体改版。锁定原壳、安装孔和要求保留的网络，先确认计划，再生成独立候选。 |
| 冲突定位与回滚 | `eda-persona boardfit --case C --out outputs/conflict` 演示重叠拦截、修正和回滚。 |
| USB-C 换型与复核 | `eda-persona ui --case B5`。用 `eda-persona boardfit-inspect --template --ref J1` 生成量测表，用 `eda-persona boardfit-recheck REVIEW` 复验评审。BF 系列仅作合成演示，真实器件保留只读证据门槛。 |
| 约束布局、基线对比和外壳交接 | `eda-persona place PROJECT --compare-baseline --export-enclosure --out outputs/placed`，可附加 `--enclosure enclosure.json`。 |
| 定位电气与布局问题 | `eda-persona audit PROJECT --json-out audit.json`，按位号查看规则编号、严重度和涉及的网络。 |
| 验证或打开交付工程 | `eda-persona format-check PROJECT` 后执行 `eda-persona open-in-eda PROJECT --live`。 |
| 将摆件应用到正在编辑的 PCB | 先运行 `eda-persona live-apply PROJECT` 预览。在目标工程的 PCB 页运行 `eda-persona live-apply PROJECT --session ID --live`。查看事务和健康探测两行结果。 |
| 配置模型、交互许愿或选择评测模型 | `eda-persona ui`，通过回环地址进入「电路设计与问答」。 |

## 最小系统板和开发板

1. 从完整型号和封装确定物理脚号。列全电源、地、时钟、复位、启动、下载和外设占用。未连接脚保留在 pins 中并设 `net: null`，不要把多个脚接到同名 NC 网络。
2. STM32F103C8T6 和 STM32F030F4P6 可由本地规划器给空闲 GPIO 添加排针。保留用户指定的接口、板框与禁用项。自定义连接器按真实针距和孔径选择，先核算可用板边长度。若 20 针单排放不下，应按板框拆分接口。调试信号与地要能通过同一接口接出。
3. 去耦电容分别靠近对应电源脚，晶振和负载电容靠近振荡脚。按物理焊盘顺序排列扩展接口，保留插拔和丝印空间。检查板角、安装孔及外壳开孔。
4. 核对 `mcu_pinout.csv` 中的物理脚号、网络与连接器针号。看到 E9 检查料号、脚表和供电，E10 检查重复或漏接的扩展信号，E11 检查启动、下载和去耦。交付说明分开列出 GPIO 数、未布通对数和已实际运行的 ERC / DRC 结果。注明合成封装和未验证项目。

离线改造使用单独的输出目录。GUI 打开同一工程时严禁并发覆盖磁盘上的 .esch2 / .epcb2。交付前通过本机官方 `format validate` 的 0-Error 门禁。实时探测另查器件数、网络数、飞线数和 DRC 叶节点数。

`wish` 与 `audit` 的四态退出码为 0 通过、1 电气或布局违例、2 契约冲突、3 配置或环境及文件读写失败。遇到 2 时保留冲突报告，按允许的板框或双面放置条件重算。

参数、外壳 JSON 与多厂商复现命令见[工作流速查](references/workflow_cheatsheet.md)。
