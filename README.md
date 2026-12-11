<h1 align="center">EDA-Persona & Layout</h1>

<p align="center"><strong>懂画图习惯、守物理规则、顺带把外壳也一起想明白的嘉立创EDA 多智能体硬件助手</strong></p>

<p align="center">#嘉立创EDA AI生态热身赛</p>

<p align="center">
  <a href="ACCEPTANCE.md"><img src="https://img.shields.io/badge/Version-v0.7.0-blue" alt="Version"></a>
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

所以 **EDA-Persona & Layout** 换了一个思路：**把大模型擅长的语义规划、习惯抽象与审查，和确定性 Python 几何/物理求解器拆开**。你既可以从一句话“许愿”生成整套原理图、PCB 布局和外壳草图，也可以把已有的 `.eprj3` 工程丢进来按自己的习惯重构原理图、优化 PCB 布局、或者做一次彻底的电气与结构排查。

---

## 核心能力一览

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
    CR -->|通过| OUT[".eprj3 工程 + 三张SVG + 外壳JSON/SCAD"]
```

| 模块 | 解决什么问题 | 关键实现 |
| :--- | :--- | :--- |
| **个人习惯 DNA (`persona`)** | 原理图不顺手、不合团队规范 | 扫描历史 `.eprj3` 自动提取连线流派、信号流向、电源命名、常用封装与立创料号；支持一键双风格重构并强制校验**网表 100% 电气等价**、**A4 右下角标题栏 0 侵入**。 |
| **物理 + 板壳协同布局 (`placement`)** | AI 猜坐标乱摆、板子做好做不了外壳 | 自动识别板边接口、去耦/晶振/DC-DC 微集群、模数隔离、M3 螺丝柱圆形禁布区与顶盖按键/LED 对齐，由确定性求解器算出无重叠低飞线布局，并同步导出 **`enclosure_spec.json`、`enclosure_preview.svg` 和可直接编译的 OpenSCAD 3D 外壳 `enclosure_shell.scad`**。 |
| **E0–E6 电气算术 Critic (`critic`)** | 只看 DRC 容易“假绿灯”，上电才烧板 | 覆盖无源电源轨（E0）、跨轨耐压（E1）、串联件自短路（E2）、I²C 缺上拉（E3）、跨压域逻辑电平（E4）、TVS 未接地（E5）、极性反接与反相负压白名单（E6）；按位号聚合输出 P0–P3 分级与四态退出码（`0/1/2/3`），支持限轮自动修复。 |
| **双通道 EDA 接入 (`eda`)** | 没装客户端也能测、装了客户端能真机联动 | 离线完整读写嘉立创EDA专业版 `.eprj3` 双竖线流（原理图 `10 mil` / PCB `1 mil`，兼容 `\|\|\|` 墓碑空壳与前置库区块保留）；在线通过 `lceda-pro` CLI 执行 `format validate`、`open`、事务化 `live-apply` 与实时健康探测。 |
| **极简本地控制台 & 多模型 (`web` / `llm`)** | 配 API 和测多家模型太麻烦 | 零前端构建依赖的 `eda-persona ui` 本地控制台（参考 CC Switch 极简体验）：支持 OpenAI Chat / **Responses (原生)** / Anthropic / Google Gemini / Ollama，支持**完整 URL 开关、保存前拉取模型列表、一键测速**，以及同一中转站多模型自动推断厂商去重评测。 |

---

## 快速上手（Windows PowerShell）

环境要求：**Python 3.11+**；如需运行嘉立创官方格式校验或真机打开，建议安装 **嘉立创EDA专业版 4.1.70+**（本机已自动探测常见路径，也可用环境变量 `LCEDA_PRO_PATH` 指定）。

```powershell
git clone https://github.com/Dekeo/EDA-Persona-Layout.git
cd EDA-Persona-Layout
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\Activate.ps1
```

### 方式一：打开本地 Web 控制台（最推荐）

```powershell
eda-persona ui
```

浏览器会自动打开 `http://127.0.0.1:8765/`（仅监听本机，密钥只存在用户目录 `~/.eda-persona/providers.json`，不进入 Git 仓库）：
- **供应商管理**：填名称、Key、请求地址就能直接测速；展开「高级选项」可切换上游格式（含 `Responses (原生)`）、一键**获取模型列表**并搜索勾选多个模型；
- **硬件工作台**：输入自然语言需求、选画图风格（支持离线 Mock 或已激活真实模型），页面直接展示五角色过程、Critic 分级结果和原理图 / PCB / 板壳叠加三张 SVG；
- **多厂商评测**：展开中转站勾选不同厂商模型，一键跑同版本对比并按真实归属厂商自动去重计分。

### 方式二：一键跑通 6 个标准测试案例（3 正常 + 3 异常）

```powershell
eda-persona run-cases --out outputs/v07_cases
```

汇总报告位于 `outputs/v07_cases/suite_report.json`。每个案例都可以单独复现：

| 单案命令 | 预期结果 |
| :--- | :--- |
| `eda-persona run-cases --case case01_555_breathing_led` | 555 锂电充电板端到端闭环通过，Type-C 侧壁开孔与 LED 顶盖窗口合规，0 重叠、0 标题栏侵入，输出 `.eprj3`、三张 SVG 和外壳 JSON/SCAD。 |
| `eda-persona run-cases --case case02_stm32_style_transfer` | STM32 最小系统分别重构为 `modular_netlabel` 与 `compact_signal_flow` 并可逆回抽风格，前后网表 100% 等价、0 标题栏侵入。 |
| `eda-persona run-cases --case case03_buck_control_placement` | 26 器件 `65 × 42 mm` 控制板优化布局，飞线降幅 ≥25%（当前实测 51.1%），接口/去耦/微集群 100% 达标，接口聚合在 ≤2 条边，输出外壳 JSON 与 SCAD。 |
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

```powershell
# 1. 一句话许愿生成（默认离线 mock；配好供应商后传 --provider active）
eda-persona wish "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --out outputs/case01

# 2. 已有工程：提取个人风格 / 原理图重构 / 物理板壳布局 / 电气+布局审计
eda-persona profile-extract <历史工程目录> --out outputs/my_style.json
eda-persona restyle <工程目录> --profile modular_netlabel --out outputs/restyled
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

---

## 当前实测表现与坦诚边界

**已经跑通并有自动化证据的部分：**
- **135 项测试全部通过**（屏蔽 EDA 客户端和外网时 131 项通过，4 项官方 CLI 测试按预期跳过），`ruff check` 与 `format --check` 全绿；
- **官方格式强校验**：6 个标准案例共 27 份 `.esch2` / `.ecfg` / `.epcb2` 经 Windows 嘉立创EDA专业版 `4.1.128` `format validate` 实测 **0 error、0 warning**；
- **布局量化提升（Case 03，26 器件 `65 × 42 mm`）**：相对均匀网格基线，估算飞线总长从 `1004.28 mm` 降到 `490.78 mm`（**-51.1%**），交叉数从 `96` 降到 `31`（**-67.7%**），所有接口/去耦/微集群 100% 达标；
- **3D 外壳联动**：生成的 `enclosure_shell.scad` 经 OpenSCAD 实测编译为 4,296 个三角面的完整底壳与顶盖。

**当前边界与已知限制（绝不夸大）：**
- 目前交付到 **原理图 + PCB 物理/板壳布局 + 外壳草图** 阶段，不含自动布线；离线模板使用抽象符号与封装包络，投板前需在嘉立创EDA中核对具体库封装、完成布线并跑客户端 DRC；
- 实测真机 `live-apply` 在**含真实封装库**的工程上可正常事务提交摆件与健康探测；纯离线生成的独立副本因未内嵌官方 `FOOTPRINT` 库区块，客户端会读到 0 个可摆件器件并安全拦截写回（详见 [ACCEPTANCE.md](ACCEPTANCE.md)）；
- 在线 6~10 家真实云端/本地模型厂商实测榜单与三位电子信息老师的审图反馈正在收集与整理中。

---

## 迭代路线与相关文档

- [x] **v0.1** `.eprj3` 双竖线流读写解析、真实 88 器件工程往返无损、`lceda-pro` CLI 桥接与 SVG 预览
- [x] **v0.2** 官方 `format validate` 0-Error 合规、个人习惯 DNA 提取（`Style Profiler`）与网表等价原理图重构
- [x] **v0.3** 物理约束 + 板壳机电协同 PCB 布局求解器、量化评测与外壳三件套导出（JSON / SVG / SCAD）
- [x] **v0.4** 五角色许愿与改造编排、十家主流厂商统一适配层、E0–E6 电气算术 Critic 与闭环自愈
- [x] **v0.5** 6 个可运行标准案例库 `cases/`、小模型 JSON 归一化、同版本多厂商评测矩阵与真机命令
- [x] **v0.6** CC Switch 风格本机供应商配置中心、一键测速与零依赖本地 Web 控制台
- [x] **v0.7** 极简表单 + OpenAI Responses 原生协议 + 模型列表拉取、Agent Skill 安装、`live-apply` 与验收表同步
- [ ] **v1.0** 真实 6~10 家全球模型厂商同版本榜单、嘉立创真机与 3D 外壳截图、完整演示视频
- [ ] **v1.1+** 落地三位电子信息老师审图迭代、立创基础库省钱替代与功耗降额检查、GitHub Pages 在线展示页

更多材料：[目标验收表与实测矩阵 (ACCEPTANCE.md)](ACCEPTANCE.md) · [专家规则与 DFM 基线](docs/expert_knowledge_baseline.md) · [演示视频脚本](docs/demo_script.md) · [老师与社区反馈记录表](docs/expert_review_log.md)
