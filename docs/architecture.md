# BoardFit AI 技术架构

[工作台与示例](../README.md) · [工作流](workflows.md) · [验收标准](acceptance/boardfit.md)

## 面板与原壳

浏览器与桌面共用 `web/server.py` 的回环服务。首页提供「面板新建」「保留原壳改版」和「USB-C 换型」。`boardfit/panel.py` 读取原板、面板尺寸、开孔和限高区，或从单灯、八灯环模板建板。板框左下角为原点，领域坐标使用 mm，逆时针角度为正。

1. `boardfit/workflow.py` 将本轮需求、编辑操作和锁定范围汇总为待确认的计划。模型可以解释需求、读取机械图纸。图纸尺寸仍要经过来源、单位、方向和公差核对。
2. `placement/` 与 `mechanical/` 处理板边、电气连接、器件高度、限位和插拔空间。原壳改版在同一组约束下比较局部避让与整体重排。换型还要核对引脚、焊盘和开孔。B5 的 BF 系列用于合成演示，实件筛查保持只读。
3. `boardfit/verification.py` 从工程副本读回网表、器件位置和铜线，检查锁定、偏差、重叠和连通性。`boardfit/port_audit.py` 复核替代件证据。冲突时停止无效写入。
4. `boardfit/store.py` 保存独立副本与评审记录。接受和回滚前核对工程摘要，另存的编辑副本独立保留。

## 电路设计与问答

经典工作台从 `?classic=1` 进入。`agents/orchestrator.py` 协调 Architect、Schematic、Placement、Critic。架构师规划器件与引脚连接，`persona/` 按固定模板确定性排版并核对网表，随后求解布局、审查并交付。原理图和布局的可选模型只提供建议。`llm/` 处理供应商协议、主模型、回退和推理强度。问答只使用架构师。

`core/` 定义电路、改版计划、快照和版本差异。工作台对已接受的版本、待审候选和编辑副本分别管理。多模型比较由 `eval/` 执行，按[六案清单](../benchmarks/boardfit_cases.md)保留各次结果。

## 工程格式与校验

`eda/eprj3.py` 读写单 JSON 索引和 `{header}||{body}|` 文档流，保留 `|||`、前置库和源数据。原理图每单位 0.254 mm，PCB 每单位 0.0254 mm。原理图 Y 向上，A4 标题栏禁区为 x 465–1165、y 5–190。文件角度为 `(360 - rotation_api) % 360`。

`eda/cli_bridge.py` 封装本机官方命令。逐文件检查 `format validate` 的错误数。原生 ERC、DRC、飞线数、客户端重开与实体装配分别记录。GUI 打开同一工程时严禁从磁盘并发覆盖。
