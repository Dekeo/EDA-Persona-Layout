# v0.7 演示分镜（5 分 40 秒）

录制对象为需要复用个人绘图习惯、并向结构同事交付开孔与螺柱尺寸的硬件工程师。按使用场景、真实操作与条件变化、目标对照与复现三段录制。发布标题可用「从一句需求到板壳交接｜EDA Persona v0.7 #嘉立创EDA AI生态热身赛」。视频标题、简介和发布话题均完整保留 **#嘉立创EDA AI生态热身赛**。[赛事演示要求](https://oshwhub.com/activities/ai-hardware-tool-ecosystem)

从仓库根目录开始，准备两个已激活项目虚拟环境的 PowerShell 窗口。录制使用 Mock 预设，便于观众复现。全片只展示脱敏配置。

### 0:00–0:35　给谁用，解决什么问题

展示需求「USB-C 供电的 555 呼吸灯」，指出工程师关心的两个位置：USB 须对准侧壁，LED 须对准顶盖。打开验收表 G2、G3，说明稍后要看的风格、接口与机械交接物。

```powershell
Get-Content -Encoding utf8 cases/case01_555_breathing_led/case.json
```

### 0:35–1:30　实际配置与选模型

```powershell
eda-persona ui
```

在「供应商管理」点击 Mock 预设，命名为「录制用 Mock」。从折叠的「高级选项」进入模型映射，点「获取模型列表」，输入 `determ` 过滤，显示默认模型。点测速、保存。在「兼容性评测」展开该配置，展示逐模型复选框；在线中转站的六案成绩在有实测记录后展示。

### 1:30–2:30　从输入到工程

在「硬件工作台」选 Mock 和模块化风格，输入上述需求，点击「开始生成」。镜头依次停在五角色记录、PCB 和板壳叠加图，指出 LED 窗口与 USB 开口。在第二个窗口运行同一离线案例，定位交接文件。

```powershell
eda-persona run-cases --case case01_555_breathing_led --out outputs/demo07
$suite = Get-Content -Raw -Encoding utf8 outputs/demo07/suite_report.json | ConvertFrom-Json
$pcb = Split-Path $suite.results[0].artifacts.eprj3
Get-Content -Encoding utf8 $suite.results[0].artifacts.enclosure_spec -TotalCount 35
```

### 2:30–3:40　改变内腔后如何处理

展示 7 × 5 mm 固定内腔的冲突报告和建议扩容值，再展示 12 × 12 mm 条件下低矮器件翻面后的指标。在画面上区分被测工作流的冲突码 2 与整个异常案例按预期处理后的 PASS。

```powershell
eda-persona run-cases --case edge01_small_enclosure_conflict --out outputs/demo07
$edge = (Get-Content -Raw -Encoding utf8 outputs/demo07/suite_report.json | ConvertFrom-Json).results[0]
Get-Content -Encoding utf8 $edge.artifacts.conflict_report
$edge.metrics | Select-Object blocked_exit_code,blocked_without_project,both_layers,overlaps
```

### 3:40–4:35　验证文件和写回边界

```powershell
eda-persona format-check $pcb
eda-persona live-apply $pcb
```

放大每份文件的 error 列，再展示事务与探测两行 dry-run 输出。若录制真机操作，在独立工程副本上执行 `eda-persona open-in-eda $pcb --live`，点选 PCB 页，再执行 `eda-persona live-apply $pcb --live`。照读实际的器件、网络、飞线和 DRC 计数。布局交付后仍可能需要布线。

### 4:35–5:40　逐项对照与复现

```powershell
eda-persona install-skill --target custom --dest outputs/demo07/skills --force
eda-persona run-cases --out outputs/v07_cases
Get-Content -Encoding utf8 ACCEPTANCE.md | Select-String 'G[1-6] \|'
```

让六案运行期间展示 G1 文件验证、G2 风格迁移、G3 飞线长度对照、G4 异常修复和 G5 六案入口，镜头最后回到终端结果。G6 展示当前验收矩阵，说明真实厂商六案、老师审图与打样的实际进度。在简介附仓库链接、复现用版本与 README 安装命令。
