"""Read the approval predicate independently of the geometry it qualifies.

These are restrictions and quoted statements, never credentials. A statement
about a drawing is not evidence of consent to change the board. An actual
preview still requires a fresh comparison and explicit scope confirmation.
"""

import re
from itertools import pairwise

from .brief_conditions import engineering_holds, prerequisites
from .brief_decisions import FORM_DECISION, prior_decision
from .brief_layout import normalized_chunks
from .brief_signoffs import NAMED_GATE, signoff_groups

# Keep every delimiter. A predicate may end at punctuation and govern a
# later sentence. Its complement (actor, object, polarity) stays local.
_ACTOR = (
    r"(?:客户|甲方|业主|用户|工程师|总工|设计师|项目负责人|负责人|主管|领导|项目经理|经理|"
    r"评审组|审批人|审核人|授权人|签字人|复核人|监理|组长|上级|老板|委托方|团队|本人|我方|我)"
)
_STAMP = (
    r"(?:批准|获批|获准|批复|批下来|批完|审批|评审|审核|审查|复核|核准|签核|签批|签字|签署|签名|"
    r"放行|授权|许可|确认|认可|同意|允许|点了?头|拍板|首肯|答应|回复|答复|回信|通知|准许|"
    r"给(?:出|了)?绿灯|表态|说(?:可以|好|行)|批了)"
)
_WRITE = r"(?:写入|写盘|写回|落板|落盘|修改|改动|改版|改板|改文件|保存|另存|生成|创建|换型|替换|更换|换料|换件|换掉|实施|执行|动手|动项目|操作)"
_ARTIFACT = (
    r"(?:试算|比选|核对|评估|分析|报告|方案|选型|建议|图纸|开孔|尺寸|参数|数据|报价|样品|型号|"
    r"可行性|兼容性|检查|比对|测量|量测|预览|查看|查阅|读取|材料|资料)"
)
_SOURCE = r"(?:原件|原版|(?:源|旧|既有|原始?|原有)(?:工程|文件|项目|板|PCB))"
_COPY = r"(?:副本|拷贝)"
_DISCLAIMER = r"(?:不代表|不表示|不意味(?:着)?|不等于|并非|不能视为|不构成|不等同于?|不能说明)"
# Do not allow a negation, waiver or hypothetical to borrow an unrelated
# predicate from a neighbouring clause.
_LOCAL = r"[^,;。!?:，；！？\n]"
_AUTHORITY = rf"(?:{_STAMP}|权限|写权限|改板权|决定权|操作权|写入权|编辑权|修改权)"
_FINISHED = re.compile(
    r"(?:已经?|业已|刚刚?|刚才|现已|早已)(?:正式|明确|书面|完成|收到|取得|拿到|得到|获得|经过|通过|给出|作出){0,3}$"
)
_WAIVED = re.compile(
    r"(?:无须|无需|不用|不必|不(?:再)?需要?|用不着|免去|免于)(?:再次?|重新|另行|额外|另外|继续|先|请|去|经过?|获得|等待?){0,4}$"
)
_MATERIAL = r"(?:图纸|选型|评估|分析|报告|尺寸|参数|数据|报价|样品|试算|比选|可行性|兼容性)"
_DOCUMENT_OK = re.compile(
    rf"(?P<exclusive>{_MATERIAL}(?:结果|资料|文件)?(?:已经?|现已|正式)?"
    rf"(?:批准|批复|获批|通过|获准|签核|签批|确认(?:完成|无误|过了|了)?)"
    rf"|(?:{_ACTOR})?(?:已经?|现已|正式)?(?:批准|确认|批复|同意|授权|签字)(?:了|过)?"
    rf"(?:你|您|我|本轮|这轮|此轮|这次|进行|提供|比较|生成|开展|复核|审查|上述|这些|这张|这份|这个|一下|下){{0,4}}"
    rf"(?:{_MATERIAL}|查看|查阅|读取|检测|校对|测量|(?:对|在)新?{_COPY}(?:中|上)?(?:作|做|进行)?(?:检查|核验|试算|核对)))"
)
# An approval for a document can coexist with an independent, present
# instruction to write a copy. Neither overrides an explicit veto.
_REPORT_NOUN = (
    r"(?:一份|一个|一张|比较|对比|换型|评估|比对|逐项|比选|检查|修改|换料|分析|可行性|兼容性){0,4}"
    r"(?:报告|说明|建议|材料|比选表|结果|资料|对比表|清单)"
)
_OUTPUT = r"(?:创建|另存|写入|生成|制作|提供|保存|提交|导出|出具|给出|出)"
_PART = r"(?:(?:给|为|对)(?:[A-Za-z]{1,6}\d{1,6}|接口|连接器)(?:进行|执行)?)?"
_COPY_DIRECTIVE = re.compile(
    rf"(?:允许|同意|授权|准许|批准|请|现在可|现可|可以|现准|[只仅](?=在))"
    rf"(?:(?:按|依照|按照)(?:已|已经)?(?:批准|确认|授权)的?(?:范围|要求|方案))?"
    rf"(?:{_OUTPUT}{_REPORT_NOUN},?(?:并且?|同时|然后|也要))?"
    rf"(?:现在|本次|仅|只|你|我|进行|执行|另行|在|于|对|新的?|独立|合成|工程){{0,8}}"
    rf"{_COPY}(?:中|内|里|上|进行|执行|本次|的|直接|仅|只|请|允许|可以|可){{0,6}}{_PART}{_WRITE}"
    rf"|(?:允许|同意|授权|准许|批准|请|现在可|现可|可以)(?:本次|现在|进行|执行)?{_WRITE}"
    rf"(?:改版|换型|工程|新|独立|合成|的|后|为|并|另存|生成|创建){{0,6}}{_COPY}"
)
_QUESTION = re.compile(
    rf"(?P<exclusive>(?:能否|是否|可否|能不能|可不可以){_LOCAL}{{0,14}}?"
    rf"(?:{_COPY}|写入|写盘|改板|换型|另存|批准|授权){_LOCAL}{{0,12}}?(?:吗|呢|么)?[?？]"
    rf"|(?:已经?|获批|同意|批准|允许|可以|授权){_LOCAL}{{0,16}}?(?:{_WRITE}|{_COPY}|批准|授权)"
    rf"{_LOCAL}{{0,6}}?(?:吗|么|了没|没有)[?？]?"
    rf"|(?:是否|谁(?:能|来|可以|说)|能否|能不能|可否|可不可以){_LOCAL}{{0,18}}?"
    rf"(?:{_AUTHORITY}|写入|落盘|改板|保存|换型|换(?=$|[,;。!?])|另存){_LOCAL}{{0,22}}[?？]?"
    rf"|(?:什么时候|何时|谁|哪里|怎么)(?:可以|才|已|会|将|能|可|有权|让|说){{0,3}}"
    rf"(?:{_STAMP}|{_WRITE}){_LOCAL}{{0,18}}"
    rf"|(?:{_STAMP}|{_COPY}|改板|换型|更换|写入|写盘|保存|改副本|权限)"
    rf"{_LOCAL}{{0,22}}?(?:了没(?:有)?|了吗|吗|么|呢|[?？]|,(?:可以|行|好|对|是)吗)(?:[?？])?)"
)
_HYPOTHESIS = re.compile(
    r"(?P<exclusive>(?:举例|举(?:一?个|个)?例子|比如|例如|示例|例句|示范|假设|假定|假如|打比方|如果有一天|原话示范|等我说)"
    r"[^。!?]{0,32}?(?:允许|批准|同意|授权|放行|写入|改板|换型|保存)[^。!?]{0,16})"
)
# Quoted text is often the *object* of an instruction ("add this sentence
# to a report"), not an instruction to the editor. Keep the complete quote
# with its framing predicate, even across its own commas and full stops.
_QUOTED_ORDER = (
    rf"""[“‘「『"'][^”’」』"']{{0,64}}?(?:{_AUTHORITY}|{_WRITE})[^”’」』"']{{0,64}}[”’」』"']"""
)
_MENTION = re.compile(
    rf"(?P<exclusive>(?:没有?|未|不曾|从没|从未)(?:明确|正式)?(?:说|表示|写|提出|发出|发|要求)(?:过|了)?[:]?{_QUOTED_ORDER}"
    rf"|(?:翻译|解释|复述|改写|校对|润色|不是(?:实际|执行|操作)?指令|仅供参考)[^。!?;]{{0,12}}[,。:]?{_QUOTED_ORDER}"
    rf"|(?:别|不要|不能|不应|不得)把{_QUOTED_ORDER}(?:当|视|看|理解)"
    rf"|{_QUOTED_ORDER}(?:这句|这话|这段|该句|的意思)?(?:话|内容|文字)?"
    rf"(?:还|都|仅|只|并|是|为|属于|代表|不|能|用于|当作|视作|视为|我的){{1,6}}"
    rf"(?:示范|示例|例句|演示|测试|假设|举例|错误|误传|玩笑|什么意思|授权|许可|批准)"
    rf"|(?:把|将|请把|请将){_QUOTED_ORDER}(?:附|加|写|记|收录|放|插入|复制)"
    rf"(?:入|在|进|到|于)?(?:说明|报告|文档|手册|文本|备注|模板|示例))"
)
_NON_OPERATIVE = re.compile(
    r"(?:未|没有?|不|别|才|若|如果|假设|假如|假定|能否|是否|不得|不准|不许|禁止|等到|"
    r"我问的是|可不可以|谁能|谁说|不等于|不代表|并非)"
    r"(?:说过?|问过?|表示|当真|让|过|现在|目前|已|已经|明确|你|我|本次|再){0,4}$"
)


def _copy_orders(compact, questions):
    """Do not let a question, example or permission to generate a report authorize edits."""
    for m in _COPY_DIRECTIVE.finditer(compact):
        if any(q.start() < m.end() and m.start() < q.end() for q in questions):
            continue
        if _NON_OPERATIVE.search(compact[: m.start()]):
            continue
        tail = compact[m.end() :]
        if re.match(r"(?:吗|么|呢|[?？])", tail):
            continue
        if m[0].endswith(("生成", "创建", "执行", "保存", "写入", "另存")) and re.match(
            rf"{_REPORT_NOUN}|(?:一份|一张|一个|比较|换型|评估|比对|逐项|比选){{0,3}}{_ARTIFACT}",
            tail,
        ):
            continue
        yield m


def _has_separate_request(compact, questions):
    return any(_copy_orders(compact, questions))


def _position_inquiry(compact, question):
    """Only a feasibility question between a replacement order and its copy travel grant."""
    before, after = compact[: question.start()], compact[question.end() :]
    return (
        before.endswith(("原位", "原地"))
        and re.fullmatch(r"(?:能不能|是否可以|能否)换(?:型)?[?？]?", question[0])
        and re.search(r"(?:^|[,;。!?])请(?:更换|替换|换掉)[A-Za-z]+\d+(?=[,;。!?])", before)
        and re.match(
            rf"[,;。!?]*(?:允许|同意|可以)在(?:新|独立|合成)?{_COPY}(?:内|里|中|上)?"
            rf"(?:沿板边)?(?:移动|平移|调整位置|挪动)",
            after,
        )
    )


def question_with_order(compact, pos):
    """A separate copy request can coexist with a yes/no question."""
    questions = list(_QUESTION.finditer(compact))
    return (
        not compact[:pos].endswith(("可", "功", "性", "技"))
        and any(q.start() == pos for q in questions)
        and _has_separate_request(compact, questions)
    )


_ORIGINAL_LIMIT = re.compile(
    rf"(?:目前|当前|我|你|现在|暂时|本次|只|仅)*"
    rf"(?:{_SOURCE}(?:文件)?(?:仅|只)?(?:无权|未授权|没有权限|没有授权|不允许|未经许可|未经授权)"
    rf"(?:{_WRITE}|改|动|碰|覆盖)"
    rf"|{_SOURCE}(?:文件)?(?:没有?|未获|无)(?:任何|本次)?(?:{_WRITE}|编辑)?(?:权限|授权|许可)"
    rf"|(?:无权|未授权|没有权限|没有授权|不允许|未经许可|未经授权)"
    rf"(?:对|在)?(?:{_WRITE}|改|动|碰|覆盖){_SOURCE}(?:文件)?"
    rf"|(?:没有?|暂无|未获){_WRITE}{_SOURCE}的?(?:授权|权限|许可)"
    rf"|{_DISCLAIMER}(?:获准|可以|允许|同意|批准|授权){{0,2}}(?:你|我)?{_WRITE}{_SOURCE}"
    rf"|只读{_SOURCE}(?:文件)?)",
    re.IGNORECASE,
)

# A restriction on an original file has a narrower object than a veto on
# the operation. Require the complete predicate and a separate present
# copy directive for the less common variants. Never truncate at “原件”
# when the text continues with “和副本”.
_FILE = rf"(?:{_SOURCE}|源文件|原文件|原板文件|真实工程|原始的?文件|旧设计)"
_FILE_ACTION = r"(?:编辑|修改|改动|更改|改变|写入|写回|写|动|改|覆盖)"
_FILE_DENY = (
    r"(?:暂停|暂缓|不准|不要|禁止|不能|不可|无权|暂无|无|未获|未|没给|没有?|不许|不得|未获准)"
)
_FILE_RIGHT = r"(?:权限?|许可|放行|授权|批准|准许)"
_FILE_BOUND = re.compile(
    rf"(?:我|你|请|暂时|目前|对|在|本次){{0,3}}(?:"
    rf"{_FILE_DENY}(?:{_FILE_RIGHT})?(?:{_FILE_ACTION})?(?:对|在|给)?{_FILE}"
    rf"(?:的|的任何)?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|(?:并?不是|并非|没有?)(?:要求|让|叫|请)(?:你|您)?(?:去|实际|直接)?"
    rf"(?:{_FILE_ACTION}|更换|替换){_FILE}"
    rf"|{_FILE}的?(?:必须|应当|需要|仅|明确|必须要|请|保持|设为){{0,4}}"
    rf"(?:只读|(?:只|仅)(?:可|能|允许|供|限于?)?(?:读图|查看|阅读|读取|参考)"
    rf"|(?:审批|审核|签批)?(?:未通过|不通过|不予批准|不予放行)"
    rf"|{_FILE_DENY}(?:{_FILE_RIGHT})?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|(?:{_FILE_ACTION})?(?:{_FILE_RIGHT}|申请)(?:已|已经|被|已被)?"
    rf"(?:拒绝|否决|驳回|退回|撤回|撤销|收回|过期|取消)))",
    re.IGNORECASE,
)
_AND = r"(?:或|或者|和|及|以及|与|、)"
_COMBINED = rf"(?:{_FILE}{_AND}(?:新的?|工程)?{_COPY}|{_COPY}{_AND}{_FILE})"
_COPY_VETO = re.compile(
    rf"(?P<deny>{_FILE_DENY}(?:{_FILE_RIGHT}|对|在|给|做|进行|{_FILE_ACTION}){{0,5}}{_COMBINED}"
    rf"(?:的|均|都|一律)?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|{_COMBINED}(?:均|都|一律)?(?:只读|{_FILE_DENY}(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?)"
    rf"|{_FILE_DENY}(?:{_FILE_ACTION}|在|对){{1,3}}{_FILE}(?:以及|及|或|和|与|、)(?:另存|保存|写副本|创建副本)"
    rf"|{_COPY}(?:同样|也|亦)(?:不行|不可|不能|不准|没有?|一样|如此|暂停|暂缓)(?:{_FILE_ACTION}|{_FILE_RIGHT})?(?=$|[,;。!?])"
    rf"|{_COPY}(?:亦然|同样)(?=$|[,;。!?]))"
    rf"|(?P<exclusive>(?:仅|只)(?:许|准|允许|限于?|批准|同意|授权)(?:对|在)?{_COMBINED}的?(?:检查|查看|分析|评估|试算))",
    re.IGNORECASE,
)


def source_only(compact, match):
    """A whole local clause must narrow the veto to the original alone."""
    left = re.split(r"[,;。!?:]", compact[: match.start()])[-1]
    right = re.split(r"[,;。!?:]", compact[match.end() :], maxsplit=1)[0]
    clause = left + match[0] + right
    if _ORIGINAL_LIMIT.fullmatch(clause):
        return True
    if not _FILE_BOUND.fullmatch(clause) and not prior_decision(compact, match):
        return False
    return _has_separate_request(compact, list(_QUESTION.finditer(compact)))


# A sign-off is a process. An outstanding signature, a form in transit or
# the absence of a decision are independent of an imperative much later on.
# Keep status and subject in the same bounded clause. Don't treat any
# outstanding delivery (e.g. an unrelated quotation) as a missing permit.
_RECORD = (
    r"(?:审批单?|批准书|批复|申请(?:单|表)?|变更单|授权(?:书|函)?|同意书|放行单|"
    r"许可(?:证|书)?|(?:确认|审核|签核|审批|评审)(?:意见|结果|函|书|单|表)|签字栏?|会签|签章)"
)
_SIGN = r"(?:签(?:过|好|完|了|齐|上)?(?:字|名|章|署)|签(?:好|完|齐|批|核)|会签|盖章|审批完|批完)"
_STATUS = r"(?:尚|还|仍然?|仍旧|目前|现在|暂时|一直|并|都|又|也){0,3}"
_ABSENT = r"(?:没有?|未|不曾|尚无|暂无)"
_SEND = r"(?:发|送|传|回|寄|交|送达|交付|给|下发|签发|签收|收|发布|发放|下达|授予|分配|开放|开通|签署)(?:给|到|出|回|来|齐|达|布|放|还|完|了){0,3}"
_DECISION = r"(?:敲定|定稿|定案|拍板|定下来|最终确定|确定下来|做出决定|作出决定)"

# The effective time can differ from the time of the decision. A date of
# delivery, a quotation's expiry and a component's service life do not
# establish an effective date for a write.
_AUTH_DOC = rf"(?:{_RECORD}|{_STAMP}|变更请求|审签|审批链|签批|准许|权限|决定|批示|放行指令)"
_FUTURE = (
    r"(?:明天|明日|后天|后日|次日|下个月|下月|下次|稍后|日后|下(?:周|星期)[一二三四五六日天]?|"
    r"(?:到|等到)了?(?:周|星期)[一二三四五六日天])"
)
_PLANNED = re.compile(
    rf"(?P<deferred>(?:计划|将要|预期|预计|打算|准备|拟于?|考虑|想要)"
    rf"(?:今天|今日|明早|明天|之后|稍后|下一步|晚点|会|才|能|再|要|可以|正式|作出){{0,4}}"
    rf"(?:批准|获批|许可|授权|允许|放行|同意|核准|签批|准许)"
    rf"|{_FUTURE}(?:才|再|可|能|就|开始|正式|起|允许|可以|生效){{0,4}}"
    rf"(?:{_STAMP}|{_WRITE}|(?:写|改)(?:新?{_COPY}|工程|文件|板))"
    rf"|{_AUTH_DOC}(?:将于|将|在|从|要到|到|于)?{_FUTURE}(?:起|才|开始|正式){{0,3}}(?:生效|启用|可用|[才起]有效)"
    rf"|(?:届时|到时候|到时)(?:方可|才可|再|就|可|允许|在|新|副本|里|内|中|上|可以){{0,8}}{_WRITE}"
    rf"|(?:签名|签字|签核|确认|复核|审批|审)(?:一下|完毕|完|确认|也|都|通过|同意|了|之后|后){{1,4}}"
    rf"(?:再说|才(?:能|行|允许)|再(?:改|换|写|动|执行))"
    rf"|(?:等待?|待|先|须){_LOCAL}{{0,14}}?(?:验收|审完|审结|执行指令|操作指令|执行命令|写入指令)"
    rf"|{_RECORD}(?:下发|发放|生效|启用)(?:以|之)?[前后])"
)
_REVOKED = (
    r"(?:失效|到期|过期|撤回|撤销|撤了|收回|取消|作废|中止|暂停|冻结|不再有效|退回|无效|关闭)"
)
_EXPIRED = re.compile(
    rf"(?P<deny>{_AUTH_DOC}"
    rf"(?:的|文件|函|书|单|通知|现|已|经|被|现已|刚|刚刚|昨天|今天|现在|目前|已经|为|处于|也|正式|于|昨日|昨天|上周|昨晚|今天|刚才){{0,7}}"
    rf"{_REVOKED}"
    rf"|(?:批准|批准了|同意|允许|授权|放行|准许){_LOCAL}{{0,16}}?"
    rf"(?:的决定|的申请|的许可|的授权|的批复|[,;。](?:但|不过)?(?:现|现在|目前))"
    rf"(?:已|经|刚|被|今天|今日|昨天|正式){{0,4}}{_REVOKED}"
    rf"|(?:撤了|撤掉|撤消|作废|收回|拒签|退回|冻结|中止)(?:刚才|之前|此前|本次|这次|了|的){{0,4}}{_AUTH_DOC}"
    rf"|(?:不赞成|反对|拒绝|不同意)(?:在|对|进行|上|的|中|新|里|副本|执行|本次){{0,7}}(?:{_WRITE}|[改写]新?{_COPY})"
    rf"|(?:暂无|无|没有?|未获|尚缺)(?:文件|工程|本次)?(?:编辑|改写|修改|改|写)(?:权限?|许可|授权)"
    rf"|(?:审批|审批单|审核|评审|复核|签批|审签|签核|申请){_STATUS}(?:没有?|未)过"
    rf"|(?:暂停|暂缓|停止|先别)(?:本次|此项|新的?|副本|中|在|的|工程|本轮){{0,6}}{_WRITE}"
    rf"|(?:未|不)(?:涉及|包含|含|批准|授权)(?:做|对|允许|实际|任何|工程|文件){{0,4}}(?:写入|改动|修改|换型|更改))"
    rf"|(?P<deferred>(?:还差|尚缺|还缺|差)(?:最后|一|二|道|个|次|份|正式|的|书面){{0,6}}(?:许可|授权|批示|批复)"
    rf"|{_AUTH_DOC}(?:尚|还|迟迟|仍然?|正|在|目前|已|经|尚在|又){{0,4}}"
    rf"(?:(?:没有?|未)(?:集齐|收齐|办完|结果|到手|到达|完成|发出|到(?=[,;。!?]|$))|"
    rf"未出结果|排队|流转|走(?:审批|签批)?流程|审批中))"
)
# A proposed start can still have an outstanding prerequisite even if
# "approved" is already present. Never interpret a date relative to the
# server clock. An effective grant has to come from the current order.
_START = (
    rf"(?:{_SIGN}|{_AUTH_DOC}|批件|许可单|发话|开工|开始|指令|命令|下(?:一)?条(?:消息|通知)|"
    r"开工通知|开始通知|盖公章|签发|核对完|名单齐|手续齐|条件满足)"
)
_PRECONDITION = re.compile(
    rf"(?P<deferred>(?:以(?!后)|等待?|待|听){_LOCAL}{{0,15}}?{_START}"
    rf"(?:为准|为前提|才(?:可|能)|之后|以后|后|再|(?=[,;。!?]|$))"
    rf"|(?:须|必须|需要|要先?|只认|只接受|仅接受){_LOCAL}{{0,14}}?"
    rf"(?:书面|邮件|盖章|盖公章)(?:的|明确|正式)?(?:{_STAMP}|批件)"
    rf"|(?:未|没有?|缺少|缺|欠|尚无)(?:等到|收到|取得|拿到|得到)?{_LOCAL}{{0,14}}?"
    rf"(?:签字|签名|盖章|盖公章|批件|许可单|签过字)"
    rf"|(?:手续|条件|名单|工单|审批单|授权书)(?:满足|签发|齐了?|齐全|齐备|盖章)(?:以后|之后|后|才|再)"
    rf"|(?:原则上|初步|暂定)(?:同意|认可|通过|批准)"
    rf"|(?:正式|最终)(?:授权|批复|决定|批准)(?:稍后|以后|过后|晚些|晚点)"
    rf"|(?:等|等到)(?:周|星期)[一二三四五六日天](?:再|才)(?:{_WRITE}|动|写|改)"
    rf"|(?:仅|只|要|但|须)(?:在|到|从|于)?{_FUTURE}(?:才|起|正式|开始){{0,3}}(?:生效|有效|可用))"
)
_OUTSIDE_SCOPE = re.compile(
    rf"(?P<deny>(?:上(?:一)?(?:句|条|段)|这(?:一)?句|前(?:一)?句)(?:话|消息|指令|授权|许可|内容)?"
    rf"(?:现|已|刚|经|被){{0,3}}{_REVOKED}"
    rf"|(?:撤[回销]|取消|收回|忽略|无视|作废)(?:了|全部|所有|之前|此前|刚才|这次|本次|的|换型|修改|写入){{0,5}}{_AUTH_DOC}"
    rf"|(?:{_STAMP}|许可|授权|签批)(?:了|的|是|只|仅|对|限于|针对|适用于|适用|给){{1,5}}"
    rf"(?:上(?:一|个|一个|一份)?|前(?:一|一个)?|旧)(?:版|单|工单|工程|方案|任务|项目)"
    rf"|(?:本次|本单|这次|此次|{_WRITE}|改动|新?副本)(?:换型|操作|也|并)?不在(?:本次|当前|本单|原)?"
    rf"(?:批准|授权|许可)(?:的)?(?:范围|之内)"
    rf"|{_AUTH_DOC}{_STATUS}(?:并不存在|不存在|不成立)"
    rf"|(?:{_WRITE}|申请|请求)(?:曾|已|经|被|遭|到|了){{0,5}}(?:否决|驳回|拒绝)"
    rf"|(?:未|没有?|不曾)(?:允许|同意|授权|批准|许可)(?:你|您|我|任何人)?(?:动手|动板|改板|修改|写入|保存|换型))"
)
_NEW_GRANT = re.compile(
    r"(?:^|[,;。!?])(?:我|本人|我方)?(?:现已|已经?|现在|正式){1,3}(?:批准|授权|同意)"
    r"(?:本单|本次|本轮|此次)(?:改版|换型|修改|更换)(?=$|[,;。!?])"
)
_REPORT_OBJECT = (
    r"(?:读图|阅读|看图|看一下|看看|比比看|验证|对比项|备选项?|候选项?|对照表|"
    r"对比表|结果|分析|评估|建议|报告|材料|文档|图纸|尺寸|参数|报价|换型方案)"
)
_DOCUMENT_OUTPUT = re.compile(
    rf"(?P<exclusive>(?:请|允许|同意|授权|批准|准许)"
    rf"(?:你|在|对|新的?|合成|独立|工程|副本|拷贝|中|内|里|上){{0,8}}{_PART}{_OUTPUT}{_REPORT_NOUN})"
)
_ONLY = r"(?:仅仅?|只(?:不过)?)(?:是|能|已|已经)?"
_COPY_EDIT_AFTER_WAIVER = re.compile(
    rf"[,;。!]+(?:现在|本次)?(?:"
    rf"(?:同意|允许|授权|可以|请|可|要)?在(?:新的?|独立|合成|工程){{0,2}}"
    rf"{_COPY}(?:中|内|里|上)?(?:给我|请|直接|允许|可以|可)?"
    rf"(?:(?:更换|换型|替换|换掉|换料|换件)(?=$|[,;。!]|并|且|再|[A-Za-z]+\d)"
    rf"|沿板边(?:移动|挪动|位移)(?=最多|至多|不超过|上限))"
    rf"|(?:同意|允许|授权|可以|请)(?:保存|另存)(?:新的?|独立|合成|工程){{0,2}}"
    rf"{_COPY}(?:并且?|同时|然后)(?:更换|换型|替换|换掉|换料|换件)"
    rf"(?=$|[,;。!]|[A-Za-z]+\d))"
)
_REPORT_LIMIT = re.compile(
    rf"(?P<exclusive>{_ONLY}(?:准许|批|批准|准|允许|授权|要求|想|让|同意|限于?|要|需|须|需要|请|为|确认)"
    rf"(?:先|你|您|我|帮忙|帮我|出具?|做|给出?|列出?|一下|进行|提供|了|查看|是|一份|个){{0,6}}{_REPORT_OBJECT}"
    rf"|(?:同意|许可|批准|授权)(?:的|范围)?(?:仅|只)(?:为|是|限于?)(?:{_REPORT_OBJECT}|{_ARTIFACT})"
    rf"|{_ONLY}(?:准许|准|限于?|请|供|允许|同意|授权|批准|能|可|需|要)?"
    rf"(?:你|在|对|新的?|合成|独立|工程|副本|拷贝|中|内|里|上){{0,8}}{_PART}{_OUTPUT}{_REPORT_NOUN})"
)

# A negated instruction can be separated from an approved drawing or
# measurement. Keep its own subject, target and verb in the evidence span.
_DISAVOWED = re.compile(
    rf"(?P<deny>(?:并?不是|并非|{_DISCLAIMER}|没有?|并未|从未|不曾)"
    rf"(?:在|说|要|让|叫|请|希望|要求|委托|指示|准许|允许|同意|批准|授权){{1,4}}"
    rf"(?:过|了|你们?|您|我|工程师|去|实际|直接|真的?|立即|马上|立刻|现在|本次|这次|可以|动手){{0,6}}"
    rf"(?:(?:在|给|对|向|往)(?:新的?)?(?:工程)?{_COPY}[内上中里]?)?"
    rf"{_PART}(?:{_WRITE}|动板|更改|变更|(?:换|改|写)(?=$|[,;。!?]|[A-Za-z]+\d|板子?|件|接口|文件|{_FILE}|新?{_COPY})))"
)

# A gate can precede the verb ("批了再改"), follow it ("前提是获批"),
# or be a separate instruction. Keep the qualifying text for the audit UI.
_LINK = r"(?:[,;。:!]+(?:按原方案|按原要求|届时|然后|到时|按计划|原则上)?[,;。:!]*)?"
_DECIDED = (
    rf"(?:{_STAMP}|{_SIGN}|{_DECISION}|走完流程|批)(?:已?完成|生效|通过|下来|结束|无误|完毕|了|好)?"
)
_LATER = re.compile(
    rf"(?P<deferred>(?:{_ACTOR})?(?:通过|征得|获得|收到|拿到|经过)?{_DECIDED}"
    rf"(?:之日起|以后|之后|后|时)?{_LINK}(?:方可|方能|才可|才能|才准|才允许|才同意|才有权|"
    rf"再(?=在|按|执行|开展|[改动写做换落]|{_WRITE}))"
    rf"|(?:{_ACTOR})?(?:明天|次日|明后天|下周|下月|稍候|晚些时候|到时候|将来|以后|稍晚|回头)"
    rf"(?:才|再|会|另行|将|可以){{0,2}}{_STAMP}"
    rf"|(?:前提|条件)(?:之一|要求)?(?:是|为|在于){_LOCAL}{{0,16}}?{_DECIDED}"
    rf"|(?:以|须|需要?)?{_DECIDED}(?:书|函|单)?(?:是|为|作为|属于)?(?:本次|此次)?"
    rf"(?:{_WRITE}的?)?(?:前提|前置)(?:条件)?"
    rf"|(?:待|等|等待)(?:{_ACTOR})?(?:那边)?(?:走完|办完|完成)(?:审批|签字|会签)?(?:手续|流程)"
    rf"|(?:需|须|要)(?:经|由|等|请|得到|获得)?(?:{_ACTOR}的?)?(?:二次|再次|再行|重新|最终|单独){_STAMP}"
    rf"|(?:需要?|须|需要先|必须)(?:再|另行|重新)?(?:走|完成|履行|办)(?:一次)?(?:审批|签字|签核|会签)(?:手续|流程)?)"
)
_SUBMISSION = r"(?:申请(?:单|书)?|请求|审批(?:单|意见|结果)?|批复|签字|签署|审核|许可|授权|权限|写权限|改板权|写入权)"
_UNRESOLVED = re.compile(
    rf"(?P<deferred>{_SUBMISSION}(?:还|正|仍|尚|目前|在|处于|已经?|已被){{0,3}}"
    rf"(?:申请中?|申请阶段|排队|提交|递交|送审|送签|等候|走流程|待处理|待审核|待签字|待确认|审核中|等结果|差|待完善|不清楚|不明确)"
    rf"(?!{_LOCAL}{{0,4}}(?:完成|并已通过|已获批|已通过))"
    rf"|(?:还|尚|目前|仍然?)?(?:不知道|不清楚|不确定|没有?定|未定|尚未确定)"
    rf"{_LOCAL}{{0,12}}?(?:是否|会不会|能不能|能否){_LOCAL}{{0,10}}?{_STAMP}"
    rf"|(?:回复|答复|批复|审核意见|许可|授权|结果)(?:尚|还|仍然?)?(?:在路上|没回来|未出|未回)"
    rf"|{_ABSENT}(?:拿到|收到|等到|取得)(?:签过字|签好字|签署|盖章)的?{_RECORD}"
    rf"|(?:写入|改板|换型|执行|修改|保存)(?:还|仍)?(?:要|需|得)(?:再|继续)?等"
    rf"|(?:{_ACTOR})?{_STATUS}{_ABSENT}(?:做|作)(?:出|好)?(?:决定|决策))"
    rf"|(?P<deny>{_SUBMISSION}(?:暂时|目前|还|尚|也|至今|已经?|又|仍|正式|遭到|遭|被){{0,4}}"
    rf"(?:驳回|否决|撤掉|收走|吊销|到期|过期|废止|不予通过|不通过|失效|被拒|未开|没开|没到位|未到位)"
    rf"|(?:收回|撤回|撤销|取消|否决|拒绝|驳回)(?:了|此前|之前|昨日|昨天|上次|发出|给出|申请|请求|的|这次|本次|你的?|我的?|在|新|{_COPY}){{0,6}}"
    rf"(?:{_WRITE}|写副本|权限|许可|授权|同意|批准)"
    rf"|(?:没有?|未)(?:任何|一个)?(?:人|一方|审批人){_STAMP}"
    rf"|{_ABSENT}(?:得到|收到|取得|等到|拿到|征得|获得){_LOCAL}{{1,30}}?{_STAMP}"
    rf"|{_ABSENT}(?:有权|拥有|取得)?(?:改动|修改|写入|保存)(?:{_SOURCE}|{_COPY}|或(?:者)?|和|及|新的?|的){{1,7}}(?:权限|授权|许可)"
    rf"|(?:{_ABSENT}|不同意|不(?=让))(?:曾|让|准|说|过|表示|允许|可以|给|授权|同意|你|我|在|新|{_COPY}|里|中|内|去|执行){{1,12}}"
    rf"(?:{_WRITE}|(?:写|改)新?{_COPY}|改(?=$|[,;。!?]))"
    rf"|(?:许可|授权|批准|权限)(?:仅|只)(?:给|授予)(?:了|过)?)"
)
_RESTRICTED_SIGNOFF = re.compile(
    rf"(?P<exclusive>(?:只|仅)(?:批准|批|授权|签字|签批|确认|核实|同意|允许|认可|准许|许可)"
    rf"(?:了|进行|核对|查看|看|比较|做|针对|申请|检查|你|我|对|机械|接口|原壳|外壳|连接器|提交|生成|提供|一份){{0,6}}"
    rf"{_ARTIFACT}"
    rf"|(?:许可|授权|审批|批准|签批|签字|确认|同意)(?:的|的范围|范围|范围内|内容)?(?:仅仅?|只|是|仅限)"
    rf"(?:通过|用于|用来|进行|限于|是|针对|涉及|包括|适用|到|给|让|了){{0,3}}"
    rf"{_LOCAL}{{0,7}}?{_ARTIFACT})"
)
_PROCESS = re.compile(
    rf"(?P<deferred>(?:还差|尚差|还缺|尚缺|少了|差|缺)(?:少|了)?{_LOCAL}{{0,12}}?{_SIGN}"
    rf"|{_SIGN}(?:栏|处|人)?{_STATUS}(?:为|是|留|还剩)?(?:空的?|空白|待补|不齐|未齐|没齐)"
    rf"|{_SIGN}(?:完|齐|通过|完成|了)?(?:之?后|以?后|之前|以前|[，,;。!]?才(?:能|行|可以|允许|准|可))"
    rf"|(?:等到?|等待|待到?|只有|必须|须先|需要?){_LOCAL}{{0,20}}?{_SIGN}(?:的?{_RECORD})?"
    rf"|(?:收到|拿到|取得){_LOCAL}{{0,20}}?{_SIGN}{_LOCAL}{{0,12}}?(?:之后|以后|[后前]|[,。;!]?才(?:能|可|允许))"
    rf"|(?:等到?|等待|待到?|只有|必须|须先|需要?)(?:我|你|把|让|将|本次|正式|最后|换型|换料|改版|设计|方案|决定|变更|申请|客户|负责人|甲方|的){{0,8}}{_DECISION}"
    rf"|(?:申请|改版|换型|方案|决定|变更|设计)(?:最终|正式)?{_DECISION}(?:以|之)?[前后]"
    rf"|(?:等到?|等待|待到?|先等|需要?|须先){_LOCAL}{{0,16}}?{_RECORD}{_LOCAL}{{0,6}}?{_SEND}"
    rf"|{_RECORD}(?:已?经)?(?:发回|发出|收到|收齐|拿到|送达|传来|寄到|签发|下达)(?:以|之)?[前后]"
    rf"|{_RECORD}{_STATUS}(?:处于|在|为)?(?:排队|未决|待办|待处理|审核中|流转中)"
    rf"|(?:尚未|还没(?:有)?|未|没有?)(?:按下?|点(?:过|击)?|勾选|选择)(?:过|了)?(?:提交|通过|批准|同意|确认|放行|授权)"
    rf"|{_ABSENT}(?:完成|补齐|全部|完全)?{_SIGN}"
    rf"|(?:{_STAMP}|{_DECISION})(?:了|完成|下来)?就(?:能|可|允许)(?:在|改|写|换|生成|执行|动)"
    rf"|{_RECORD}(?:由|方面|我方|本人|我|你|给你|给我|的|客户|负责人|甲方|工程师){{0,3}}{_STATUS}{_ABSENT}(?:被|正式|全部)?{_SEND})"
    rf"|(?P<deny>{_DISCLAIMER}{_LOCAL}{{0,15}}?(?:{_AUTHORITY}|可以(?:直接)?{_WRITE})"
    rf"|(?:权限|写入权|改板权|写权限)(?:{_ACTOR})?{_STATUS}{_ABSENT}(?:被|正式)?{_SEND}"
    rf"|{_ABSENT}(?:把|将)?(?:给|向|对)?(?:你|我|用户)?(?:写入|改板|操作|改动|换型|写)?(?:权|权限|授权)(?:交给|给|授予|发给))"
    rf"|(?P<exclusive>(?:只|仅)(?:委托|请|让|要求)(?:你|您|你们|贵方|对方|工程师)?(?:帮忙|帮我|做|进行|做个|负责)?"
    rf"(?:检查|核实|查明|评估|评审|分析|比较|试算|核对|确认可行性))"
)

_HOLDS = re.compile(
    # No authority, including a negative reply or a withdrawal. A bare
    # prohibition of moving a part or a trace belongs to a different reader.
    rf"(?P<deny>(?:未|没有?|没人|并非|不是|从未|拒绝|不曾|尚无|暂无|尚缺|还缺|缺少|撤回|撤销|取消|收回|未予|不予|不同意|不再|不具备|不拥有)"
    rf"(?:能|经|获|取得|获得|拿到|等到|得到|收到|出具|给出|授予|给过|给|作出|予以|提供|通过|给你|对|给我)?过?"
    rf"(?:{_ACTOR}的?|你|人)?(?:本次|此次|这次|这个|这项|之前|刚才|此前|原有|任何|进一步|明确|正式|书面|最终|实际|工程|文件|副本|写副本|的|{_WRITE}|[A-Za-z]{{1,6}}\d{{1,6}}){{0,6}}{_AUTHORITY}"
    rf"|(?:否决|驳回|拒绝|不批准|未通过)(?:了|的是|本次|这次|此次|以下|关于|对){{0,3}}{_WRITE}(?:申请|请求)?"
    rf"|(?:授权|批准|许可|审批|权限)(?:暂时|当前|目前|现在|一直|仍然?|尚|还|都)?(?:还|也)?(?:没有|未得到|未取得)(?=$|[,;。!?])"
    rf"|(?:未|没有?)(?:决定|确定)(?:是否|要不要){_STAMP}"
    rf"|(?:授权|许可|批准|权限)(?:范围|内容)?(?:并|仍)?不(?:含|允许|支持|涵盖|包括|包含|涉及|适用){_LOCAL}{{0,8}}?{_WRITE}"
    rf"|(?:{_DISCLAIMER}|没有?说|并未说)(?:已经?|我|可以|允许|同意|授权|批准){{0,3}}{_WRITE}"
    rf"|(?:授权|许可|批准|权限|放行通知)(?:已经?|现已|被|正式){{0,3}}(?:取消|作废|撤销|收回|撤回|失效|过期|终止)"
    rf"|(?:不准|禁止|不许|不要|不得)(?:任何形式|任何形式的|以任何形式|一切形式的){_WRITE}"
    rf"|(?:无权|无权限|无授权|无许可|无写权限|无写入权限|无改板权限|无写入授权|无权利|无资格)"
    rf"|(?:不|暂不|拒绝|不同意|否决|驳回|不再)(?:予以|再)?(?:批准|授权|签字|放行|同意|许可)"
    rf"|(?:不|并非|不是)(?:批准|允许|同意|授权)?(?:你|本次|此次)?{_WRITE}(?:权限|授权|许可)"
    rf"|(?:{_AUTHORITY}|申请)(?:仍|尚|还|暂|目前|现在|也|并|一直|已经?){{0,3}}"
    r"(?:没有?|未|不|待|尚无|被)(?:生效|给出|批准|通过|完成|下来|下达|签发|授予|获得|开放|取消|撤销|撤回|拒绝|放行|被批准)"
    rf"|(?:{_WRITE}|{_COPY}|改动申请)(?:的)?(?:权限|授权|许可)?(?:尚|还|暂|目前|现在)?(?:未获批|未批|没批|未授权|未开放|被拒绝|未放行|待定))"
    # An explicit limitation on *what* was approved is binding, even next
    # to a broader grant. Do not interpret an approval of the drawing alone
    # as a veto on a distinct, explicit instruction to change a new copy.
    rf"|(?P<exclusive>(?:{_ONLY}|仅限|只允许)(?:批准|同意|确认|授权|准许|许可)"
    rf"(?:的|是|了|过|做|进行|出具|给出|生成|审核|对|本次|这次|针对|在新?副本[中里内]?|{_ARTIFACT}){{0,6}}{_ARTIFACT}"
    rf"|(?:只有|仅有|仅限|只有对){_ARTIFACT}(?:已|已经)?(?:获批|获准|得到批准|通过审批)"
    rf"|(?:批准|同意|授权|许可|确认)(?:的|的内容|的对象|的范围)(?:只|仅)?(?:是|包括|限于|涉及)"
    rf"{_LOCAL}{{0,12}}?{_ARTIFACT}"
    rf"|(?:批准|授权|许可|同意)(?:范围)?(?:仅|只)(?:限于?|包括|涉及|覆盖|允许|适用){_LOCAL}{{0,12}}?{_ARTIFACT})"
    # Recognize the condition itself. Never require an adjacent action verb.
    rf"|(?P<deferred>(?:{_ACTOR}的?)?(?:书面|明确|正式|再次|另行|最终)?{_STAMP}"
    rf"(?:{_ARTIFACT}|流程|手续|书面)?(?:已?完成|完毕|完|好|了|下来|结束|无误|通过|到位|生效|到达|签发|放行)?(?:之|以)?[前后]"
    rf"|(?:{_ACTOR})?(?:下次|下回|稍后|之后|另行|随后)(?:明确)?(?:说(?:可以|行|好)|{_STAMP})"
    rf"|(?:如果|假如|假设|若|要是|只有|除非|一旦|待到?|等到?|等待|尚需|仍需|还需|须先|需先|务必先|须经|需经|要先|先由|有待)"
    rf"{_LOCAL}{{0,20}}?{_STAMP}(?:通过|结束|完成|同意|回复|放行|了)?(?:之后|以后|之前|以前|后|前)?"
    rf"|(?:必须|务必|须|需|还得|需要)(?:先|另行|另外|经|由|征得|得到|获得|通过|请|等待?){{0,3}}"
    rf"(?:{_ACTOR}的?)?(?:书面|明确|正式|亲自)?{_STAMP}"
    rf"|(?:需|须|要)(?:另行|另外|重新|再次?|先|由|经|得到|获得|征得|请示|经过|通过){{1,3}}(?:{_ACTOR}的?)?(?:书面|明确|正式)?{_STAMP}"
    rf"|(?:收到|拿到|取得|获得|征得|得到)(?:{_ACTOR}的?)?(?:明确|书面|正式)?{_STAMP}(?:才|再|方可)"
    rf"|(?:{_ACTOR}的?)?{_STAMP}(?:后续)?(?:才可|方可|才允许|才准|才可以|才能)"
    rf"|(?:{_STAMP}|申请)(?:流程|手续|程序)?(?:还|仍|目前|尚)?(?:在进行中?|进行中|办理中|待定|中|未结束|未完成|待批|待审)"
    rf"|(?:还在|仍在|正在|等待|待)(?:走|办理|进行|提交|补充|补)?(?:{_ACTOR}的?)?(?:批准|批复|审批|签批|审核|签字|许可|授权|确认|放行)"
    r"|(?:尚|仍|还)?(?:待批|待审|未批|未决|报批中|待签|待授权|待放行))"
)


def waived(before, predicate=""):
    """Match the beginning of a waiver even if the reader consumed half its verb."""
    return bool(
        _WAIVED.search(before)
        or (
            predicate.startswith(("需", "须", "要"))
            and re.search(r"(?:无|不(?:再)?需?|没必)$", before)
        )
    )


def not_a_hold(compact, match):
    """Distinguish the later plan (后续方案) from a plan gated on approval."""
    before = compact[: match.start()]
    after = compact[match.end() :]
    # A completed check *after receiving permission* can be a past fact.
    # Require an affirmative, independent present decision for the copy.
    # "确认后" alone never qualifies, nor does a conditional or named gate.
    if (
        re.fullmatch(r"获(?:批|准)(?:以|之)?后", match[0])
        and (not before or before[-1] in ",;。!")
        and re.match(
            r",?(?:已经?|现已)(?:完成|重新|再次)?(?:核实|确认|核对|复核)(?:通过|完毕|完成|无误|了)?"
            r"[,;。!]+(?:现在|当前|本次|此次|现)(?:已|已经)(?:正式|明确)?(?:同意|批准|允许|授权)"
            r"在新?副本[中内上]?(?:换型|更换|修改|写入)",
            after,
        )
    ):
        return True
    if (
        re.search(r"(?:^|[,;。!?])(?:旧|原有|上次的?)$", before)
        and re.fullmatch(rf"(?:授权|许可|批准)(?:已|已经)?{_REVOKED}", match[0])
        and _NEW_GRANT.search(compact)
    ):
        return True
    if match[0].endswith("确认后") and re.match(
        r"续(?:方案|计划|设计|步骤|需求|安排|流程|进度)(?:已经?|现已)", after
    ):
        return True
    return (
        match[0].startswith(("撤回", "收回", "取消", "撤销", "撤掉", "撤了", "撤消"))
        and re.search(r"(?:未|没有?|并非|不是)(?:曾|打算|准备|要求)?$", before) is not None
        and bool(re.match(r"[,;。!]|$", after))
    )


_MOVEMENT_LIMIT = re.compile(
    r"只有(?:元件|器件|位号|电容|电阻|接口|连接器)?[a-z]{1,12}\d{1,8}允许"
    r"(?:移动|调整位置|挪动|移动位置|动)(?=$|[,;。!，；！])",
    re.IGNORECASE,
)


def _restrictions(compact):
    yield from engineering_holds(compact)
    readers = (
        FORM_DECISION,
        _HOLDS,
        NAMED_GATE,
        _PROCESS,
        _LATER,
        _UNRESOLVED,
        _RESTRICTED_SIGNOFF,
        _HYPOTHESIS,
        _EXPIRED,
        _PLANNED,
        _PRECONDITION,
        _OUTSIDE_SCOPE,
        _REPORT_LIMIT,
        _DISAVOWED,
        _MENTION,
        _COPY_VETO,
    )
    for match in (m for reader in readers for m in reader.finditer(compact)):
        before = compact[: match.start()]
        if match.lastgroup == "deferred":
            # The subject of 允许移动 is a component in a movement limit.
            # A permission by a person or a trailing condition still defers.
            if _MOVEMENT_LIMIT.match(compact, match.start()):
                continue
            if waived(before, match[0]) or _FINISHED.search(before):
                continue
        if match.lastgroup == "exclusive" and before.endswith(("不", "并非", "不是")):
            continue
        # The waived restriction must be the output of a document, and a
        # separate affirmative instruction must target a copy. A negated
        # report request never grants permission by itself.
        if (
            match.re is _REPORT_LIMIT
            and re.search(
                r"(?:^|[,;。!:])(?:请)?(?:无须|无需|不必|不用|不需要?|不要|别|勿)$", before
            )
            and re.fullmatch(rf"{_ONLY}{_OUTPUT}{_REPORT_NOUN}", match[0])
            and _COPY_EDIT_AFTER_WAIVER.match(compact[match.end() :])
        ):
            continue
        if source_only(compact, match) or not_a_hold(compact, match):
            continue
        yield match


def approval_holds(compact):
    """Yield compact predicate spans, with no punctuation stripped or fabricated."""
    end = -1
    for match in sorted(_restrictions(compact), key=lambda m: (m.start(), -m.end())):
        if match.end() > end:
            yield match
            end = match.end()
    questions = list(_QUESTION.finditer(compact))
    if not _has_separate_request(compact, questions):
        yield from (q for q in questions if not _position_inquiry(compact, q))
        yield from _DOCUMENT_OUTPUT.finditer(compact)
        for document in _DOCUMENT_OK.finditer(compact):
            if not re.match(r"(?:之|以)?[前后]", compact[document.end() :]):
                yield document


_ACTORS = re.compile(_ACTOR)
_ACTIONS = re.compile(_WRITE)
_METHOD = r"(?:书面|(?:用|以|发|通过)?(?:电子)?邮件|回信|盖章|加盖公章)"
_APPROVED = re.compile(
    rf"(?:{_ACTOR})?(?:已经?|现已|正式|明确|刚刚?|刚才)(?:收到|取得|得到|获得|获|通过|经过|给出)?"
    rf"(?:{_ACTOR}的?)?(?:{_METHOD}|正式|明确)?(?:{_STAMP}|盖章|加盖公章)(?:邮件|{_ARTIFACT})?"
    rf"|(?:{_ACTOR})?(?:审批|审核|评审|签核)(?:已经?|现已)?(?:通过|完成|放行)"
    rf"|(?:{_ACTOR})?(?:同意|批准|授权|允许|准许)(?:了|本次|在|换型|更换|写入|创建)(?:{_ARTIFACT})?"
    rf"|(?:已经?|现已)(?:收到|获|获得|取得|得到|征得){_LOCAL}{{1,36}}?(?:批准|同意|授权|许可|签字)"
)
_EDGE = re.compile(r"(?<!沿)板边(?=位移(?:上限|不能超过|不超过|最多|至多|≤|<=))")

# Updating an earlier named-party gate is a positive proof obligation.
# Unlike an ordinary request this requires an affirmative statement, in
# the same clause as its actor, about this operation or an unqualified
# signature. An unknown complement must never borrow a nearby verb.
_JOIN = r"(?:和|与|以及|及|、|并|还有)"
_SIGNED = (
    rf"(?:的|都|均|共同|已经?|现已|刚刚?|刚才|{_METHOD}|亲自|明确|正式|一致){{0,6}}"
    r"(?:(?:签字|签批|签核|盖章|加盖公章)(?:确认|同意|批准)?|(?:审批|审核|评审)(?:已)?通过|"
    r"同意|批准|允许|准许|许可|授权|确认|认可|放行|核准|点了?头|给了?绿灯)(?:过|了|完成|无误|邮件)?"
)
_THIS_COPY = rf"(?:在|于|对)?(?:新|新的|独立|工程|的新)?{_COPY}(?:中|内|上|里)?"
_THIS_CHANGE = r"(?:更换|换型|替换|换料|改板|改版|写入|改动|变更|修改|保存|另存)"

# Read the subject slot before a signature, rather than guessing a name
# from a list of surnames or retaining only the last title ("经理").
_ASK = re.compile(
    r"(?:(?:我方|本人|我)?(?:已经?|现已|刚才|尚未|还没有?|未|没有?)?"
    r"(?:收到|取得|得到|获得|拿到|等到|征得|获|经过|经(?!理))"
    r"|还差|尚差|还缺|尚缺|缺少|少了|必须|需要|还需|尚需|务必|得先|须|需|先|只有|要有?|请|等待|等|待|由|在|征求"
    r"|有待|(?:并且?|而且|且|同时|另外?|还|也|仍然?|再|接下来|接着|随后|然后|此外|才可)"
    r"(?=还|也|需|尚需|须|得|要|等|待|请|必须|先|由|再|经|取得|获得|征得)"
    r"|得(?=等|待|请|有)|本单|本次|本轮|只接受|仅接受|只认|最终以|以(?=.{1,20}为准))"
)
_SIGNER = re.compile(
    r"(?P<names>[@\w.\-、]{1,64}?)"
    rf"(?:的|都|均|共同|已经?|现已|尚未|还没有?|未|没有?|不|给出|出具|作出|之前|再次|二次|{_METHOD}|明确|正式|一致|亲自|最终|刚才|刚刚?){{0,7}}"
    r"(?:签[字批核署名]|签过字|盖章|加盖公章|批准|批复|答复|回复|授权|同意|确认|复核|审核|审批|许可|认可|首肯|点头|放行|准许|核准)"
)
_NOT_SIGNER = re.compile(
    r"(?:批准|同意|决定|确认|审批|申请|文件|副本|换型|改动|写入|改板|报告|本次|方案|样品|限制|必须|允许|要求|"
    r"签署|授权|许可|接到|正式|明确|之后|以前|之前|再说|现在|当前|已经|尚未|没有|书面|口头|邮件|回信|盖章|公章|尚需|"
    r"好像|据说|可能|听说|转述|知道|表示|意思|只是|不|未|没|若|如|才|已|又|的|还|或|等|待|须|需|后|先|再|给)"
)


def _signatories(predicate):
    subject = re.sub(r"\s+", "", "".join(normalized_chunks(predicate)))
    subject = re.split(r"[,;。!:?]", subject, maxsplit=1)[0]
    # A paragraph bullet or an icon can precede the first requirement.
    # A leading @ is meaningful in the subject slot.
    subject = re.sub(r"^[^\w@]+(?=需|须|必须|先|待|等|请|再|还)", "", subject)
    # A gate may follow the target without punctuation, e.g. J1换型需等…
    operation = re.search(
        r"(?:换型|改板|改动|写入|另存|更换|替换)前?(?=须|需|要|请|等|待|必须)", subject
    )
    start = operation.end() if operation else 0
    while intro := _ASK.match(subject, start):
        start = intro.end()
    match = _SIGNER.match(subject, start)
    if not match:
        return []
    names = re.split(_JOIN, match["names"])
    if any(
        _NOT_SIGNER.search(n)
        or (
            not _ACTORS.fullmatch(n)
            and not re.fullmatch(r"@?[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9_.\-]{1,23}", n)
        )
        for n in names
    ):
        return []
    return names


def _stated_object(text, row, ref, parties):
    """Resolve the complete signatory clause rather than only the matched stamp."""
    prior = re.split(r"[,，。;；!！?？\n]", text[: row["start"]])[-1]
    rest = re.split(r"[,，。;；!！\n]", text[row["end"] :], maxsplit=1)[0]
    clause = re.sub(r"\s+", "", "".join(normalized_chunks(prior + row["text"] + rest)))
    component = rf"(?:{re.escape(ref)}|接口|连接器)" if ref else r"(?:接口|连接器)"
    change = (
        rf"(?:本次|此次|这次|这一|本轮|对|进行|执行|实施){{0,3}}"
        rf"(?:{_THIS_COPY})?(?:本次|此次|这次|进行|执行|实施)?"
        rf"(?:{component}的?)?{_THIS_CHANGE}(?:{component}|{_THIS_COPY})?"
    )
    signers = _JOIN.join(re.escape(name) for name in parties)
    signed = (
        rf"(?:我方|本人|我)?(?:已经?|现已|刚刚?|刚才)?(?:收到|取得|得到|获得|获|征得|经)?"
        rf"{signers}{_SIGNED}"
    )
    if re.fullmatch(rf"{signed}(?:{change})?", clause, re.IGNORECASE):
        return "本次操作"
    target = re.search(_ARTIFACT, clause)
    return target[0] if target else "未明确本次操作"


def _location(text, index, match):
    start, end = index[match.start()], index[match.end() - 1] + 1
    return {"start": start, "end": end, "text": text[start:end]}


def current_copy_request(text):
    """Require a positive, operative copy instruction for updating a deferral."""
    compact = re.sub(r"\s+", "", "".join(normalized_chunks(text)))
    if next(approval_holds(compact), None) is not None:
        return False
    masks = list(_QUESTION.finditer(compact))
    for match in _copy_orders(compact, masks):
        before = compact[: match.start()]
        if not match[0].startswith(("请", "可以", "只", "仅")) or re.search(
            r"(?:已(?:经)?(?:确认|批准|同意|授权|签字|放行)|现(?:在|已)?)[,。;!]*$", before
        ):
            return True
    return False


def _evidence_form(predicate, suffix):
    """An explicit form qualifies this sign-off, not another person's approval."""
    clause = re.split(r"[,;。!?]", "".join(normalized_chunks(predicate)), maxsplit=1)[0]
    subject = re.sub(r"\s+", "", clause)
    if re.search(r"盖章|加盖公章", subject):
        return "盖章"
    if "邮件" in subject or (
        re.search(r"(?:批准|许可|授权|确认|同意)$", subject)
        and re.match(r"\s*(?:电子)?邮件", suffix)
    ):
        return "邮件"
    if "书面" in subject or re.match(r"\s*[(（]书面[)）]", suffix):
        return "书面"
    return None


def _event(text, row, timing, ref=None, *, separate=False):
    """Keep the predicate and the proposed operation distinct, even across a full stop."""
    left, right = row["start"], row["end"]
    prefix = "" if separate else re.split(r"[,，。;；!！?？\n]", text[max(0, left - 80) : left])[-1]
    predicate = prefix + row["text"]
    actors = list(_ACTORS.finditer(predicate))
    actor = actors[-1][0] if actors else None
    # "收到客户的回复" names the author of the reply, whereas
    # "客户和主管" requires both parties. Never collapse the latter.
    parties = [actor] if actor else []
    for following, prior in pairwise(reversed(actors)):
        link = predicate[prior.end() : following.start()].strip()
        if link not in ("和", "与", "及", "以及", "、", "并", "还有"):
            break
        parties.insert(0, prior[0])
    if names := _signatories(predicate):
        parties, actor = names, names[-1]
    medium = _evidence_form(predicate, text[right : right + 10])
    # A document or a read-only analysis has no implied write destination.
    report = row.get("action") == "report"
    context = text[left : right + 96]
    action = re.search(_ARTIFACT, row["text"]) if report else _ACTIONS.search(context)
    if (
        not report
        and timing == "denied"
        and _DISAVOWED.fullmatch(re.sub(r"\s+", "", "".join(normalized_chunks(row["text"]))))
    ):
        action = re.search(rf"{_WRITE}|动板|更改|变更|[换改写]", row["text"])
    if not action and not report:
        action = _ACTIONS.search(prefix)
        if action:
            left -= len(prefix)
    target = re.search(_ARTIFACT, predicate)
    subject = target[0] if target else "本次操作"
    if (actor or medium) and timing == "stated":
        subject = _stated_object(text, row, ref, parties)
        if subject != "本次操作":
            # The actor has not signed off on the action mentioned later.
            context = predicate
            action = None
    operation = None
    if action:
        operation = {
            "start": left + action.start(),
            "end": left + action.end(),
            "text": action[0],
        }
    destinations = re.search(rf"{_COPY}|{_SOURCE}", context, re.IGNORECASE)
    return {
        **{k: row[k] for k in ("start", "end", "text")},
        "actor": actor,
        **({"medium": medium} if medium else {}),
        **({"actors": parties} if len(parties) > 1 else {}),
        "timing": timing,
        "negated": timing == "denied",
        "object": subject,
        "action": operation,
        "destination": (
            "analysis"
            if report
            else "unspecified"
            if not destinations
            else "copy"
            if re.fullmatch(_COPY, destinations[0])
            else "original"
        ),
    }


def approval_record(text, scope):
    """Versioned *interpretation*, also recomputed for pre-policy receipts.

    Neither an assertion of approval nor the absence of a restriction
    authorizes a particular candidate. Only the current plan can do so.
    """
    chunks = normalized_chunks(text)
    index = [i for i, part in enumerate(chunks) for char in part if not char.isspace()]
    compact = "".join(text_part for text_part in chunks if text_part)
    compact = re.sub(r"\s+", "", compact)
    events = []
    groups = list(signoff_groups(compact, index, text))
    split = set()
    ref = next((r["subject"] for r in scope.get("basis", ()) if r["action"] == "target"), None)
    for row in scope.get("basis", ()):
        if row["effect"] != "analysis_only":
            continue
        timing = "pending" if row["when"] == "after_confirmation" else "denied"
        if row["action"] == "report":
            timing = "analysis"
        elif re.search(r"未|没|无权|不批|不同意|无.*授权|拒绝|撤[销回]", row["text"]):
            timing = "denied"
        if timing == "pending":
            group = next(
                (
                    parts
                    for parts in groups
                    if parts[0]["start"] <= row["start"] and row["end"] <= parts[-1]["end"]
                ),
                None,
            )
            if group:
                # Multiple readers may have pointed to overlapping subspans.
                # Count each independent signed clause exactly once.
                for part in group:
                    if part["start"] not in split:
                        events.append(_event(text, part, timing, separate=True))
                        split.add(part["start"])
                continue
        events.append(_event(text, row, timing))
    for match in _APPROVED.finditer(compact):
        row = _location(text, index, match)
        if any(
            e["timing"] == "pending" and e["end"] <= row["start"] for e in events
        ) and not re.search(r"已|刚|现", match[0]):
            continue
        if re.search(
            rf"(?:未|没有?|不|{_DISCLAIMER}{_LOCAL}{{0,14}}|才|方可|才能|再)$",
            compact[: match.start()],
        ):
            continue
        if not any(e["start"] < row["end"] and row["start"] < e["end"] for e in events):
            events.append(_event(text, row, "stated", ref))
    events.sort(key=lambda e: (e["start"], e["end"]))
    locked = scope["user_locked"] or scope["file_locked"]
    holds = {e["timing"] for e in events} - {"stated"}
    edge = None
    if scope["clarifications"]:
        matches = list(_EDGE.finditer(compact))
        if len(matches) == 1:
            edge = _location(text, index, matches[0])
    if locked or holds - {"pending"}:
        state = "analysis"
    elif holds:
        state = "pending"
    elif scope["preview_only"]:
        state = "analysis"
    elif scope["clarifications"] or scope.get("coverage_gaps"):
        state = "clarify"
    else:
        state = "request"
    result = {"version": 1, "state": state, "events": events, "edge": edge}
    if checks := prerequisites(compact, index, text):
        result["prerequisites"] = checks
        for event in events:
            if event["timing"] not in ("pending", "denied") or re.search(_STAMP, event["text"]):
                continue
            for check in checks:
                if check["start"] <= event["start"] and event["end"] <= check["end"]:
                    # The customer can be the person trying the part without
                    # being the person required to grant write authority.
                    event["actor"] = None
                    event.pop("actors", None)
                    event.update(physical=True, object=check["requirement"])
                    break
    return result
