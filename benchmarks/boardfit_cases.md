# BoardFit AI 六案评测

在仓库根目录执行。以下命令只选用 Mock。报告、逐案记录和工程副本留在新目录。模型请求数为 0 的案例只记录确定性算法结果。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$run = Join-Path '.\outputs' ('matrix-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
.\.venv\Scripts\eda-persona.exe eval-models --config benchmarks/models.example.json --only-vendor mock --only-model deterministic --out $run --markdown-out "$run\report.md"
```

| 案例 ID | 检查 |
| --- | --- |
| `case01_555_breathing_led` | 充电、电源、555、窗口和工程交付 |
| `case02_panel_ring` | 拖动八灯环后回读位置、原理图、网表和未布通数 |
| `case03_buck_control_placement` | 比较 Buck 布局与基线并核对外壳 |
| `edge01_small_enclosure_conflict` | 小空间拒绝、扩板建议与双面放置 |
| `edge02_opening_rollback` | 拦截 S1 与 D2 重叠，修正后接受和回滚，核对摘要 |
| `edge03_critic_self_heal` | 检出电气和布局错误并复验修复 |

完整套件含三个正常案例和三个边界案例。指定 `--case` 时分母取实际选择数。实测厂商只按同一模型的一次完整结果计数。更早版本的矩阵与基线保留为历史记录，不能用其中的分数代替本套件结果。

参见[模型分工与评测](../docs/workflows.md#评测多家模型)和[目标验收表](../docs/acceptance/boardfit.md)。
