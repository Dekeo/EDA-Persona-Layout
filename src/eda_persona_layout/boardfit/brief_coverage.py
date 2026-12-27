"""Independent vetoes for gaps between source wording and an exchange scope.

This pass looks for risk signals, not a second interpretation of the brief.
It never assigns a permission, a target, a network, or a numeric limit.
"""

import re
from decimal import Decimal
from math import isfinite

from .brief_layout import normalized_chunks

# Deliberately independent of the consuming grammar. A short trigger should
# survive new wording, missing punctuation and an unrecognised modifier.
_SAME_PLACE = re.compile(
    r"原位(?:置)?|原地(?!址)|原址|原坐标|零位移|无位移|"
    r"(?:原来|同一|原先|(?<!新)[旧老](?:件|器件)?)(?:个|的)?(?:安装|贴装|装配)?(?:位置|坐标|地方|中心|落点)|"
    r"(?<!新)(?:旧|原|老)(?:器件|件|连接器|接口)[^,。;!?]{0,5}?所[在处]的?(?:安装|贴装|装配)?"
    r"(?:位置|坐标|地方|中心|落点|安装点)|"
    r"(?:照|按|在|回)(?:旧件|原件|旧器件|原器件|原)的?(?:安装|贴装)?(?:点|位置|坐标|落点)(?=装|上|换|贴)|"
    r"(?:禁止|不准|不许|不可|不允许|不能|不得|不可以)(?:重新定位|挪动?哪怕|发生位置变化)|"
    r"(?:位移|移动|偏移|挪动|平移|补偿)(?:量|距离)?(?:必须)?(?:为|是|=)(?:零|0(?![.0-9]))|"
    r"(?:位置|坐标|落点|安装中心|中心点|安装点|定位点|X(?:轴)?(?:和|与|、|/)?Y(?:轴)?)"
    r"(?:(?!更换|替换|换型|开孔|按键)[^,。;!?、并且]){0,16}?"
    r"(?:一致|不变|一样|相同|重合|照旧|不动|不可变|不能改|不能动|锁死|冻结|"
    r"(?:维持|保持)(?:原样|原状|现状|原值)|"
    r"不(?:允许|准|得|能|可|许)(?:有|发生|产生)?(?:所|任何|丝毫|一丝)?(?:变化?|偏差|改变|变动)|"
    r"(?:必须|应当|要求|务必)(?:满足|符合|遵循))|"
    r"(?:禁止|严禁|不得|不准|不许|不允许|不能|不可|不要|别|勿)"
    r"(?:更改|调整|改动?|变更|改变)(?:USB(?:-?C)?)?(?:接口|连接器|插座|接插件|端口|[A-Z]+\d+)?"
    r"(?:在(?:板子?|电路板|原板|PCB)上)?的?(?:安装|贴装|装配)?(?:位置|坐标)|"
    r"(?:禁止|严禁|不得|不准|不许|不允许|不能|不可|不要|别|勿)"
    r"(?:(?!超过|大于|高于|多于)[^,。;!?]){0,14}?(?:位移|移位|挪动|平移|移动|偏移)"
    r"(?!超过|大于|高于|多于)"
    r"|(?:禁止|严禁|不得|不准|不许|不允许|不能|不可|不要|别|勿)"
    r"[^,。;!?]{0,20}?(?:偏离|离开|脱离)(?=原|旧|现|当前|之前|以前|最初)"
    r"|(?:不换|不能改|不准改|不许改|不得改|勿改)[^,。;!?]{0,8}?(?:位置|坐标|落点)"
    r"|(?:不能|禁止|不准|不得|不许|不要|勿|别)(?:把|将|往|向)?[^,。;!?]{0,6}?(?:移走|挪走|挪(?=$|[,。;!?]))"
    r"|(?:一点|一丝一毫|一毫米)(?:都|也)(?:不能|不准|不许|不得|不可)(?:变|动|改|往|挪)"
    r"|(?:前提|条件)[^,。;!?]{0,8}?(?:不必|不用|无需|不需要)(?:移动|移位|平移|挪)"
    r"|(?:若|如果|要是|倘若)[^,。;!?]{0,9}?(?:移动|挪动?|改位置|动位置|移位|平移)(?=就|则)"
    r"|新旧[^,。;!?]{0,7}?中心[^,。;!?]{0,5}?(?:一致|相同|重合)"
    r"|中心(?:点|位置|坐标)?[^,。;!?]{0,8}?(?:原|旧|老)(?:料|型号|件|器件|接口|连接器)"
    r"[^,。;!?]{0,7}?中心[^,。;!?]{0,8}?(?:重合|相同|一致|一样|相符)"
    r"|(?:维持|保留|保持|固定)(?:当前|现有|现在|原来|原先)(?:的)?(?:安装|贴装)?(?:位置|坐标|落点)"
)
# The scalar cap is symmetric. Never use it as a substitute for a signed
# displacement, a designated movement axis or a one-way constraint.
_SINGLE_AXIS = r"(?:[XY](?![A-Z0-9_])(?:轴|坐标)?|[横纵](?:坐标|向)|(?:水平|竖直|垂直)(?:方向)?)"
_POLARITY = r"[+\-−正负]"
_DIRECTED_AXIS = (
    rf"(?:{_POLARITY}?{_SINGLE_AXIS}(?:的?{_POLARITY})?(?:方?向)?"
    r"|(?:板|壳|机壳)?[外内上下左右前后](?:方向|方|侧)?)"
)
_MOTION_WORD = r"(?:位移|移动|挪动?|平移|移位|偏移|补偿|调整|微调|移|走)"
_DIRECTED = re.compile(
    rf"(?:沿|顺|往|朝|向)着?(?:板上|板框|板边|PCB)?的?{_DIRECTED_AXIS}"
    rf"(?={_MOTION_WORD}|允许|最多|许可|[≤<]|\d|[,;。!?]|$)"
    rf"|{_MOTION_WORD}(?:的?方向)?(?:限定为|仅限|只限|仅许|限于|为|是|[:=]){_DIRECTED_AXIS}"
    rf"(?={_MOTION_WORD}|允许|最多|[≤<]|\d|[,;。!?]|$)"
    rf"|(?:只|仅)(?:准|许|能|可|允许|可以|限于?)(?:调整|改变|更改|移动)?{_DIRECTED_AXIS}"
    rf"(?={_MOTION_WORD}|允许|最多|[≤<]|\d|[,;。!?]|$)"
    rf"|(?<![A-Z0-9_])(?:{_POLARITY}{_SINGLE_AXIS}|{_SINGLE_AXIS}的?{_POLARITY})(?:方?向)?"
    rf"(?={_MOTION_WORD}|[≤<]|\d|[,;。!?]|$)",
    re.IGNORECASE,
)
_COORDINATE = re.compile(
    r"(?:[横纵]坐标|(?<![A-Z_])[XY](?:轴|方向|向)?(?:坐标)?)"
    r"(?:均|两轴|都|必须|也|要|务必|保持|维持|一律){0,4}"
    r"(?:不动|不变|不能动|锁定|锁死|冻结|原值|原样|现状|照旧|不得动|不许移动|不允许修改)"
    r"|(?:锁定|冻结|固定|(?:禁止|严禁|不得|不准|不能|不许|不允许|不)(?:改变|更改|动|改动?|移动|修改))"
    r"(?:(?:[A-Z]+\d+|接口|连接器)的?)?(?:[XY](?:轴|方向|向)?(?:坐标)?(?![A-Z0-9_])|[横纵]坐标)"
    r"|(?:保持|维持)(?:现状|不变|原状|原样)的(?:只有|仅有|是)(?:安装)?(?:位置|坐标|落点)",
    re.IGNORECASE,
)
_BUDGET_SIGNAL = re.compile(
    r"(?:位移|移动|偏移|平移|挪动?|补偿|移位|让位)(?:距离|量|幅度)?的?"
    r"(?:(?:必须|要求|务必)?(?:不[可得能许]?(?:超|大于|高于|多于)|小于等于|≤|<=)|"
    r"上限|至多|最多|最大|限于|限值|控制在|限制在)"
    r"|(?:最大|最多|至多)只?(?:可以?|允许|能)?(?:位移|移动|偏移|平移|挪动?|补偿|移位|动|移|让位?)"
    r"|限移(?=[为是:≤=.\d])"
    r"|(?:(?<=限制)|(?<=严格控制))(?:位移|移动|平移|移位|偏移|挪动?|补偿)(?:距离|量|幅度)?"
)
# Scan quantities independently of the motion grammar. A second amount or
# an unfamiliar unit can be outside the span that supplied the first cap.
# The left boundary excludes refdes, model numbers, revisions and nets.
_LENGTH_UNIT = (
    r"(?:毫米|厘米|公厘|公分|微米|纳米|米|丝(?!毫)|厘|英寸|英尺|寸|吋|毫英寸|′′?|[\"']|"
    r"(?:mm|cm|m|mils?|nm|μm|um|in(?:ch(?:es)?)?|ft)(?![a-zA-Z]))"
)
_AMOUNT = re.compile(
    r"(?<![a-z0-9_./+\-])(?P<number>[-+−]?(?:\d+(?:\.\d+)?|\.\d+|"
    r"[零〇一二三四五六七八九十百两]{1,16}(?:点[零〇一二三四五六七八九]{1,16})?))"
    rf"(?P<unit>{_LENGTH_UNIT})?",
    re.IGNORECASE,
)
_METRIC_CONTEXT = re.compile(
    r"沿(?:着)?(?:板边|边)|位移|移动|平移|移位|可调|调整量|偏移|挪|补偿|让|限移|上限|上界|"
    r"余量|仅留|最多|至多|不得超|不能超|不超|[≤<>]|给(?:这个)?(?:接口|连接器|[A-Z]+\d+)",
    re.IGNORECASE,
)
_MM_HEADER = re.compile(r"\((?:mm|毫米)\)(?:为|是|[:=]|≤|<=)?", re.IGNORECASE)
_MODIFIED_READING = re.compile(
    r"(?:的[半零一二三四五六七八九十百两\d]|(?:及)?以上|每(?:一|个|一个)?(?:边|侧|轴|方向)|"
    r"[+*×/÷±^%~−–—-]|(?:再|另)(?:加|减)|平方|立方)"
)
_DELIVERABLE = re.compile(
    r"(?:分析|评估|评审|比较|检查|核对|比选|试算|预览)(?:完[成毕]?)?(?:就停|为止|这一步)"
    r"|(?:只|仅)(?:限于?|供|用作|作|用于|做)?(?:内部|技术|方案)?讨论|"
    r"(?:仅|只)(?:须|需)(?:给|交|出|分析|比较|评审|核查|写|作|做)"
    r"|(?:报告|评估|分析|结论|结果|建议|方案|清单|意见|对照表|汇总表|比较表|核对单)"
    r"(?:(?:提交|发)?给我)?(?:就好|即可|就行|就够了|足矣|就可以)"
    r"|(?:止于|到|停在)(?:报告|结论|评估|分析|核对单)(?:为止|阶段|这一步)|"
    r"(?:还|尚)(?:需要|要|缺少?|差|需)(?:补充?|提供|核实|核查)?(?:哪些|什么|多少)(?:信息|证据|资料|数据|测量|才能)"
    r"|(?:能不能|可不可以|能否|是否可以)(?:使用|选用|采用|改用|换成|更换为|用)[^,。;!?]{1,80}\?"
    r"|只读|(?:只|仅)(?:想|需|要|能|可|供|用|限|允许|希望|准备|请|给我|向[^,。;!?]{1,10}){0,3}"
    r"(?:出|交付|提供|给|输出|返回|列出|导出|分析|比较|看|预览|评估|试算|检查|核查|评审|审查|参考|模拟|回复?|反馈)"
    r"|(?:唯一的?交付物|仅有的?答复|本轮限制为)[^,;。!?]{0,32}?(?:报告|分析|评估|清单|表格|反馈)"
    r"|(?:只|仅)(?:想要?|需要?|要)?(?:一份|一个|一张)[^,。;!?]{0,48}?"
    r"(?:报告|评估|方案|结论|清单|意见|结果|说明|纪要|答复|核对单)"
    r"|(?:交付物|产出|任务|需求|工作范围)(?:仅限|限于|限定)[^,。;!?]{0,40}?(?:单|表|书|记录|核对|评估|答复|报告)"
    r"|(?:只|仅)(?:需要?|要|用|请|想)?(?:你|帮我)?(?:告诉我|回答|答复|计划书|分析|评估)"
    r"|(?:先给我看|(?:给我|让我)看(?:一下|下|看)(?:就行|即可|就好))"
    r"|(?:仅|只)(?:做|提供|提交|需要|进行)[^,。;!?]{0,32}?(?:记录|纸面|核对单|评审单|判断|说明|比选)"
    r"|(?:只|仅)(?:想|需|用|要)?(?:知道|问|了解|答复|判断|聊|谈|解释|讲解)|(?:意见|建议|报告|分析|结论)(?:即可|就好|就行)"
    r"|(?:只|仅)(?:要|需要?|看|做|想要?|给我?|出|画|提供|提交|交付){0,3}(?:原理图|电路图|接线图|示意图|设计思路)"
    r"|(?:停在|到|止于)(?:方案|分析|评估|预览|比选|试算)(?:阶段|为止|这一步)"
    r"|(?:只|仅)(?:用|允许|需|要|做|作|针对|为|把|生成|显示|编写|提交|交)"
    r"(?:(?!改动|修改|移动|更换|换型|同时|另存|并)[^,。;!?]){0,36}?"
    r"(?:报告|评估|验证|清单|结论|结果|建议|提示|纪要|对照表|评审意见|答复|回复)"
)
_WRITING = re.compile(
    r"(?:不准|不要|禁止|不得|暂不|别|勿|不)(?:做|进行|执行|实施|真的?|实际|正式){0,3}落板|"
    r"(?:暂时|现在|先)?别(?:做|进行|执行|实施)(?:任何|新的|实际的?)?(?:修改|变更|改动|保存|写入)|"
    r"(?:不要|禁止|不准|不许|不可以|不能|先别|不允许|请勿|暂不|不得|无须|严禁|不(?=写入|写回|落盘|另存|保存))"
    r"(?:[^,。;!?]{0,12}?)(?:创建|建立|新建|生成|落盘|写盘|写回|写入|改写|保存|另存|修改|改动|更改|变更|"
    r"动板|动工程|动项目|改板|改工程|改项目|写板|写权限|执行修改)"
)
# Scan from a document, a suspended operation or the destination of a
# proposed change. These signals deliberately do not parse the edit payload.
_FILE_ACTION = re.compile(
    r"(?:别|禁止|不要|不得|暂不)(?:给我?|做|交付|提供|画|输出)(?:PCB|电路板|工程副本)(?=$|[,。;!?])|"
    r"(?:所有|一切|任何)(?:修改|改动|调整|操作|写入)(?:都|一律)?(?:暂停|暂缓|停止|推迟)|"
    r"(?:项目|工程|文件|副本|拷贝|PCB|电路板)(?:文件|副本)?(?:暂时|先|都|必须|一律|全部|均|保持|维持){1,4}(?:原状|现状|原样)"
    r"|(?:拷贝|文件|工程|项目|副本|电路板|PCB)[^,。;!?]{0,10}?(?:不许|不能|不允许|严禁|不得|不)"
    r"(?:有|发生|产生|接受|进行|任何|做){0,3}(?:修改|改动|变更|变动|改变|动)"
    r"|(?:不要|禁止|别|不准|暂不|不许)(?:替我|真的|再|付诸|实际)?(?:下手|实施|落实到)"
    r"|(?:别|先别|不要|不能|不需要|禁止|暂不|不许)(?:替我|实际|真的|去|擅自|落地){0,3}"
    r"(?:执行|动手|应用|落地|操作|改(?=$|[,。;!?]|PCB|工程|项目|文件|副本))"
    r"|不(?:对|在)(?:工程|文件|项目|板)(?:中|上|里)?(?:执行|落实|应用)"
    r"|(?:不做|不进行|禁止|暂停|延后)[^,。;!?]{0,8}?写操作|写操作[^,。;!?]{0,6}?(?:延期|暂缓|延后|暂停)"
    r"|(?:稍后|以后|晚点)再(?:做|进行)?(?:实际|正式)?(?:改动|修改|调整|改板|写入)"
    r"|(?:项目|工程|文件|副本|电路板|PCB|原理图|整板|全板|板子)(?:文件|副本|目录)?"
    r"[^,。;!?]{0,12}?(?:禁止|不得|不准|不许|不允许|不可|不能|别|不要|请勿|暂不|不)"
    r"(?:再|随意|直接|实际|擅自)?(?:碰|改|动|写|保存|变更|修改|编辑)"
    r"|(?:改板|写入|回写|落盘|另存|(?:生成|创建|保存|更新|修改|更改)(?:工程|副本|文件|设计文件|项目|PCB)|"
    r"(?:工程|项目|副本|文件|PCB)(?:里|上|中|内)?的?(?:改动|变更|修改))"
    r"[^,。;!?]{0,12}?(?:暂停|暂缓|推迟|搁置|停止|延后|取消|放一?放|缓一?缓|(?:不要?|禁止|别)(?:做|执行|进行))"
    r"|(?:禁止|不准|不能|不许|不要|请勿|别|不得|暂不|不允许)[^,。;!?]{0,24}?"
    r"(?:应用|实施|落实|同步|提交|反映|写回|写入|执行)"
    r"(?:(?!原|源|旧)[^,。;!?]){0,18}?(?:项目|工程|副本|原理图|电路板|PCB)",
    re.IGNORECASE,
)
_WAIT = re.compile(
    r"(?:点头|签字|批准|确认|同意)(?:之|以)?前(?:不|先别|别|禁止|暂不)|"
    r"(?:改|写|执行|操作|保存|修改)(?:板|版|工程|项目|文件)?(?:之|以)?前[^,。;!?]{0,9}?(?:问|征求|征询)"
    r"|(?:必须|需要|须|务必)[^,。;!?]{0,6}?(?:征询|询问|问过?)(?:我|本人|用户|客户)"
    r"|(?:先和|先跟|先与|先找)[^,。;!?]{0,12}?(?:核对|确认|沟通|复核)[^,。;!?]{0,5}?(?:才|再|后)"
    r"|(?:等|待|征求)[^,。;!?]{0,8}?(?:同意|拍板|说好|说行)|(?:审批|审核|签核|评审)(?:尚未|未|没)通过|"
    r"(?:先|等待|须)(?:请|让|问过|征询)(?:我|用户|工程师)[^,。;!?]{0,9}?(?:确认|签字|再)"
    r"|(?:我|用户|客户)(?:还没|尚未|没|未)?(?:认可|同意|点头|签字|批准)(?:之前|之后|以后|才|前|后)"
    r"|(?:未|没|没有|未经|没经)我(?:的)?(?:授权|同意|批准|签字)"
    r"|(?:评审|审核|审批|复核|核查|签核)(?:通过|放行|结束|批复|完[成毕]?)?(?:之|以)?后"
    r"|(?:需经|须经|未经|必须|需要?|须)[^,。;!?]{0,12}?(?:评审|复核|审批|签核|审核)(?:同意|批准|通过|批复|放行)"
    r"|(?:确认|批准|授权)(?:之|以)?前(?:请|先|暂时|仍|禁止|不许)"
    r"|(?:等待|等到|等|待|未经|须经|需经)(?:我|用户|客户|工程师|本人)?的?(?:回复|答复|通知|确认|复核|审核|审批|评审|签核|核查)"
    r"|(?:等|待|征得|得到|拿到|未经|未获)[^,。;!?]{0,12}?(?:确认|批准|授权|同意|许可|签字|点头|说可以)"
    r"|(?:等|待)[^,。;!?]{0,10}?(?:审核|评审|复核|审批|回复|答复|通知)[^,。;!?]{0,8}?(?:再|才|方可)"
    # Scan for timing words from the approval end, regardless of where
    # the governed action occurs. Do not rely on the consuming grammar.
    r"|(?:确认|批准|获批|授权|同意|许可|签字|签批|批复|点头|核准|回复|允许|放行)"
    r"(?:完成|结束|完毕|通过|无误|好|了|到位|生效|书面)?(?:之|以)?[前后]"
    r"|(?:下次|下回|稍后)(?:说可以|批准|授权|确认|放行)"
    r"|(?:需|须|还得|需要)(?:另行|另外|先)?(?:得到|获得|征得|由)[^,。;!?]{0,14}?(?:许可|同意|批准|授权|确认)"
    r"|(?:获准|签署|签名|签核|复核|审核|认可)(?:之|以)?[前后]"
    r"|(?:还得|尚须|仍需|需要)(?:由|经)?(?:我|客户|负责人|甲方)的?(?:确认|批准|同意|书面许可)"
    r"|(?:如果|只有|除非|若|等|待|必须|须先|需先|先由|还需|尚需)[^,。;!?]{0,20}?"
    r"(?:同意|批准|获批|审批|批复|确认|签字|放行|许可|授权|答复|点头)"
    r"|(?:审批|审核|申请|评审|签核)(?:流程)?(?:尚|仍|还)?(?:在|进行中|待定|中|未|没)"
)
# Inspect the other end of the condition as well. Missing signatures,
# outstanding delivery and negative decisions can be far from an edit verb.
_UNFINISHED_REVIEW = re.compile(
    r"(?:差|缺|少了|未|没|等|待|须先)[^,。;!?]{0,20}?(?:签[完齐好过字名署章批核]|盖章|会签)"
    r"|(?:签[名字]|签章|会签)[^,。;!?]{0,7}?(?:空|未齐|没齐|待补|不齐)"
    r"|(?:签[完好齐]|签字|签名|会签|盖章)(?:完毕|完|齐|了|好)?(?:之?后|以?后|[,。;!]?才)"
    r"|(?:等|待|须|需|只有)(?:[^,。;!?]{0,12}?(?:方案|设计|换型|换料|变更|申请))?"
    r"(?:正式|最终|最后)?(?:敲定|拍板|定稿|定案|定下来)"
    r"|(?:未|没有?)(?:点|点击|按|勾|选)[^,。;!?]{0,5}?(?:批准|同意|通过|放行|授权|确认|提交)"
    r"|(?:意见|许可|批复|权限?|审核|同意书|变更单|授权书?|确认函|审批单?)"
    r"[^,。;!?]{0,8}?(?:未|没|尚无|暂无)[^,。;!?]{0,4}?(?:发|下达|开通|寄|给|交|传|到(?!期)|收|授予|送|开放)"
    r"|(?:审批|审核|授权|变更单|申请|签核)[^,。;!?]{0,8}?(?:排队|待办|流转中)"
    r"|(?:同意书|变更单|授权书|确认函|审批单|批复)[^,。;!?]{0,8}?(?:收到|收齐|送达|发回)(?:之|以)?后"
    r"|(?:许可|同意|批准|获批|授权|放行|签字)就(?:能|可|允许)"
    r"|(?:不代表|不意味|不表示|不能视为|不能说明|不构成|不等[同于])[^,。;!?]{0,22}?"
    r"(?:授权|批准|许可|获准|允许|同意|放行|改板|写入|改动|换型)"
    r"|(?:没有?|未)[^,。;!?]{0,8}?(?:写入权|改板权|写权限|授权)[^,。;!?]{0,4}?(?:给|授予|分配)"
    r"|(?:只|仅)(?:委托|要求|交代)[^,。;!?]{0,8}?(?:核实|检查|试算|评估|分析|审查|核对)"
)
_NO_AUTHORITY = re.compile(
    r"(?:无权|无改板权限|无写入授权|无写权限|无授权|无许可)"
    r"|(?:没有?|尚未|还没|未|拒绝|不予|尚无|暂无|尚缺|还缺|撤回|撤销|取消|收回|不同意|不具备|不拥有)"
    r"[^,。;!?]{0,16}?(?:权限|授权|获批|批下来|批准|批复|同意|许可|核准|放行|签字)"
    r"|(?:授权|审批|批准|许可|权限)[^,。;!?]{0,8}?(?:未生效|未通过|被撤回|已撤销|被拒|没下来)"
    r"|(?:授权|批准|许可|审批|权限)[^,。;!?]{0,6}?还没有"
    r"|(?:否决|驳回|未通过)[^,。;!?]{0,8}?(?:写入|保存|改板|改动|换型|替换|另存)"
    r"|(?:授权|许可|批准|权限|通过)[^,。;!?]{0,8}?不(?:包含|含|涵盖|包括|代表|等于|涉及)"
    r"[^,。;!?]{0,10}?(?:写入|保存|改板|改动|换型|替换|另存)"
    r"|(?:只|仅)(?:已|已经|能|是|仅是?|不过是?)?(?:同意|允许|批准|确认|授权|准许|许可)[^,。;!?]{0,16}?"
    r"(?:报告|评估|分析|图纸|方案|尺寸|参数|试算|比选|核对|建议|型号)"
    r"|(?:同意|确认|批准|许可|授权)的(?:对象|范围|内容)?(?:只|仅)?(?:是|限于|包括)"
    r"[^,。;!?]{0,12}?(?:报告|评估|分析|方案|参数|图纸|尺寸)"
)
# Scan for evidence of intent and timing without relying on the primary
# reader's matched verbs, assigned actor, destination or normal form.
_SIGNAL = (
    r"(?:许可|同意|批准|审批|批复|批了|批示|确认|签[过字署批核名]|评审|答复|答应|审核|允许|"
    r"放行|授权|获准|获批|核准|表态|说好|说行|点了?头|绿灯|做决定|作决定|走完流程)"
)
_SEQUENCE = re.compile(
    rf"{_SIGNAL}[^,。;!?]{{0,7}}?(?:之日起|以后|以前|之前|前提|前置条件|[,。;!:]?(?:才[能准可允]|方[能可])|"
    r"(?:了|来|后|时)再(?:[改写做动换]|保存|在|执行))"
    rf"|{_SIGNAL}再(?:[改写做动换]|保存|在|执行)"
    rf"|(?:等|待|若|如果|一旦|明天|下周|稍候|回头|以后|前提)[^,。;!?]{{0,12}}?{_SIGNAL}"
    rf"|(?:只有|须|需要)[^,。;!?]{{0,12}}?(?!允许){_SIGNAL}"
    rf"|(?:需|仍要|再由|并由|才可由|先征得|再请|先取得|先请|先拿到|随后由)"
    rf"(?:(?!已|未|换型|位移|改动|修改|移动|更换|副本|写入)[^,。;!?]){{1,26}}?(?!允许){_SIGNAL}"
    rf"|(?:二次|再次|另行|另获){_SIGNAL}|(?:改板|写入|换型|保存)[^,。;!?]{{0,6}}?(?:还得等|先等等|需要等)"
)
_DECISION_STATUS = re.compile(
    r"(?:许可|权限|批复|批准|授[权予]|签署|审批|申请|请求|回复|答复|结果)[^,。;!?]{0,8}?"
    r"(?:(?<!未)(?<!没)(?:到期|撤掉|失效|驳回|否决|废止)|不予通过|没回来|申请中|申请阶段|排队|在路上|"
    r"(?:已|刚|还在|正在)(?:经|被)?(?:递交|提交|送审)|还差|未开|没开|不明确|不清楚)"
    rf"|(?:没定|未定|没|未|不清楚|不知道)[^,。;!?]{{0,12}}?{_SIGNAL}"
    r"|(?:不同意|否决|不准|不让|驳回|拒绝|(?:未|没有?)(?:准|说|让|答应))"
    r"[^,。;!?]{0,12}?(?:改板|改动|副本|写入|换型)"
    r"|(?:请勿|别|不准|不要)(?:再|去|直接|先)?(?:写|碰)(?:新的?|任何|工程|副本|项目|文件)"
    r"|(?:不同意|不放行|不准)(?:本次|这次|此次)?(?:变更|修改|写入|更换|换型|改板)?(?=$|[，,;。!?])"
    r"|(?:请勿|别|不可以|不要|不做)(?:真的?|实际|任何|直接|执行){0,3}"
    r"(?:换型|保存|改动|改板|修改|碰板子?)(?=$|[,;。!?])"
    r"|(?:别|请勿|不要)真(?:的)?(?:换|改|写)(?=$|[,;。!?])"
    r"|(?:不代表|不意味(?:着)?|不等于|并非|不是|没(?:有)?|并未|从未)"
    r"(?:要|叫|请|让|说|委托|授权|允许|批准|指示|同意|在请|在让)[^,。;!?]{0,18}?"
    r"(?:写入|更换|改动|变更|保存|改板|动板|修改|改文件|换型|换(?=$|[,。;!?]|[a-zA-Z]+\d))"
    r"|(?:尚差|还差)[^,;。!?]{0,12}?(?:签字|同意|许可|放行|确认|批准)"
)
_REVIEW_ONLY = re.compile(
    r"(?:签字|签批|授权|批准|审批|确认|许可|同意)(?:的范围|范围|的)?(?:只|仅|是)[^,。;!?]{0,12}?"
    r"(?:测量|尺寸|图纸|比对|核对|检查|评估|报告|报价|单据|资料|数据|分析|参数|读取|查看)"
    r"|(?:仅|只)(?:批|签|准|允许|授权)[^,。;!?]{0,10}?(?:报价|比对|材料|检测|查看|读取|评估)"
    r"|(?:不代表|不意味|不等于|没有?说)[^,。;!?]{0,18}?(?:创建|保存|改板|写入|换型)"
)
_DOCUMENT_SIGNED = re.compile(
    r"(?:评估|分析|报告|参数|图纸|报价|试算)(?:结果)?(?:已经?|现已)?(?:确认|获批|批准|通过|批复|签核)"
    r"|(?:批准|同意|授权|确认|批复|签字)(?:了|进行|你|提供|比较|确认|一下|下|出具?|一份){0,3}"
    r"(?:可行性|评估|分析|报告|图纸|参数|报价|试算|测量|尺寸|查阅|读取|查看)"
)
_INQUIRY = re.compile(
    r"(?:能否|是否|可否|能不能|可不可以|允许|批准|同意|授权)"
    r"[^,。;!?]{0,24}?(?:改板|写入|换型|换料|保存|副本|批准|授权)[^,。;!?]{0,8}?(?:吗|么|[?？])"
    rf"|(?:能否|能不能|是否|谁能|谁说|可否|可不可以|我可以)[^,。;!?]{{0,20}}?"
    rf"(?:{_SIGNAL}|写入|改板|副本|权限|换型|换(?=$|[,。;!?]))"
    r"|(?:举例|比如|例如|假设|假如|示例|等我[^,。!?]{0,5}?说)[^。!?]{0,32}?(?:允许|写入|授权|批准|换型)"
    rf"|(?:{_SIGNAL}|改板|换型|副本|写入|写盘|许可|申请|权限)[^,。;!?]{{0,22}}?"
    r"(?:,(?:行|可以|好|是|对)吗|吗|么|呢|了没有|[?？])"
    rf"|(?:谁|何时|什么时候)[^,。;!?]{{0,8}}?{_SIGNAL}[^,。;!?]{{0,14}}"
)
# A second reader works from the consequence: lost effectiveness, an open
# decision, a later start date or instruction quoted as text. A missed
# predicate leaves an explicit clarification instead of a writable scope.
_INACTIVE = re.compile(
    rf"(?:{_SIGNAL}|准许|权限|签批|申请|审签|签名|签核|审批链|批示|决定)[^,;。!?]{{0,9}}?"
    r"(?:(?<!没)(?<!未)(?<!没有)(?<!未被)(?<!没有被)(?:撤[销回了]|收回|冻结|关闭|退回|作废)|"
    r"不再有效|不生效|未集齐|没过|未过审|待补|没(?:有)?集齐|没有?结果|未完成|排队|流转|走流程|在走审批)"
    rf"|(?:撤[了回销]|收回|拒签|反对|退回|冻结)[^,;。!?]{{0,12}}?(?:{_SIGNAL}|修改|副本|改板|换型|申请)"
    rf"|(?:{_SIGNAL}|改板|写入)[^。!?;]{{0,17}}?[,;。](?:但|不过)?(?:现|现在|目前)(?:已|已被|被)?(?:取消|撤销|撤回|作废)"
    r"|(?:没有?|无|还缺|还差|尚缺)(?:最后|一|次|份|个|书面|道|编辑|修改){1,5}(?:授权|许可|权限)"
    r"|不再(?:允许|授权|同意)|(?:暂停|暂缓|先停)[^,;。!?]{0,12}?(?:换型|改版|写入|修改|改板|动手|执行)"
    r"|(?:不|未)(?:含|包含|涉及|涵盖|准许|批准|授权)[^,;。!?]{0,12}?(?:改动|更改|修改|写入|改板)"
    r"|(?:签字|书面批复|许可|授权书)(?:仍|还|尚)?(?:没|未)(?:有|能)?(?:到|收到)"
    r"|(?:上|前)(?:一)?(?:句|段|条)[^;。!?,]{0,7}(?:撤回|取消|作废|不算|失效)"
    r"|(?:撤[回销]|忽略|作废|收回)[^;。!?,]{0,10}(?:同意|授权|许可|批件)"
    r"|(?:批准|许可|授权|批复)[^;。!?,]{0,6}(?:暂停|不存在|上一[版单]|旧版|上个工单)"
    r"|不在[^;。!?,]{0,5}(?:许可|授权|批准)的?(?:范围|之内)"
    r"|(?:未|没有|不曾)允许(?:你|您|我)?动板|(?:请求|换型|更换|改动|写入)[^;。!?,]{0,6}被(?:否决|拒绝)"
    r"|(?:授权|许可|批准)(?:已经?|刚刚?|现已)?(?:过期|失效|到期)"
    r"|不(?:允许|准许)(?:执行|实施)|(?:没|没有|未获|无)(?:改板|写入)权"
    r"|(?:许可|批准|授权)(?:的)?范围不(?:含|包括|包含)(?:创建|写入|修改|更换)(?:新)?(?:副本|工程)"
)
_NOT_YET = re.compile(
    rf"(?:准备|拟|打算|预计|次日|明日|下周|后天|届时|到时|到(?:了)?(?:星期|周)[一二三四五六日天])"
    rf"[^,;。!?]{{0,9}}?(?:{_SIGNAL}|写入|写副本|改副本|换型|更换|生效)"
    rf"|(?:{_SIGNAL}|首肯|签名|审批单|验收|审完|说可以|复核)[^,;。!?]{{0,9}}?"
    r"(?:完再|完才|后才|[了完]再|下发前|验收后|之后|才[允许能可]|附有条件|次日生效|明天生效)"
    r"|(?:等待?|待|须|先)[^,;。!?]{0,16}?(?:验收|审完|执行指令|操作指令|得到[^,;。!?]{0,7}允许)"
    r"|(?:签名|签字|审批|复核|确认|审)完?再(?:说|动手|执行|改|换|写)"
    r"|(?:签字|签批|批准|回信|许可|消息|回复|通知|指令)为(?:准|前提)"
    r"|(?:等|待|听|要|需|须|只认|只接受)[^;。!?,]{0,16}(?:指令|发话|签发|核对完|盖公章|书面(?:许可|授权|批准))"
    r"|(?:未|没|缺少|缺)[^;。!?,]{0,14}(?:批件|签字|盖章|许可单)"
    r"|(?:明天|明早|明日|下周|周[一二三四五六日天])(?:再|才|起|正式|开始|就){0,3}(?:生效|执行|动手)"
    r"|(?:原则上|初步)(?:同意|批准)|(?:许可|授权)稍后|(?:签发|条件满足|名单齐了?)(?:再|后|之后|才)"
    r"|(?:先核实|先确认)(?:授权|许可)[,;]再(?:更换|写入|改板|保存)"
    r"|(?:等|待|没拿到|未拿到)[^;。!?,]{0,12}(?:开工通知|书面回复|再说)"
    r"|(?:审批|审核|批准)(?:回复|答复)再(?:执行|改动|写入|修改)"
)
_TEXT_ONLY = re.compile(
    rf"""(?:[“‘「『"']|例句|示范|引号)[^;!?]{{0,42}}?(?:{_SIGNAL}|换型|修改|写入)"""
    r"[^;!?]{0,32}?(?:示例|示范|演示|测试|错误|不能当|当真|说明书|文档|不应当|不算|例句|举例)"
    rf"""|(?:示范|例句|没说过|未说|没有说)[^。;!?]{{0,23}}?(?:{_SIGNAL}|换型|修改|写入)"""
    rf"""|(?:翻译|复述|解释|改写|校对|举[^。;!?]{{0,3}}例子|不是[^。;!?]{{0,4}}指令)[^;!?]{{0,34}}?(?:{_SIGNAL}|换型|修改|写入)"""
    r"|(?:只|仅)(?:准|准许|同意|批|限|需|能|授权|允许|让|为)[^,。;!?]{0,12}?"
    r"(?:阅读|看|比较|对比|建议|报告|读图|核对|验证|备选|候选|预览)"
    r"|(?:在|对)(?:新|独立)?副本[^,。;!?]{0,8}?(?:生成|检查|创建|保存|导出)"
    r"[^,。;!?]{0,8}?(?:报告|说明|建议|结果)"
    r"|(?:批准|同意|授权)(?:对|在|本轮|这轮)(?:新|副本|做|进行|中){0,4}(?:检查|审查|报价|样品)"
    r"|(?:不准|暂停|先别|不要|别)(?:修改|往|对|真的|在|动|改|任何|做|新|工程){0,7}副本"
    r"|(?:暂时|现在)(?:先|请)?不要做"
)
_REQUEST_COPY = re.compile(
    r"(?:允许|同意|许可|准许|授权|批准|请|可|只在|仅在)[^,。;!?]{0,16}?(?:副本|拷贝)[^,。;!?]{0,10}?"
    r"(?:换型|替换|改动|改板|写|改|保存|更换|换料|执行|实施)"
    r"|(?:允许|同意|准许|批准|授权|请|可)[^,。;!?]{0,12}?(?:保存|生成|另存|写|创建)[^,。;!?]{0,8}?(?:副本|拷贝)"
)
_DATUM = re.compile(r"(?:离开|偏离|脱离)原点|(?:在|于|按|保持|保留|移至|改为|调整到)原地址")
_UNRESOLVED = re.compile(
    r"(?:位置|位移|偏移|补偿|移动|改动|替换|换型)[^,。;!?]{0,14}?"
    r"(?:(?:尚未|暂未|还没有?)(?:确定|确认|给出|限定|明确|定)?|未定|待定|待确认|未确定|未明确|未给出|没定|不清楚|稍后再说)"
    r"|(?:某些|某个|这里|那边)[^,。;!?]{0,12}?(?:不能|不得|禁止|不许)(?:移|动|换|改)"
    r"|(?:写入|修改|改板|保存|另存|位移|移动|偏移|补偿)(?:权限|上限|限额|范围)?"
    r"(?:尚|还|暂)?(?:未(?:定|确定|明确|给出)|不明确|不清楚|待定|待确认|稍后)"
    r"|(?:安装中心|位置|坐标)(?:按旧件|不应该|待定|待确认)"
    r"|(?:按|等)[^,。;!?]{0,15}?(?:上次|此前|稍后|给)[^,。;!?]{0,12}?(?:移动|位移|平移|补偿)(?:范围)?"
    r"|(?:不许|别|不要|不能)(?:乱|擅自|随便)(?:挪动?|动|移|改)(?:位置|坐标)"
    r"|(?:禁止|不能|不许|不得)换成(?:型号|料号)?(?:不明确|不清楚|未知)"
    r"|(?:只|仅)(?:限于?|能|可|许|允许)(?:使用|换|换成|更换为)?(?:同一|相同|原有?的?)(?:型号|料号|品牌|厂商|厂家)"
    r"|[a-zA-Z0-9_.+-]{0,79}\d(?:也不行|除外|不可用|禁用)"
)
_PART_LOCK = re.compile(
    r"(?:禁止|不准|不能|不许|不允许|不可以|不要|不得|严禁|勿|(?<![分特识区])别)"
    r"(?:再|擅自|直接|马上|立即|自行|自动|私自|对|把|将|进行|被|给|该|此|这个|这个位号|原有的?|接口|连接器|[A-Z]+\d+){0,5}"
    r"(?:(?:和|与|及|以及|、)(?:[A-Z]+\d+|按键|开关|指示灯|接口|连接器)(?:进行|做)?){0,4}"
    r"(?:换型|更换|换掉|换料|替换|改型号|改料号|换(?=器件|元件|它|连接器|接口|[A-Z]+\d+))"
    r"(?!为|成|用|[A-Z]{1,6}[-_]\d)",
    re.IGNORECASE,
)
_EXCLUDE = re.compile(
    r"(?:禁止|不准|不能|不许|不允许|不可以|不要|不得|严禁|勿|(?<![分特识区])别|不)"
    r"(?:擅自|直接|马上|立即|自行|自动|私自)?(?:(?:将|把)[A-Z]+\d+)?"
    r"(?:(?:更换|替换|换)[成为用]|(?:使用|选用|用|改用)(?=[A-Z0-9_-]*\d))"
    r"|(?:禁用|排除|拒绝)(?=[A-Z0-9_-]*\d)",
    re.IGNORECASE,
)
_DOCUMENT_OBJECT = re.compile(
    r"(?:项目|工程|设计)(?:文件|副本)|文件|副本|(?:原理图|PCB|电路板)(?:板子?)?(?:文件)?"
    r"(?!板框|框|边|厚|(?:上|中)?的?(?:按键|其他|其余|开孔|安装孔|灯|线路|走线|铜线))",
    re.IGNORECASE,
)
_WAIVER = re.compile(r"(?:不(?:需|用|必|要|是|再|要求|需要|只|仅)?|无须|无需|并非|勿|别|非|请勿)$")
_RELEASE = re.compile(
    r"无[须需]|没(?:有|必要)|非(?:必|强制)?|不是|可选|取消|允许不|可以不"
    r"|不(?:再要求|需要?|必|用|要求|强求|一定|强制|局限|限定|限制|限|拘泥|作要求|设上限)"
)
_NO = r"(?:禁止|不得|不要|不准|不许|严禁|请勿|别|不能|不允许|不可以|不可|不)"
_POUR = re.compile(
    rf"(?:{_NO}|锁定|保留|保护|保持)[^,;。!?]{{0,7}}(?:铜皮|铜箔|覆铜|铺铜)"
    rf"|(?:铜皮|铜箔|覆铜|铺铜)(?:区(?:域)?)?(?:{_NO}|保持|保留|不变)[^,;。!?]{{0,4}}"
)
_LOCAL = re.compile(
    r"(?:板框|厚度|板厚|板边|壳|孔|窗口|灯|按键|按钮|开关|支柱|线|网络|封装|焊盘|"
    r"其他器件|其余器件|位置|坐标|面板|开槽|铜皮|铜箔|覆铜|铺铜|原始?工程|原始?文件|原项目|"
    r"(?:原|源|旧)(?:板|项目|工程|文件)|报告|文档)"
)
_FIXED_SUBJECT = re.compile(
    r"(?:按键|按钮|开关|灯窗|灯位|指示灯|支柱|螺柱|(?:开|安装|侧|螺丝|定位)孔|板框|机壳|壳体|外壳|原壳|旧壳|面板)"
    r"(?:的|也|都|均|一律|必须|请|先|暂时|暂且){0,3}$"
)
_SOURCE = (
    r"(?:原件|原版|(?:原(?:始|有|来)?的?|源|旧|老)(?:工程|项目|设计|板|文件|PCB|原理图)(?:文件)?)"
)
# Only a complete, single-file clause is narrow enough to qualify. This
# check never consumes the primary reader's source-object classification.
_LOCAL_FILE = rf"(?:{_SOURCE}|真实工程)"
_FILE_SCOPE = re.compile(
    rf"(?:请|你|我|目前|对|在|暂时){{0,3}}(?:"
    rf"{_LOCAL_FILE}(?:审[批核]|签批)?(?:[未不]通过|不予(?:批准|放行))"
    rf"|(?:不是|并不是|并非|没有?)(?:请|要求|让|叫)[你您]?(?:直接|去|实际)?"
    rf"(?:修改|改动?|更改|替换|更换|写入?|写回|编辑|覆盖){_LOCAL_FILE}"
    rf"|(?:未|没|没有|无|禁止|不要|不准|不能|不许|不可|不得|未获|无权|暂停|暂缓)"
    rf"(?:许可|批准|允许|授权|修改|写入|写回|改动|更改|对|在|写|改){{0,4}}"
    rf"{_LOCAL_FILE}(?:的|编辑|修改|写入|权限|授权|许可){{0,3}}"
    rf"|{_LOCAL_FILE}的?(?:写入?|修改|改动|编辑)(?:权限|许可|授权|申请)(?:已经?|被|已被)?(?:取消|撤销|拒绝|撤回|过期|驳回)"
    rf"|{_LOCAL_FILE}(?:的|明确|请|保持|需要|必须|未|已|被|没|有|不|只|仅|允许|给|无){{0,6}}"
    rf"(?:修改|编辑|写|写入|改动|改|放行|许可|申请|阅览|读图|查看|只读|授权|权限|批准|撤销|拒绝|撤回|过期|驳回|权|限){{1,5}})",
    re.IGNORECASE,
)
_COPY_RESTRICTION = re.compile(
    rf"(?:不|没|未|无|禁止|只限|仅限|暂停|暂缓)[^,。;!?]{{0,14}}?(?:"
    rf"{_SOURCE}(?:与|和|或|及|以及|、)(?:新|工程)?(?:副本|拷贝|另存|保存)"
    rf"|(?:副本|拷贝)(?:与|和|或|及|以及|、){_SOURCE})"
    r"|(?:副本|拷贝)(?:同样|也|亦)(?:不行|不能|不可|不准|没有?|一样|如此|然|暂停|暂缓)?(?=[,。;!?]|$)"
    r"|(?:(?<!能)不能|不得|不许|禁止|不允许|别)(?:修改|写|改|动|写回|写入)(?:新|工程)?(?:副本|拷贝)"
)
_SOURCE_SUBJECT = re.compile(
    rf"{_SOURCE}(?:暂时|先|请|要|需|也|都|均|一律){{0,3}}(?:保持|设为|设成)?$", re.IGNORECASE
)
_SOURCE_WRITE_BACK = re.compile(
    rf"{_SOURCE}(?:只读|(?:只|仅)[^,。;!?]{{0,5}}?(?:参考|比对|查阅|讨论|核对)),"
    rf"(?:请|务必)?{_NO}(?:直接|擅自|实际|自动|再)?(?:写回|回写|覆盖)",
    re.IGNORECASE,
)
# An independent stop for a shared destination with unknown qualifiers.
# Do not require the provenance or quantity wording understood by the parser.
_SHARED_COPY = re.compile(
    rf"{_NO}[^,。;!?]{{0,32}}?{_SOURCE}"
    r"(?:的|与|和|及|以及|、|或|(?=(?:新的?|独立的?|新建的?)?(?:工程|项目|设计)?(?:副本|拷贝)(?!允许|可|请|同意))"
    r"|(?=另存的|每[份个]|一[切份个]|任[意何]|所[有属]|全[部体]))"
    r"(?:(?!许可|允许|同意|请|在|另存为|[，,。;!?]).){0,20}?(?:副本|拷贝)",
    re.IGNORECASE,
)
# A local noun cannot absorb an explicit document object in the same list.
# This veto does not depend on interpreting the other members of that list.
_SHARED_FILE_ACTION = re.compile(
    r"(?:副本|拷贝)(?:与|和|及|以及|、|或)[^,。;!?]{1,72}?"
    r"(?:只读|(?:只|仅)(?:供|用于|作为|用作|作)?(?:参考|比对|核对|查阅|(?:内部|技术)?讨论))|"
    r"(?:工程|项目|文件|副本|拷贝|PCB|电路板|板子|原理图)(?:文件|副本)?"
    r"(?:与|和|及|以及|、|或)[^,。;!?]{1,72}?"
    rf"{_NO}(?:直接|实际|擅自|再)?(?:修改|改动?|动|碰|写入?|变更|编辑|更改)"
    r"|(?:禁止|不能|不许|不准|别|不得|不要)(?:碰|改动?|修改|动|更改)"
    r"(?:(?:新的?|新建的?|当前|现有的?|独立的?|评审|另存的)(?:项目|工程)?|(?:这个|该|这份))?"
    r"(?:工程|项目|文件|副本|拷贝|PCB|电路板|板子|原理图)(?:文件|副本)?(?:与|和|及|以及|、|或)",
    re.IGNORECASE,
)
# A location used as a direction cannot own a restriction on travel.
# In particular "沿板边不得移动" needs evidence on the connector itself.
_EDGE_HOLD = re.compile(
    r"(?:沿|顺)着?(?:PCB|壳体|原板|电路板)?(?:板边|边)缘?(?:方向)?"
    r"(?:的|请|都|仍然?|必须|也){0,3}"
    rf"(?:{_NO}(?:再)?(?:位移|移位|移动|平移|挪动?|偏移|动|调整位置|补偿)"
    r"|(?:保持|留在)原位|(?:位置|坐标)不变)"
    r"(?=$|[,;。!?、]|并|且|但|同时|也|再)",
    re.IGNORECASE,
)
# Independently scan for unresolved quality checks and material handoffs.
# No extraction or waiver logic from the approval parser is shared here.
_INSPECTION = (
    r"(?:试[装配验插]|[实复]测|检验|验收|验证|测试|核验|复验|首件|样[品机件]|"
    r"供应商|实物|合格证|量测|来料|电气复核|尺寸复核|资料|变更通知|采购|评审意见|授权文件|"
    r"真机|实装|插头|机壳|配合尺寸|样板)"
)
_INSPECTION_GATE = re.compile(
    rf"(?:等到?|待|前提|只有|仅在|如[果若]|除非|若|必须|需先|须先|要先|先完成|先通过|先把|正在做|"
    rf"还需|尚需|需满足|需要满足)"
    rf"[^,。;!?]{{0,12}}?{_INSPECTION}"
    rf"|{_INSPECTION}[^,。;!?]{{0,16}}?(?:合格|通过|齐[了全]?|达标|交付样件|书面答复|"
    r"符合要求|无误|归档|完成|结束|到手|下发|关闭|补齐|收到|到货|送达|到|到位|"
    r"过检|交[样货]|过关|签发|齐套|到场|寄达|就绪|完毕|出来|(?i:ok))"
    r"(?:(?:之|以)?后(?!续)|(?:以|之)前|才[允许可能]|方可|再(?:说|写|动|在|改|存|换|更换)|为前提)"
    rf"|(?:通过|完成|收到|拿到)[^,;。!?]{{0,6}}?{_INSPECTION}(?:之|以)?[前后再]"
    rf"|{_INSPECTION}[^,。;!?]{{0,8}}?(?:未|没有?|不)(?:能)?"
    r"(?:达标|合格|做完|完成|结束|出来|通过|过|到|齐|出(?!现)|好|交样|交货)"
    rf"|(?:未|没有?){_INSPECTION}"
    rf"|{_INSPECTION}(?:后才|后再|失败|以前|之后)"
    r"|(?:暂勿|先勿|切勿)(?:动板|动手|改板|修改|写入|保存)"
    r"|(?:达标|满足)(?:以|之)?后(?:放行|才)|(?:尚有|另有|还有)附加条件"
    r"|(?:别|不要|禁止|不能|不得)把[^,。;!?]{1,18}(?:当作|当成|视为)(?:批准|授权|许可)"
    r"|(?:先|暂时)?别(?:急着|着急|急于)(?:写|做|动|改)"
)
# A pasted result column can reverse an imperative, even where there is no
# ordinary sentence about waiting. Look for blocked results near field names
# independently of the parser's field separators and state classification.
_FORM_RESULT = re.compile(
    r"(?:审[核批签]|批准|签[核批]|变更单|变更申请|(?:本次|该)变更|申请|许可|工单|授权|意见|批复|"
    r"签字|放行|回复|答复|提议|副本(?:也|亦|同样)|这单|审批人)"
    r"[^,;。!?]{0,10}?"
    r"(?:待[审批定签补复授确会处办放]|未(?:审|签|获批|授权|填)|[不未](?:予|生效|通过|同意|认可|批准)|"
    r"作废|撤单|冻结|拒绝|反对|驳回|否决|退回|挂起|暂缓|空白|拒签|搁置|走流程|"
    r"(?:审核|评审|复核|审批|签[批核]|流程|过程|办理|处理|会签|申请|送审|流转)中)"
    r"|在(?:审批|签批|审核|评审)(?:流程|过程)?中"
    r"|(?:否决|拒绝|驳回)了?(?:这次|此次|本次|本轮)?(?:换型|申请|改板|写入|更换|修改)"
)
_OLD_RESULT = re.compile(
    r"(?:上一?[轮版次]|前一?[轮版次]|旧|其他项目|另一个项目)的?"
    r"(?:审批|审核|申请|签批|复核|授权|许可)(?:单|状态|结论|结果|意见)?"
    r"(?:已|经|被|已被|为|[:=|/]){0,3}(?:[未不]通过|驳回|否决|拒绝|作废|待定|撤销|退回)"
)
_CURRENT_RESULT = re.compile(
    r"^[,;。!?]+(?:本次|本轮|本单|此次|本项目|新的?申请|新版申请)"
    r"(?:修改|更换|换型|改版|改板|申请|写入)?(?:现在|现已|已经?|正式|明确){0,3}"
    r"(?:批准|同意|获批|授权|获准|审[批核]通过)(?=[,;。!?]|在新?副本)"
)
_RULES = (
    (_EDGE_HOLD, "shift", "请确认沿板边移动限制指向的器件，原位要求不能用板边固定代替"),
    (_DIRECTED, "direction", "单轴或单向移动不能按双向上限处理。请确认是否允许沿板边双向补偿"),
    (_DATUM, "shift", "请明确基准是旧件安装中心、PCB 坐标原点还是其他地址"),
    (_SAME_PLACE, "shift", "请明确位置要求针对的位号，是否允许沿板边移动"),
    (_COORDINATE, "shift", "请明确单轴锁定是否要求原位换型"),
    (_BUDGET_SIGNAL, "budget", "请用非负毫米数说明该位号的位移上限"),
    (_AMOUNT, "quantity", "请确认该数值的对象和单位，按单一毫米上限重新填写"),
    (_DELIVERABLE, "report", "请明确是否仅需报告或分析"),
    (_WRITING, "write", "请明确禁止修改的对象是否包含新副本"),
    (_FILE_ACTION, "write", "请核对文件是否可写、改板是否仍暂停"),
    (_SHARED_COPY, "destinations", "请明确受保护的原件和副本范围"),
    (_SHARED_FILE_ACTION, "destinations", "请核对并列对象是否包括本次工程副本"),
    (_WAIT, "wait", "请明确本次是否仍在等待确认"),
    (_FORM_RESULT, "wait", "请核对审批单上的决定及适用对象"),
    (_INSPECTION_GATE, "wait", "请核对本次试装、检验或交付条件是否已经满足"),
    (_UNFINISHED_REVIEW, "wait", "请核对本次申请的签批、送达和授权是否已完成"),
    (_SEQUENCE, "wait", "请说明本次换型的前置条件是否已经完成"),
    (_DECISION_STATUS, "wait", "请核对本次审批结果及许可的有效期"),
    (_COPY_RESTRICTION, "wait", "请明确副本是否也受原件的限制"),
    (_INACTIVE, "wait", "请核实决定是否已撤回、暂停或尚待处理"),
    (_NOT_YET, "wait", "请核实授权是否已生效，是否还有先决条件"),
    (_TEXT_ONLY, "wait", "请分清示例、材料审查和对本次换型的授权"),
    (_REVIEW_ONLY, "report", "请核对批准范围是否仅限查阅、分析或出具材料"),
    (_NO_AUTHORITY, "wait", "请明确是否已获得本次换型及新副本的写入许可"),
    (_DOCUMENT_SIGNED, "wait", "材料审批和副本写入的对象不同，请单独说明副本换型的依据"),
    (_INQUIRY, "wait", "询问写入条件不能视作已批准本次修改"),
    (_PART_LOCK, "replace", "请明确禁止更换的器件及型号"),
    (_EXCLUDE, "model", "请用完整型号列出应排除的候选"),
    (_POUR, "pour", "铺铜与走线是不同对象，当前合成换型无法核实铺铜要求，请先复核铜区"),
    (_UNRESOLVED, "uncertain", "请先明确对象、允许动作和位移范围"),
)


def _compact(value):
    return "".join(c for chunk in normalized_chunks(value) for c in chunk if not c.isspace())


def _locked_net_subject(before, index, scope):
    """Require every name in this clause to have its own preserved source span."""
    prefix = re.split(r"[,。;!?]", before)[-1]
    start = len(before) - len(prefix)
    match = re.fullmatch(
        rf"(?:(?:原板|原工程|PCB|板子|电路板)(?:上|中|里)的?|原板的|原工程的|{_SOURCE}(?:和|与|及|以及|、))?"
        r"(?P<subject>(?:全部|所有|任何)?(?:走线|网络|布线|铜线|线路)|"
        r"(?:网络)?(?P<names>[A-Z0-9_.-]+(?:(?:和|与|及|以及|、|[+/])[A-Z0-9_.-]+)*)"
        r"(?:的|这|那)?(?:[两一二三四五六七八九十0-9]+[条根个])?(?:网络|走线|铜线|线路|布线|线)?)"
        r"(?:必须|均|也|都|一律|暂时|先){0,3}",
        prefix,
        re.IGNORECASE,
    )
    if not match:
        return False
    spans = {
        (r["start"], r["end"], r["subject"].casefold())
        for r in scope["basis"]
        if r["action"] == "route" and r["effect"] == "preserve" and r["prohibited"]
    }
    if not match["names"]:
        return (
            scope["intent"]["protect_all"]
            and not scope["allowed"]
            and (
                index[start + match.end("subject") - 2],
                index[start + match.end("subject") - 1] + 1,
                "全部网络",
            )
            in spans
        )
    start += match.start("names")
    protected = {n.casefold() for n in scope["protected"]}
    return all(
        n[0].casefold() in protected
        and (index[start + n.start()], index[start + n.end() - 1] + 1, n[0].casefold()) in spans
        for n in re.finditer(r"[A-Z0-9_.-]+", match["names"], re.IGNORECASE)
    )


def _net_signals(scope):
    """Independent literal vetoes only for copper that could still be redrawn."""
    intent = scope["intent"]
    allowed = {n.casefold() for n in scope["allowed"]}
    blocked = {n.casefold() for n in scope["protected"]}
    only = {n.casefold() for n in intent["only_route"]}
    if (
        not {n.casefold() for n in intent["protected_nets"]} <= blocked
        or (only and not allowed <= only)
        or (intent["protect_all"] and allowed)
        or allowed & blocked
    ):
        raise ValueError("保护网络或允许重布的范围与意图不一致。")
    if not allowed:
        return
    noun = r"(?:走线|布线|铜线|线路|网络)"
    change = r"(?:更改|改动?|修改|动|重布|调整|碰|移动)"
    name = r"(?<![A-Z0-9_])(?:" + "|".join(map(re.escape, sorted(allowed))) + r")(?![A-Z0-9_])"
    locked = re.compile(
        rf"(?:保护|锁定|保留|保持|{_NO}{change})(?:网络)?{name}"
        rf"|{name}(?:的?{noun})?(?:也|都|均|必须)?(?:{_NO}{change}|保持不变)",
        re.IGNORECASE,
    )
    yield locked, "route", "原话中提到的网络仍可改动，请明确要保护的网名"
    # Only match a complete command. An exception list or a preceding net
    # name needs separate handling by the scope grammar, not a global veto.
    blanket = re.compile(
        rf"(?:^|(?<=[,;。!?]))(?:同时|但|并且|并)?(?:请|千万|绝对)?"
        rf"(?:{_NO}(?:(?:重新)?拉线|改线|动线|重布|{change}(?:任何)?{noun})"
        rf"|(?:所有|全部|任何)?{noun}(?:都|均|一律|一概)?(?:{_NO}{change}|保持不变))"
        rf"(?=$|[,;。!?])"
    )
    yield blanket, "route", "仍有可改动的网络，请确认是否禁止全部改线"
    if not only:
        direct = "|".join(map(re.escape, sorted(scope["direct"])))
        restricted = re.compile(
            rf"(?:只|仅)(?:能|准|可|允许|许)?{change}(?:网络)?(?:{direct})(?![A-Z0-9_])",
            re.IGNORECASE,
        )
        yield restricted, "route", "请明确允许改动的完整网名列表"


def _check_structure_reading(item, ref):
    """Reconstruct each length from its literal suffix and its physical owner."""
    raw = _compact(item["text"])
    measure = re.search(r"([0-9]{1,5}(?:\.[0-9]{1,6})?)(?:mm|毫米)$", raw, re.IGNORECASE)
    if measure is not None:
        name = re.sub(r"[为是:=]$", "", raw[: measure.start()])
        noun = re.sub(r"^(?:原外壳|原壳|旧壳)的?", "", name)
        opening = re.sub(rf"^{re.escape(ref)}的?", "", noun, flags=re.IGNORECASE)
        expected = None
        if noun != name and re.fullmatch(r"(?:器件|零件|元件)?限高", noun):
            expected = "原壳元件限高"
        elif axis := re.fullmatch(r"(?:侧面开孔|侧孔|开孔)的?([宽高])度?", opening):
            expected = "原壳侧孔" + axis[1] + "度"
        if (
            expected
            and item["subject"] == expected
            and item["effect"] == "reference"
            and item["scope"] == "structure"
            and item["explicit"]
            and not item["prohibited"]
            and item["when"] == "now"
            and item["unit"] == "mm"
            and type(item["value"]) in (float, int)
            and isfinite(item["value"])
            and Decimal(str(item["value"])) == Decimal(measure[1])
        ):
            return
    raise ValueError("原壳尺寸的对象、原始读数或单位与文字不一致。")


def coverage_gaps(text, ref, scope):
    """Check literal offsets, evidence aggregation, and independently found signals."""
    basis = scope["basis"]
    limits = []
    veto = False
    for item in basis:
        left, right = item["start"], item["end"]
        if (
            type(left) is not int
            or type(right) is not int
            or not 0 <= left < right <= len(text)
            or text[left:right] != item["text"]
            or type(item["explicit"]) is not bool
            or type(item["prohibited"]) is not bool
            or item["when"] not in ("now", "after_confirmation")
        ):
            raise ValueError("限制依据与原文位置不一致，请重新比选。")
        if item["action"] == "measure":
            _check_structure_reading(item, ref)
        if item["effect"] == "limit":
            value = item["value"]
            if (
                item["subject"] != ref
                or item["action"] != "shift"
                or item["scope"] != "copy"
                or item["explicit"] is not True
                or item["unit"] != "mm"
                or type(value) not in (float, int)
                or not isfinite(value)
                or item["prohibited"] != (value == 0)
                or item["when"] != "now"
                or value < 0
            ):
                raise ValueError("位移上限依据缺少对象、数值或单位。")
            literal = _compact(item["text"])
            numbers = [
                Decimal(n)
                for n in re.findall(r"(\d+(?:\.\d+)?)(?=mm|毫米)", literal, re.IGNORECASE)
            ]
            for header in _MM_HEADER.finditer(literal):
                if count := re.fullmatch(r"(\d+(?:\.\d+)?)(?:以内)?", literal[header.end() :]):
                    numbers.append(Decimal(count[1]))
            # Independent decimal reconstruction without the parser's float
            # conversion or translation table.
            digits = "零一二三四五六七八九"
            for whole, fraction in re.findall(
                rf"([{digits}])点([{digits}]+)(?=mm|毫米)",
                literal.replace("〇", "零"),
                re.IGNORECASE,
            ):
                parts = tuple(digits.index(c) for c in whole + fraction)
                numbers.append(Decimal((0, parts, -len(fraction))))
            if (value and not numbers) or any(n != Decimal(str(value)) for n in numbers):
                raise ValueError("位移上限数值与原文不一致。")
            limits.append(value)
        if item["effect"] == "analysis_only":
            if (
                not item["prohibited"]
                or item["scope"] != "all"
                or item["action"] not in ("report", "write")
            ):
                raise ValueError("仅分析的限制依据和生效范围不一致。")
            veto = True
        if item["effect"] == "part_lock" and not scope["user_locked"]:
            raise ValueError("禁止更换的原文未绑定到换型锁定。")
        if item["effect"] == "not_required" and not _RELEASE.search(_compact(item["text"])):
            raise ValueError("原文中没有明确免除该位置要求的依据。")
        if item["action"] == "target" and (
            item["subject"] != ref
            or not re.fullmatch(
                rf"{re.escape(ref)}|接口|连接器|插座|接插件|端口|USB-?C",
                _compact(item["text"]),
                re.IGNORECASE,
            )
        ):
            raise ValueError("换型对象与原文依据不一致。")
        if item["effect"] in ("select_model", "exclude_model"):
            deny = item["effect"] == "exclude_model"
            selected = scope["excluded_models" if deny else "requested_models"]
            if (
                item["action"] != "model"
                or item["prohibited"] != deny
                or item["subject"] not in selected
                or item["subject"] not in _compact(item["text"])
            ):
                raise ValueError("指定或排除型号与原文不一致。")
        if item["effect"] == "pending" and not scope["clarifications"]:
            raise ValueError("原文依据仍待确认，不能省略澄清。")
    if (
        scope["preview_only"] is not veto
        or isinstance(scope["max_shift_mm"], bool)
        or scope["max_shift_mm"] != min(limits, default=None)
    ):
        raise ValueError("只读或位移上限与原文依据不一致。")

    chunks = normalized_chunks(text)
    index = [i for i, chunk in enumerate(chunks) for ch in chunk if not ch.isspace()]
    compact = "".join(ch for chunk in chunks for ch in chunk if not ch.isspace())
    gaps = []
    for pattern, kind, prompt in (*_RULES, *_net_signals(scope)):
        for found in pattern.finditer(compact):
            a, b = found.span()
            left, right = index[a], index[b - 1] + 1
            before, after = compact[:a], compact[b:]
            if pattern is _EDGE_HOLD:
                if scope["user_locked"] or any(
                    row["action"] == "shift"
                    and row["subject"] == ref
                    and row["end"] >= right
                    and row["start"] < right
                    and row["effect"] == "limit"
                    and row["value"] == 0
                    for row in basis
                ):
                    continue
            elif kind == "quantity":
                if (found["unit"] or "").casefold() in ("mm", "毫米") and any(
                    row["action"] == "measure" and row["start"] <= left and row["end"] == right
                    for row in basis
                ):
                    continue
                if (
                    found[0] == "一丝"
                    and (
                        (
                            before.endswith(("不得有", "不能有", "不许有", "不允许有"))
                            and after.startswith(("变化", "偏差", "变动", "改变"))
                        )
                        or re.match(r"(?:也|都)(?:不得|不能|不许|不允许)", after)
                    )
                    and any(
                        row["action"] == "shift"
                        and row["start"] <= left
                        and right <= row["end"]
                        and row["value"] == 0
                        for row in basis
                    )
                ):
                    continue
                if not found["unit"]:
                    # Counts ("一份报告", "10 个焊盘") are not distances.
                    if not re.search(r"[\d点]", found["number"]) or re.match(
                        r"(?:个|页|份|条|项|颗|种|次|片|根|枚|组|对|焊盘|引脚)", after
                    ):
                        continue
                    fragment = re.split(r"[,;。!?]", before[-24:])[-1]
                    if not _METRIC_CONTEXT.search(fragment) and not re.match(
                        r"以内|上限|余量|余地|允许偏差|补偿", after
                    ):
                        continue
                if not _MODIFIED_READING.match(after) and any(
                    row["start"] <= left
                    and right <= row["end"]
                    and row["action"] == "shift"
                    and row["subject"] == ref
                    and row["effect"] == "limit"
                    and row["unit"] == "mm"
                    and (
                        row["value"] == 0
                        or (found["unit"] or "").lower() in ("mm", "毫米")
                        or (
                            not found["unit"]
                            and any(
                                mark.end() == len(before) for mark in _MM_HEADER.finditer(before)
                            )
                        )
                    )
                    for row in basis
                ):
                    continue
            elif kind in ("uncertain", "route", "pour", "direction"):
                if veto or scope["clarifications"]:
                    continue
            elif kind == "model":
                if veto or any(
                    row["start"] <= left
                    and right < row["end"]
                    and (
                        (row["effect"] == "exclude_model" and "/" not in row["subject"])
                        or (row["effect"] == "part_lock" and row["subject"] == ref)
                        or (
                            found[0] == "不用"
                            and row["effect"] == "not_required"
                            and row["action"] == "shift"
                            and re.match(rf"{re.escape(ref)}(?![A-Z0-9_-])", after, re.IGNORECASE)
                        )
                    )
                    for row in basis
                ):
                    continue
            elif kind == "replace":
                if scope["user_locked"] or veto or scope["clarifications"]:
                    continue
                if (
                    found[0].endswith("替换")
                    and after.startswith("件")
                    and any(
                        row["effect"] == "limit"
                        and row["action"] == "shift"
                        and row["subject"] == ref
                        and row["value"] == 0
                        and row["start"] <= left
                        and right < row["end"]
                        for row in basis
                    )
                ):
                    continue
                if re.match(r"其[他余它]|按键|原壳|开孔|外壳|板框|灯|(?:原有的?)?安装孔", after):
                    continue
                if any(
                    row["effect"] == "preserve"
                    and row["start"] <= left
                    and right <= row["end"]
                    and (
                        (
                            row["action"] == "write"
                            and row["scope"] == "original"
                            and re.search(
                                rf"{_SOURCE}[里内上中]?$", _compact(row["text"]), re.IGNORECASE
                            )
                        )
                        or (
                            row["action"] == "replace"
                            and row["subject"] != ref
                            and not re.search(
                                rf"(?<![A-Z0-9]){re.escape(ref)}(?![A-Z0-9])",
                                _compact(row["text"]),
                                re.IGNORECASE,
                            )
                        )
                    )
                    for row in basis
                ):
                    continue
            elif kind == "destinations":
                if veto:
                    continue
                if (
                    pattern is _SHARED_FILE_ACTION
                    and re.search(r"(?:原(?:始|来|有)?的?|源|旧|老)$", before)
                    and not re.search("副本|拷贝", found[0])
                ):
                    continue
            elif kind in ("report", "write", "wait"):
                # A clause preserving a mechanical feature does not veto
                # the entire operation. Keep separate vetoes independent.
                if (
                    pattern is _DECISION_STATUS
                    and re.fullmatch(r"不做(?:任何)?修改", found[0])
                    and re.search(
                        r"(?:^|[,;。!:])(?:板框|板边|外壳|开孔|安装孔|灯窗|按键)(?:暂时|暂且|本次)?$",
                        before,
                    )
                    and re.match(r"(?:[,;。!]|$)", after)
                ):
                    continue
                # "没有要求" negates a placement requirement only when the entire
                # clause identifies the waived position. Never skip a denial of
                # the operation, an addressee, or a second action in the clause.
                if (
                    pattern is _DECISION_STATUS
                    and re.search(
                        rf"(?:^|[,;。!:])(?:(?:连接器|接口)?{re.escape(ref)})?$",
                        before,
                        re.IGNORECASE,
                    )
                    and re.fullmatch(
                        r"没有要求(?:在)?(?:原位(?:置)?|原地|原址|原坐标)(?:换型|更换)",
                        found[0],
                    )
                    and re.match(r"(?:[,;。!]|$)", after)
                    and any(
                        row["effect"] == "not_required"
                        and row["action"] == "shift"
                        and row["subject"] == ref
                        and row["start"] <= left
                        and right <= row["end"]
                        for row in basis
                    )
                ):
                    continue
                if pattern is _SEQUENCE and (
                    (found[0].startswith(("须", "需")) and before.endswith(("无", "不", "不再")))
                    or re.search(
                        r"(?:无须|无需|不用|不必|不需要)(?:再|先)?(?:经由?|取得|拿到|征得)?$",
                        before,
                    )
                ):
                    continue
                if pattern is _INSPECTION_GATE and (
                    re.search(
                        r"(?:无需|不必|无须|不用|不需要?|不要求)(?:等待?|等到|再)?(?:样机|样件|实物|来料)?$",
                        before,
                    )
                    or (before.endswith("不") and found[0].startswith("等"))
                    or re.search(
                        r"(?:换型|改版|更换|写入|保存|改副本)(?:完成|结束|完)?后再", found[0]
                    )
                    or re.match(r"[^,;。!?]{0,16}的要求(?:已|已经)(?:取消|撤销|解除)", after)
                    or re.match(
                        r"(?:我|本人|客户|主管|甲方)?(?:现已|已经?)(?:正式)?(?:批准|授权|同意)",
                        after,
                    )
                ):
                    continue
                if pattern is _NOT_YET and re.fullmatch(
                    r"准备好(?:以|之)?后(?:我|本人|客户|甲方)?(?:现已|已经?)(?:批准|同意|授权)",
                    found[0],
                ):
                    continue
                if (
                    pattern is _NOT_YET
                    and found[0].startswith(("须", "需", "要"))
                    and re.search(r"(?:无|不|不需)$", before)
                ):
                    continue
                if (
                    pattern is _INACTIVE
                    and found[0].startswith("不在")
                    and re.search(
                        rf"(?:^|[,;。!?])(?:修改|改动|写入)?{_SOURCE}$", before, re.IGNORECASE
                    )
                ):
                    continue
                if (
                    pattern in (_INACTIVE, _FORM_RESULT)
                    and re.search(r"(?:^|[,;。!?])(?:旧|原有|上次的?)$", before)
                    and re.fullmatch(
                        r"(?:许可|授权|批准)(?:已|已经)?(?:取消|作废|撤销|撤回|失效)", found[0]
                    )
                    and re.search(
                        r"(?:^|[,;。!?])(?:本人|我方?)?(?:已|经|现|在|正式){1,4}(?:批准|同意|授权)"
                        r"(?:本次|此次|本单|本轮)(?:换型|更换|改版|修改)(?:[,;。!?]|$)",
                        compact,
                    )
                ):
                    continue
                if _REQUEST_COPY.search(compact):
                    clause = (
                        re.split(r"[,;。!?:]", before)[-1]
                        + found[0]
                        + re.split(r"[,;。!?:]", after, maxsplit=1)[0]
                    )
                    if _FILE_SCOPE.fullmatch(clause):
                        continue
                    tail = re.split(r"[,;。!?]", after, maxsplit=1)[0]
                    decision = re.split(r"[,;。!?]", before)[-1] + found[0] + tail
                    if _OLD_RESULT.fullmatch(decision) and _CURRENT_RESULT.match(
                        after[len(tail) :]
                    ):
                        continue
                if (
                    kind == "wait"
                    and re.fullmatch(r"获(?:批|准)(?:之|以)?后", found[0])
                    and re.search(r"(?:^|[,;。!])$", before)
                    and re.match(
                        r",?(?:现已|已经?)(?:重新|再次|完成)?(?:复核|核对|核实|确认)(?:了|通过|完成|完毕|无误)?"
                        r"[,;。!]+(?:本次|此次|现(?:在)?|当前)已经?(?:明确|正式)?"
                        r"(?:授权|允许|批准|同意)在新?副本[上中内]?(?:更换|修改|写入|换型)",
                        after,
                    )
                ):
                    continue
                if kind == "wait" and (
                    (
                        found[0].endswith("确认后")
                        and re.match(
                            r"续(?:方案|计划|设计|步骤|需求|安排|流程|进度)(?:已经?|现已)", after
                        )
                    )
                    or (found[0].endswith("没") and re.match(r"(?:有)?问题(?=[,。;!?]|$)", after))
                    or re.fullmatch(
                        r"(?:没有?|未)(?:被)?(?:撤回|收回|取消|撤销)(?:许可|批准|授权)", found[0]
                    )
                    or (
                        re.search(r"(?:未|没有?)(?:被)?$", before)
                        and re.fullmatch(r"(?:撤回|收回|取消|撤销)(?:许可|批准|授权)", found[0])
                    )
                ):
                    continue
                if pattern is _INQUIRY and (
                    _REQUEST_COPY.search(before) or _REQUEST_COPY.search(after)
                ):
                    continue
                if (
                    pattern is _INQUIRY
                    and any(
                        row["effect"] == "hypothetical"
                        and row["action"] == "shift"
                        and row["start"] <= left
                        and right <= row["end"]
                        for row in basis
                    )
                    and any(
                        row["effect"] == "copy_request" and row["start"] >= right for row in basis
                    )
                ):
                    continue
                if (
                    pattern is _TEXT_ONLY
                    and re.match(r"(?:在|对)(?:新|合成|独立)?副本", found[0])
                    and (_REQUEST_COPY.search(before) or _REQUEST_COPY.search(after))
                ):
                    continue
                if pattern is _DOCUMENT_SIGNED and _REQUEST_COPY.search(compact):
                    continue
                # "只" may constrain the destination of two explicitly
                # ordered actions. A request *for* a replacement report
                # has no conjunct linking a board edit and a second action.
                if pattern in (_TEXT_ONLY, _NO_AUTHORITY, _REVIEW_ONLY) and re.fullmatch(
                    r"(?:只|仅)(?:批准|授权|允许|同意|准许)在新?副本[上中内]?"
                    r"(?:换型|更换|改板|修改|替换)(?:[A-Za-z]+\d+)?"
                    r"(?:并且?|同时|然后|再)(?:出具?|给出|提供|提交|生成|制作)"
                    r"(?:一份|对比|评估|分析){0,3}(?:报告|建议|结果|对比|评估|分析)",
                    found[0],
                ):
                    continue
                if pattern is _SEQUENCE and re.search(
                    r"(?:无须|无需|不必|不用|不需要?)(?:再|另行)?(?:客户|甲方|主管|我|负责人)的?$",
                    before,
                ):
                    continue
                if kind == "wait" and (
                    re.fullmatch(
                        rf"(?:没有?|暂无|未获)(?:改动|修改|写入|覆盖){_SOURCE}的?(?:许可|授权|权限)",
                        found[0],
                        re.IGNORECASE,
                    )
                    or re.match(
                        rf"(?:修改|更改|覆盖|写入|改动){_SOURCE}(?=$|[,。;!?])",
                        after,
                        re.IGNORECASE,
                    )
                    or (
                        re.search(rf"(?:{_SOURCE}|既有工程)$", before, re.IGNORECASE)
                        and re.match(r"(?:修改|写入|覆盖|改动)?(?=$|[,。;!?])", after)
                    )
                ):
                    continue
                if (
                    kind == "report"
                    and found[0] == "只读"
                    and re.match(rf"{_SOURCE}(?=$|[,。;!?])", after, re.IGNORECASE)
                ):
                    continue
                if kind == "wait" and re.search(
                    r"(?:无须|无需|不必|不用|不(?:再)?需要?)(?:再次?|重新|额外|继续|另外|另行)?$",
                    before,
                ):
                    continue
                if veto or _WAIVER.search(before):
                    continue
                if kind == "wait" and (
                    (
                        pattern not in (_INQUIRY, _DOCUMENT_SIGNED, _TEXT_ONLY, _INACTIVE, _NOT_YET)
                        and before.endswith(("已", "已经"))
                    )
                    or re.match(
                        rf"(?:请|先)?(?:不要|不准|不许|不得|禁止|不)(?:对|在|改动?|动|修改|覆盖|写入){_SOURCE}",
                        after,
                        re.IGNORECASE,
                    )
                ):
                    continue
                if kind == "report" and (
                    (_SOURCE_SUBJECT.search(before) or before.endswith(("报告", "结果", "结论")))
                    and found[0].endswith(("参考", "只读", "讨论"))
                ):
                    continue
                if (
                    kind == "report"
                    and found[0].endswith("给")
                    and re.match(
                        rf"(?:{re.escape(ref)}|接口|连接器)(?:换型|换料|换件|换型号|改型号)",
                        after,
                        re.IGNORECASE,
                    )
                ):
                    continue
                if kind == "write":
                    if (
                        before.endswith("能")
                        and found[0].startswith("不能")
                        and _REQUEST_COPY.search(after)
                    ):
                        continue
                    if any(
                        row["action"] == "write"
                        and row["scope"] == "original"
                        and row["effect"] == "preserve"
                        and row["start"] <= left
                        and right <= row["end"]
                        and (
                            re.search(
                                rf"{_SOURCE}[里内上中]?$", _compact(row["text"]), re.IGNORECASE
                            )
                            or (
                                _SOURCE_WRITE_BACK.fullmatch(_compact(row["text"]))
                                and not _DOCUMENT_OBJECT.match(after)
                            )
                        )
                        for row in basis
                    ):
                        continue
                    if re.search(
                        rf"(?:动|碰){_SOURCE}(?:并|也|同时|但)?另存$", found[0], re.IGNORECASE
                    ) and not after.startswith("的"):
                        continue
                    if (
                        pattern is _FILE_ACTION
                        and (
                            re.search(r"(?:原(?:有|始|来)?的?|旧|老|源)$", before)
                            or (
                                found[0].startswith("文件")
                                and re.search(r"(?:原(?:有|始|来)?的?|旧|老|源)板$", before)
                            )
                        )
                        and not re.search("副本|拷贝", found[0])
                    ):
                        continue
                    # Local nouns qualify only the nearest verb, never another
                    # sentence. A general file prohibition still needs a veto.
                    tail = re.split(r"[,。;!?]|并|但|同时", after, maxsplit=1)[0]
                    if (
                        not tail
                        and re.fullmatch(rf"{_NO}(?:改动?|修改|更改|变更)", found[0])
                        and _locked_net_subject(before, index, scope)
                    ):
                        continue
                    if (
                        not tail
                        and not _DOCUMENT_OBJECT.match(found[0])
                        and (_FIXED_SUBJECT.search(before) or _SOURCE_SUBJECT.search(before))
                    ):
                        continue
                    if any(
                        row["action"] == "shift" and row["start"] <= left and right <= row["end"]
                        for row in basis
                    ):
                        continue
                    together = re.search(
                        rf"{_SOURCE}(?:和|与|及|以及|、)(?:新的?|另存的?)?(?:项目|工程)?副本",
                        found[0] + tail,
                        re.IGNORECASE,
                    )
                    if (
                        not together
                        and not _DOCUMENT_OBJECT.match(tail)
                        and not re.match(
                            r"(?:到|至)?(?:任意|任何|所有)(?:地方|位置|路径|文件)", tail
                        )
                        and (
                            _LOCAL.search(found[0] + tail[:16])
                            or re.search(_SOURCE, found[0], re.IGNORECASE)
                            or re.match(rf"框|边|厚|{_SOURCE}", tail, re.IGNORECASE)
                        )
                    ):
                        continue
                    named = re.match(r"[A-Za-z0-9_]+", tail)
                    if scope["user_locked"] or (
                        named
                        and named[0].casefold()
                        in {
                            name.casefold()
                            for name in (*scope["protected"], *scope["intent"]["locks"])
                        }
                    ):
                        continue
            else:
                # A protected structure is not a justification for silently
                # ignoring a new replacement predicate in a purpose clause.
                action = found[0].startswith("原") and after.startswith(
                    ("换", "更换", "替换", "代换")
                )
                if any(
                    row["start"] <= left
                    and right <= row["end"]
                    and row["action"] == "shift"
                    and (
                        row["effect"] in {"pending", "not_required"}
                        or (row["effect"] == "limit" and (kind == "budget" or row["value"] == 0))
                        or (
                            row["effect"] == "hypothetical"
                            and (
                                veto
                                or (
                                    limits
                                    and any(t["effect"] == "copy_request" for t in basis)
                                    and re.search(
                                        r"(?:能否|能不能|是否可以|可不可以)(?:换|更换|替换)",
                                        _compact(row["text"]),
                                    )
                                )
                            )
                        )
                        or (row["effect"] == "preserve" and not action)
                    )
                    for row in basis
                ):
                    continue
                if scope["user_locked"] and kind == "shift":
                    continue
                if kind == "shift" and not action:
                    if _FIXED_SUBJECT.search(before):
                        continue
                    named = re.match(r"([A-Za-z]+\d+)(?![A-Za-z0-9_])", after)
                    if named and named[1].upper() in scope["intent"]["locks"]:
                        continue
                if kind == "shift" and re.match(
                    r"(?:其他|其余|其它)(?:元件|器件)|灯|按键|按钮|开关|孔|板框|外壳|面板|安装孔",
                    after,
                ):
                    continue
            gaps.append(
                {
                    "kind": kind,
                    "action": "shift"
                    if kind in ("shift", "budget", "quantity", "direction")
                    or (
                        kind == "uncertain"
                        and re.search(r"位移|偏移|移位|位置|平移|移动|坐标|补偿|中心", found[0])
                    )
                    else kind,
                    "start": left,
                    "end": right,
                    "text": text[left:right],
                    "reason": f"“{text[left:right]}”的作用范围待澄清。{prompt}，再重新比选。",
                }
            )
    return gaps
