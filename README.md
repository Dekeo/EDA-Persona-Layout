# BoardFit AI

面向嘉立创 EDA 专业版的本地工作台，支持**按既定面板设计新 PCB** 和**保留原有外壳升级电路（换板不换壳）**。

Python 3.11+ · [MIT](LICENSE) · AI Agent 赛道 · #嘉立创EDA AI生态热身赛

[快速开始](#快速开始) · [B5–B8 开发历程与实测](docs/development.md) · [555 工作台操作指南](docs/boardfit-b8.md) · [目标验收表](docs/acceptance/boardfit.md)

![面板驱动的 555 八灯环，工作台同时显示 PCB 走线和两种候选方案](docs/images/boardfit/panel-ring.png)

在 70 × 48 mm 的 555 样板上拖动灯环，工作台按八个灯窗重新布置主灯。图中两种方案都完成了布线，右侧可以直接比较移动器件数、改动网络数、线长和过孔。

| 工作台案例 | 操作 | 如何核对 |
| --- | --- | --- |
| A · 555 八灯环 | 在「面板新建」拖动灯环 | 回读 PCB，检查八颗 LED 与灯窗的偏差、器件重叠和未布通对数 |
| B · 旧壳限高 | 在「保留原壳改版」添加横梁限高，锁定面板和安装孔 | 在相同网表与锁定条件下，对比局部和整体方案的移动器件、改线网络 |
| C · 单灯与按键 | 将 S1 移到 D2 灯窗，修正位置后生成候选 | 查看冲突定位、接受方案并回滚，核对原工程摘要 |

工作台在独立副本上生成可编辑的原理图和 PCB。Python 包名 `eda_persona_layout` 和启动命令 `eda-persona` 保持兼容。

## B8 · 从一句设计要求查到板上的器件

打开「555 核对」，载入「单灯与充电指示」，选「单颗主灯」。核对方案并确认生成新副本后，点「从盘上重读」。选中原话里的主灯要求，就能在逻辑网表、原理图、PCB 和物料表中对照 D1，再切到 D2 查看充电指示支路。选择八灯环时，工作台单独统计八颗呼吸主灯和一颗充电指示灯。

[查看图纸、焊盘和网络的操作步骤](docs/boardfit-b8.md) · [查看本机模型生成与参数追溯](docs/development.md#b8)

## B7 · 什么时候能换型，哪条线值得保留？

[两分钟操作与本机 555 生成](docs/boardfit-b7.md) 介绍三种核对方法。在 USB-C 候选页对照“确认后”和“已确认”，给出明确依据后重新比选。在旧壳限高案例里比较局部改线与保留 RAMP 的代价。使用本机已有权重生成新板时，按回复逐项追溯到原理图、PCB 和 BOM。

## B6 · 原壳最多让 0.32 mm，够不够？

在「真实错孔 → 量测导入」用合成示例试 0.299、0.300 和 0.320 mm。沿刻度看最少要挪多少、离对中还差多少，再补一项插深读数，核对前后变化。[两分钟操作与命令行复算](docs/boardfit-b6.md) 还展示了怎样核对“只能原位”和“只出报告”的生效范围。外部量测始终只读。

## B5 · J1 停产，能保住原壳吗？

先看两款真实 USB-C 母座。将六个焊盘对齐后，定位孔仍错开 **0.226822 mm**。试着把孔对齐，再看焊盘排。随后进入标有「合成演示」的十焊盘试验，比较原位替换和只移动 J1 的代价。实件资料用于只读筛查，BF 系列合成板用于验证换型、保存和回滚。

在仓库根目录使用已配置的项目 `.venv`。以下命令不需要旧输出、厂商图纸、EDA 客户端、模型或网络。每次生成新目录，双击终端打印的 `验收入口.html`，保留旁边的 `验收资源`。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -B -m scripts.boardfit_b5_local core
```

将 `core` 换成 `full` 可增加同板对照、锁线组合、故障注入与逐点试算。用 `workbench` 启动可交互的合成副本工作台，打开终端打印的回环地址。无归档时仅显示内置的少量实件尺寸摘录。详细步骤见 [B5 本地复现](docs/boardfit-b5.md)，包括可选的真实筛查、本机读图、独立回读及生成对照截图。

**B3 六焊盘路径** 仍可单独启动。对 BF-612 预览沿边补偿，换成 BF-613 点上沿查看高度冲突。BF 系列均为合成演示。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
.\.venv\Scripts\eda-persona.exe ui --case B3 --port 0 --output-root outputs/demo-b3/workbench
```

原案例 **B** 可在「局部」与「留线」之间切换，定位 RAMP 与 C3.1 的交点。**B2** 展示同一位姿下多改的网络。要核对结构余量，打开[四面窄槽案例](docs/boardfit-examples.md#横梁之间的窄槽)，在 PCB 上点 C3 并选择要测量的边。

从头验证可参考[空目录彩排](docs/boardfit-examples.md#在新目录完成本地彩排)。[缺少尺寸的旧工程样例](docs/boardfit-examples.md#旧工程缺失尺寸时)可用于体验导入、补录与原壳冻结。[孔柱避让示例](docs/boardfit-examples.md#用孔柱检验原布线保护)展示器件完全不动时，如何找出必须改变的网络。[文字输入](docs/boardfit-examples.md#用文字调整位置)覆盖灯环定位、限高和原线保护。

## 快速开始

在项目根目录打开 **Windows PowerShell**。本地工作区已有 `.venv` 时，直接执行下面两行。默认使用 Mock，不需要密钥。通过 `Ctrl+C` 结束本次服务，重启后从「评审记录」恢复。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
.\.venv\Scripts\eda-persona.exe ui --output-root outputs/demo-classic/workbench
```

通用工作台默认地址是 `http://127.0.0.1:8765/`。端口被占用时保留已有服务，向上面的命令追加 `--port 0`，按终端打印的地址访问。仅体验 B5 时可直接运行上方 `workbench` 命令。

<details>
<summary>仅首次配置 Python 环境时需要</summary>

首次安装需要 Python 3.11 或更新版本。如果只安装了其他受支持版本，请将 `-3.11` 改成对应版本。离线安装需要提前备好依赖。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

</details>

下面两行在当前 PowerShell 窗口生效。新开窗口时重新执行，后面的示例都用到 `$eda`。

```powershell
$eda = '.\.venv\Scripts\eda-persona.exe'
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
```

### 五分钟体验

1. [打开工作台](http://127.0.0.1:8765/)，点「保留原壳改版」。查看 70 × 48 mm 原板和横梁，搜索 C3。预览计划，确认并生成。点击表头切换局部与整体方案，点位号、网络或实际走线查看差异。
2. 选择 B2，横梁下边界改为 18 mm。勾选「增加同位置整板布线对照」，对比保留布线和缩短走线的代价。可选任一通过检查的方案，也可拒绝。本机记录只在主动接受后切换版本。
3. 选择「面板新建」，拖动灯环中心，或填入「板框 80×50 mm，灯环右移 1 mm」。在单灯示例 C 中依次将 S1 移到 (18.5, 45) 和 (31, 45) mm，体验冲突拦截、修正、接受和回滚。
4. 本机已有完全离线的嘉立创 EDA 专业版时，在候选下点「在副本上核查 ERC / DRC」。查看客户端报告的规则项、飞线、引脚、器件通道和铜线长度。切换方案时只展示对应记录。[原生检查步骤与边界](docs/boardfit-examples.md#原生检查与回执)说明如何复核异常。

离线验收页提供「立创 EDA 实测」入口时，可从当前候选跳到客户端截图和原始检查记录。直接检查、保存重开和仅几何相同的其他案例分开统计。编辑后需要使用新副本重新检查。

以下命令只操作仓库模板派生的本地副本。可将 `all` 换成 `B`、`B2`、`A`、`C` 单独运行。每份工程应保留整个目录，打开其中同名的 `.eprj3`。

**需要继续编辑时**，在工作台接受方案，切回已接受的那一列，点「生成编辑副本」。把返回的工程索引路径复制到本机编辑器。原板、评审档案和验收页所引用的文件请保持只读。编辑副本与评审分开保存，回滚不会丢掉后续手工修改。详见[另存可编辑工程](docs/boardfit-examples.md#另存可编辑工程)。

若要体验手工修改后的下一次避让，可按[从已编辑的 B 继续改版](docs/boardfit-examples.md#从已编辑的-b-继续改版)导入独立副本，核对原线、备注和回滚版本。

```powershell
& $eda boardfit --case all --out outputs/demo-classic/replay
```

旧壳导入支持本地文件夹工程及原壳 JSON。点击「核对结构尺寸」查阅开孔、支柱和装配余量，筛选待复核项，点击位号定位。两层直线和过孔、实际焊盘、原理图引脚、器件高度等证据完整时才能自动改写副本。复杂铺铜、异形板或特殊焊盘需要额外处理。格式、离线连通性、二维净距、装配几何、原生 ERC/DRC 和实物验证分开记录。

切换候选后点击任一网络，可核对保留原始 ID、属性及顺序的记录数。用[同网钻孔对照](docs/boardfit-examples.md#同网钻孔与保留原记录)体验双层通孔接替旧过孔、保留原线段和禁止改线时的拦截。

在示例 B 里输入「仅允许移动 C3，禁止重布 GND。」可查看沿原线寻找焊盘接点的结果。若只需保持线宽，写「GND 线宽不能改。」即可允许调整线路。选中网络后，差异图用淡蓝色标出保留段、橙色虚线标出移除段、青色标出新增段。详见[保护路径和保留尺寸](docs/boardfit-examples.md#保护路径和保留尺寸)。

### 电路设计与问答

1. 点工作台右上「电路设计与问答」，或打开[经典工作台](http://127.0.0.1:8765/?classic=1)。选「Mock · 离线生成」和「555 呼吸灯 + Type-C 充电」。
2. 在「原理图排版模板」选择固定模板，在输入框右侧调整推理强度，再点「开始生成」。检查既定开孔与限高时，回到面板工作台。
3. 在右侧查看原理图、PCB 和审查结果。试着输入 **把 USB-C 移到左边缘，板宽增加到 80 mm，并增加测试排针**。预览改板计划，确认范围并生成候选，在「改版对照」中核对差异后再接受。

`ui` 未指定输出目录时默认使用 `outputs/ui/`。端口占用时运行 `& $eda ui --port 0 --output-root outputs/demo-classic/workbench`，只打印地址可加 `--no-browser`。

<details>
<summary>可选的独立桌面窗口</summary>

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
& $eda desktop
```

桌面版与浏览器工作台共用本机配置和工程目录。

</details>

## 生成一块 555 呼吸灯板

如需区分真实模型调用、逐脚选网、程序组装及 Mock，可先读[本机生成与盘上复核](docs/boardfit-b7.md#本机生成与盘上复核)。下方保留原有 Mock 用法。

也可以直接使用命令行。`wish` 默认考虑外壳装配。示例每次新建一个输出目录，便于保留各次结果。

```powershell
$run = Join-Path '.\outputs' ("555-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
& $eda wish "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --provider mock --out $run

$source = Join-Path $run '555-Breathing-Light'
$project = Join-Path $source '555-Breathing-Light.eprj3'
& $eda validate $project
& $eda audit $project --json-out "$run\audit.json"
```

该离线示例生成的板框为 70 × 48 mm，含 24 个器件、14 个网络。`validate` 应显示 `overlapCount = 0`，`audit` 应显示 `P0=0  P1=0  P2=0  P3=0`。

| 想检查什么 | 在 `$run` 下查看 |
| --- | --- |
| 工程能否重新打开 | `555-Breathing-Light/` 内的同名 `.eprj3` 索引。复制时保留整个工程目录 |
| 走线和接口位置 | `sch_preview.svg`、`pcb_preview.svg`、`enclosure_preview.svg` |
| 器件位置、开孔和限高 | `design_snapshot.json`、`enclosure_spec.json`、`enclosure_shell.scad` |
| 哪些规则未通过 | `critic_report.json` 和上面单独生成的 `audit.json` |
| 实际生成方式和未布通连接 | `workflow_trace.json` 中的 `delivery.mode`、`delivery.fallback_reason`、`delivery.unrouted_pairs` 和顶层 `warnings` |

**离线示例用于验证流程和布局。** 离线工程使用简化符号和封装，缺少原生铺铜。格式校验通过、器件无重叠或未布通数为零都不能替代原生 ERC、DRC 和打样前的人工复核。

### 八灯环与单灯版

在「电路设计与问答」选择「555 八灯环 + Type-C 充电」可使用灯环模板。命令行生成裸板时显式指定 `--bare-board`。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$ring = Join-Path '.\outputs' ("ring-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
& $eda wish "555 八灯环呼吸灯" --provider mock --bare-board --out $ring
$ringProject = Join-Path $ring 'BREATH-555\BREATH-555.eprj3'
& $eda validate $ringProject
```

| 离线模板 | 板框 | 器件 / 网络 | 布局 |
| --- | --- | --- | --- |
| 555 呼吸灯，命令行默认带安装孔 | 70 × 48 mm | 24 / 14 | 保留单灯电路，D1、D2 和开关在上侧，四角有安装孔 |
| 555 八灯环，裸板 | 70 × 36 mm | 35 / 22 | 左侧充电与电池接口，右侧以 U2 为中心，LED 和串联电阻分列两圈 |

使用默认原理图排版模板时，两套离线原理图都按输入、充电、电池、开关、振荡和驱动分区。安装孔单列在左下方。八灯环中，D1 和 D3 到 D9 以 U2 为中心，每隔 45° 排列在半径 15.5 mm 的外圈。内圈 R8 到 R15 各串联一路 LED。封装和位号沿半径旋转，程序根据焊盘方向让电阻输出端与 LED 阳极相对，间距允许时用一段顶层走线直连。D2 用于指示充电。

离线模板的电阻环半径为 11.5 mm。使用真实器件库时，程序按符号尺寸排版原理图，电阻环半径调整为 10.1 mm，并检查包括焊盘与丝印在内的封装外框间距。八灯环的外框间距下限为 0.8 mm，项目指定更大间距时采用更严格的值。已有工程会保留导入的库和网络。

设计沿用带保护的单节电池接口，串联电阻取示例值。实际亮度、电流和呼吸周期需要结合所选器件验证。

## 生成带 GPIO 排针的 STM32 最小系统板

先执行快速开始里的两条 PowerShell 设置。以下命令使用本地模板和离线封装，保留已有工程。

```powershell
$run = Join-Path '.\outputs' ("STM32-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
& $eda wish "STM32F103C8T6 最小系统板，Type-C 取电，8 MHz 晶振，SWD，复位键，电源灯，空闲 GPIO 全部引到两排排针" --provider mock --bare-board --out $run
$project = Join-Path $run 'STM32F103C8T6-Minimal\STM32F103C8T6-Minimal.eprj3'
& $eda validate $project
& $eda audit $project --json-out "$run\audit.json"
Import-Csv "$run\mcu_pinout.csv" | Where-Object 引脚名 -eq PA15
```

默认参考板为 70 × 48 mm。U2 的 48 个物理脚均联网，J3、J4 各有 20 针，合计引出 33 路 GPIO。PA15 对应 U2 的 38 脚和 J4 的第 10 针。J2 独立引出 SWD、复位、3.3 V 和地。Type-C 仅供电。PA13 / PA14 留给 SWD，PD0 / PD1 留给晶振。使用 PA15、PB3、PB4 前请在固件中核对 JTAG 复用，PB2 兼作 BOOT1。

生成新板时，架构师会按 STM32F103C8T6 或 STM32F030F4P6 的封装脚表补齐空闲 GPIO，保留连接外设的信号。明确指定“不要排针”可关闭自动扩展。其他型号只按可识别的封装脚数和模型声明的端点检查。遇到板宽不足、缺少引脚、调试口缺地等问题时，外部模型会收到具体错误并重试。修订会检查原来要求引出的脚是否仍然接到连接器。

查看工作台的引脚统计和工程包里的 `mcu_pinout.csv`。离线布线逐网检查焊盘、线段和过孔的连通性，原生工程还要求编辑器回读飞线为零。格式校验不验证实物电气性能。投板前按实际采购料号核对焊盘、USB 插座定位、晶振负载、稳压器散热及电源回流路径，再运行客户端 ERC / DRC。

引脚和去耦参考 ST 的 [STM32F103x8/xB 数据手册](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf)、[AN2586 硬件设计指南](https://www.st.com/resource/en/application_note/an2586-getting-started-with-stm32f10xxx-hardware-development-stmicroelectronics.pdf) 和 [STM32F030 数据手册](https://www.st.com/resource/en/datasheet/stm32f030f4.pdf)。

## 对比 PCB 布局与改版差异

以下命令沿用上面的变量。`$source` 是已保存的工程目录，`$project` 指向同名索引。请把副本输出到源工程之外的新目录。

```powershell
& $eda layout-eval $project
& $eda place $project --out "$run\placed" --compare-baseline --export-enclosure
& $eda layout-eval (Join-Path "$run\placed" (Split-Path $source -Leaf))
```

- **布局与审计**　`place` 会在副本上重排器件，重算本工具生成的离线布线。两次 `layout-eval` 分别评估源工程和副本。`--compare-baseline` 使用算法生成的基准布局。外部工程的原生走线需要在编辑器中重新布线并复查。
- **布线记录不一致**　如果 `validate` 报告 PCB 走线或过孔与索引不符，`preview` 和 `place` 会停止。先保留源工程，检查是否手动改过布线，或从上一个一致的版本重新生成。
- **版本对比**　用 `diff-revisions` 比较两个版本目录。以下命令使用仓库自带的样例。

```powershell
& $eda diff-revisions .\tests\fixtures\v18\rev1_base .\tests\fixtures\v18\rev2_move_only --out "$run\diff.json"
```

## 接入模型与嘉立创 EDA

BoardFit AI 的新工作台默认使用 Mock。已有本机 GGUF 权重与支持 `--offline` 的 llama-server 时，可运行 `& $eda ui --local-model qwen3-vl:4b --output-root outputs/demo-classic/workbench`，并在「计划模型」选择本机模型。加载本地文件，不会自动下载。离线开关无法替代供应商选择。下文是「电路设计与问答」的模型设置，联网供应商和半离线切换均不属于本轮本地复现流程。

| 选择 | 影响 |
| --- | --- |
| `--provider mock` | 使用本地模板规划电路，适合复现示例。客户端可用时仍可能尝试原生建图 |
| `--provider active` | 使用已激活的供应商。工作台可为架构、原理图、布局和审查分别绑定模型，并配置架构师的回退顺序 |
| `EDA_PERSONA_OFFLINE_ONLY=1` | 停用原生建图、运行模式探测和切换。经典工作台仅可用 Mock，仍可显式运行官方格式校验。其他命令行工具的供应商选择独立，离线时须显式使用 Mock 或本机权重 |

供应商与工作台设置默认保存在 `~/.eda-persona/`。用 `EDA_PERSONA_CONFIG_DIR` 改路径时请选择 Git 仓库外的目录。建议通过 `--api-key-env` 引用密钥，直接填写的密钥会保存在本地配置中。连接外部模型前，请确认允许发送相关设计信息和已启用的 Skill 内容。

安装专业版客户端后可自动探测，也可将 `LCEDA_PRO_PATH` 或 `EASYEDA_PRO_PATH` 指向对应版本的可执行文件。先用下列命令检查生成的工程。

```powershell
& $eda format-check $project
& $eda open-in-eda $project
& $eda live-apply $project
```

`format-check` 调用官方 CLI 检查 `.esch2`、`.ecfg`、`.epcb2`。后两条命令默认预演，加 `--live` 才会打开工程或执行布局事务。**编辑器打开工程期间，不要从磁盘覆盖同一工程。**

两版均已安装时，运行 `& $eda format-check $ringProject --edition both` 可逐文件查看大陆版和国际版的校验结果。也可指定 `mainland` 或 `international` 只检查其中一版。自动选择模式下，若大陆版首个校验命令无法执行，程序会尝试国际版。官方已返回的格式错误会保留。

原生建图自动选择客户端时，大陆版全离线且国际版已处于半离线或在线模式，会优先用国际版。若大陆版模式查询或工程启动失败，程序也会尝试国际版并使用独立的临时工程。指定了有效的客户端路径时沿用该路径。

要尝试原生建图，先停止工作台，在当前 PowerShell 执行 `Remove-Item Env:EDA_PERSONA_OFFLINE_ONLY -ErrorAction SilentlyContinue` 后重新启动。客户端处于全离线模式时，原生建图会尝试切到半离线。**这个切换影响该客户端的全部窗口，重启后仍生效。** 如需复用本地器件库，见[客户端与模型配置](docs/workflows.md#客户端与模型配置)。

## 开发检查

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
```

测试使用隔离配置。缺少客户端、Arm GCC 或 ngspice 时，对应集成测试会跳过。沿用快速开始的离线设置时，不运行需要联网器件库的测试。

## 进阶阅读

- [B3 换型与图纸核对](docs/boardfit-b3.md) · [案例与原壳格式](docs/boardfit-examples.md) · [开发检查](#开发检查) · [进阶指南](docs/workflows.md)
- [插件、Skill 与并行设计](docs/workflows.md#插件与-skill) · [宿主 Agent 命令手册](skills/eda-persona-layout/SKILL.md) · [评测案例与复现](benchmarks/boardfit_cases.md)
- [交付与成本](docs/workflows.md#交付与成本) · [单极点 RC 仿真](docs/workflows.md#单极点-rc-仿真) · [STM32 固件核对](docs/workflows.md#固件核对)
- [项目架构](docs/architecture.md) · [当前验收标准](docs/acceptance/boardfit.md)
