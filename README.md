# EDA-Persona & Layout

> **懂习惯、守物理的多智能体硬件协同设计系统（面向嘉立创EDA专业版）**
>
> 统一参赛话题：**#嘉立创EDA AI生态热身赛**

[![Track](https://img.shields.io/badge/Track-AI%20Agent%20%E8%B5%9B%E9%81%93-blue)](#)
[![EDA](https://img.shields.io/badge/EDA-%E5%98%89%E7%AB%8B%E5%88%9BEDA%20%E4%B8%93%E4%B8%9A%E7%89%88%20CLI%20%2B%20.eprj3-orange)](#)
[![Python](https://img.shields.io/badge/Python-3.11%2B-green)](#)
[![License](https://img.shields.io/badge/License-MIT-lightgrey)](LICENSE)

---

## 一、 项目背景与核心痛点

当前 AI 辅助硬件设计主要存在两大真实工程痛点：

1. **原理图风格“千篇一律”，无法迎合个人/团队习惯**：不同工程师与实验室对连线流派（网络标签模块化卡片风 vs 直接连线信号流风）、信号流向（左进右出）、电源/网络命名规范、默认阻容封装与立创基础库选型偏好差异很大。现有 AI 画出的原理图往往“能连通但不好读、二次修改成本高”。
2. **PCB 布局缺乏物理合理性**：纯大模型直接猜测 `(x, y)` 坐标极易造成器件重叠、接插件未靠板边、去耦电容远离电源引脚、晶振与 DC-DC 功率回路过大、飞线杂乱交叉等问题，无法直接进入布线与打样阶段。

**EDA-Persona & Layout** 采用 **“个人习惯 DNA 提取 + 物理约束确定性布局求解 + 多 Agent 协同闭环审查”** 架构，既支持从自然语言需求全流程“许愿式”生成，也支持导入已有 `.eprj3` 工程进行一键风格重构与 PCB 布局优化。

---

## 二、 系统架构（双通道 + 五角色协同）

```mermaid
flowchart LR
    U["用户需求 / 历史 .eprj3 工程"] --> SP["Style Profiler Agent<br/>个人习惯 DNA 提取"]
    U --> AR["Architect Agent<br/>架构拆解与立创选型"]
    SP -->|style_profile.json| SC["Schematic Agent<br/>按个人习惯绘制原理图"]
    AR -->|结构化网表与BOM| SC
    SC -->|.esch2 / 网表| PL["Placement Agent + Python 求解器<br/>物理约束提取 & 确定性几何布局"]
    PL -->|.epcb2 / CLI 写入| CR["Critic Agent<br/>规则 + 视觉闭环审查"]
    CR -->|违例修复指令| SC
    CR -->|布局微调指令| PL
    CR -->|验收通过| OUT["可打开的 .eprj3 工程 + 量化评测报告 + SVG 预览"]
```

### 双通道 EDA 接入
- **离线通道（`.eprj3` 明文工程引擎）**：直接解析与生成嘉立创EDA专业版文件夹化工程（`*.eprj3`、`sch/*.esch2`、`pcb/*.epcb2`），支持离线风格分析、布局求解、SVG 可视化预览与批量自动化评测。
- **在线通道（`lceda-pro` CLI 桥接）**：对接嘉立创EDA专业版内置 CLI（`doctor` / `session` / `invoke`）及官方 Skill，驱动本地客户端执行器件放置、连线、网表读取与 DRC 核验。

---

## 三、 迭代路线图（持续更新中）

- [x] **v0.0.1（项目启动）**：立项方案定稿、仓库初始化、中文 README 与目标验收表建立
- [x] **v0.1（底座打通）**：`.eprj3` 双竖线流读写解析器、结构校验器、SVG 预览器与 `lceda-pro` CLI 桥接层（46 项测试通过，真实 88 器件工程往返无损）
- [x] **v0.2（痛点一攻克）**：官方 `lceda-pro format validate` 0-Error 合规补齐 + `Style Profiler` 个人习惯 DNA 提取器 + `SchematicRestyler` 原理图风格化重构引擎（58 项测试通过，网表 100% 电气等价，0 侵入 A4 标题栏）
- [x] **v0.3（痛点二攻克）**：物理约束 + 板壳机电协同 PCB 布局求解器 + 嘉立创 DFM 布局门禁 + 外壳联动交接包（`enclosure_spec.json` / SVG / `.scad`）
- [x] **v0.4** 五角色许愿与工程改造、十家模型配置、E0–E6 算术审查、限轮修复和交付前网表回读。
- [x] **v0.6** 本机自定义供应商、短请求测速、激活配置、同版本评测与本地 Web 工作台。
- [x] **v0.5** 六个标准案例、厂商评测引擎、官方格式校验与工程打开命令。离线基线 6/6，在线成绩按实测记录。
- [x] **v0.7** 原生 Responses、模型列表、多模型评测、Agent Skill 安装、PCB 事务写回与健康探测、验收表同步和演示分镜。
- [ ] **v1.0（最终交付）** 真实多厂商榜单、老师与社区反馈、演示视频。

---

## 四、 目标验收表（概要）

完整验收细则、测试用例命令及多模型厂商实测记录见 [ACCEPTANCE.md](ACCEPTANCE.md)。

| 类别 | 编号 | 验收项 | 目标状态 |
| :--- | :--- | :--- | :--- |
| 核心模块 | M1 | `.eprj3` 读写解析 + `lceda-pro` CLI 桥接双通道 | 已完成 (`v0.1.0`) |
| 核心模块 | M2 | `Style Profiler` 个人习惯提取与风格化原理图生成 | 已完成 (`v0.2.0`) |
| 核心模块 | M3 | 物理约束 + 板壳协同确定性 PCB 布局求解器（飞线降幅 ≥25%，0 重叠，外壳联动） | 已完成 (`v0.3.0`) |
| 核心模块 | M4 | Multi-Agent 协同闭环 + Critic 自动检错修复 | 已完成 (`v0.4.0`) |
| 核心模块 | M5 | 统一多模型适配层与同版本同样例自动化评测 | v0.5 矩阵与离线基线已验证，在线厂商成绩待测 |
| 正常测试 | T1 | 案例 1：Type-C 供电 555/LED 呼吸灯充电板端到端闭环 | 已验证 (`v0.4.0`) |
| 正常测试 | T2 | 案例 2：STM32/ESP32 最小系统板双风格迁移对比 | 已验证 (`v0.2.0`) |
| 正常测试 | T3 | 案例 3：带 Type-C + Buck DC-DC + 晶振控制板物理与板壳协同布局优化 | 已验证 (`v0.3.0`) |
| 异常测试 | E1 | 异常 1：板框尺寸过小触发空间冲突拦截与扩容/双面建议 | 已验证 (`v0.3.0`) |
| 异常测试 | E2 | 异常 2：参考风格残缺或器件缺货时自动降级并输出告警 | 已验证 (`v0.2.0`) |
| 异常测试 | E3 | 异常 3：去耦电容、接口和螺柱禁布违例的检出与重新布局 | 已验证 (`v0.3.0`) |

---

## 五、 快速开始（开发初始化阶段）

```bash
# 1. 克隆仓库
git clone https://github.com/Dekeo/EDA-Persona-Layout.git
cd EDA-Persona-Layout

# 2. 安装开发依赖（Python 3.11+）
pip install -e ".[dev]"

# 3. 运行测试套件（随版本迭代持续扩充）
pytest
```

### v0.7 安装与完整复现（PowerShell）

在仓库根目录使用 Python 3.11+。可通过环境变量 `LCEDA_PRO_PATH` 指向本机嘉立创EDA专业版可执行文件。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\Activate.ps1
eda-persona install-skill --target codex
eda-persona run-cases --out outputs/v07_cases
$suite = Get-Content -Raw -Encoding utf8 outputs/v07_cases/suite_report.json | ConvertFrom-Json
$board = Split-Path $suite.results[0].artifacts.eprj3
eda-persona format-check $board
eda-persona live-apply $board
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
```

预期六案全部 PASS。安装了官方 CLI 时检查每份源文件的 error 列。默认 `live-apply` 展示两个待执行命令及 JS 摘要。执行真机写回时，先 `eda-persona open-in-eda $board --live`，在目标工程点选 PCB 页，再运行 `eda-persona live-apply $board --live`；有多个会话时用 `--session ID` 指定。摆件进入同一撤销组，健康表另列器件数、网络数、飞线数与 DRC 叶节点数。任何一步失败，命令返回非零。GUI 打开工程期间严禁从磁盘覆盖同一份源文件。

`install-skill` 还支持 `--target claude`、`--target antigravity`。Cursor 或嘉立创专用 Agent 可用 `--target custom --dest <宿主的skills目录>`，安装器会创建 `eda-persona-layout` 子目录。已有同名技能时用 `--force` 更新。源码与 wheel 均包含技能；自定义资源根可设 `EDA_PERSONA_SKILL_DIR`。命令决策树与参数见[技能包](skills/eda-persona-layout/SKILL.md)。录屏和审图分别使用[演示脚本](docs/demo_script.md)与[反馈记录表](docs/expert_review_log.md)。

### 本地控制台与自定义供应商

从仓库根目录运行 `eda-persona ui`，浏览器会打开 [本地控制台](http://127.0.0.1:8765/)。使用 `eda-persona ui --port 8766 --no-browser` 可指定端口并手动打开页面。按 Ctrl+C 关闭服务。

- **供应商管理**。选择内置预设或添加自定义连接，填写模型、请求地址和凭据。完整 URL 开关适用于中转专用端点。关闭时按协议补全路径。高级选项支持自定义认证头、前缀和评测开关。编辑时留空 API Key 会保留已有密钥。
- **硬件工作台**。输入需求并选择风格，使用 Mock 可直接离线生成。使用「当前激活供应商」可调用已配置模型。页面显示五角色步骤、布局指标、Critic 分级及三张 SVG。工程和板壳文件保存在 `outputs/ui/` 下的独立运行目录。
- **模型列表**。填写请求地址与凭据即可测速。在「高级选项」选上游格式，可使用 `Responses (原生)`。「获取模型列表」支持保存前拉取、按关键词过滤、点击添加或设为默认，也可手动输入 ID。根域名自动补全生成路径，带版本的中转前缀按原样使用。
- **兼容性评测**。展开供应商并逐个勾选模型和案例。报告显示推断的厂商、逐模型通过率和耗时。同一中转站可评测多家厂商，多个同厂模型只计一家。

本机配置保存在 `~/.eda-persona/providers.json`。可用 `EDA_PERSONA_CONFIG_DIR` 指向 Git 仓库外的私有目录。直接填写的密钥以明文保存在该文件中。使用环境变量时，文件只需记录变量名。CLI 交互输入密钥时会隐藏输入。直接密钥的优先级高于环境变量。

```powershell
eda-persona provider-add --name "我的模型" --vendor openai --model gpt-4.1-mini --url https://api.openai.com/v1 --api-key-env OPENAI_API_KEY --activate
eda-persona providers
eda-persona provider-test "我的模型"
eda-persona provider-use "我的模型"
eda-persona wish "USB-C 供电的 555 呼吸灯" --provider active --out outputs/my-wish
eda-persona run-cases --provider active --case case01_555_breathing_led
eda-persona eval-models --from-saved --case case01_555_breathing_led
eda-persona provider-remove "我的模型"
```

`wish` 和 `run-cases` 默认使用 Mock。`eval-models --provider active` 只评测当前配置，`--from-saved` 读取所有启用评测的配置。JSON 与 Markdown 报告沿用 `benchmarks/` 输出路径，复现命令引用配置名称。单个配置可用 `--only-profile "我的模型"` 筛选。

### 同一中转站的多厂商实测

单中转站、多模型的六案实测可用以下命令复现。先用实际的中转站域名、模型 ID 与凭据环境变量配置，评测的运行目录由命令打印。验收表会选取每家表现最好的同一模型运行，逐案记录保留所有模型。

```powershell
eda-persona provider-add --name Relay --vendor custom --model gpt-4.1-mini --api-style openai_responses --url https://relay.example --api-key-env RELAY_API_KEY
eda-persona provider-models Relay --save
# 只保存匹配的可选模型时可用 provider-models Relay --filter claude --save
eda-persona eval-models --from-saved --only-profile Relay --out benchmarks/runs
$summary = Get-ChildItem benchmarks/runs/*/summary.json | Sort-Object LastWriteTime -Descending | Select-Object -First 1
eda-persona sync-acceptance $summary.FullName --acceptance ACCEPTANCE.md
```

### v0.5 六个标准案例

在仓库根目录激活 `.venv` 后，执行 `eda-persona run-cases --out outputs/v05_cases`。总表在 `outputs/v05_cases/suite_report.json`，包含每个案例的实测指标、产物路径及逐文件官方校验计数。重复运行保留上一轮工程。任一案例失败时命令返回非零。

| 单案命令 | 预期结果 |
| --- | --- |
| `eda-persona run-cases --case case01_555_breathing_led` | 555 锂电充电板通过审查，Type-C 侧壁开口和 LED 顶盖窗口合规。0 重叠、0 标题栏侵入，交付工程、三张 SVG 和外壳规格及 SCAD。 |
| `eda-persona run-cases --case case02_stm32_style_transfer` | 从两份 STM32 工程回抽出各自的连线与电源命名风格，逐脚网表等价，标题栏侵入为 0。 |
| `eda-persona run-cases --case case03_buck_control_placement` | 26 器件、65 × 42 mm 控制板飞线降幅 ≥25%，接口、去耦和微集群全部达标，接口最多占两条边，交付外壳 JSON 与 SCAD。 |
| `eda-persona run-cases --case edge01_small_enclosure_conflict` | 7 × 5 mm 板框触发退出码 2 并建议扩容。12 × 12 mm 单面排不下，启用双面后低矮被动件翻面，0 重叠。两阶段均符合预期时案例返回 0。 |
| `eda-persona run-cases --case edge02_sparse_profile_fallback` | 画像保留有效的 VSS 偏好，网格回退为 2.54 mm。缺封装和网标的参考工程产生非空 warnings 与 fallback_fields。 |
| `eda-persona run-cases --case edge03_critic_self_heal` | 初审定位 E6 反接、E3 缺上拉、去耦超距、USB 错边错向。修复后回读工程复检，退出码 0、违例 0。 |

### 同版本模型评测与真机命令

默认使用 mock。Case 01 的 Architect 调用选定模型生成拓扑，Case 02 至 Edge 03 使用固定输入复核设计工具链。报告逐案列出模型请求次数。配置文件可在顶层用 `case_ids` 指定子集，也可重复传入 `--case`。各模型共用一次选定的案例集合。

```powershell
eda-persona eval-models --config benchmarks/models.example.json --out benchmarks/runs --only-vendor mock
eda-persona format-check outputs/v05_cases/case01_555_breathing_led/555-Breathing-Light
eda-persona open-in-eda outputs/v05_cases/case01_555_breathing_led/555-Breathing-Light
```

十个云端或本地厂商模板与 mock 配置见 [models.example.json](benchmarks/models.example.json)。按账号实际可用的模型标识填写 `model`。中转站可覆盖 `base_url`、`api_style`、`api_key_env`，密钥由对应环境变量提供。Ollama 需在本机运行并已加载所配置模型。运行后查看 `benchmarks/runs/<run_id>/summary.json`、各厂商 JSON 与 `benchmarks/MODEL_COMPATIBILITY.md`。报告保留配置模型名及服务端返回的版本，同一厂商多个通过模型计一次。[离线基线示例](benchmarks/baseline_mock_report.md)

`format-check` 对每个源文件列出 error、warning、info 计数。客户端可通过 `LCEDA_PRO_PATH` 指定。未安装时案例表将官方校验标为 SKIP，也可显式传入 `--skip-official-validate`。`open-in-eda` 默认打印命令，加 `--live` 打开工程，加 `--headless` 选择隐藏窗口。

### v0.4 许愿、审查与工程改造

```powershell
.\.venv\Scripts\eda-persona.exe providers
.\.venv\Scripts\eda-persona.exe wish "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --provider mock --out outputs/case01
.\.venv\Scripts\eda-persona.exe audit outputs/case01/555-Breathing-Light --json-out outputs/case01/audit.json
```

`wish` 默认使用离线 `mock`。555 电路使用 TP4056 给带保护的单节锂电池充电，开关接通后由升压模块向 NE555 提供 5.1 V。STM32、ESP32 和 Buck 模板可分别用对应关键词调用。`--profile` 接受预设名或 JSON 路径，重复传入 `--ref` 可从历史工程提取风格。参考工程不可读时，降级原因写入 `workflow_trace.json`。

切换模型时先按 `.env.example` 在当前进程环境中设置所选厂商的变量，再传入 `--provider`。可用 `--model` 覆盖模型名或豆包接入点 ID，用 `--base-url` 指定 API 根地址，用 `--critic-provider` 增加独立复核。Ollama 默认连接本机 11434 端口，模型需已在本地安装。真实模型接收设计需求与风格，复核模型接收确定性审查结果。

已有工程可通过 Python 接口改造，输入和输出使用独立目录。

```python
from pathlib import Path
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider

workflow = HardwareWorkflowOrchestrator(UnifiedLLMClient(resolve_provider("mock")))
result = workflow.run_upgrade(
    Path("outputs/case01/555-Breathing-Light"),
    Path("outputs/upgraded"),
    style_preset_or_path="compact_signal_flow",
    max_repair_rounds=3,
)
print(result.exit_code, result.artifacts)
```

成功后，输出目录包含工程子目录、三张 SVG 预览、风格画像、外壳 JSON 与 OpenSCAD 文件、Critic 报告和逐步追踪。退出码 `0` 表示通过，`1` 表示仍有电气或版面违例，`2` 表示契约冲突，`3` 表示配置、环境或读写失败。审查保留 P2 电气裕量提示。布局违例会拦截交付。固定外壳可在 `--enclosure` JSON 中设置 `fixed_cavity`、`board_width_mm`、`board_height_mm` 和 `max_internal_height_mm`。失败运行可从输出目录的报告与追踪中查看原因。

本里程碑交付到 PCB 布局阶段。离线模板使用抽象符号、引脚网表和封装包络。投板前仍需核对库封装和焊盘、完成布线并运行客户端 DRC。

### PCB 布局与外壳导出

```powershell
.\.venv\Scripts\eda-persona.exe demo-eprj3 --out outputs/input
.\.venv\Scripts\eda-persona.exe place outputs/input/TypeC-Status --out outputs/placed --compare-baseline --export-enclosure
.\.venv\Scripts\eda-persona.exe layout-eval outputs/placed/TypeC-Status
```

`--enclosure profile.json` 可覆盖壳体参数。`--allow-dual-side` 允许在单面求解失败后尝试翻面放置高度不超过 1.2 mm 的低矮被动件。无可行布局时，命令返回非零退出码并报告约束冲突及板框尺寸建议。

新建器件时用 `width_mm`、`footprint_depth_mm` 指定平面尺寸，用 `height_mm` 指定 Z 高度。读入旧工程时沿用原生 `HeightMm` 作为封装纵深，缺失的 Z 高度取 1.5 mm。默认 PCB 厚度为 1.6 mm、支撑高度为 2 mm，两者均可在壳体参数中调整。交接包的 XY 原点在板框左下，Z 原点在底壳外底面，开孔宽高各增加 0.4 mm 总装配余量。

基线和优化版均按每个网络的器件中心到质心的星型长度估算飞线。交叉数统计不同网络线段的内部交点。微集群默认使用器件中心距离，提供供电脚偏移后，去耦距离从该引脚起算。

---

## 六、 开源协议与参赛声明

本项目采用 [MIT License](LICENSE) 开源，为赛事期间全新立项并持续迭代开发。

**#嘉立创EDA AI生态热身赛**
