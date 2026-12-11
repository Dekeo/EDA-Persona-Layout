# v0.5.0 离线基线示例

作品版本 `0.5.0` · 运行 `20261211T044747Z-4c1c6efc`

配置覆盖 1 个厂商标识。实际调用模型并通过全部所选案例的厂商共 0 家，按厂商去重。mock 单列为离线基线。

耗时包含求解、文件读写与已启用的官方校验。token 为服务端返回的用量，含架构校正轮次。

| 厂商 | 配置模型 | 服务端模型版本 | 协议 | 通过 | 耗时 ms | 输入 / 输出 token | 模型请求 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| mock | deterministic | 未提供 | mock | 6/6 | 27718 | 0 / 0 | 0 |

## mock · deterministic

逐案记录与产物路径见 `benchmarks/runs/20261211T044747Z-4c1c6efc/mock.json`。

| 案例 | 结果 | 退出码 | 官方格式校验 | 模型请求 |
| --- | --- | ---: | --- | ---: |
| `case01_555_breathing_led` | 通过 | 0 | 通过 | 0 |
| `case02_stm32_style_transfer` | 通过 | 0 | 通过 | 0 |
| `case03_buck_control_placement` | 通过 | 0 | 通过 | 0 |
| `edge01_small_enclosure_conflict` | 通过 | 0 | 通过 | 0 |
| `edge02_sparse_profile_fallback` | 通过 | 0 | 通过 | 0 |
| `edge03_critic_self_heal` | 通过 | 0 | 通过 | 0 |

复现命令（PowerShell）

```powershell
eda-persona eval-models --config 'benchmarks\models.example.json' --cases-dir 'cases' --out 'benchmarks\runs' --only-vendor 'mock' --only-model 'deterministic' --case 'case01_555_breathing_led' --case 'case02_stm32_style_transfer' --case 'case03_buck_control_placement' --case 'edge01_small_enclosure_conflict' --case 'edge02_sparse_profile_fallback' --case 'edge03_critic_self_heal'
```

运行 JSON 和工程产物默认保存在本地。执行上面的命令可生成自己的运行编号和完整记录。
