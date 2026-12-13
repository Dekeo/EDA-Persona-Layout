<h1 align="center">EDA-Persona & Layout</h1>

<p align="center"><strong>懂画图习惯、守物理规则、提前为外壳装配留好边界的嘉立创EDA 多智能体硬件助手</strong></p>

<p align="center">#嘉立创EDA AI生态热身赛</p>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v0.21.0-blue" alt="Version">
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
