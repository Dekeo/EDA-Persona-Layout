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
- [ ] **v0.4（多 Agent 许愿闭环）**：`Architect → Schematic → Placement → Critic` 完整协同闭环与统一多模型 Provider 适配层
- [ ] **v0.5（多模型实测与真机验证）**：3 个正常案例 + 3 个异常案例全量验证、多厂商模型实测记录与嘉立创EDA真机联调
- [ ] **v1.0（最终交付）**：Agent Skill 封装、一键复现脚本、A/B 对比演示视频与完整文档

---

## 四、 目标验收表（概要）

完整验收细则、测试用例命令及多模型厂商实测记录见 [ACCEPTANCE.md](ACCEPTANCE.md)。

| 类别 | 编号 | 验收项 | 目标状态 |
| :--- | :--- | :--- | :--- |
| 核心模块 | M1 | `.eprj3` 读写解析 + `lceda-pro` CLI 桥接双通道 | 已完成 (`v0.1.0`) |
| 核心模块 | M2 | `Style Profiler` 个人习惯提取与风格化原理图生成 | 已完成 (`v0.2.0`) |
| 核心模块 | M3 | 物理约束 + 板壳协同确定性 PCB 布局求解器（飞线降幅 ≥25%，0 重叠，外壳联动） | 已完成 (`v0.3.0`) |
| 核心模块 | M4 | Multi-Agent 协同闭环 + Critic 自动检错修复 | 待开发 |
| 核心模块 | M5 | 统一多模型适配层与同版本同样例自动化评测 | 待开发 |
| 正常测试 | T1 | 案例 1：Type-C 供电 555/LED 呼吸灯充电板端到端闭环 | 待验证 |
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

### PCB 布局与外壳导出

```powershell
.\.venv\Scripts\eda-persona.exe demo-eprj3 --out outputs/input
.\.venv\Scripts\eda-persona.exe place outputs/input/TypeC-Status --out outputs/placed --compare-baseline --export-enclosure
.\.venv\Scripts\eda-persona.exe layout-eval outputs/placed/TypeC-Status
```

`--enclosure profile.json` 可覆盖壳体参数。`--allow-dual-side` 允许在单面求解失败后尝试翻面放置高度不超过 1.2 mm 的低矮被动件。无可行布局时，命令返回非零退出码并报告约束冲突及板框尺寸建议。

新建器件时用 `width_mm`、`footprint_depth_mm` 指定平面尺寸，用 `height_mm` 指定 Z 高度。读入旧工程时沿用原生 `HeightMm` 作为封装纵深，缺失的 Z 高度取 1.5 mm。默认 PCB 厚度为 1.6 mm、支撑高度为 2 mm，两者均可在壳体参数中调整。交接包的 XY 原点在板框左下，Z 原点在底壳外底面，开孔宽高各增加 0.4 mm 总装配余量。

基线和优化版均按每个网络的器件中心到质心的星型长度估算飞线。交叉数统计不同网络线段的内部交点，微集群距离按器件中心计算。

---

## 六、 开源协议与参赛声明

本项目采用 [MIT License](LICENSE) 开源，为赛事期间全新立项并持续迭代开发。

**#嘉立创EDA AI生态热身赛**
