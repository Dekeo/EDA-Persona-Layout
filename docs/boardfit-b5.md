# B5 · 原壳不动，USB-C 能换到哪一步？

[回到首页](../README.md) · [目标验收表](acceptance/boardfit.md) · [B3 六焊盘换型](boardfit-b3.md) · [原壳与案例格式](boardfit-examples.md)

**实件只读筛查，合成板演示换型。** 工作台用实件资料对照焊盘和定位孔，标出尺寸冲突。十焊盘可写试验使用 BF 系列自建器件、单灯示例板与合成原壳。切换任何真实料号、导入量测表或调用模型，都不能获得真实写入许可。

## 先生成一份可双击的报告

在仓库根目录的 PowerShell 中执行。使用已配置项目依赖的 `.venv` 和 Python 3.11+。核心演示从源码和模板生成，不读旧输出、不装包、不需要密钥或 EDA。每个新终端先设离线变量。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$env:PYTHONUTF8 = '1'
$py = '.\.venv\Scripts\python.exe'
$eda = '.\.venv\Scripts\eda-persona.exe'
$run = Join-Path 'outputs/boardfit-b5/runs' ([guid]::NewGuid().ToString('N').Substring(0,10))
& $py -B -m scripts.boardfit_b5_local core --out $run
& $py -B -m scripts.boardfit_b5_local verify --out $run
```

双击 `$run` 里的 `验收入口.html`，与同目录 `验收资源` 一起保留。页面使用本地脚本和 SVG，浏览器需要允许本地 JavaScript。首次打开无需服务。`verify` 重新读取原板和保存副本，重建页面数据与清单，并核对本地证据摘要。若修改了源码或证据，请另选目录重跑并保留旧记录。签名、原生规则和实体装配仍需独立验证。

## 两分钟走查

| 时间 | 操作 | 应看到什么 |
| --- | --- | --- |
| 0:00–0:25 | 在「原壳目标」点「补偿后」 | 合成件 BF-1002 原位沿边偏差 +0.350 mm，移动 J1 的 Y 坐标 −0.350 mm 后回中。扣除累计公差后，对中要求还剩 +0.050 mm |
| 0:25–0:55 | 在「真实错孔」依次点「焊盘对齐」「各让一半」「定位孔对齐」 | C2880644 与 C2686967 的孔心到焊盘排相差 0.226822 mm。折中时两者各错 0.113411 mm，对齐孔位又会错开焊盘排。两款还需单查板边切口 |
| 0:55–1:25 | 看「候选比选」，从 BF-1005 的原因跳到焊盘 10，再看 BF-1002 | 前者缺实际接网，应补证。后者仅在合成测试中可预览，需改 CC1、CC2、VBUS。比较不移动 J1 的 BF-1001 |
| 1:25–2:00 | 进入「保存回读」，筛选 VBUS 或 CC1，切换固定件和交付记录 | 核对磁盘端点、固定件、铜线、板壳摘要和回滚状态。打开的是已有合成副本的复验结果 |

没有提供完整目录时，错孔页使用注明出处的少量实件尺寸摘录。`full` 增加位移、锁线和同板对照。模型纠错页需要真实运行产生的对应记录，不能用 Mock 填充。

### 再用三分钟查边界

1. **选型依据。** 进「料号核查」对比 C2688790、C2919646 和 C2689836。按脚号排序且只忽略实体 ID 时，十个 PAD 一致，包围框和 UUID 有差异。核对 7–10 号脚，尤其是实际屏蔽网络、安装孔槽、插接面、轴高与有效插深。看共用 UUID 的另一组如何暴露安装方向冲突。
2. **条件算例。** 在「插头试算」切换「金属端」和「假设包胶进入」。用「取上限」和「上限 +0.01」观察金属端余量跨界，再「恢复标称」。GCT USB4125 A6 使用外高一半假设轴高。USB4135 A2 标出安装脚底到轴心。基准、插深和包胶肩部是否进入开孔须实测。
3. **改动代价。** 在完整报告里试锁 VBUS，查看 BF-1002 能否保留原线。把位移拉到临界点，分别看中心线内缩量和旧铜投影。投影是单条等宽直线段矩形与焊盘的交叠面积，不能证明可制造性或替代间距、网络连通检查。去「证据 → 同板对照」比较 B2 三种方案的 LEDK，再看 BF-1002 的直接网络全部重画试算。
4. **模型误读。** 如有读图回执，进入「读图纠错」筛选「一致但有误」。整页与局部来自同一张图，证据相关。点两款母座各自的槽孔实体编号，按库回执核对孔型与长短轴。图纸预置值、模型原文、量测更正与规则推算各有来源。

### 换个位置能少改线吗？

在「位移与接触」里选择 BF-1002，点「看依据」。两幅图共用原板坐标。把焊盘从区间起点挪到终点，原线仍留在原处。切换证据可查看两种判断。

- **同网入盘。** 让焊盘沿板轴连续移动，所有位置合起来仍是一个矩形。如果同层同网旧线的中心线都没进入这个矩形内部，就无法靠换一个位置消除断开或贴边复核。BF-1002 在 −0.300 mm 看似只需改两网，J1.B5 的 CC2 中心线却恰好贴边。试试「向内 0.001」。
- **异网净距。** 选 BF-1003 的 J1.A5。整段允许位移内，同一段 VBUS 原线相对焊盘的两端净距为 0.250 和 0.150 mm。焊盘矩形和走线线段都是凸集。将两端的最近点对按位移比例插值，可得中间位置的一对可行点。它们的距离不超过两个端点中的较大值，再减去固定线宽的一半，净距仍小于 0.260 mm。两个端点由不同线段挡住时不能用这一推断。

下限只针对本例的沿边单轴移动、原定网络关系和上述两项离线检查。原线改动按网络去重。每个试布点还要单独检查开孔、插头、装配和连通。中心线进入焊盘但内缩不足半线宽仍需人工复核，不能据此确认可生产。

## 可保存的本机演示

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
.\.venv\Scripts\python.exe -B -m scripts.boardfit_b5_local workbench
```

按终端打印的 `127.0.0.1` 随机端口访问。服务只提供 B5 功能。也可用 `eda-persona ui --case B5 --port 0 --no-browser --output-root outputs/boardfit-b5/workbench`。前者通过 `--survey`、后者通过 `--b5-survey` 接受已复验的本机筛查目录。按 Ctrl+C 关闭本次服务。重启时使用同一输出根目录以恢复评审。

- 在「候选比选」点「新建合成原板并比选」。输入「J1 停产，保留外壳、安装孔、按键和灯窗，只能调整 J1 和必要走线。」检查固定器件、保护网络及原文定位。「只作比较」不应开放保存。另见 [B6 原话与保存复验](boardfit-b6.md)。
- 试「限移 0.320 mm」并重新排序。BF-1002 移动 −0.320 mm 后仍偏 +0.030 mm，扣除公差后剩 +0.020 mm 的对中余量。在「位移与接触」尝试完全回中，−0.350 mm 超出用户限移，应拦截。恢复初始要求并重新排序。
- 选择 BF-1002，核对改动范围后点「确认范围，生成预览」。读完摘要再勾选保存确认，点「保存副本并回读」。也可拒绝全部。保存只产生待评审的独立合成副本。
- 对照新旧原理图、PCB、附件、插口偏差和网络。接受后可「另存编辑副本」并「回滚到原板」。在「保存回读」刷新评审记录，核对当前版本与留存的历史结果。修改输入、锁线或更换版本后须重新生成预览。

## 分开复现各组实验

每个生成命令使用新目录。以下命令与首段的 `$py`、`$eda` 变量配合使用。`full` 比 `core` 耗时更久，包含手工可查的反例和逐点扫描。若只需工程副本，可单独运行 `& $eda boardfit --case B5 --out <未使用目录>`。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$full = Join-Path 'outputs/boardfit-b5/runs' ([guid]::NewGuid().ToString('N').Substring(0,10))
& $py -B -m scripts.boardfit_b5_local full --out $full
& $py -B -m scripts.boardfit_b5_local verify --out $full
```

| 组 | 输入与预期 | 到哪里复核 |
| --- | --- | --- |
| 十焊盘正对照 | 六个电气触点、四个独立贴片固定焊盘。BF-1001 原位保留 15/15 网。BF-1003 沿 Y 正移 0.25 mm 保留 14/15。BF-1002 沿 Y 负移 0.35 mm 保留 12/15。三者无关网络变化为 0 | `fixture/B5.json`、`fixture/B5/comparison-cards.json` 和各评审的 `readback.json` |
| 实件反例 | 焊盘重合但孔距错位。C42463335 与同封装的卧式料号方向冲突。均不能写入。未给全量目录时仅按注明的摘录核对 | `controls/real/`、`controls/summary.json`、`b4/R1.json` |
| 缺证与冲突 | BF-1005 缺第 10 脚网络，BF-1007 的第 8 脚错位，另测高度与包胶止挡。无评审编号、无候选副本、原始摘要不变 | `fixture/B5/*-denied.json`、`controls/synthetic/` |
| 防止带错交付 | 写入过程中修改铜线，保存后篡改铜线或附件。检查拦截、受影响记录和隔离。故障样本不计入正式样板 | `controls/faults/results.json` 与同目录诊断 |
| 同板对照 | A、B、B2、C 各在自己的冻结基线上对照。B2 多同位置重布。十焊盘夹具的全直接网重画仅在内存试算。不能把其他案例的整体重排当成本夹具的实测 | `cases/`、`comparison/`、`验收资源/positions.csv`、`验收资源/locks.csv` |
| 兼容性 | `--case all` 仅含 A、B、B2、C。B3 六焊盘另跑。B4 只调用 `replay` 并指定全新的目录 | `b3/` 与 `b4/`，B4 未传库目录时使用随源码提供的固定读数 |

### 只读核对已保存的工程与量测表

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$fixture = Join-Path $run 'fixture/B5'
$record = Get-Content (Join-Path $run 'fixture/B5.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$shift = $record.B5.evidence.groups.shift
& $eda boardfit-recheck $shift.folder --strict
& $eda boardfit-recheck $shift.folder --project $shift.editable.project
& $eda boardfit-inspect --file (Join-Path $fixture 'teaching-measurement.json')
& $eda boardfit-inspect --template
```

工程回读用 `project_passed` 判断，严格模式另查 `review_integrity.passed`。只检查工程时后者为 `null`。指定可编辑副本不会改变严格模式核验的原评审目录。

真实量测从「真实错孔 → 量测导入」下载空表，或将 `--template` 的 JSON 存为 UTF-8。填入型号与料号、版次页码、证据摘要、口面基准、尺寸和公差、各物理 PAD 的层与网络、孔槽和安装信息。可用 `boardfit-inspect --template --project <已关闭的工程副本> --shell <原壳JSON>` 从独立副本预填。复核时改用 `--file <量测表>`，仍传同一对副本和原壳。表中数值不等于用户授权。

- 坐标用 mm，角度逆时针。原理图坐标每单位 0.254 mm，PCB 每单位 0.0254 mm。API 旋转值与文件旋转值按 `rotation_file = (360 - rotation_api) % 360` 转换。读 PCB 原始 `COMPONENT.angle` 时，它已经是文件中的角度，按本地官方 `TMPcbComponent` 定义逆时针为正，无需再次反号。
- 未知保留 `null`。只有已核实不存在才用空列表。壳脚不可默认接地。同号焊盘保留每个实体与原始定位信息。库、图纸、实测和规则推算分开记录。
- B5 可写夹具限单板单页。工程索引、各文档标识、默认页、上级原理图和板的引用须一致，还要核对画布单位与方向。画布显示原点不会改变任何图元的位置。单文件格式通过后仍需核对这些跨文件关系。
- 输入保持只读。只在本机用已关闭的独立副本，避免网络盘、同步目录、符号链接或客户端正在编辑的项目。量测导入无真实写入路径。

## 可选的离线证据

以下各项均使用已有的本机工具或资料。没有就保留未验证，基础演示不需要补装。

- `full --archive <本机归档目录>` 需要 B4 的目录清单、检索与几何回执、库记录及已匹配的图纸。原材料只读。输出 `survey/` 中的摘要、CSV、候选明细、配对、配准和校验清单。核查来源可用 `verify --out <本次目录> --archive <同一归档>`。真实料号数、重复 UUID 与 PAD 独立计数。
- 有全量归档时，在「真实错孔 → 原件比选」把 C2688790 作为假定原件。点各步骤查看首次不符原因，切换剩余候选，打开「逐脚叠图」或下载量测底稿。`验收资源/shortlist.csv` 列出各基准对应的其他料号、冲突、缺证和双侧几何回执摘要。两个比较方向分别计数，待补证的配对另按无序组合去重。
- 在「逐脚配准」选「触点齐，固定脚错位」。C42400240 与 C42400241 的 8、9 号脚跨距差 0.030099 mm。平移或转动不改变两点间距，原脚号对应时至少一处中心会偏离 0.0150495 mm 或更多。这个下界与按六触点对齐后的具体偏移是两种量。`验收资源/spans.csv` 保留各组的读数和实体 ID。同号多枚按分组内的距离顺序比较。只检查精确重合的必要条件，未计入制造公差，零下界也不能证明适配。
- `--model qwen3-vl:4b` 仅使用本机 GGUF 和支持离线参数的 llama-server。`full` 另跑 16 条固定合成需求。指定归档和本机模型后，`--optics` 通过已有的 `pdftoppm` 渲染两份指定版次图纸，留存整页和区域提问、哈希与原始结果。`python -B -m scripts.boardfit_b5_optics --sources <图纸目录> --out <读图目录> --verify` 可重渲染复算，不启动模型。这里的 Python 均指项目解释器。
- `--validate` 使用国际版 `easyeda-pro` 做逐文件 `format validate`。优先通过 `EASYEDA_PRO_PATH` 或本机自动发现，避免两个版本的路径混用。记录退出码、输入路径、前后 SHA-256、错误和警告。故障注入样本单列。**不能从格式通过或离线连通推断 ERC、DRC、飞线、客户端保存重开或装配通过。**
- `--browser` 需要已有 Node.js、Playwright 和本机浏览器。必要时将 `NODE_PATH` 指向本机已有的模块目录。浏览器只打开本地文件和本次回环服务。以下步骤会生成无私人图纸的错孔对照图和合成试改截图，保留在本机。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$shot = Join-Path 'outputs/boardfit-b5/runs' ([guid]::NewGuid().ToString('N').Substring(0,10))
& $py -B -m scripts.boardfit_b5_local core --browser --out $shot
Get-ChildItem -LiteralPath (Join-Path $shot 'browser/report') -Filter '02-*.png'
```

复核 `browser/browser-check.json` 的布局、前端错误、外部请求以及重启记录。浏览器实测、模型观察、格式回执和实际装配是不同证据。未测旧壳、线缆包胶、插深、焊后高度及实体配合前不能据此下单或投产。
