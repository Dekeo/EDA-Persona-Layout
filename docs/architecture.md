# EDA-Persona & Layout 技术架构设计（RFC v0.1）

## 1. 核心设计原则

1. **LLM 与确定性几何计算解耦**：
   - 大模型擅长**电路语义理解、个人习惯抽象、物理规则提取与审查诊断**；
   - 确定性 Python 求解器擅长**无重叠几何排布、飞线最短化、引脚距离约束与冲突检测**。
   - 这种解耦不仅让 PCB 布局质量远超纯 LLM 盲猜坐标，也让不同参数规模与厂商的模型都能稳定通过统一测试用例。

2. **离线 `.eprj3` 与在线 `lceda-pro` CLI 双通道并轨**：
   - 所有核心逻辑围绕中间领域模型（`CircuitDesign` / `StyleProfile` / `PlacementConstraint` / `BoardLayout`）运转；
   - 底层提供两个可插拔后端：
     - `Eprj3Backend`：直接读写嘉立创EDA专业版 `.eprj3` 文件夹格式（`*.eprj3` 单 JSON 索引 + `sch/<SchematicTitle>/<Sheet>.esch2` + `pcb/<PcbTitle>.epcb2`，双竖线记录流 `header||body|`，原理图单位 `10 mil / 0.01 inch`、PCB 单位 `1 mil / 0.001 inch`），并附带 SVG 渲染预览，实现无客户端依赖的快速开发与 CI 自动化评测；
     - `LcedaCliBackend`：封装 `lceda-pro doctor / session / invoke` 命令桥接，用于嘉立创EDA专业版真机联调、立创实时选型与最终 DRC/制造输出。

## 2. 计划目录结构

```text
EDA-Persona-Layout/
├── README.md                    # 中文主文档（含参赛话题与快速开始）
├── ACCEPTANCE.md                # 目标验收表与多模型实测矩阵
├── pyproject.toml               # Python 项目配置
├── docs/
│   └── architecture.md          # 本架构说明
├── src/eda_persona_layout/
│   ├── __init__.py
│   ├── cli.py                   # 统一命令行入口
│   ├── core/                    # 领域模型（原理图/网表/PCB/物理约束/风格画像）
│   ├── eda/                     # .eprj3 读写校验器 + lceda-pro CLI 桥接 + SVG 预览
│   ├── persona/                 # Style Profiler（习惯提取与风格化原理图排版）
│   ├── placement/               # 物理约束提取 + 确定性 PCB 布局求解器 + 评测指标
│   ├── llm/                     # 统一多模型 Provider 适配层（兼容多家云端与本地 Ollama）
│   └── agents/                  # Architect / Schematic / Placement / Critic 协同工作流
├── skills/                      # 面向 Claude Code / Antigravity / 嘉立创 Agent 的 Skill 封装
├── cases/                       # 3 个正常测试案例 + 3 个异常测试案例
├── benchmarks/                  # 各版本进化数据与多模型实测日志
└── tests/                       # 自动化单元测试与集成测试
```
