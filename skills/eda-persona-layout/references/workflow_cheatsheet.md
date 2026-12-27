# 工作流速查

| 参数 | 用法 |
| --- | --- |
| `ui --case A` | 在「面板新建」调整灯窗，核对实际 LED 坐标。 |
| `ui --case B` | 比较原壳限高下的改版方案，先核对锁定项与改线范围。 |
| `boardfit --case C --out outputs/conflict` | 在独立副本验证冲突、修正、接受与回滚。 |
| `wish --provider mock --bare-board` | 按本轮需求生成裸板，另传需求文本和 `--out`。 |
| `place --enclosure enclosure.json` | 长度单位 mm，坐标原点位于板框左下角。 |
| `place --allow-dual-side` | 单面求解失败时允许低矮被动件翻面。 |
| `--compare-baseline --export-enclosure` | 输出 PCB 对照图、开孔尺寸、螺柱与顶盖窗口、OpenSCAD 外壳。 |
| `open-in-eda --live` | 打开工程，输出中可读取 sessionId；切换到 PCB 标签再执行事务写回。 |
| `LCEDA_PRO_PATH` | 本机官方可执行文件的位置，适用于自动探测失败的环境。 |

固定内腔示例，可保存为 `enclosure.json`。

```json
{
  "enclosure_name": "sensor-box",
  "fixed_cavity": true,
  "board_width_mm": 60,
  "board_height_mm": 40,
  "max_internal_height_mm": 12,
  "primary_io_edge": "left",
  "height_keepout_zones": [
    {"name": "battery", "bbox": {"min_x": 6, "min_y": 19, "max_x": 16, "max_y": 29}, "max_height_mm": 1.3}
  ]
}
```

### 多厂商评测

在仓库根目录运行以下命令，将示例域名和默认模型替换为中转站实际值。凭据由宿主环境提供。协议可选 `openai_compatible`、`openai_responses`、`anthropic`、`google_gemini`、`ollama` 或 `mock`。

```powershell
eda-persona provider-add --name relay --vendor custom --model gpt-4.1-mini --url https://relay.example --api-style openai_responses --api-key-env RELAY_API_KEY
eda-persona provider-models relay --save
eda-persona eval-models --from-saved --only-profile relay --out outputs/eval
```

`provider-models relay --filter claude --save` 只保存匹配的可选模型，默认模型始终可用。网页可逐个添加或勾选。将评测输出的 summary.json 路径传给 `eda-persona sync-acceptance`。同厂商多个模型各自跑六案，只要一个模型实测全部通过即计一家。Mock 单列离线基线。
