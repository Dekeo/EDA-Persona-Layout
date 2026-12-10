# AGENTS.md — EDA-Persona-Layout 开发铁律（面向 Codex / AI 编码助手）

本项目是面向 **嘉立创EDA专业版（EasyEDA Pro `.eprj3` + CLI）** 的“懂习惯、守物理”多智能体硬件协同设计系统（`#嘉立创EDA AI生态热身赛`）。

## 1. 本地工具链与命令（Windows）

- **虚拟环境与测试**（始终使用 `.venv`，不要用全局旧 Python）：
  - `.\.venv\Scripts\pytest.exe -q`
  - `.\.venv\Scripts\ruff.exe check src tests`
  - `.\.venv\Scripts\ruff.exe format --check src tests`
- **本机嘉立创EDA专业版 CLI**（已就绪，可用于真实格式验证与文档自查）：
  - 默认本机路径：`E:\lichuang\lceda-pro\lceda-pro.exe`（代码中**禁止硬编码**该私有路径，请通过 `LCEDA_PRO_PATH` 环境变量或自动探测回退）
  - 官方离线格式强校验（毫秒级，无需打开 GUI）：
    `& "E:\lichuang\lceda-pro\lceda-pro.exe" format validate <path_to_esch2_or_epcb2>`
  - 查询精确官方字段定义（严禁猜字段名）：
    `& "E:\lichuang\lceda-pro\lceda-pro.exe" doc format --search <keyword>`
    `& "E:\lichuang\lceda-pro\lceda-pro.exe" doc api --search <keyword>`
- **已安装的官方 Skills**（位于 `%USERPROFILE%\.codex\skills\`）：
  - `easyeda-cli-skill`、`easyeda-eprj3-skill`、`easyeda-api-skill`

## 2. 不可违背的工程与坐标铁律

1. **单位换算（SCH 与 PCB 差 10 倍）**：
   - 领域模型内部统一 `mm`，逆时针角度为正；
   - `.esch2` 原理图坐标单位：`10 mil (0.01 inch = 0.254 mm)`，左下原点，Y 向上；
   - `.epcb2` PCB 坐标单位：`1 mil (0.001 inch = 0.0254 mm)`，`CANVAS.unit = "mil"`；
   - 角度换算：`rotation_file = (360 - rotation_api) % 360`。
2. **A4 原理图标题栏禁区（已实测校准）**：
   - 屏幕坐标（Y 向下）为 `x ∈ [465, 1165], y ∈ [635, 820]`；
   - 换算到 `.esch2`（左下原点、Y 向上，图高 825）右下角禁区为 **`x ∈ [465, 1165], y ∈ [5, 190]`**。
3. **`.eprj3` 真实流规范**：
   - 工程索引 `<Project>.eprj3` 为单 JSON 对象；`.esch2`/`.epcb2`/`.ecfg` 为 `{header}||{body}|` 双竖线多文档流，必须兼容 `|||` 墓碑空壳并无损保留前置 `SYMBOL`/`FOOTPRINT`/`DEVICE` 区块；
   - 客户端打开工程时内存态优先，禁止在 GUI 打开同一工程时并发覆盖磁盘文件。
4. **开源安全与测试自包含**：
   - **严禁**在 `src/` 或 `tests/` 中硬编码依赖 `2026-12-08-10-18-08/` 或本地 `*.pdf`（已被 `.gitignore` 忽略，后续会删除）；
   - 所有提交到 Git 的 `pytest` 测试必须在无 EDA 客户端的干净环境中 100% 通过；涉及真实 `lceda-pro.exe` 的测试必须通过 `pytest.mark.skipif` 优雅跳过。

## 3. 提交前必检清单

每次完成一个里程碑，必须满足：
1. `.\.venv\Scripts\pytest.exe -q` 全绿；
2. `.\.venv\Scripts\ruff.exe check src tests` 与 `format --check` 零告警；
3. 生成的示例 `.esch2` / `.epcb2` 经本机 `lceda-pro.exe format validate` 验证达到 `error == 0`。
