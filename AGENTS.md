# AGENTS.md — BoardFit AI 开发铁律（面向 Codex / AI 编码助手）

BoardFit AI 面向 **嘉立创EDA专业版（EasyEDA Pro `.eprj3` + CLI）**，支持按既定面板设计新 PCB、保留原有外壳升级电路（换板不换壳）两个场景（`#嘉立创EDA AI生态热身赛`）。

## 1. 本地工具链与命令（Windows）

- **虚拟环境与测试**（始终使用 `.venv`，不要用全局旧 Python）：
  - `.\.venv\Scripts\pytest.exe -q`
  - `.\.venv\Scripts\ruff.exe check src tests`
  - `.\.venv\Scripts\ruff.exe format --check src tests`
- **嘉立创EDA专业版 CLI** 可用于离线格式校验和文档自查。通过 `LCEDA_PRO_PATH`、`EASYEDA_PRO_PATH` 或自动探测定位程序，代码中**禁止硬编码**本机安装路径。按官方文档核实字段，严禁猜字段名。

  ```powershell
  $cli = $env:LCEDA_PRO_PATH
  if (-not $cli) { $cli = $env:EASYEDA_PRO_PATH }
  if (-not $cli) {
      $cli = (Get-Command lceda-pro.exe,easyeda-pro.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
  }
  if (-not $cli) { throw '请先配置本机 EDA CLI 路径' }
  & $cli format validate --file $file
  & $cli doc format --search $keyword
  & $cli doc api --search $keyword
  ```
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
   - **严禁**在 `src/` 或 `tests/` 中硬编码依赖 `.gitignore` 中的本地样本目录或本地 `*.pdf`。测试使用自包含的样例。
   - 所有提交到 Git 的 `pytest` 测试必须在无 EDA 客户端的干净环境中 100% 通过；涉及真实 `lceda-pro.exe` 的测试必须通过 `pytest.mark.skipif` 优雅跳过。

## 3. 提交前必检清单

每次完成一个里程碑，必须满足：
1. `.\.venv\Scripts\pytest.exe -q` 全绿；
2. `.\.venv\Scripts\ruff.exe check src tests` 与 `format --check` 零告警；
3. 生成的示例 `.esch2` / `.epcb2` 经本机 `lceda-pro.exe format validate` 验证达到 `error == 0`。
