# EDA-Persona & Layout

**为嘉立创 EDA 专业版打造的多 AI 协作框架（Agent Harness），让新设计沿用你的画图习惯。**

v0.23.0 · Python 3.11+ · [MIT](LICENSE) · #嘉立创EDA AI生态热身赛

从一句话生成 `.eprj3` 工程，或从旧工程提取连线、命名和封装偏好。你可以让不同模型分工规划和审查电路，由本地算法计算器件位置、布线与间距，再对照两个版本决定是否接受改动。

[快速开始](#快速开始) · [生成示例](#生成一块-555-呼吸灯板) · [已有工程](#按自己的习惯重排) · [六个验收案例](#运行验收案例) · [进阶指南](docs/workflows.md)

| 555 呼吸灯板 · 模块化原理图 | 555 呼吸灯板 · 双层 PCB |
| :---: | :---: |
| [<img src="docs/images/555-schematic.svg" alt="555 模块化原理图" width="420">](docs/images/555-schematic.svg) | [<img src="docs/images/555-pcb.svg" alt="555 双层 PCB 预览" width="420">](docs/images/555-pcb.svg) |

## 快速开始

在项目根目录打开 **Windows PowerShell**。首次安装需要 Python 3.11 或更新版本。已有 `.venv` 可跳过第一行，无需激活。如果只安装了其他受支持版本，请将 `-3.11` 改成对应版本。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

下面两行在当前 PowerShell 窗口生效。新开窗口时重新执行，后面的示例都用到 `$eda`。

```powershell
$eda = '.\.venv\Scripts\eda-persona.exe'
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
```

### 打开本地工作台

```powershell
& $eda ui
```

1. 浏览器打开 [本地工作台](http://127.0.0.1:8765/)。选「Mock · 离线生成」和「555 呼吸灯 + Type-C 充电」，第一次运行无需 API 密钥或 EDA 客户端。
2. 工作台默认生成裸板。需要检查接口开孔、安装孔和限高时，打开「考虑外壳装配」，再点「开始生成」。
3. 在右侧查看原理图、PCB 和审查结果。试着输入 **把 USB-C 移到左边缘，板宽增加到 80 mm，并增加测试排针**。预览改板计划，确认范围并生成候选，在「改版对照」中核对差异后再接受。

默认输出到 `outputs/ui/`。用 `Ctrl+C` 停止服务后可继续执行下文命令。端口被占用时运行 `& $eda ui --port 0`，只打印访问地址可加 `--no-browser`。

<details>
<summary>可选的独立桌面窗口</summary>

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
& $eda desktop
```

桌面版与浏览器工作台共用本机配置和工程目录。

</details>

## 生成一块 555 呼吸灯板

也可以直接使用命令行。`wish` 默认考虑外壳装配。示例每次新建一个输出目录，便于保留各次结果。

```powershell
$run = Join-Path '.\outputs' ("555-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
& $eda wish "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --provider mock --out $run

$source = Join-Path $run '555-Breathing-Light'
$project = Join-Path $source '555-Breathing-Light.eprj3'
& $eda validate $project
& $eda audit $project --json-out "$run\audit.json"
```

页首两张图来自这个离线示例，点击可查看大图。板框为 70 × 48 mm，含 24 个器件、14 个网络。`validate` 应显示 `overlapCount = 0`，`audit` 应显示 `P0=0  P1=0  P2=0  P3=0`。

| 想检查什么 | 在 `$run` 下查看 |
| --- | --- |
| 工程能否重新打开 | `555-Breathing-Light/` 内的同名 `.eprj3` 索引。复制时保留整个工程目录 |
| 走线和接口位置 | `sch_preview.svg`、`pcb_preview.svg`、`enclosure_preview.svg` |
| 器件位置、开孔和限高 | `design_snapshot.json`、`enclosure_spec.json`、`enclosure_shell.scad` |
| 哪些规则未通过 | `critic_report.json` 和上面单独生成的 `audit.json` |
| 实际生成方式和未布通连接 | `workflow_trace.json` 中的 `delivery.mode`、`delivery.fallback_reason`、`delivery.unrouted_pairs` 和顶层 `warnings` |

**离线示例用于验证流程和布局。** 离线工程使用简化符号和封装，缺少原生铺铜。格式校验通过、器件无重叠或未布通数为零都不能替代原生 ERC、DRC 和打样前的人工复核。

## 按自己的习惯重排

以下命令沿用上面的变量。处理自己的项目时，把 `$source` 换成已保存的单页工程目录，`$project` 指向其中的同名索引。完整布局和审计还需要对应的 PCB。将输出放在源工程之外，每次重排使用新的目标目录。

```powershell
& $eda profile-extract $source --out "$run\my_style.json"
& $eda restyle $source --profile compact_signal_flow --out "$run\restyled"
& $eda layout-eval $project
& $eda place $project --out "$run\placed" --compare-baseline --export-enclosure
& $eda layout-eval (Join-Path "$run\placed" (Split-Path $source -Leaf))
```

- **提取与重排**　`profile-extract` 可接收多个历史工程。把 `compact_signal_flow` 换成 `"$run\my_style.json"` 即可使用提取出的风格。对照 `restyled/` 中的 `sch_before.svg` 和 `sch_after.svg`，核对网表等价性及 A4 标题栏侵入数。
- **布局与审计**　`place` 会在副本上重排器件，重算本工具生成的离线布线。两次 `layout-eval` 分别评估源工程和副本。`--compare-baseline` 使用算法生成的基准布局。外部工程的原生走线需要在编辑器中重新布线并复查。
- **布线记录不一致**　如果 `validate` 报告 PCB 走线或过孔与索引不符，`preview` 和 `place` 会停止。先保留源工程，检查是否手动改过布线，或从上一个一致的版本重新生成。
- **学习与改版**　`diff-learn` 对比生成版和手改版，预览候选偏好。确认和撤销请看[个人风格指南](docs/v0.15_personal_style.md)。`diff-revisions` 可独立比较两个版本目录，仓库内有一组可直接运行的样例。

```powershell
& $eda diff-revisions .\tests\fixtures\v18\rev1_base .\tests\fixtures\v18\rev2_move_only --out "$run\diff.json"
```

## 接入模型与嘉立创 EDA

| 选择 | 影响 |
| --- | --- |
| `--provider mock` | 使用本地模板规划电路，适合复现示例。客户端可用时仍可能尝试原生建图 |
| `--provider active` | 使用已激活的供应商。工作台还可分别为风格、架构、原理图、布局和审查五个角色指定模型与回退顺序 |
| `EDA_PERSONA_OFFLINE_ONLY=1` | 停用原生建图、运行模式探测和切换。仍可显式运行官方格式校验，也不会阻止已选的外部模型接收请求 |

供应商与偏好默认保存在 `~/.eda-persona/`。用 `EDA_PERSONA_CONFIG_DIR` 改路径时请选择 Git 仓库外的目录。建议通过 `--api-key-env` 引用密钥，直接填写的密钥会保存在本地配置中。连接外部模型前，请确认允许发送相关设计信息和已启用的 Skill 内容。

安装专业版客户端后可自动探测，也可将 `LCEDA_PRO_PATH` 或 `EASYEDA_PRO_PATH` 指向对应版本的可执行文件。先用下列命令检查生成的工程。

```powershell
& $eda format-check $project
& $eda open-in-eda $project
& $eda live-apply $project
```

`format-check` 调用官方 CLI 检查 `.esch2`、`.ecfg`、`.epcb2`。后两条命令默认预演，加 `--live` 才会打开工程或执行布局事务。**编辑器打开工程期间，不要从磁盘覆盖同一工程。**

要尝试原生建图，先停止工作台，在当前 PowerShell 执行 `Remove-Item Env:EDA_PERSONA_OFFLINE_ONLY -ErrorAction SilentlyContinue` 后重新启动。客户端处于全离线模式时，原生建图会尝试切到半离线。**这个切换影响该客户端的全部窗口，重启后仍生效。** 如需复用本地器件库，见[客户端与模型配置](docs/workflows.md#客户端与模型配置)。

## 运行验收案例

```powershell
& $eda run-cases --provider mock --out .\outputs\cases
```

预期输出 `6/6 passed`。在 `outputs/cases/suite_report.json` 查看逐案指标。检测到客户端时还会校验官方格式，未安装或加 `--skip-official-validate` 时该列显示 `SKIP`。只跑一案可加 `--case case01_555_breathing_led`。

| 案例 ID | 通过条件摘要 |
| --- | --- |
| `case01_555_breathing_led` | 生成 555 充电板和结构清单，无重叠、无标题栏侵入 |
| `case02_stm32_style_transfer` | 两种原理图风格可辨识，重排前后网表等价 |
| `case03_buck_control_placement` | 控制板飞线长度降低至少 25%，接口聚合在至多两条边 |
| `edge01_small_enclosure_conflict` | 过小板框触发预期阻断码 `2`，允许双面回退的样例无重叠。案例本身通过时返回 `0` |
| `edge02_sparse_profile_fallback` | 残缺风格和工程能回退，报告列出警告与回退字段 |
| `edge03_critic_self_heal` | 发现注入的电气和布局问题，修复后回读复检 |

### 开发检查

```powershell
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
```

测试使用隔离配置。缺少客户端、Arm GCC 或 ngspice 时，对应集成测试会跳过。沿用快速开始的离线设置时，不运行需要联网器件库的测试。

## 进阶阅读

- [插件、Skill 与并行设计](docs/workflows.md#插件与-skill) · [宿主 Agent 命令手册](skills/eda-persona-layout/SKILL.md) · [模型兼容性记录](benchmarks/MODEL_COMPATIBILITY.md)
- [交付与成本](docs/workflows.md#交付与成本) · [单极点 RC 仿真](docs/workflows.md#单极点-rc-仿真) · [STM32 固件核对](docs/workflows.md#固件核对)
- [项目架构初稿](docs/architecture.md) · [v0.23 验收说明](docs/acceptance/v0.23.md)
