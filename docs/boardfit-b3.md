# B3 · USB-C 换型，原壳不改

[返回工作台说明](../README.md) · [G1–G6 验收表](acceptance/boardfit.md) · [其他案例与原壳格式](boardfit-examples.md)

双击本机的 `outputs/boardfit-b3/验收入口.html`，可直接检查原件、直接替换、补偿后三栏，打开工程位置和原始证据。工作台需要启动本机服务。从项目根目录运行下列 PowerShell 命令。

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
.\.venv\Scripts\eda-persona.exe ui --case B3 --port 0 --output-root outputs/boardfit-b3/workbench
```

默认在本机随机空闲端口打开工作台。也可双击验收入口同目录的「启动工作台.cmd」。按 Ctrl+C 结束这次服务。若 Windows 询问是否终止该批处理，输入 Y。重启后点击「评审记录」，可打开已生成的方案或查看回滚历史。未生成的核对草稿只在当前会话保留。

## 五分钟操作

1. **选 J1。** 核对原板的位置和左侧孔。演示使用单灯模板，专门赋予原件合成编号 BF-610。可修改右侧文字、额外锁定位号、保护网络或中心偏差上限。点击「核对 J1 和图纸」。
2. **查依据。** 查看原件图号、9 项读数和焊盘表，核对后勾选两项。点「核对替换件」，选择 BF-612，点 D 检查原图的 +0.35 mm。按需放大、框选标注或填入校正值。检查该型号与范围，再预览。预填示例不调用视觉模型。
3. **看叠图。** 原点在 Y = 27.00 mm 时，直换后的插口中心是 27.35 mm。补偿把 J1 原点移到 26.65 mm，插口回到 27.00 mm。点三栏中的「中心」「上沿」等格子，查看名义值、最坏值和要求，再点图号定位标注。回到核对表后需重新预览。
4. **生成与验收。** 查看改动范围，再点「确认生成换型副本」。在评审处查看新旧料号、位移、线长、过孔、未布通和逐网回读。完全离线客户端可在检查专用副本上核查 ERC、DRC、飞线。选择「接受换型副本」后才能另建编辑副本。复制新索引路径到嘉立创 EDA 专业版打开。可拒绝未接受的候选，或回滚已接受的方案。独立编辑副本会保留。
5. **换上过高型号。** 点顶部「USB-C 换型」新开一份示例。选择 BF-613，核对后点上沿冲突。即使沿边回中，名义上沿间隙仍为 −0.300 mm。扣除 0.045 mm 公差，距 0.200 mm 装配要求差 0.545 mm。此时无法生成候选。

预填指令可直接编辑。

> 旧板的 J1 停产了，请按这份规格书评估替换型号。保留外壳、开孔、安装孔、按键和灯窗，只允许调整 J1 和必要的相关走线。先给我看尺寸依据和改动范围，确认后再生成副本。

文字由本机规则限定换型范围。锁定冲突优先拦截。结构化选择、图纸和用户的明确确认共同决定写入。仅在合成案例脚本和测试中模拟用户勾选。

可在原句后增加一条限制，核对界面中的实际保护项目。写「只评估，不要生成副本」仍可查看三栏叠图。对于 BF-616，写「锁定 VBUS」会阻止必要的改线，写「不改走线」则保护全部 14 网。指定料号与新图不一致时也需要返回核对。自然语言覆盖有限，重要的限制请同时在保护列表上明确选择。

## 输入真实资料

在「设计起点」选「导入本地工程」。填写已在客户端关闭的工程目录或 `.eprj3` 索引，以及对应的完整原壳 JSON，点「按原壳评估换型」。工程和壳体输入只读。不要把输出目录设在工程内部。请用本机独立磁盘目录，避开网络盘、联接、云占位文件和同步目录。

- **原件与替换件分开。** 原件型号需与原理图和 PCB 一致。两边均为空时，另填能查到实物标识或 BOM 行号的依据并确认，关联绑定本次基准工程摘要、位号和旧型号。已有料号冲突时不会被这个选项覆盖。
- **机械图。** 选择不超过 16 MiB 的 PNG、JPG 或本地 PDF。PDF 用本机 `pdftoppm` 渲染，可改页码后点「载入此页」。服务通过同源回环接收选定文件。图像、单页快照、摘要与识别原文一起归档。浏览器选择的文件在核对及生成前检查同一文件句柄。需要持续核对磁盘原件时，用「按本机路径载入」，评审还会在后续接受时复查原路径。无法读取 PDF 时可改为图片或手录。
- **真模型。** 点「本机读图」才启动专用离线进程。仅用本地 Qwen3-VL 4B 和配套 GGUF 视觉投影，先比对清单和文件 SHA-256。图片只与通用字段指令一起传给本机自启的回环进程。结构化结果保留原文，不预选料号，不自动套用焊盘，不替用户确认。若缺本地模型、投影或程序，请手工核对。不会在线下载或切换供应商。
- **图上定位。** 点尺寸行，在左图拖框或填写对应图号和标注编号。只有与本机演示图摘要相符的 PDF 页或受支持的对应图片才能按 BF 模板定位 9 项标注。框位来自绘图模板，模型不输出定位框。其他手册需自行框选或写明依据。重新识别、换图和换页会重新建立未核对记录。
- **手录与 JSON。** 可选「手工录入」并填入记录名称、页码、型号、单位、数值和出处。也可分别选用一份不超过 512 KiB 的 UTF-8 JSON。`*-linked.json` 需要继续载入所引原页，核对原文件和单页两个摘要。导入清空所有核对勾选。导入文件和识别结果保留原读数，改数使用「校正」。标注有矛盾时返回核对页，重新确认再计算。
- **封装。** 展开焊盘表，核对每个引脚编号、功能、相对基准的坐标、形状、层、宽高和钻孔。其他型号通过「编辑焊盘表 JSON」录入独立资料。合成 BF-6P 只用于演示图，不可当成通用 USB-C 封装。屏蔽脚、定位孔和开槽必须明确给出。空数组代表明确无此结构，`null` 表示资料不足。

## 数据与判定

所有 BF 型号均为虚构的顶面、六脚供电型例子。**不作为采购或投板依据。** 只自动写入局部插接方向为 −X、基准为焊盘中心、同平面本体、六枚矩形顶层焊盘、无额外定位孔、屏蔽脚或槽的已核对接口。逐一比对嵌入符号、脚号、引脚功能、原有网络和真实封装几何。存在供应商绑定、独立 3D 模型、换库要求、原点不同或其他不支持的结构时停止写入。不会自动生成新封装或重构整板。

| 图注 | JSON 字段 | 物理含义 |
| --- | --- | --- |
| W / H | `mouth_width` / `mouth_height` | 插口净宽、净高 |
| D | `offset` | 相对封装原点的局部 +Y 偏移，可正可负 |
| Z | `center_z` | 插口中心距 PCB 安装面高度 |
| L | `reach` | 从封装原点沿局部 −X 到插接面的距离 |
| P | `projection` | 插接面相对板边的伸出量，负为内缩 |
| X / Y / T | `body_x` / `body_y` / `body_z` | 本体平面外形和高度 |

**特别核对剖视图上的 Z 和 T。** 本机模型曾在无表格的 BF-837 箭头图上对调这两个数，把中心高度读成 3.28 mm，本体高度读成 1.64 mm。插口上沿 Z + H/2 = 4.54 mm 会越出本体。返回原图逐项校正到 Z = 1.64 mm 和 T = 3.28 mm。该图仍缺 D，也没有完整的焊盘依据，平面外形与示例原件不一致，禁止自动生成副本。不能把没有标注的偏移补成零。

每个 `fields` 项保存 `raw`、`unit`、`tolerance`、`corrected`、`annotation`、`region`、`confirmed` 和 `method`。可用 mm、mil、in，每条记录的图纸单位应统一。`region` 为相对图像左上起算的左、上、宽、高，范围 0 到 1。`source` 保存图名、页码和摘要。换算值与问题保存在 `plan.json` 的 `replacement.old.rows` 和 `replacement.new.rows`。缺尺寸、无依据的零偏移、多义数值、图号或单位不一致均须复核。缺公差单列，数值计算只覆盖有证据的公差。

板坐标原点在板框左下角。局部向量 `(−L, D)` 按板面镜像、逆时针旋转后加到封装原点，得到插接面中心，再按所在侧边投影。高度零点在壳底，板顶高度等于底壁厚度加支柱高度再加板厚。顶面接口中心还需加 Z。XY 补偿无法改变高度。示例 0.1 mm 是沿边中心的数字阈值。四边配合要求取原壳侧孔 `tolerance_mm` 的一半。每格显示名义间隙减已有尺寸公差最坏叠加，再减装配要求。

独立回读中的 `measured.center_mm` 沿用板框左下角的 XY。三维装配日志中的 `plug.position_mm` 以壳体外角计算 XY，需加壁厚和单侧装配余量。本例两轴各加 2.2 mm，因此板坐标 (0, 27, 7.2) 对应装配坐标 (2.2, 29.2, 7.2)。两者 Z 的基准均为外壳底面。

原壳 JSON 可增加下列可选字段，示例值只用于合成压力测试。应按实际图号提供 `evidence`，缺项可以省略。

```json
{
  "connector_checks": {
    "J1": {
      "evidence": "演示原壳公差表 rev. 4 与插头包络图 P.2",
      "tolerances_mm": {
        "wall": 0.01, "standoff": 0.03, "board": 0.02, "edge": 0.01,
        "along": 0.02, "width": 0.02, "height": 0.01, "z_bottom": 0.01
      },
      "projection_limit_mm": 0.20,
      "plug": {"width_mm": 6.0, "height_mm": 2.0, "depth_mm": 6.5}
    }
  }
}
```

公差键按顺序对应底壁厚、支柱、板厚、板边法向位置、沿边孔心、开孔宽高和底边高度。均填非负的绝对半幅。`projection_limit_mm` 为插接面相对原板变化和板边伸出量核对的限值。未给定时借用原壳单侧装配余量 `xy_fit_per_side_mm`，需要按真实插深复核。`plug` 是有依据的外包长方体，会先核对孔边再按实际插接面沿法向做名义扫掠。扫掠沿用现有装配检查的 0.1 mm 最小间距。数字表中的插头公差覆盖给定孔位与插口位置，不含连接器变形。没有插头资料就保留未验证。实际有效插深、线缆弯折、完整公差链、STEP 碰撞和试装须另行确认。

## 离线复现

```powershell
$env:EDA_PERSONA_OFFLINE_ONLY = '1'
$eda = '.\.venv\Scripts\eda-persona.exe'
$py = '.\.venv\Scripts\python.exe'
& $eda boardfit --case B3 --out outputs/boardfit-b3/replay
& $eda boardfit --case all --out outputs/boardfit-b3/legacy-replay
```

B3 命令从新目录构造示例。若目标已存在，会创建独立的 `replay-时间-编号` 目录。命令打印实际结果和编辑副本位置。`B3/scenario.json` 按分组记录测量、冲突和候选。`B3/inputs` 提供各型号的原图、JSON 和一份七页 PDF。`all` 保持四例兼容性。命令行演示不调用视觉模型。

| 示例 | 观察点 |
| --- | --- |
| 原件 BF-610 | 单灯模拟基准，原点 (4.45, 27.00) mm，原板未提供实际采购料号 |
| BF-611 | 原位改料号，铜线保持 |
| BF-612 | 正偏移 0.35 mm，移动 J1 后仍接触原铜线 |
| BF-613 | 上沿冲突，不能靠平移修好 |
| BF-614 | 缺 Z，需独立补测 |
| BF-615 | 负偏移 0.25 mm，原点向正向补偿 |
| BF-616 | 大偏移引起 VBUS 改线。额外保护 VBUS 时拦截 |

若要从保存的评审再核对一份工程，使用以下只读命令。请将 `$root` 指向命令实际生成的 B3 文件夹。结果使用冻结原壳与两份核定 JSON，独立读取原理图、PCB、焊盘和铜线。即使项目哈希改变，也会尝试给出具体几何或电气差异。通过时退出码为 0。命令不会改写输入工程和档案。

```powershell
$root = 'outputs/boardfit-b3/replay/B3'
$record = Get-Content -Raw -Encoding utf8 "$root/scenario.json" | ConvertFrom-Json
$case = $record.groups.shift
& $eda boardfit-recheck "$root/$($case.id)" --project $case.editable.project
```

每次确认只会创建局部换型候选。`plan.json`、`constraints.json`、`old-connector.json`、`new-connector.json`、对应图像和可用的 `*-vision.json` 保留依据。`baseline` 冻结原工程、原壳与开孔，`local` 保存 `exchange.json`、`diff.json`、`checks.json`、`assembly.json` 和 `routing-impact.json`。新旧料号写入并回读原理图和 PCB 的 `Value` 及 `Manufacturer Part`。可编辑目录位于 `editable`，含工程索引、可重新导入的型号记录与交付清单。修改独立编辑副本后，原有核定摘要会与新文件不同。请保留冻结档案。

### 可选本机工具实测

前两条命令使用本地 `pdftoppm`。独立图像实测还需本地权重、投影和 `llama-server`。原生保存重开复核需要完全离线的嘉立创 EDA 专业版，使用 `LCEDA_PRO_PATH` 或自动探测。每次使用新目录，所有测试只确认合成夹具。无需联网。

```powershell
& $py scripts/boardfit_b3_materials.py --out outputs/boardfit-b3/materials-replay
& $py scripts/boardfit_b3_controls.py --out outputs/boardfit-b3/controls-replay
& $py scripts/boardfit_b3_blind.py --out outputs/boardfit-b3/blind-replay
& $py scripts/boardfit_b3_vision_stress.py --out outputs/boardfit-b3/vision-stress-replay
& $py scripts/boardfit_b3_leaders.py --out outputs/boardfit-b3/leaders-replay
& $py scripts/boardfit_b3_native.py (Split-Path -Parent $case.editable.project) --out outputs/boardfit-b3/native-replay
```

浏览器复测使用本机 Chrome 和已安装的 Node Playwright。脚本通过项目虚拟环境启动私有工作台，限定同源回环。需要时设置 `NODE_PATH` 指向本机现有模块目录。可分别省去 `--vision`、`--native`，仅测结构化操作。浏览器输出目录必须是新目录。

```powershell
node scripts/boardfit_b3_browser.cjs outputs/boardfit-b3/browser-replay --vision --native
node scripts/boardfit_b3_browser.cjs outputs/boardfit-b3/old-board-replay --import
node scripts/boardfit_b3_browser.cjs outputs/boardfit-b3/constraints-replay --constraints
node scripts/boardfit_b3_browser.cjs outputs/boardfit-b3/correction-replay --leaders
```

四条命令分别检查读图交付、无料号板导入、文字保护、无表格箭头图和校正。第一条和第四条命令所用的模型文件不随工程提供。导入脚本只在其新建的夹具中改动材料，测试生成前原图变化及接受前 JSON 变化的拦截。第二条命令输出的 `input` 保留旧板和原壳，`materials` 保留独立记录和关联 PDF。

单文件格式校验可能提示 `REF_UNVERIFIABLE`，因为 META 引用了同一工程的其他文档。对于本轮每份单板、单页的合成样例，可用下列命令保存原始回执，再离线核对 `.eprj3` 索引中的页、原理图、PCB 和板卡编号。第二条命令只适用于这些文档和提示结构符合预期的样例。

```powershell
& $py scripts/boardfit_b3_validate.py $root --out outputs/boardfit-b3/format-replay
& $py scripts/boardfit_b3_validate.py --link-receipts outputs/boardfit-b3/format-replay --out outputs/boardfit-b3/references-replay
```

各台机器的模型输出、工程 UUID、运行时长和文件摘要可能不同，应按输入与实际回读重新核实。历史 `outputs/boardfit` 中的代码指纹属于当时版本。不要覆盖该目录或使用旧证据替代本次结果。
