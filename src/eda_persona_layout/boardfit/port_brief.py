"""Literal constraints specific to changing a single part.

The selected board instance and checked records are authoritative. Wording
can narrow the permitted work, never grant write access or choose a part.
"""

import re

from .brief_approval import (
    OPERATIONS,
    approval_holds,
    approval_record,
    current_copy_request,
    declared_operation,
    incompatible_grants,
    not_a_hold,
    question_with_order,
    source_only,
    waived,
)
from .brief_layout import normalized_chunks
from .planner import DENY

_BOUNDARY = r"(?<![a-zA-Z0-9_+./-])"
_END = r"(?![a-zA-Z0-9_+/-]|\.[a-zA-Z0-9])"
_REPLACE = r"(?:更换|替换|换型|换料|换掉|改换|换)"
_DENY = rf"(?:{DENY}|不|禁)"
_PART = r"(?:原板(?:上)?的?)?(?:连接器|接插件|接口|元件|器件|位号)?"
_REF = rf"{_BOUNDARY}([a-zA-Z]{{1,12}}\d{{1,8}}){_END}"
_MODEL = r"([a-zA-Z0-9_+./-]{2,80})"


def component_wording(text, ref):
    """The frozen cutout is a shell object, even when named after the part."""
    name = rf"(?:{_BOUNDARY}{re.escape(ref)}{_END}|接口|接插件|连接器)"
    hole = rf"{name}\s*(?:的)?\s*(?:外壳|原壳|面板|壳体)?(?:开孔|侧孔|窗口|孔口)"
    fixed = (
        rf"(?:(?:{_DENY})\s*(?:移动|改动|修改|调整|挪动|改变|动|改)|锁定|固定|保留|保持|冻结|保护)"
    )
    text = re.sub(rf"({fixed}\s*){hole}", r"\1侧孔", text, flags=re.IGNORECASE)
    return re.sub(rf"{hole}(?=\s*(?:{fixed}|保持原位|不变))", "侧孔", text, flags=re.IGNORECASE)


def specified_part(text, ref, refs):
    known = {r.casefold() for r in refs}
    for pattern in (
        rf"{_REPLACE}\s*{_PART}\s*{_REF}",
        rf"{_REF}\s*(?:已|已经|要|需要|必须|将|需|即将|请)?\s*(?:停产|换型|换料|换成|换为|改为|更换|替换)",
    ):
        for match in re.finditer(pattern, text):
            name = match[1]
            if re.search(rf"{_DENY}\s*$", text[: match.start()]):
                continue
            if name.casefold() != ref.casefold() and (
                name.casefold() in known or re.fullmatch(r"[Jj]\d+", name)
            ):
                raise ValueError(f"文字指定 {name}，当前选中 {ref}，请先统一换型位号。")


def named_models(text, ref):
    """Extract explicit targets only. A drawing or a previous model alone is not a request."""
    part = re.escape(ref)
    prefix = rf"(?:更换为|替换为|更换成|替换成|换成|换为|改用|改为|{_BOUNDARY}{part}{_END}\s*换|(?:指定|目标|新|替换件)(?:型号|料号)(?:为|是)?)"
    found = set()
    for match in re.finditer(
        rf"{prefix}\s*[：:=]?\s*[「“‘]?(?:型号\s*)?{_MODEL}", text, re.IGNORECASE
    ):
        code = match[1].rstrip(".")
        if (
            re.search(r"[a-z]", code, re.IGNORECASE)
            and re.search(r"\d", code)
            and not re.fullmatch(r"\d+(?:\.\d+)?(?:mm|mil|in)", code, re.IGNORECASE)
        ):
            found.add(code)
    return sorted(found)


def explicit_lock(text, ref):
    noun = rf"(?:{_BOUNDARY}{re.escape(ref)}{_END}|连接器|接插件|接口)"
    action = rf"(?:{_REPLACE}|移动|改动|挪动|调整)"
    when = r"(?:(?:目前|暂时|暂且|暂|先|请|这次|现在)\s*){0,3}"
    return bool(
        re.search(
            rf"{_DENY}\s*(?:把|将)?\s*(?:{action}\s*{noun}|{noun}\s*{action})"
            rf"|{noun}\s*{when}{_DENY}\s*{action}",
            text,
            re.IGNORECASE,
        )
    )


# Distinguish the requested deliverable from the object of a prohibition.
# "报告" alone is compatible with saving a copy. "不改板框" protects a
# structure, while "不改板" with no narrower object is a write veto.
_ONLY = (
    r"(?:仅仅|仅|只是|只|唯独)(?:是|希望|想要?|需要?|须|要|能|可以?|准|供|许|允许|限于?|"
    r"作为|用作|用于|用|在(?:本机|屏幕上|电脑上))?"
)
_TOPIC = r"(?:兼容性?|可行性|换型|评估|评审|检测|分析|检查|对比|比较|问题|风险|测试|核对|设计|方案)"
_SUBJECT = r"(?:[A-Z]+\d+|接口|连接器|插座|接插件)"
_ABOUT = rf"(?:为|给|对|针对|关于|有关)(?:板上|现有|原来的?)?{_SUBJECT}的?"
_DESCRIPTION = (
    r"(?:一?[份个张])?(?:(?:书面|详细|简短|简单|完整|初步|最终|文字)的?)?"
    rf"(?:{_ABOUT}|{_SUBJECT}的?)?"
    r"(?:(?:能否|是否)(?:兼容|可行|换型)的?)?"
)
_REPORT = (
    rf"{_DESCRIPTION}{_TOPIC}{{0,4}}"
    r"(?:报告|结论|清单|建议|结果|说明|方案|意见|问题)"
)
_PRESENT = (
    r"(?:请)?(?:给我|帮我|为我|向我)?(?:做|作|进行|出具?|给出?|提供|输出|生成|返回|显示|列出?|"
    r"拿到|收到|获取|发给|提交|保存|导出|写|来)?(?:给我|我)?"
)
# A document's language, file format and subject are open vocabulary. Bind the
# limiting adverb to a delivery verb or a quantified object. An independent
# action ("只调整 J1 并输出报告") ends that noun phrase.
_DOCUMENT_NOUN = (
    r"报告|结论|清单|建议|结果|说明|方案|意见|问题|列表|文档|表格|"
    r"(?:核对|核验|比对|对比|对照|检查|评估|风险|建议|验证|统计|汇总|比较|数据|尺寸)表|"
    r"纪要|提示|反馈|摘要|汇总|评估|分析|核验|比较|对比|判断|检查|验证|核对|"
    r"原理图|电路图|接线图|示意图|设计思路|可行性|原理说明|接线说明|"
    r"答复|回复|记录|计划书|(?:评审|核查|检查|核对|评估|反馈|建议)单"
)
_DOCUMENT = (
    r"(?:(?!同时|然后|再将|并|且|以及|之后|可以|允许|只许|另存|保存副本|"
    r"在新?(?:工程|项目)?副本(?![里中内上]?的)|改动|修改|移动|挪动)[^，,；;。!?！？]){0,96}"
    rf"(?:{_DOCUMENT_NOUN})"
)
_DELIVERY = (
    rf"(?:{_ONLY}(?:{_ABOUT})?(?:请)?(?:给我|帮我|为我|向我)?"
    r"(?:出具?|给出?|提供|输出|生成|返回|显示|列出?|拿到|收到|获取|提交|"
    r"导出|发给|交付|编写|整理|呈现|做|作|写|把|要|需要?|想要|回(?:传|复|答|馈)?|反馈|包括|包含|(?=一?[份个张页]))"
    r"|(?:唯一|仅有|全部)(?:的)?(?:交付物|产出|答复|回复|输出|要求|任务)(?:是|为|包括|包含|:)"
    r"|(?:本次|本轮|当前|此次|这次|现阶段|交付物|交付内容|需求|任务|工作范围)(?:仅限于?|限制为|限定为))"
    rf"{_DOCUMENT}"
)
_INSPECT = (
    rf"{_DESCRIPTION}{_TOPIC}{{0,3}}(?:看看?|知道|你?告诉我|回答|答复|了解|对比|比较|判断|评审|核算|列出|试算|测算|"
    r"查看|评估|分析|检查|核对|核查|预览|预演|验证|参考|演示|模拟|比选|排查|评判|审查|诊断|检测|"
    r"(?:内部|技术|方案)?讨论|谈谈?|聊聊?|讲解?|解释|问(?:可行性|兼容性|风险|能否|是否|能不能))"
)
# A stopping point is a limit on the current hand-off. The subject can
# include a qualifier such as compatibility, without naming a document.
_STOP_AT = (
    rf"(?:只到|仅到|止于|停在|做到|到){_TOPIC}{{0,2}}"
    rf"(?:评估|分析|比选|预览|评审|试算|核对|{_DOCUMENT_NOUN})(?:为止|阶段|这一步|为限|就停下?)"
    r"|(?:分析|核对|评估|试算|预览|比选|评审)完[成毕]?就停下?"
)
_DEFER = rf"(?:暂时|暂且|暂|先)?(?:{_DENY}|不需要|不用|无需|无须|不必|不想|不打算|不希望|暂缓|暂停|停止|避免)"
_MODIFIERS = (
    r"(?:真的?|你们?|您|替我|帮我|给我|让|用户|软件|去|再|直接|实际|正式|马上|立即|擅自|自动){0,3}"
)
_PURPOSE = r"(?:(?:为|为了)(?:本次|这次|此次|当前|本轮)?(?:评估|分析|试算|验证|比对|检查|测试)而?)?"
_LOCAL_PART = (
    r"板框|开孔|侧孔|孔位|孔口|安装孔|螺丝孔|支柱|螺柱|板厚|按键|按钮|开关|灯窗|灯位|指示灯|面板|外壳|壳体|原壳|旧壳|机壳|"
    r"走线|铜线|布线|网络|条线|根线|铜箔|铜皮|(?:铺铜|覆铜)(?:区域?)?|原件|器件|元件|接口|连接器|位置|坐标|落点|"
    r"定位点|安装点|线宽|过孔(?:外径|内径|孔径|尺寸|规格)?|[XY](?:轴|方向)"
)
_BOARD = (
    r"(?:(?:这|那|该|当前|现有|新旧|新的?|另存的?)(?:一?[块份个])?)?(?:(?:PCB(?:板子?)?|原理图)(?:文件)?|电路板|板子|板卡|(?<!面)板|"
    r"(?:设计|工程|项目)(?:文件|副本|目录)?|文件|副本|拷贝|磁盘|硬盘|整板|全板)"
    r"(?!子|卡|文件|副本|板)"
    r"(?!框|厚|边|外形|宽|长|高|形|层|面|孔|(?:上|中|里)?的?(?:其[他它余])?"
    rf"(?:所有|任何|全部)?(?:{_LOCAL_PART}|[A-Z]+\d+))"
)
_QUANTITY = (
    r"(?:任何|所有|一切|全部|丝毫|一点|一丁点)?(?:实际|实质性?|形式|程度|正式|新|磁盘上)?的?"
)
_CHANGE = r"(?:(?:设计|工程)(?:修改|改动|变更)|修改|改动|变更|更改|操作|调整|变动|改变|编辑|更新)"
_EXECUTE = r"(?:执行|实施|实施到|落实|应用|进行|作出?|做出?|落地|产生|发生|付诸实施|下手)"
# "工程文件暂时一律不能动" and "副本现在都不能动" have the same subject.
# Keep the gap to the predicate bounded and reject unrelated intervening nouns.
_QUALIFIERS = (
    r"(?:现阶段|暂时|暂且|目前|这[次回轮]|本[次轮]|当前|现在|一律|一概|全都|统统|全部|"
    r"绝对|一并|务必|必须|仍然?|还是?|都|均|也|请|暂|先|一点|一丁点|丝毫){0,4}"
)
_SUSPEND = (
    r"(?:(?:暂停|暂缓|停止|搁置|推迟|延后|取消)(?:执行|进行)?|(?:暂时?|先)?"
    rf"(?:{_DENY}(?:执行|进行|做)|放一放|缓一缓|放放|缓缓))"
)
_PENDING_WORK = (
    rf"(?:改板|写操作|{_CHANGE}{_BOARD}|{_BOARD}(?:上|中|里|内)?的?{_CHANGE}|"
    rf"(?:回写|写入|写盘|落盘|落板|出板|另存|保存)(?:{_BOARD})?|(?:创建|生成|新建){_BOARD}|"
    r"(?:所有|任何|本轮|这次|本次)(?:修改|改动|变更))"
    rf"(?:相关)?的?(?:操作|工作|步骤|任务|动作|计划|这一步|这件事)?{_QUALIFIERS}{_SUSPEND}"
)
# Distinguish the proposed edit from its destination. The target of a
# prohibition may occur *after* the entire description of the replacement.
_EDIT = (
    r"(?:(?:这|那|该|本|此)(?:一?[个次轮项份种只])?|上述|当前|刚才的?|新的?|你的|我的){0,2}"
    rf"(?:(?:(?:对|关于)?{_SUBJECT}的?)?(?:{_REPLACE}|{_CHANGE}|换件|替代|改型)"
    rf"(?:{_SUBJECT}|件)?(?:的?(?:方案|内容|操作|结果|建议|申请|计划|决定))?|方案)"
)
_APPLY = r"(?:应用|落实|实施|执行|同步|写回|写入|写进|更新|提交|反映|落地|落(?=[到在入至]))"
_ORIGINAL_FILE = r"(?:原件|原版|(?:原(?:有|始|来)?的?|源|旧|老)(?:(?:工程|项目|设计|PCB|原理图|图纸|图|板)(?:文件)?|文件))"
# A prohibition shared by an original and a copy also governs the copy.
# Keep an intervening new verb out of the list ("原件不改，并另存副本").
_LIST_JOIN = r"(?:以及|和|与|及|或者?|、)"
# A board can be a grammatical object in a list with a protected key or
# net. A locative ("PCB 上的 VBUS") has no list separator after the board.
_COMPANION = (
    rf"(?:原有的?|现有的?|其[他余])?(?:[两一二三四五六七八九十0-9]{{1,3}}[条个处枚根])?"
    rf"(?:{_LOCAL_PART}|(?:网络)?"
    r"[A-Z0-9_+./-]{1,80}(?:的?(?:网络|走线|铜线|线路|布线))?)"
)
_BOARD_LIST = rf"{_BOARD}(?:{_LIST_JOIN}(?:{_BOARD}|{_COMPANION})){{1,8}}"
_COPY_NOUN = (
    r"(?:任何|任意|所有|全部|一切|每|任|各|这|那)?(?:一?[个份]|一)?的?"
    r"(?:新的?|新建的?|独立的?|另存的|已有的?|测试|评审)?(?:设计|工程|项目)?(?:副本|拷贝)"
)
_WITH_COPY = (
    rf"{_ORIGINAL_FILE}(?:{_LIST_JOIN}{_ORIGINAL_FILE})*"
    rf"(?:{_LIST_JOIN}(?:其|它的?)?(?:{_COPY_NOUN}|{_QUANTITY}{_BOARD})"
    rf"|的{_COPY_NOUN}|{_COPY_NOUN}(?!允许|可|请|同意))"
)
_APPLY_TO = rf"(?:(?:把|将){_EDIT}{_APPLY}|{_APPLY}{_EDIT})(?:到|至|在|于|进|入)?{_QUANTITY}"
_APPLY_EDIT = rf"{_APPLY_TO}(?:{_WITH_COPY}|{_BOARD})(?:里|上|内|中)?"
# A negated file action can contain a part change as its payload. Only
# consume the bounded action, never neighbouring locks or an unknown target.
APPLIED_CHANGES = re.compile(
    rf"{_DEFER}{_MODIFIERS}{_PURPOSE}{_APPLY_TO}"
    rf"(?:{_WITH_COPY}|{_BOARD}|(?P<original>{_ORIGINAL_FILE}))(?:里|上|内|中)?",
    re.IGNORECASE,
)
_WRITE = (
    r"(?:另存|存为|复制(?=工程|项目|文件|副本)|导出|输出|出图|出文件|落盘|保存|生成|创建|改版|写盘|提交|落库|产出|"
    r"出(?:新)?(?:板|文件|副本|工程)|写入|回写|写回|写(?!入|回)|覆盖|存盘|落板(?:操作)?)"
)
_END_ACTION = r"(?=$|[,，。!！?？;；、]|并|且|但|同时|再|或|就|吧|哦|啊|了|为止)"
# A shared negative applies to the coordinated operations up to, but
# never across, their object. "不要确认并保存" and "禁止接受或另存".
_NEGATIVE_LIST = (
    rf"(?:(?:接受|确认|批准|核准|审核|执行|提交|修改|更换|保存|另存|写入)"
    rf"(?:{_LIST_JOIN}|并且?|且)){{1,6}}"
    rf"(?:直接)?{_WRITE}(?!{_ORIGINAL_FILE}|{_REPORT})"
)
_CONFIRM = (
    r"(?:(?:我|本人|人工|用户|客户|工程师)的?)?(?:明确|再次|最终|最后|书面|手动|另行|重新|另作|另外)?"
    r"(?:同意|批准|确认|确定|认可|许可|授权|点头|拍板|说(?:可以|行|好)|签字|签核)(?:方案|结果|报告|型号|范围|一下)?"
)
_AFTER = r"(?:之?后|以?后|之前|以前|前)(?:方可|才能?|再|才允许)?"
_REVIEW = r"(?:我|用户|客户|工程师|本人)?的?(?:评审|审核|审批|复核|核查|签核)"
_OUTCOME = r"(?:完[成毕]?|通过|结束|放行|批复|同意|批准)"
_WAIT = (
    rf"(?:(?:征得|征求|得到|拿到|获得|等到|等待|等|待|需经|未经|经|未获){_CONFIRM}(?:{_AFTER}|再|才能?)?"
    rf"|(?:等到|等待|等|待)(?:我|本人|用户|客户|工程师)?的?下(?:一?[次轮]|一?条(?:消息|指令|通知))"
    rf"(?:中|里)?{_CONFIRM}(?:{_AFTER}|再|才能?)?"
    rf"|(?:等到|等待|等|待)(?:结论|方案|结果|图纸|型号|报告|范围)(?:经|由)?{_CONFIRM}(?:了|好|完成)?(?:{_AFTER}|再|才能?)?"
    rf"|{_REVIEW}(?:还没|尚未|未|没){_OUTCOME}(?:之?前|以前)?"
    rf"|(?:先|须先)(?:跟|和|与|找)(?:我|用户|客户|本人)(?:确认|复核|核对|沟通){_OUTCOME}?(?:再|才|后)"
    r"|(?:改(?:工程|版|板|项目|动)?|修改|保存|写入|操作|执行)(?:之?前|以前)"
    r"(?:麻烦|请|务必|必须|要|须)?(?:先|另行|另外)?(?:咨询|询问|问过?|征求)(?:我|用户|客户|本人)"
    rf"|(?:等到|等待|等|待)(?:我|用户|客户|工程师|本人)?的?(?:回复|答复|通知)(?:{_AFTER}|再|才能?)?"
    rf"|(?:等到|等待|等|待|需经|须经|未经){_REVIEW}{_OUTCOME}?(?:{_AFTER}|再|才)?"
    rf"|(?:必须|需要?|须)(?:先|由)?{_REVIEW}{_OUTCOME}(?:{_AFTER}|再|才)?"
    rf"|{_REVIEW}{_OUTCOME}?{_AFTER}"
    rf"|(?:先|须先)(?:(?:征询|询问|问过)(?:我|用户|本人)|(?:请|让){_CONFIRM})(?:再|才|后)"
    rf"|(?:我|本人|用户)?(?:没(?:有)?|尚未|还没|未)(?:经|得到|获得)?(?!确定){_CONFIRM}(?:{_AFTER})?"
    rf"|{_CONFIRM}(?:之前|以前|前)(?=请|先|暂时|仍|禁止|严禁|不|别)"
    rf"|(?:必须|须|需|要)(?:先|等)?(?:由|经|得到)?{_CONFIRM}"
    r"|(?:必须|须|需|要)(?:先|等|另行|另外)?(?:征询|询问|问过?)(?:我|用户|客户|本人)"
    r"|(?:未经|须经|要经)(?:我|用户|本人)的?允许"
    rf"|{_CONFIRM}{_AFTER})"
)
# Include only a directly governed board action in this span. A following
# command to enlarge a cutout or move another part is still checked normally.
_DEFERRED = re.compile(
    rf"{_WAIT}(?:(?:进行|执行)?(?:{_CHANGE}|动|改|碰|{_WRITE})(?:{_BOARD})?)?",
    re.IGNORECASE,
)
_READ_ONLY = re.compile(
    rf"(?P<exclusive>只读|{_DELIVERY}|{_ONLY}(?:{_ABOUT})?"
    rf"{_PRESENT}(?:{_REPORT}|{_INSPECT})"
    r"|(?:给我|让我)(?:看一下|看下|看看)(?:即可|就行|就好)"
    rf"|{_STOP_AT}"
    rf"|(?:一[张份个页])?(?:{_DOCUMENT_NOUN})(?:给我|发给我|提交给我)?"
    r"(?:就好|即可|就行|就够了|足矣|就可以)"
    rf"|(?:给我|出具?|提供|生成|发给我|输出|提交){_DOCUMENT}(?:就好|即可|就行|就够了|足矣|就可以)"
    rf"|(?:{_REPORT}|{_INSPECT})(?:就好|即可|就行|就够了|足矣|就可以)"
    rf"|(?:dry[-_ ]?run|read[-_ ]?only|no[-_ ]?(?:write|save)))"
    rf"|(?P<deny>{_DEFER}{_MODIFIERS}{_PURPOSE}(?:(?:在|对|给|往|向){_QUANTITY}(?:{_WITH_COPY}|{_BOARD})"
    rf"(?:(?:和|与|及|、|以及){_BOARD})*(?:上|里|中|内)?(?:进行|做|作)?"
    rf"{_QUANTITY}(?:{_CHANGE}|{_WRITE}|{_EXECUTE}|{_REPLACE}|动|改)"
    rf"|{_APPLY_EDIT}"
    rf"|{_NEGATIVE_LIST}"
    rf"|(?:进行|做|作|开展)?{_QUANTITY}写操作"
    rf"|(?:落实|实施|应用)(?:到|在){_QUANTITY}{_BOARD}"
    rf"|(?:把|将){_QUANTITY}{_CHANGE}(?:内容)?{_WRITE}(?!(?:到|至|在|入)?{_ORIGINAL_FILE})"
    rf"|(?:把|将)(?:设计|分析|比选|比较|试算|评估)?(?:结果|结论|方案|{_CHANGE})"
    rf"(?:另存|保存|存|写)(?:为|成|进|入|到){_QUANTITY}{_BOARD}"
    rf"|(?:产生|建立|新建|创建|写出|拷贝|留下?){_QUANTITY}(?:改版|合成|独立)?{_BOARD}"
    rf"|(?:做出?|给出?|输出|交付|提供|画|绘制){_QUANTITY}(?:PCB|电路板|工程文件|工程副本)"
    r"(?=$|[。;,!?]|并|且|和|或|了|就)"
    rf"|(?:做|进行|执行|实施){_MODIFIERS}落板(?:操作)?"
    rf"|(?:{_EXECUTE})?(?:{_CHANGE}|动|改|碰|{_WRITE})(?:到|至|入)?{_QUANTITY}{_WITH_COPY}"
    rf"|(?:{_EXECUTE})?{_WRITE}(?!(?:到|至|在|入)?{_ORIGINAL_FILE}|{_REPORT})"
    rf"|(?:{_EXECUTE})?{_QUANTITY}(?:{_CHANGE}|动|改|碰|动手改){_QUANTITY}{_BOARD}"
    rf"|(?:{_EXECUTE})?{_QUANTITY}(?:{_CHANGE}(?:任何内容)?|{_EXECUTE}|改|动(?:手|任何东西)|{_REPLACE}){_END_ACTION})"
    rf"|(?:暂时|暂且|暂|先)(?:{_DENY}|不用|无需)移?动{_END_ACTION})"
    rf"|(?P<board>(?:{_WITH_COPY}|{_BOARD_LIST}|{_BOARD})(?:上|里|中|内)?(?:任何东西|任何内容)?{_QUALIFIERS}{_DEFER}{_MODIFIERS}"
    rf"(?:{_EXECUTE}|有|出现)?{_QUANTITY}(?:{_CHANGE}|改|动|碰|{_WRITE}){_END_ACTION}"
    rf"|{_BOARD}{_QUALIFIERS}(?:保持|维持)?(?:不变|原样|原状|现状|原封不动){_END_ACTION}"
    rf"|{_BOARD}{_QUALIFIERS}{_DEFER}(?:接受|产生|进行|发生){_QUANTITY}{_CHANGE}"
    rf"|(?:稍后|以后|之后|晚点|过后)(?:再|才)(?:做|进行)?(?:实际|正式)?(?:{_CHANGE}|改板|写入|保存)"
    rf"|(?:对|在){_BOARD}(?:上|中|里|内)?的?{_QUANTITY}{_CHANGE}{_QUALIFIERS}{_DEFER}{_END_ACTION}"
    rf"|{_PENDING_WORK}{_END_ACTION})"
    rf"|(?P<deferred>{_DEFERRED.pattern})",
    re.IGNORECASE,
)
_LOCAL_OBJECT = re.compile(
    rf"(?:(?P<protected>{_LOCAL_PART}|{_ORIGINAL_FILE}|报告)"
    r"|[a-z0-9_]{1,80})(?:都|也|均|一律|务必|绝对?|必须|请|先|暂时|暂|暂且|丝毫|一丝|一点|一丁点){0,3}$",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    rf"(?:{_DENY}|并非|不是|并不|不必|不再|无需|无须|不用|不需要|不止|非)(?:是|再|想|要)?$"
)
_FILE_USE = r"只读|(?:仅|只)(?:供|用于|用作|作为|作)?(?:参考|核对|查阅|比对|(?:内部|技术)?讨论)"
# The last noun in a list does not own a shared prohibition. In a standalone
# source clause only a bare write-back verb refers to the same object. Do
# not infer its destination for saving, creating or a named second file.
_OTHER_COPY = re.compile(rf"(?:副本|拷贝){_LIST_JOIN}[^,，。;；!?]{{0,72}}$")
_SOURCE_PURPOSE = rf"{_ORIGINAL_FILE}(?:{_FILE_USE})[,，](?:请|务必)?"
_NO_WRITE_BACK = rf"{_DEFER}{_MODIFIERS}(?:覆盖|回写|写回)"
_FIRST_LOOK = re.compile(
    r"先(?:做|进行)?(?:对比|看看?|核|试算|比较|评估|分析|给(?:我)?(?:方案|建议|结果|看))"
    r"|(?:还|尚)(?:需要|需|要|缺少?|差)(?:补充?|提供|核对|核实|核查|测量)?(?:什么|哪些|多少)"
    r"(?:才能(?:下结论|确认|判断|确定)|证据|信息|资料|测量|数据|尺寸|证明|依据)"
    r"|(?:能不能|可不可以|能否|是否可以)(?:使用|选用|采用|改用|换成|更换为|用)"
    r"[^,。;!?]{1,80}(?=[?？]|,(?:还|尚|仅|只))"
)


def read_only_matches(compact, *, preliminary=False, operation=None):
    """Yield positive evidence in compact NFKC text for both policy and highlighting."""
    literal = [
        m
        for m in _literal_limits(compact, preliminary=preliminary)
        if not source_only(compact, m) and not not_a_hold(compact, m)
    ]
    yield from literal
    for gate in approval_holds(compact):
        if not any(m.start() <= gate.start() and gate.end() <= m.end() for m in literal):
            yield gate
    yield from incompatible_grants(compact, operation)


def _literal_limits(compact, *, preliminary):
    for match in _READ_ONLY.finditer(compact):
        before = compact[: match.start()]
        if match["exclusive"] and _NEGATED.search(before):
            continue
        if (
            match["exclusive"]
            and re.fullmatch(_FILE_USE, match[0])
            and re.search(
                rf"{_ORIGINAL_FILE}(?:请|要|需)?(?:保持|设为|设成)?$", before, re.IGNORECASE
            )
            and not _OTHER_COPY.search(before)
        ):
            continue
        if (
            match["deny"]
            and re.fullmatch(_NO_WRITE_BACK, match[0])
            and re.match(_END_ACTION, compact[match.end() :])
            and re.search(rf"{_SOURCE_PURPOSE}$", before, re.IGNORECASE)
        ):
            continue
        if (
            match["exclusive"]
            and before.endswith(("报告", "结论", "结果"))
            and match[0].endswith("参考")
        ):
            continue
        if match["deny"] and before.endswith(("并非", "不是")):
            continue
        if (
            match["deny"]
            and before.endswith("能")
            and match[0].startswith("不能")
            and question_with_order(compact, match.start() - 1)
        ):
            # “能不能” asks a question. Preserve every separate prohibition.
            continue
        if (
            match["deny"]
            and re.fullmatch(r"(?:不能|不要|不)换(?:型)?", match[0])
            and (
                (
                    before.endswith("能")
                    and re.match(
                        r"[,;。!?](?:但|同时|另)?(?:明确)?(?:允许|可以|同意|授权)在(?:新|独立)?副本",
                        compact[match.end() :],
                    )
                )
                or re.search(
                    r"(?:如果|倘若|若|要是)(?:必须|需要?|要|得)(?:动位置|移动|平移|挪动?|移位)(?:就|则)$",
                    before,
                )
            )
        ):
            # Separate an inquiry from a following explicit copy instruction.
            # Conditional displacement vetoes belong to the location grammar.
            continue
        if (
            match["board"]
            and (
                re.search(r"(?:原(?:有|始|来)?的?|旧|老|源)$", before)
                or (
                    match[0].startswith("文件")
                    and re.search(r"(?:原(?:有|始|来)?的?|旧|老|源)板$", before)
                )
            )
            and not re.search("副本|拷贝", match[0])
        ):
            continue
        if match["deferred"]:
            if waived(before, match[0]) or re.search(r"(?:不要|已|已经|现已|均已)$", before):
                continue
            if re.match(
                rf"(?:先|请|暂时)?(?:{_DENY}|不)(?:对|在|改动?|动|修改|覆盖|写入|写回){_ORIGINAL_FILE}",
                compact[match.end() :],
                re.IGNORECASE,
            ):
                continue
        if match["deny"] and (local := _LOCAL_OBJECT.search(before)):
            # A local object only qualifies a bare verb, never an explicit
            # global object such as “J1 暂时不动板子”.
            if (
                local["protected"]
                and re.fullmatch(_ORIGINAL_FILE, local["protected"], re.IGNORECASE)
                and re.fullmatch(rf"{_DEFER}{_MODIFIERS}(?:覆盖|回写|写回)", match[0])
            ):
                continue
            if (
                local["protected"]
                and not re.search(_BOARD, match[0], re.IGNORECASE)
                and (local["protected"] == "报告" or not re.search(_WRITE, match[0]))
            ):
                continue
            if not re.search(rf"{_BOARD}|{_WRITE}|{_EXECUTE}|任何|一切", match[0], re.IGNORECASE):
                continue
        yield match
    if preliminary:
        for match in _FIRST_LOOK.finditer(compact):
            if (
                match[0] in ("先看", "先看看")
                and re.match(r"(?:原位|原地)(?:能不能|是否可以|能否)换", compact[match.end() :])
                and current_copy_request(compact[match.end() :])
            ):
                continue
            if not _NEGATED.search(compact[: match.start()]):
                yield match


_COPY_STEP = re.compile(r"确认之?后再(?:生成|创建|写入?|另存|保存)新?(?:工程|项目)?副本")


def _write_limits(compact, *, preliminary, confirm_copy, operation):
    """B3's existing second confirmation can govern a standalone copy step.

    A named approver, a wait, a board action or any separate restriction
    remains a deferral. The B5 evidence path always uses every match.
    """
    for match in read_only_matches(compact, preliminary=preliminary, operation=operation):
        if (
            confirm_copy
            and match.lastgroup == "deferred"
            and _COPY_STEP.fullmatch(match[0])
            and (match.start() == 0 or compact[match.start() - 1] in ",。;.!?")
            and (match.end() == len(compact) or compact[match.end()] in ",。;.!?")
        ):
            continue
        yield match


def preview_only(text, *, preliminary=False, confirm_copy=False, operation=None):
    """Return a veto only. Absence of a veto is not a write token."""
    compact = re.sub(r"\s+", "", "".join(normalized_chunks(text)))
    return any(
        _write_limits(
            compact, preliminary=preliminary, confirm_copy=confirm_copy, operation=operation
        )
    )


def write_permission(text, *, preliminary=False, confirm_copy=False, operation=None):
    """Explain the planner's literal veto without manufacturing a credential.

    Offsets refer to the original text. A pending, denied or analysis-only
    clause takes precedence over a positive clause. An ordinary work order
    can still request a preview without containing a formal grant.
    """
    from .brief_evidence import Brief

    brief = Brief(text)
    for m in _write_limits(
        brief.compact, preliminary=preliminary, confirm_copy=confirm_copy, operation=operation
    ):
        brief.record_veto(m)
    reading = approval_record(
        text,
        {
            "basis": brief.ordered(),
            "user_locked": False,
            "file_locked": False,
            "preview_only": bool(brief.basis),
            "clarifications": [],
        },
        include_context=True,
    )
    reason = "未读到独立禁写条件。核对计划后仍需人工确认。"
    status = "implicit"
    if brief.basis:
        status = "blocked"
        priority = {"denied": 0, "pending": 1, "analysis": 2, "stated": 3}
        event = min(reading["events"], key=lambda e: priority[e["timing"]])
        reason = {
            "denied": "禁止写入或许可已经失效",
            "pending": "尚需满足审批或前置条件",
            "analysis": "仅供分析或未明确要求写入",
        }[event["timing"]]
        if event["object"] == "授权对象不符":
            reason = f"中的许可不适用于{OPERATIONS[operation]}"
        snippet = event["text"]
        quoted = f"「{snippet}」" if "“" in snippet else f"“{snippet}”"
        if field := event.get("field"):
            decision = f"为“{answer['text']}”" if (answer := event["answer"]) else "为空或缺列"
            quoted = f"工单中“{field['text']}”的决定{decision}，"
        reason = f"{quoted}{reason}。请按实际许可更新完整原话，再重新核对。"
    elif any(
        e["timing"] == "stated" and e["destination"] == "copy" and e["action"]
        for e in reading["events"]
    ):
        status = "declared"
        reason = "原话含副本操作许可声明。仍需核对范围并人工确认。"
    elif operation and (event := declared_operation(brief, operation)):
        reading["events"].append(event)
        status = "declared"
        reason = f"原话含{OPERATIONS[operation]}许可声明。仍需核对范围并人工确认。"
    return {
        "allowed": not brief.basis,
        "status": status,
        "reason": reason,
        "events": reading["events"],
        "context": reading["context"],
        **({"operation": operation} if operation is not None else {}),
        **({"prerequisites": reading["prerequisites"]} if "prerequisites" in reading else {}),
    }
