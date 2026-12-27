# BoardFit AI 进阶指南

先按 [README 的快速开始](../README.md#快速开始) 安装。以下命令都在项目根目录的 Windows PowerShell 中运行。`$rev` 是**版本目录**，其中应包含 `design_snapshot.json`。首版用会话根目录，后续版本用对应的 `rev_N` 子目录。请把示例路径换成自己的路径。

```powershell
$eda = '.\.venv\Scripts\eda-persona.exe'
$rev = '.\outputs\示例会话\rev_2'
```

[客户端与模型](#客户端与模型配置) · [插件与 Skill](#插件与-skill) · [交付与成本](#交付与成本) · [RC 仿真](#单极点-rc-仿真) · [固件核对](#固件核对)

## 客户端与模型配置

### 从离线到原生工程

本机工作台支持嘉立创 EDA 专业版大陆版和 EasyEDA Pro 国际版。可在「设置」中选择版本，或设置 `LCEDA_PRO_PATH`、`EASYEDA_PRO_PATH`。启用原生建图前，请先查看[运行模式及切换影响](../README.md#接入模型与嘉立创-eda)。

- **器件库**　半离线使用时，可把 `LCEDA_LIBRARY_PROJECT` 指向含真实器件库区块的文件夹工程，或将工程放到 `~/.eda-persona/catalog/`。设了 `EDA_PERSONA_CONFIG_DIR` 时，默认查找该目录下的 `catalog/`。未命中的器件可能通过客户端商城库检索。
- **原生建图**　支持按实际引脚、型号、封装和数值核对料号，在客户端生成原理图、导入 PCB、双层布线及铺铜。检查 `workflow_trace.json` 中的 `delivery.mode`、ERC、DRC 和警告。若回退为离线工程，先根据 `fallback_reason` 处理原因。
- **结构约束**　从「面板新建」或「保留原壳改版」核对接口、灯窗、安装孔和限高。经典工作台的电路请求与命令行 `wish` 默认考虑外壳装配，需要裸板时用 `wish --bare-board`。

### 模型分工与审查

在「供应商管理」中选择模型接口，支持 OpenAI 兼容接口、Responses、Anthropic 和本地 Ollama 等。保存并激活供应商后，可用 `wish --provider active`。从「电路设计与问答」进入「设置 → AI 角色模型」，选择「四角色分模型协同」。架构师可指定主模型和回退顺序，原理图与布局可选辅助建议模型，审查可绑定独立模型。模型请求可能产生费用，请先确认服务端和发送范围。

| 阶段 | 主要工作 |
| --- | --- |
| Architect | 规划功能模块、元件、电源轨和网络连接 |
| Schematic | 按内置或已启用的插件模板排版，避让 A4 标题栏，检查网表和引脚连接 |
| Placement | 本地算法求解板边、去耦、晶振、电源回路、安装孔和外壳约束 |
| Critic | 按位号和 P0–P3 严重程度列出电气与布局问题，复查修复结果 |

电气检查 E0–E8 覆盖无源电源轨、跨轨耐压、串联件短路、I²C 上拉、跨压域逻辑电平、并联 TVS 接地、极性、单引脚悬空网络及 LED 回路。对具体器件的检查取决于已有参数和连接信息，仍需核对数据手册。

### 评测多家模型

在「兼容性评测」中选择要比较的供应商及模型，或用下面的命令。示例 URL 和模型名是占位符。先在本机设置 `RELAY_API_KEY` 环境变量，不要把密钥直接写在命令或项目文件中。`provider-models --save` 会联网读取并保存模型清单，`eval-models` 会实际调用所选模型。

```powershell
& $eda provider-add --name Relay --vendor custom --model your-model --api-style openai_responses --url https://your-relay.example --api-key-env RELAY_API_KEY
& $eda provider-models Relay --save
& $eda eval-models --from-saved --only-profile Relay --out .\outputs\eval --markdown-out .\outputs\eval\report.md
```

查看 `outputs/eval/report.md` 和本次运行的 `summary.json`。统计按厂商选取一份完整结果，同一厂商不同模型的通过案例不会拼接。离线基线不计入在线厂商数。[六案清单](../benchmarks/boardfit_cases.md)列出各项检查，案例 ID 与当前集合不符的历史矩阵不能用于同步。

若已有本地验收表，可以用 `& $eda sync-acceptance $summary --acceptance $acceptance` 更新它。`$summary` 和 `$acceptance` 分别是该次 `summary.json` 和验收表的路径。命令会改写「三、全球模型厂商兼容性实测矩阵」下的表格，请先备份。仓库没有附带这个本地验收表。

## 插件与 Skill

从「设置 → 插件管理」展开「插件清单规范」，点击「生成示例插件模板」下载 `bench-demo.zip`。粘贴 ZIP 路径或选择解压后的目录即可安装。启停和卸载即时保存，原始包不受影响。页面也会检测大陆版和国际版 EDA 客户端、Arm GCC、ngspice 与 CadQuery。

安装示例后，在「电路设计与问答」的「原理图排版模板」可选「打样示例 · 0805」，在「交付与成本」可以按需选择插件报价表。模板报价只用于演示，已标为过期。停用插件会撤下预设和报价表，并停用附带 Skill。重新启用时保留每条 Skill 原来的开关。

### 开发声明式插件

在插件根目录保存 `plugin.json`，并按清单放入对应文件。示例中的三类贡献都可省略。

```json
{
  "schema_version": 1,
  "id": "bench-demo",
  "name": "打样示例",
  "version": "1.0.0",
  "skills": ["skills/probe-check"],
  "style_presets": ["styles/bench.json"],
  "price_tables": ["prices/demo.json"]
}
```

- `skills/probe-check/SKILL.md` 的目录名是 Skill ID。YAML 头支持 `name`、`description`、`version` 和 `roles: [architect, critic]`，默认只用于 Architect。正文写 Markdown 指令。
- `styles/bench.json` 遵循 `StyleProfile`，例如 `{"profile_name":"bench_demo","preferred_passive_package":"0805"}`。预设名和 Skill ID 分别全局唯一。
- `prices/demo.json` 使用下文人民币阶梯报价数组或含 `price_table` 的对象。插件提供料号报价，板数、备料率和加工费用由本次核算指定。
- 插件和 Skill ID 匹配 `^[a-z0-9][a-z0-9_-]{1,48}$`，保留内置 ID 和系统设备名。清单使用相对路径和正斜杠。目录和 ZIP 限 1024 项，包体及解压总量各限 10 MiB。ZIP 支持存储或 Deflate 压缩。禁止路径穿越和符号链接。工作台只安装声明的数据文件，不运行插件脚本。

「设置 → Skill 管理」可导入本地目录、新建指令或查看全文。默认启用电源与退耦核查，手焊指南可按需开启。新工作流会为 Architect 和启用模型审查的 Critic 各准备最多 4000 字符的指令，按列表顺序截断。`workflow_trace.json` 的 `active_skills` 记录生效项的 ID、名称、来源和角色。离线 Mock 沿用确定性算法。**Skill 正文会进入所选模型的上下文，请仅安装可信内容，勿写入密钥。**

扩展存于 `EDA_PERSONA_CONFIG_DIR`（默认 `~/.eda-persona`）下的 `plugins/`、`skills/` 和 `extensions_state.json`。同页的宿主分发仅安装或更新软件自带的 `eda-persona-layout`，支持 Codex、Claude Code、Antigravity 和自定义 skills 目录。

下列命令可按需单独使用。安装前准备好 `bench-demo.zip`，导入前准备好包含 `SKILL.md` 的 `my-checklist` 目录。删除命令会移除已安装的本地副本。

```powershell
& $eda plugins install .\bench-demo.zip
& $eda plugins list
& $eda skills list
& $eda skills enable hand-solder-dfm-guide
& $eda skills import .\my-checklist
& $eda verify-delivery $rev --scope pcba --plugin-price-table bench-demo/prices/demo.json
& $eda plugins disable bench-demo
& $eda plugins enable bench-demo
& $eda plugins remove bench-demo
& $eda skills disable my-checklist
& $eda skills remove my-checklist
```

再次安装同 ID 的插件或导入同 ID 的本地 Skill 时，加 `--overwrite` 确认更新。生成期间可随时点击「新建硬件设计」继续发起任务，也可在其他会话中改板。工作区蓝点标记在途任务，点击可查看各自的事件与计时。后台完成只更新工作区并弹出提示。同一进程内仅原生 EDA 建图互斥，等待时事件流会显示排队提示。

### 安装到宿主 Agent

```powershell
& $eda install-skill --target codex
```

也可将 `codex` 换成 `claude` 或 `antigravity`。其他宿主可以用 `& $eda install-skill --target custom --dest $skillsDir`，其中 `$skillsDir` 为宿主的 skills 目录。安装范围和示例命令见 [Skill 手册](../skills/eda-persona-layout/SKILL.md)。

## 交付与成本

在工作台打开已接受版本，先从「产物文件」导出原生制造文件，再到「交付与成本」选范围、填板数和报价，点击「核查交付并计价」。没有制造文件也可以估算成本。候选版只能预检，正式交付绑定当前已接受版及其内容摘要。系统止于导出，不会下单。装配卡上的「从该问题发起改板」会预填指令并打开改板范围确认，替代料也需要用户确认。

| 交付范围 | 放行条件 |
| --- | --- |
| `pcb_only` 制板 | 当版格式错误为零，网表一致，电气和布线无阻断。Gerber 压缩包、双面铜层和阻焊、钻孔及板框尺寸通过核查。无法解析的板框须人工复核。 |
| `pcba` 加做贴片 | 另查 UTF-16 或 UTF-8 分组 BOM、位号、料号、板面和贴装坐标。原生 PnP 按 Ref X/Y 对照封装原点，只有 Mid X/Y 时按中心核对。默认使用毫米、逆时针方向，位置和旋转容差分别为 0.05 mm 和 0.1°。 |
| `full_assembly` 带壳整机 | 另查外壳清单、壳体模型、STEP 位号覆盖、装配方向及已通过的闭合装配报告。缺模型、只有板体、插拔空间未验证或裸板模式均不放行整机。 |

省略 `--out` 时，报告保存到本版目录。指定新的输出目录可得到带制造文件副本的独立清单。校验阻断或需要复核时，CLI 仍输出报告并返回非零退出码。

```powershell
& $eda check-assembly $rev
& $eda verify-delivery $rev --scope pcba --price-table prices.json --boards 10 --out outputs/batch-review
```

CLI 的 `prices.json` 可使用下方对象，也可仅传报价数组。工作台「导入或粘贴阶梯报价」使用其中的 `price_table` 数组，其余参数在表单填写。金额用人民币十进制字符串，备料率 0.10 表示 10%。

```json
{
  "spare_ratio": "0.10",
  "pcb_unit_cost": "3.50",
  "setup_cost": "12.00",
  "smt_point_cost": "0.05",
  "dnp_refs": [],
  "price_table": [
    {"lcsc_part":"C100","source":"示例报价","currency":"CNY","valid_until":"2027-12-31",
     "tiers":[[1,"0.12"],[30,"0.08"]],"moq":25,"pack_multiple":10}
  ]
}
```

若每板只装两个 C100，10 块板需 20 只，加备料为 22 只，起订 25 只、每包 10 只，最终采购 30 只。按 0.08 元计料费 2.40 元，整批 50.40 元，均摊 5.04 元。将 R2 标为 DNP 后仍买 30 只，贴装点从 20 降至 10，整批 49.90 元。明细按分四舍五入，均摊从整批金额计算。缺价、过期或缺必要工费时，`cost.json` 只给出已知小计，`grand_total` 和均摊均为空。手插件计用量、免贴装点，安装孔和 DNP 均不计用量。

闭合装配以外底面为 Z 零点，沿用 `enclosure_spec.json`。默认检查 0.1 mm 壳内间隙，距阈值 0.001 mm 内须复核。板框左下、右下、左上三个基准点逐点比对，残差不得超过 0.01 mm。插头包络从设计快照的 `metadata.plug_models` 按位号读取，每项含 `width_mm`、`height_mm`、`depth_mm`。平放打印的 SCAD 保持不变。内置解析几何针对轴对齐长方体和轴向扫掠，异形器件、圆柱支柱按包围盒预警。可选扩展 `.\.venv\Scripts\python.exe -m pip install -e ".[step]"` 提供 `mechanical.interference.check_step_pair`，用于精查已在同一装配坐标系下的两个 STEP 实体。

原生导出的 `mfg/<批次>/export.json` 保存来源版本、工程摘要、各文件 SHA-256 和单项错误。核查只读取最新一次导出，旧格式缺少来源证据时请重新导出。`assembly_report.json` 记录配准、覆盖与干涉位置。`delivery_manifest.json` 记录三档结论及各文件的相对路径和摘要。再次调用 `eda_persona_layout.manufacturing.validate.verify_manifest_integrity(path)` 可从 `tampered_files` 定位改动。请独立留存原始清单，SHA-256 校验无法认证同时被重写并重新计算摘要的文件和清单。

## 单极点 RC 仿真

启动工作台前，将本机 ngspice 控制台程序加入 `PATH`，或将 `NGSPICE_PATH` 设为可执行文件的完整路径。Windows 发行包若同时提供两个程序，优先使用 `ngspice_con.exe`。仿真只运行固定的理想阻容和电压源模板，不接受自定义脚本。仅验证选定支路，不能由此判断整板稳定性或 EMC。

1. 在工作台用离线 Mock 生成「单极点 RC 低通」，打开预览中的「仿真」。确认输入、输出、参考地与输出负载。留空表示空载，纯阻负载以 Ω 填写。核对后勾选「已确认输出空载或上述等效纯阻负载」。
2. 锁定 C1，目标设为 100 Hz，运行 15k、16k、18k 三个候选。图上可移动指针或用左右键逐点读数。留空目标频率可只测量原支路。
3. 16 kΩ 配 100 nF 的标称截止频率约为 99.47 Hz，符合 ±1% 要求。R ±1%、C ±5% 的四个极限组合约覆盖 93.80–105.76 Hz，**不满足全容差 ±3%**。两项判定分别显示。
4. 从正式基准确认一项单器件改动会创建待审版本并重新测量。在「改版对照」核对差异后再决定是否接受。原有布局和布线保持不变，若器件已绑定料号，交付前还须核对实际料号和 DRC。

命令行可用仓库中的快照独立试跑。默认写入版本目录下的 `simulation/<job_id>/`，指定 `--out` 后写入该目录下的独立任务文件夹。

```powershell
& $eda simulate-rc tests/fixtures/v21 --refs R1,C1 --input IN --output OUT --lock C1 --target-hz 100 --candidates 15k,16k,18k --out outputs/rc
```

候选为 E24 标准值，电容使用 `--capacitor-candidates 150nF,160nF,180nF`。存在外接负载时需要 `--load-confirmed` 确认，可同时给出 `--load-ohm`。每个任务单独保存参数、网表、原始日志和测量结果。缺引擎、超时、数据无效或量程不足时，查看本次 `result.json` 的诊断并重新运行。

## 固件核对

在工作台选择离线 Mock 和「STM32F030F4P6 固件样板」，生成后打开「固件」。点击信号行，可在原理图和 PCB 中同时定位 MCU 与对端。先在 v1 点「生成并构建」，再发出改板指令 **将 TEST_OUT 从 PA5 改接到 PA6**。确认改板范围并生成 v2 后，固件页会标明 U2.11 → U2.12 的变化。重建只更新所选版本的固件目录。

命令行可直接指定含工程快照的版本目录。默认只核对并生成源码。加上 `--build` 后，若没有可用编译器或编译失败，命令返回非零退出码。

```powershell
& $eda firmware-check $rev
& $eda firmware-check $rev --build --out "$rev\firmware"
```

- 仅支持 **STM32F030F4P6 / TSSOP-20**。引脚依据 [ST DS9773 Rev 5](https://www.st.com/resource/en/datasheet/stm32f030f4.pdf#page=27) 图 9、表 11 和表 12。I2C1 使用 PA9、PA10 的 AF4。GPIO 输出用大写的 `*_OUT` 网络名，或在设计快照的 `metadata.gpio_outputs` 中显式列出大写网络名。保留晶振、供电、复位、启动与 SWD 引脚。
- 在 `PATH` 中提供 `arm-none-eabi-gcc`，或把 `ARM_GCC_PATH` 设为编译器文件或其 bin 目录，再启动工作台。内置最小寄存器模板参照 [STM32CubeF0 v1.11.5](https://github.com/STMicroelectronics/STM32CubeF0/tree/v1.11.5) 和 [RM0360 表 75](https://www.st.com/resource/en/reference_manual/dm00091010-stm32f030x4x6x8xc-and-stm32f070x6xb-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=557)，使用复位默认 HSI 8 MHz、I2C1 100 kHz 与外部上拉。默认不探测地址、不烧录、不打开串口。
- 默认输出到当前版本的 `firmware/`。只在 `generated/` 内更新模板，`user/app_main.c` 仅首次创建。`preferences.json` 的 `macro_prefix` 默认是 `BOARD`。`pinmap.json` 记录映射，`build.json` 记录构建和观测证据，`build/` 保存 ELF、MAP 和日志。当前版本重新构建后，台架与实板状态恢复为未验证。
- 可在版本目录提供 `sch_pins.json` 与 `pcb_pads.json`，采用完整的端点到网络对象，如 `{"U2.17":"SCL","J3.3":"SCL"}`，未连接脚可用 `null`。原生交付有快照时也可从工程回读 PCB。只有快照时允许预览与试编译，未核实焊盘或仍有未布通连接时不能判为可交付。台架应答和实板观测可在构建后手动记录，分别判定。
