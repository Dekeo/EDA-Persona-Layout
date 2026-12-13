<h1 align="center">EDA-Persona & Layout</h1>

<p align="center"><strong>懂画图习惯、守物理规则、提前为外壳装配留好边界的嘉立创EDA 多智能体硬件助手</strong></p>

<p align="center">#嘉立创EDA AI生态热身赛</p>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v0.23.0-blue" alt="Version">
  <a href="https://lceda.cn"><img src="https://img.shields.io/badge/EDA-%E5%98%89%E7%AB%8B%E5%88%9BEDA%20%E4%B8%93%E4%B8%9A%E7%89%88%20CLI%20%2B%20.eprj3-orange" alt="EDA"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-green" alt="Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-lightgrey" alt="License"></a>
</p>

---

## 为什么做这个工具？

做这个项目的起因很直接——和电子信息专业的老师、还有身边经常画板的朋友聊下来，大家对现在“让 AI 画板子”的吐槽几乎都集中在三件事上：

1. **原理图能连上，但越看越别扭**：有人习惯分模块画虚线框 + 短引线网络标签，有人习惯左进右出直接连线，电源叫 `+3V3` 还是 `3V3`、默认阻容用 `0603` 还是 `0402` 都不一样。AI 画出来的图不迎合个人习惯，拿到手还得推倒重排。
2. **PCB 布局只看网表，不讲物理也不管外壳**：大模型直接猜 `(x, y)` 坐标很容易器件重叠、去耦电容离电源脚老远、晶振和 DC-DC 回路拉得很长；更头疼的是对外接口散落在四条边、安装孔边上塞满贴片阻容，板子焊好了外壳却根本没法开孔装配。
3. **接不同模型太折腾**：官方 API、各种中转站、本地 Ollama 接口和路径五花八门，换个模型光改环境变量和 URL 就能折腾半天。

所以 **EDA-Persona & Layout** 换了一个思路：**把大模型擅长的语义规划、习惯抽象与交叉审查，和立创真实器件库 + 确定性 Python 几何/物理求解器拆开**。你既可以从一句话“许愿”并在多轮对话里持续改板，生成带真实 LCSC 料号的原理图、物理与结构友好 PCB 布局及结构接口清单，也可以把已有的 `.eprj3` 工程丢进来按自己的习惯重构原理图、优化 PCB 布局或做电气与结构排查。

---

## v0.23.0 本地插件、Skill 与并行设计

从「设置 → 插件管理」展开「插件清单规范」，点击「生成示例插件模板」下载 `bench-demo.zip`。粘贴 ZIP 路径或选择解压后的目录即可安装。启停和卸载即时保存，原始包不受影响。页面也会检测大陆版和国际版 EDA 客户端、Arm GCC、ngspice 与 CadQuery。

安装示例后，在首页或旧图重排可选「打样示例 · 0805」，在「交付与成本」可以按需选择插件报价表。模板报价只用于演示，已标为过期。停用插件会撤下预设和报价表，并停用附带 Skill。重新启用时保留每条 Skill 原来的开关。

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

```powershell
eda-persona plugins install .\bench-demo.zip
eda-persona plugins list
eda-persona skills list
eda-persona skills enable hand-solder-dfm-guide
eda-persona skills import .\my-checklist
eda-persona verify-delivery $rev --scope pcba --plugin-price-table bench-demo/prices/demo.json
eda-persona plugins disable bench-demo
eda-persona plugins enable bench-demo
eda-persona plugins remove bench-demo
eda-persona skills disable my-checklist
eda-persona skills remove my-checklist
```

再次安装同 ID 的插件或导入同 ID 的本地 Skill 时，加 `--overwrite` 确认更新。生成期间可随时点击「新建硬件设计」继续发起任务，也可在其他会话中改板。工作区蓝点标记在途任务，点击可查看各自的事件与计时。后台完成只更新工作区并弹出提示。同一进程内仅原生 EDA 建图互斥，等待时事件流会显示排队提示。

## 交付与成本（v0.22）

在工作台打开已接受版本，先从「产物文件」导出原生制造文件，再到「交付与成本」选范围、填板数和报价，点击「核查交付并计价」。没有制造文件也可以估算成本。候选版只能预检，正式交付绑定当前已接受版及其内容摘要。系统止于导出，不会下单。装配卡上的「从该问题发起改板」会预填指令并打开 v0.19 范围确认，替代料也需要用户确认。

| 交付范围 | 放行条件 |
| --- | --- |
| `pcb_only` 制板 | 当版格式错误为零，网表一致，电气和布线无阻断。Gerber 压缩包、双面铜层和阻焊、钻孔及板框尺寸通过核查。无法解析的板框须人工复核。 |
| `pcba` 加做贴片 | 另查 UTF-16 或 UTF-8 分组 BOM、位号、料号、板面和贴装坐标。原生 PnP 按 Ref X/Y 对照封装原点，只有 Mid X/Y 时按中心核对。默认使用毫米、逆时针方向，位置和旋转容差分别为 0.05 mm 和 0.1°。 |
| `full_assembly` 带壳整机 | 另查外壳清单、壳体模型、STEP 位号覆盖、装配方向及已通过的闭合装配报告。缺模型、只有板体、插拔空间未验证或裸板模式均不放行整机。 |

版本根目录为 v1，后续版本使用对应的 `rev_N` 目录。将下方 `$rev` 换成要核查的目录。省略 `--out` 时，报告保存到本版目录。指定新的输出目录可得到带制造文件副本的独立清单。校验阻断或需要复核时，CLI 仍输出报告并返回非零退出码。

```powershell
.\.venv\Scripts\eda-persona.exe check-assembly $rev
.\.venv\Scripts\eda-persona.exe verify-delivery $rev --scope pcba --price-table prices.json --boards 10 --out outputs/batch-review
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

闭合装配以外底面为 Z 零点，沿用 `enclosure_spec.json`。默认检查 0.1 mm 壳内间隙，距阈值 0.001 mm 内须复核。板框左下、右下、左上三个基准点逐点比对，残差不得超过 0.01 mm。插头包络从设计快照的 `metadata.plug_models` 按位号读取，每项含 `width_mm`、`height_mm`、`depth_mm`。平放打印的 SCAD 保持不变。内置解析几何针对轴对齐长方体和轴向扫掠，异形器件、圆柱支柱按包围盒预警。可选扩展 `pip install ".[step]"` 提供 `mechanical.interference.check_step_pair`，用于精查已在同一装配坐标系下的两个 STEP 实体。

原生导出的 `mfg/<批次>/export.json` 保存来源版本、工程摘要、各文件 SHA-256 和单项错误。核查只读取最新一次导出，旧格式缺少来源证据时请重新导出。`assembly_report.json` 记录配准、覆盖与干涉位置。`delivery_manifest.json` 记录三档结论及各文件的相对路径和摘要。再次调用 `eda_persona_layout.manufacturing.validate.verify_manifest_integrity(path)` 可从 `tampered_files` 定位改动。请独立留存原始清单，SHA-256 校验无法认证同时被重写并重新计算摘要的文件和清单。

## v0.21 单极点 RC 仿真

启动工作台前，将本机 ngspice 控制台程序加入 `PATH`，或将 `NGSPICE_PATH` 设为可执行文件的完整路径。Windows 发行包若同时提供两个程序，优先使用 `ngspice_con.exe`。仿真只运行固定的理想阻容和电压源模板，不接受自定义脚本。仅验证选定支路，不能由此判断整板稳定性或 EMC。

1. 在工作台用离线 Mock 生成「单极点 RC 低通」，打开预览中的「仿真」。确认输入、输出、参考地与输出负载。留空表示空载，纯阻负载以 Ω 填写。
2. 锁定 C1，目标设为 100 Hz，运行 15k、16k、18k 三个候选。图上可移动指针或用左右键逐点读数。留空目标频率可只测量原支路。
3. 16 kΩ 配 100 nF 的标称截止频率约为 99.47 Hz，符合 ±1% 要求。R ±1%、C ±5% 的四个极限组合约覆盖 93.80–105.76 Hz，**不满足全容差 ±3%**。两项判定分别显示。
4. 从正式基准确认一项单器件改动会创建待审版本并重新测量。在「改版对照」核对差异后再决定是否接受。原有布局和布线保持不变，若器件已绑定料号，交付前还须核对实际料号和 DRC。

命令行可用仓库中的快照独立试跑。默认写入版本目录下的 `simulation/<job_id>/`，指定 `--out` 后写入该目录下的独立任务文件夹。

```powershell
.\.venv\Scripts\eda-persona.exe simulate-rc tests/fixtures/v21 --refs R1,C1 --input IN --output OUT --lock C1 --target-hz 100 --candidates 15k,16k,18k --out outputs/rc
```

候选为 E24 标准值，电容使用 `--capacitor-candidates 150nF,160nF,180nF`。存在外接负载时需要 `--load-confirmed` 确认，可同时给出 `--load-ohm`。每个任务单独保存参数、网表、原始日志和测量结果。缺引擎、超时、数据无效或量程不足时，查看本次 `result.json` 的诊断并重新运行。

## v0.20 固件核对

在工作台选择离线 Mock 和「STM32F030F4P6 固件样板」，生成后打开「固件」。点击信号行，可在原理图和 PCB 中同时定位 MCU 与对端。先在 v1 点「生成并构建」，再发出改板指令 **将 TEST_OUT 从 PA5 改接到 PA6**。确认改板范围并生成 v2 后，固件页会标明 U2.11 → U2.12 的变化。重建只更新所选版本的固件目录。

命令行可直接指定含工程快照的版本目录。会话根目录对应 v1，后续版本使用对应的 `rev_N` 子目录。把下方 `$rev` 换成实际版本目录。默认只核对并生成源码。加上 `--build` 后，若没有可用编译器或编译失败，命令返回非零退出码。

```powershell
$rev = ".\outputs\示例会话\rev_2"
.\.venv\Scripts\eda-persona.exe firmware-check $rev
.\.venv\Scripts\eda-persona.exe firmware-check $rev --build --out "$rev\firmware"
```

- 仅支持 **STM32F030F4P6 / TSSOP-20**。引脚依据 [ST DS9773 Rev 5](https://www.st.com/resource/en/datasheet/stm32f030f4.pdf#page=27) 图 9、表 11 和表 12。I2C1 使用 PA9、PA10 的 AF4。GPIO 输出用大写的 `*_OUT` 网络名，或在设计快照的 `metadata.gpio_outputs` 中显式列出大写网络名。保留晶振、供电、复位、启动与 SWD 引脚。
- 在 `PATH` 中提供 `arm-none-eabi-gcc`，或把 `ARM_GCC_PATH` 设为编译器文件或其 bin 目录，再启动工作台。内置最小寄存器模板参照 [STM32CubeF0 v1.11.5](https://github.com/STMicroelectronics/STM32CubeF0/tree/v1.11.5) 和 [RM0360 表 75](https://www.st.com/resource/en/reference_manual/dm00091010-stm32f030x4x6x8xc-and-stm32f070x6xb-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=557)，使用复位默认 HSI 8 MHz、I2C1 100 kHz 与外部上拉。默认不探测地址、不烧录、不打开串口。
- 默认输出到当前版本的 `firmware/`。只在 `generated/` 内更新模板，`user/app_main.c` 仅首次创建。`preferences.json` 的 `macro_prefix` 默认是 `BOARD`，与 `personal_style.json` 分开。`pinmap.json` 记录映射，`build.json` 记录构建和观测证据，`build/` 保存 ELF、MAP 和日志。当前版本重新构建后，台架与实板状态恢复为未验证。
- 可在版本目录提供 `sch_pins.json` 与 `pcb_pads.json`，采用完整的端点到网络对象，如 `{"U2.17":"SCL","J3.3":"SCL"}`，未连接脚可用 `null`。原生交付有快照时也可从工程回读 PCB。只有快照时允许预览与试编译，未核实焊盘或仍有未布通连接时不能判为可交付。台架应答和实板观测可在构建后手动记录，分别判定。

## 核心能力一览

v0.16 工作台默认生成裸板 Demo。打开「考虑外壳装配」后，布局会考虑导轨、接口净空和限高，并输出结构预览与装配接口清单（`enclosure_spec.json`）。机械安装孔采用无网络的 NPTH-3.2。模型只给了一个或三个孔时，系统会补齐四角安装孔，板框放不下时改用两个对角孔。CLI 和未传 `include_enclosure` 的 API 请求仍默认启用外壳装配。

侧边栏显示当前客户端版本和运行模式。全离线时可点「切半离线」，原生建图前也会自动尝试切换。切换影响所选客户端的全部窗口，重启后仍生效。设置 `EDA_PERSONA_OFFLINE_ONLY=1` 可停用模式探测、切换和原生建图。离线降级时，聊天卡片与工程预览会显示原因。

原生工程按实际引脚、型号、封装与阻容值校验立创料号，支持模块内正交连线、双层网格布线、GND 铺铜和保存后的官方 DRC。工作台可下载 Gerber、BOM、贴片坐标与 STEP，导出结果会标明 STEP 是否含器件模型。

半离线使用时，可设置 `LCEDA_LIBRARY_PROJECT` 指向一个含有真实器件库区块的文件夹工程，或放到 `~/.eda-persona/catalog/` 下。配置了 `EDA_PERSONA_CONFIG_DIR` 时，默认查找该目录下的 `catalog/`。未命中的器件继续通过客户端商城库检索。

```mermaid
flowchart LR
    U["自然语言需求 / 历史 .eprj3"] --> SP["Style Profiler<br/>提取个人画图习惯 DNA"]
    U --> AR["Architect Agent<br/>拓扑规划与器件选型"]
    SP -->|style_profile.json| SC["Schematic Agent<br/>按习惯排版 · 避让A4标题栏"]
    AR -->|网表与电源轨| SC
    SC -->|.esch2| PL["Placement + 确定性求解器<br/>物理约束 · DFM · 板壳协同"]
    PL -->|.epcb2 / CLI| CR["Critic Agent<br/>E0-E6电气算术 + 布局自愈"]
    CR -->|发现违例自动修复| SC
    CR -->|发现违例自动修复| PL
    CR -->|通过| OUT[".eprj3 工程 + 原理图/PCB/结构约束预览 + 结构接口清单"]
```

| 模块 | 解决什么问题 | 关键实现 |
| :--- | :--- | :--- |
| **个人习惯 DNA (`persona`)** | 原理图不顺手、不合团队规范 | 扫描历史 `.eprj3` 自动提取连线流派、信号流向、电源命名、常用封装与立创料号；支持一键双风格重构并强制校验**网表 100% 电气等价**、**A4 右下角标题栏 0 侵入**。 |
| **物理 + 外壳装配友好布局 (`placement`)** | AI 猜坐标乱摆、板子焊好不好做外壳 | 不替你画 3D 外壳，而是在 PCB 阶段就把结构边界规划好：自动识别板边接口（聚合 ≤2 条边）、去耦/晶振/DC-DC 微集群、模数隔离、M3 安装孔圆形禁布区、顶面按键/LED 窗口与限高分区，由确定性求解器算出无重叠低飞线布局，并输出结构约束预览与 `enclosure_spec.json` 坐标清单供结构软件对接。 |
| **E0–E6 电气算术 Critic (`critic`)** | 只看 DRC 容易“假绿灯”，上电才烧板 | 覆盖无源电源轨（E0）、跨轨耐压（E1）、串联件自短路（E2）、I²C 缺上拉（E3）、跨压域逻辑电平（E4）、并联 TVS 未接地且不误杀串联保险丝（E5）、极性反接与反相负压白名单（E6）；按位号聚合输出 P0–P3 分级与四态退出码（`0/1/2/3`），支持限轮自动修复。 |
| **立创真料库 & 双通道 EDA (`eda`)** | 占位方块没法投板、离线环境又要可测 | 检测到本机嘉立创EDA专业版时，通过 `lceda-pro` CLI 调用 **`batchSearchDevices` / `getByLcscIds`** 检索立创商城真实器件（优先基础库）、原生绘制原理图并跑 ERC、`importChanges` 同步真实封装与 3D 模型、按真实封装尺寸重算摆件，支持一键导出生产制造文件；无客户端时平滑降级为 0-Error 离线 `.eprj3` 双竖线流。 |
| **原生桌面端 & 跨供应商多角色编排 (`desktop` / `web` / `llm`)** | 配多家模型太折腾、只能单轮出图 | 提供 **`eda-persona desktop` 独立原生桌面窗口**（也可 `eda-persona ui` 浏览器运行）：支持 OpenAI Chat / **Responses (原生)** / Anthropic / Google Gemini / Ollama，支持**跨不同供应商/中转站给五角色分别指定模型 + 自动回退链**、实时思考流计时、**多轮对话改板（v1→v2→v3）**、工作区置顶/重命名/标注/删除、自定义本地工程保存目录与可自由隐藏的右侧预览面板。 |

---

## 快速上手（Windows PowerShell）

环境要求：**Python 3.11+**；如需启用立创商城真料检索、官方格式校验或真机打开，建议安装 **嘉立创EDA专业版 4.1.70+**（本机自动探测，也可用环境变量 `LCEDA_PRO_PATH` 指定）。

```powershell
git clone https://github.com/Dekeo/EDA-Persona-Layout.git
cd EDA-Persona-Layout
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop]"
.\.venv\Scripts\Activate.ps1
```

### 方式一：打开独立桌面应用或本地控制台（最推荐）

```powershell
# 独立原生桌面窗口（无需浏览器）
eda-persona desktop

# 或在浏览器中打开 http://127.0.0.1:8765/
eda-persona ui
```

所有配置与密钥仅保存在用户本机 `~/.eda-persona/`，不进入 Git 仓库：
- **供应商管理 & 跨家设置**：支持接入多家不同官方 API、中转站和本地 Ollama，支持完整 URL 开关、保存前拉取模型列表与一键测速；在「设置」里可把五个角色分别分配给不同供应商的模型、配置失败自动回退链，并选择默认本地工程保存文件夹；
- **三栏硬件对话工作台**：左侧工作区支持置顶、重命名、标注标签与删除会话；中间聊天区实时展示模型思考与计时，生成后可直接继续对话迭代改板（`v1 → v2 → v3`）或纯问答咨询；右侧可自由展开/隐藏的预览面板支持原理图 / PCB / 结构约束分页缩放、版本切换、一键在嘉立创EDA中打开和下载 `.eprj3` 工程包；
- **多厂商兼容性评测**：自由勾选不同供应商及旗下模型，一键跑同版本六案对比并按真实厂商自动去重计分。

### 方式二：一键跑通 6 个标准测试案例（3 正常 + 3 异常）

```powershell
eda-persona run-cases --out outputs/v08_cases
```

汇总报告位于 `outputs/v08_cases/suite_report.json`。每个案例都可以单独复现：

| 单案命令 | 预期结果 |
| :--- | :--- |
| `eda-persona run-cases --case case01_555_breathing_led` | 555 锂电充电板端到端闭环通过，Type-C 侧壁开孔与 LED 顶面窗口合规，0 重叠、0 标题栏侵入，输出 `.eprj3`、三张 SVG 预览与结构接口清单。 |
| `eda-persona run-cases --case case02_stm32_style_transfer` | STM32 最小系统分别重构为 `modular_netlabel` 与 `compact_signal_flow` 并可逆回抽风格，前后网表 100% 等价、0 标题栏侵入。 |
| `eda-persona run-cases --case case03_buck_control_placement` | 26 器件 `65 × 42 mm` 控制板优化布局，飞线降幅 ≥25%（当前实测 51.1%），接口/去耦/微集群 100% 达标，接口聚合在 ≤2 条边，输出结构约束预览与接口坐标清单。 |
| `eda-persona run-cases --case edge01_small_enclosure_conflict` | `7 × 5 mm` 固定板框触发契约冲突（退出码 `2`）并给扩容建议；`12 × 12 mm` 紧凑板开启双面回退后低矮被动件翻面且双层 0 重叠。 |
| `eda-persona run-cases --case edge02_sparse_profile_fallback` | 残缺风格 JSON 保留有效字段并回退默认栅格 `2.54 mm`；缺失封装和网标的参考工程不崩溃并输出非空 `warnings` 与 `fallback_fields`。 |
| `eda-persona run-cases --case edge03_critic_self_heal` | 注入 E6 极性反接、E3 I²C 缺上拉、去耦超距和 USB 错边错向后，初审全部检出，经 Critic 一轮闭环自动修复后回读复检为 0 违例。 |

### 方式三：作为 Agent Skill 装进 Codex / Claude Code / Antigravity

```powershell
eda-persona install-skill --target codex       # 也支持 --target claude / antigravity
# Cursor 或嘉立创专用 Agent 可用：
eda-persona install-skill --target custom --dest <宿主的skills目录>
```

技能说明书与命令速查见 [skills/eda-persona-layout/SKILL.md](skills/eda-persona-layout/SKILL.md)。

### 常用 CLI 命令速查

[单页重排、增量学习和个人风格 API](docs/v0.15_personal_style.md) 介绍如何确认偏好、撤销学习和核对副本。

```powershell
# 1. 一句话许愿生成（默认离线 mock；配好供应商后传 --provider active）
eda-persona wish "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --out outputs/case01

# 2. 已有工程：提取个人风格 / 原理图重构 / 物理板壳布局 / 电气+布局审计
eda-persona profile-extract <历史工程目录> --out outputs/my_style.json
eda-persona restyle <工程目录> --profile modular_netlabel --out outputs/restyled
eda-persona diff-learn <生成工程目录> <手改工程目录>
eda-persona place <工程目录> --out outputs/placed --compare-baseline --export-enclosure
eda-persona audit <工程目录> --json-out outputs/audit.json

# 3. 嘉立创EDA 真机校验、打开与事务写回（GUI 打开工程期间严禁并发改写磁盘源文件）
eda-persona format-check <工程目录>
eda-persona open-in-eda <工程目录> --live
eda-persona live-apply <工程目录>              # 默认 dry-run 预览，加 --live 真机执行

# 4. 同一中转站多模型评测并同步到验收表
eda-persona provider-add --name Relay --vendor custom --model gpt-4.1-mini --api-style openai_responses --url https://your-relay.example --api-key-env RELAY_API_KEY
eda-persona provider-models Relay --save
eda-persona eval-models --from-saved --only-profile Relay --out benchmarks/runs
$summary = Get-ChildItem benchmarks/runs/*/summary.json | Sort-Object LastWriteTime -Descending | Select-Object -First 1
eda-persona sync-acceptance $summary.FullName --acceptance ACCEPTANCE.md

# 5. 运行全量回归测试与代码检查
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
```
