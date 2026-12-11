# GPT 协作开发提示词总览（Milestone Prompt Packs）

本目录存放按里程碑拆分的 **GPT 工程开发提示词文档**，用于驱动 GPT / Codex 分阶段构建 `EDA-Persona-Layout`，确保每一棒代码接口严格对齐、范围可控、自带自动化测试，并在 GitHub 留下真实连续的迭代记录。

## 协作流水线

1. **取一棒提示词**：打开对应编号的 `.md` 文档，将 `## 发送给 GPT 的提示词` 下方的完整代码块复制发给 GPT；
2. **代码落盘**：将 GPT 生成的文件写入本地仓库对应路径；
3. **自动验收与专家点评**：
   - 运行 `pytest` 与 `ruff check`，核对所有正常/异常测试用例；
   - 将生成的原理图/PCB SVG 预览图与体检报告交给**电子信息专业老师**点评，把经验与标准化要求持续补充进 [../expert_knowledge_baseline.md](../expert_knowledge_baseline.md)；
4. **规范提交与推进下一棒**：更新 [../../ACCEPTANCE.md](../../ACCEPTANCE.md) 进度，按约定提交 Commit 并推送到 GitHub，再开启下一棒。

## 里程碑提示词清单

| 编号 | 里程碑 | 提示词文档 | 核心目标 | 状态 |
| :---: | :---: | :--- | :--- | :---: |
| 01 | `v0.1` | [01_v0.1_foundation.md](01_v0.1_foundation.md) | 领域模型 + 真实 `.eprj3` 双竖线流读写校验 + `lceda-pro` CLI 桥接 + SVG 预览器 | 已完成 (`v0.1.0`) |
| 02 | `v0.2` | [02_v0.2_style_profiler.md](02_v0.2_style_profiler.md) | 官方 `format validate` 0-Error 补齐 + 个人习惯 DNA 提取器（Style Profiler）+ 原理图风格重构 | 已完成 (`v0.2.0`) |
| 03 | `v0.3` | [03_v0.3_physics_placement.md](03_v0.3_physics_placement.md) | 物理约束 + 板壳机电协同 PCB 布局求解器 + 嘉立创 DFM 门禁 + 外壳交接包（JSON/SVG/SCAD） | 已完成 (`v0.3.0`) |
| 04 | `v0.4` | [04_v0.4_multi_agent_critic.md](04_v0.4_multi_agent_critic.md) | 多模型统一 Adapter（10 厂商+Ollama）+ 五角色许愿闭环 + E0–E6 电气算术 Critic 自愈 | 已完成 (`v0.4.0`) |
| 05 | `v0.5` | [05_v0.5_cases_and_eval.md](05_v0.5_cases_and_eval.md) | 6 大可运行标准案例库 `cases/` + 多模型厂商同版本自动化评测 + 嘉立创真机联调命令 | 已完成 (`v0.5.0`) |
| 06 | `v0.6` | [06_v0.6_provider_hub_and_ui.md](06_v0.6_provider_hub_and_ui.md) | CC Switch 风格自定义供应商管理（完整 URL/认证头/测速）+ 零依赖本地 Web 控制台 | 已完成 (`v0.6.0`) |
| 07 | `v0.7` | [07_v1.0_skill_and_polish.md](07_v1.0_skill_and_polish.md) | 极简 CC Switch 表单 + 获取模型列表/Responses API + `SKILL.md` 生态封装 + 真机写回与验收同步 | 已完成 (`v0.7.0`) |
| 08 | `v0.8` | [08_v0.8_real_eprj3_and_ui_ux.md](08_v0.8_real_eprj3_and_ui_ux.md) | **真·可打开编辑的嘉立创 `.eprj3`（内嵌真实 SYMBOL/FOOTPRINT/DEVICE）** + Web 灯箱退出/一键在立创打开/下载 ZIP + 推理模型兼容修复 | 已完成 (`v0.8.0`) |
| 09 | `v0.9` | [09_v0.9_harness_ui_and_live_monitor.md](09_v0.9_harness_ui_and_live_monitor.md) | **前端交给 Claude**：DeepSeek HARNESS 极简桌面工作台风格重构 + 模型实时思考/生成可视化面板 + 侧栏历史设计记录 | 已完成 (`v0.9.0`) |
| 10A | `v0.10-A` | [10a_v0.10_codex_backend_routing_workspace_desktop.md](10a_v0.10_codex_backend_routing_workspace_desktop.md) | **后端交给 Codex**：修 E5 串联保险丝误报 + 五角色分模型编排与自动回退链 + 自定义本地保存目录 & 原生弹窗 + `eda-persona desktop` 独立桌面端入口 | 待 Codex 执行 |
| 10B | `v0.10-B` | [10b_v0.10_claude_settings_and_routing_ui.md](10b_v0.10_claude_settings_and_routing_ui.md) | **前端交给 Claude**：AstrBot 风格设置页（五角色分模型路由 + 回退链 + 本地保存目录）+ 工作台多模型直选与目录胶囊 | 待 10A 完成后执行 |
| 11 | `v1.0+` | 实测榜单、老师审图反馈与 `v1.1 / v1.2` 持续迭代 | 真实 6–10 家厂商榜单 + 真机截图 + 演示视频 → 后续 `v1.1` 基础库省钱/降额、`v1.2` GitHub Pages 展示页 | 待启动 |
