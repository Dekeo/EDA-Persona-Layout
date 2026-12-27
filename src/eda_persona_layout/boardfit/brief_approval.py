"""Read the approval predicate independently of the geometry it qualifies.

These are restrictions and quoted statements, never credentials. A statement
about a drawing is not evidence of consent to change the board. An actual
preview still requires a fresh comparison and explicit scope confirmation.
"""

import re
from bisect import bisect_left
from itertools import pairwise

from .brief_columns import decisions
from .brief_conditions import engineering_holds, prerequisites
from .brief_decisions import (
    CURRENT_TERM,
    FORM_DECISION,
    ORDER_RETAINED,
    POSITIVE_BALLOT,
    UNKNOWN_DECISION,
    UNKNOWN_STATUS,
    prior_decision,
    revoking_party,
)
from .brief_layout import normalized_chunks
from .brief_signoffs import NAMED_GATE, joint_reviews, signoff_groups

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
_TOUCH_BOARD = r"(?<!移)动板(?!子?[框边厚宽长面上孔层型])子?"
_REF = r"(?:[a-zA-Z]{1,6}\d{1,6}|接口|连接器)"
_SWAP = rf"(?:换型|替换|更换|换料|换件|换掉|换(?={_REF}))"
_WRITE = (
    rf"(?:写入|写盘|写回|落板|落盘|出板|{_TOUCH_BOARD}|修改|改动|改版|改板|改文件|保存|另存|"
    rf"生成|创建|新建|制作(?=(?:一份|一个|新的?|工程|待|评审|复核|的){{0,6}}(?:副本|拷贝))|"
    rf"{_SWAP}|实施|执行|动手|动项目|操作)"
)
_ARTIFACT = (
    r"(?:试算|比选|核对|评估|分析|仿真|报告|方案|选型|建议|图纸|效果图|开孔|尺寸|参数|数据|报价|样品|型号|"
    r"可行性|兼容性|检查|比对|测量|量测|预览|查看|查阅|读取|材料|资料)"
)
_SOURCE = r"(?:原件|原版|(?:源|旧|既有|原始?|原有)(?:工程|文件|项目|图纸|图|板|PCB))"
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
_MATERIAL = r"(?:图纸|示意图|截图|效果图|选型|评估|分析|报告|尺寸|参数|数据|报价|样品|试算|比选|可行性|兼容性)"
_DOCUMENT_OK = re.compile(
    rf"(?P<exclusive>(?:批准|授权|同意)(?:的)?(?:内容|范围)(?:为|是|:)(?:出|提供|做|生成|保存|导出)"
    rf"(?:一张|一份|一个)?(?:{_MATERIAL}|图(?=[,。;!?]|$))"
    rf"|{_MATERIAL}(?:结果|资料|文件)?(?:已经?|现已|正式)?"
    rf"(?:批准|批复|获批|通过|获准|签核|签批|确认(?:完成|无误|过了|了)?)"
    rf"|(?:{_ACTOR})?(?:已经?|现已|正式)?(?:批准|确认|批复|同意|授权|签字)(?:了|过)?"
    rf"(?:你|您|我|本轮|这轮|此轮|这次|进行|提供|比较|生成|开展|复核|审查|上述|这些|这张|这份|这个|一下|下){{0,4}}"
    rf"(?:{_MATERIAL}|查看|查阅|读取|检测|校对|测量|(?:对|在)新?{_COPY}(?:中|上)?(?:作|做|进行)?(?:检查|核验|试算|核对)))"
)
# An approval for a document can coexist with an independent, present
# instruction to write a copy. Neither overrides an explicit veto.
_FORM = r"(?:工单|(?:变更|修改|写入)?(?:申请|审批|审核)(?:单|表|书|栏))"
_REPORT_NOUN = (
    r"(?:一份|一个|一张|比较|对比|换型|评估|比对|逐项|比选|检查|修改|换料|分析|可行性|兼容性|技术|设计|"
    r"仿真|模拟|试算|选型|测量|量测|核对|评审|审批|审核){0,4}"
    rf"(?:报告|说明|建议|材料|比选表|结果|资料|对比表|清单|{_FORM})"
)
_OUTPUT = r"(?:创建|新建|另存|写入|生成|制作|提供|保存|提交|填写|填入|导出|出具|给出|出)"
_PART = r"(?:(?:给|为|对)(?:[A-Za-z]{1,6}\d{1,6}|接口|连接器)(?:进行|执行)?)?"
_COPY_ATTRIBUTE = r"(?:待(?:评审|复核|审核|审查|审)|送审)的"
_COPY_NOUN = rf"(?:一个|一份|全新|新的?|独立|合成|(?:原|旧)?工程|项目|的|改版|修改|{_COPY_ATTRIBUTE}){{0,6}}{_COPY}"
_AFTER_REPORT = rf"(?:{_OUTPUT}{_REPORT_NOUN},?(?:并且?|同时|然后|也要))?"
_PLEASE = r"(?<!申)请"
_COPY_DIRECTIVE = re.compile(
    rf"(?:允许|同意|许可|授权|准许|批准|确认|{_PLEASE}|现在可|现可|可以|现准|[只仅](?=在))"
    rf"(?:(?:按|依照|按照)(?:已|已经)?(?:批准|确认|授权)的?(?:范围|要求|方案))?"
    rf"{_AFTER_REPORT}"
    rf"(?:现在|本次|直接|仅|只|你|我|进行|执行|另行|在|于|对|新的?|独立|合成|工程|一份){{0,8}}"
    rf"{_COPY}(?:中|内|里|上|进行|执行|本次|的|直接|仅|只|请|允许|可以|可){{0,6}}{_PART}{_WRITE}"
    rf"|(?:允许|同意|许可|授权|准许|批准|{_PLEASE}|现在可|现可|可以){_AFTER_REPORT}"
    rf"(?:你|您|本次|现在|就|立即|直接|进行|执行){{0,4}}{_WRITE}"
    rf"(?:改版|换型|本次|这次|此次|后|为|并|另存|生成|创建){{0,3}}{_COPY_NOUN}"
)
_EDIT_OBJECT = rf"(?:{_COPY_NOUN}|(?:新|现有|当前)?(?:工程|项目|设计|电路板?|板子?|文件)(?:文件)?)"
_EDIT_PHRASE = rf"(?:{_WRITE}|(?:写|改|存|建|出){_EDIT_OBJECT})"
_QUESTION = re.compile(
    rf"(?P<exclusive>(?:能否|是否|可否|能不能|可不可以){_LOCAL}{{0,14}}?"
    rf"(?:{_COPY}|写入|写盘|改板|换型|另存|批准|授权){_LOCAL}{{0,12}}?(?:吗|呢|么)?[?？]"
    rf"|(?:已经?|获批|同意|批准|允许|可以|授权){_LOCAL}{{0,16}}?(?:{_EDIT_PHRASE}|{_COPY}|批准|授权)"
    rf"{_LOCAL}{{0,6}}?(?:吗|么|了没|没有)[?？]?"
    rf"|(?:是否|谁(?:能|来|可以|说)|能否|能不能|可否|可不可以){_LOCAL}{{0,18}}?"
    rf"(?:{_AUTHORITY}|写入|落盘|改板|保存|换型|换(?=$|[,;。!?])|另存|"
    rf"(?:创建|生成|编辑|修改|写|改){_EDIT_OBJECT}){_LOCAL}{{0,22}}[?？]?"
    rf"|(?:什么时候|何时|谁|哪里|怎么)(?:可以|才|已|会|将|能|可|有权|让|说){{0,3}}"
    rf"(?:{_STAMP}|{_WRITE}){_LOCAL}{{0,18}}"
    rf"|(?:{_STAMP}|{_COPY}|改板|换型|更换|写入|写盘|保存|改副本|权限)"
    rf"{_LOCAL}{{0,22}}?(?:了没(?:有)?|了吗|吗|么|呢|[?？]|,(?:可以|行|好|对|是)吗)(?:[?？])?)"
)
_HYPOTHESIS = re.compile(
    r"(?P<exclusive>(?:举例|举(?:一?个|个)?例子|比如|例如|示例|例句|示范|假设|假定|假如|打比方|如果有一天|原话示范|等我说)"
    rf"[^。!?]{{0,32}}?(?:允许|批准|同意|授权|放行|{_WRITE})[^。!?]{{0,16}}"
    rf"|(?:只|仅)?(?:供|用于)?(?:演示|示范)(?:如何|怎么|怎样)?{_EDIT_PHRASE}"
    rf"|(?:申请|审批|许可|授权)(?:改|写|做|填)(?:成|为)(?:已|已被|已经)?{_STAMP}的?(?:示例|样例|例句))"
)
# Quoted text is often the *object* of an instruction ("add this sentence
# to a report"), not an instruction to the editor. Keep the complete quote
# with its framing predicate, even across its own commas and full stops.
_QUOTED_ORDER = (
    rf"""[“‘「『"'][^”’」』"']{{0,64}}?(?:{_AUTHORITY}|{_WRITE})[^”’」』"']{{0,64}}[”’」』"']"""
)
# The normalization layer removes decoration around short field values.
# Only read a bare status as quoted when it is governed by a text job.
_FORM_VALUE = rf"(?:{_QUOTED_ORDER}|(?:现已|已经?)?(?:{_AUTHORITY}|通过))"
_TEXT_JOB = r"(?:翻译|解释|复述|改写|校对|润色|模拟|引用|引文|引述|范例|样例|示例)"
_TEXT_DESTINATION = rf"(?:报告|文档|备注|说明书?|手册|邮件|短信|消息|文本|模板|示例|{_FORM})"
_PRINTED = r"(?:(?:变更|审批|评审|签核|审核|申请|工单)(?:单|表单?|书|模板|样表)|工单|清单)"
_LABEL = r"(?:一[栏个项])?(?:标题|栏名|标签|字段名|选项名|表头|栏目名)"
_INSERT_IN_TEXT = (
    rf"(?:在|往|向)?(?:比较|分析|核对|评估|测试)?{_TEXT_DESTINATION}"
    r"(?:草稿|范本|中|里|内|上|末尾|最后|的){0,3}"
    r"(?:写着|写上|写入|填写|填入|补上|补充|加上|添加|插入|列出|附上|引用)"
    r"(?:这|以下|下面|一句|一段|一句话|的)?"
)
_MENTION = re.compile(
    rf"(?P<exclusive>(?:没有?|未|不曾|从没|从未)(?:明确|正式)?(?:说|表示|写|提出|发出|发|要求)(?:过|了)?[:]?{_QUOTED_ORDER}"
    rf"|(?:请|麻烦)(?:你|您)?(?:看一?看|检查|核对|确认|审阅)(?:这句|这段|一下)?{_QUOTED_ORDER}"
    rf"(?:这句|这段)?(?:话|内容|文字|表述)?(?:对不对|是否(?:准确|正确|有误|合适|恰当))"
    rf"|{_QUOTED_ORDER}(?:这几[个字]|这几个字)?(?:只|仅)?(?:是|为|属于|作为)"
    rf"(?:表格|表单|工单)?(?:里|上)?的?{_LABEL}"
    rf"|{_PRINTED}(?:里|内|上|中)?(?:列出|列有|印有|印着|印的|包含)了?{_QUOTED_ORDER}"
    rf"|(?:工单|申请|审批|评审)模板(?:上|里|中)?(?:写着|写明|印有|内容|示例)?:"
    rf"(?:允许|批准|同意|许可|准许|授权){_LOCAL}{{0,18}}?{_WRITE}"
    rf"|(?:{_TEXT_JOB}|{_INSERT_IN_TEXT}|不是(?:实际|执行|操作)?指令|仅供参考)[^。!?;]{{0,12}}[,。:]?{_QUOTED_ORDER}"
    rf"|{_INSERT_IN_TEXT}:?{_FORM_VALUE}"
    rf"|(?:{_TEXT_JOB}|{_INSERT_IN_TEXT})(?:以下|这|下面|一句|句|话|指令|意见|审批|的|文字|内容|命令){{0,5}}:"
    rf"{_LOCAL}{{0,20}}?(?:{_AUTHORITY}|{_EDIT_PHRASE}){_LOCAL}{{0,24}}"
    rf"|(?:别|不要|不能|不应|不得)把{_QUOTED_ORDER}(?:当|视|看|理解)"
    rf"|{_QUOTED_ORDER}(?:这句(?:话)?|这几个字)?(?:不是|并非)(?:本次|执行|写入|审批)?指令"
    rf"|{_QUOTED_ORDER}(?:这句|这话|这段|该句|的意思)?(?:话|内容|文字)?(?:,?(?:但|不过|其实))?"
    rf"(?:还|都|仅|只|并|是|为|属于|代表|不|能|用于|当作|视作|视为|我的){{1,6}}"
    rf"(?:一[句段个])?(?:示范|示例|例句|范例|引用|引述|演示|测试|假设|举例|错误|误传|玩笑|什么意思|授权|许可|批准)"
    # Inline markup is stripped from short field values such as “已批准”.
    rf"|(?:已经?|现已)?{_AUTHORITY}(?:这句(?:话)?|这几个字)?(?:(?:只是|仅是|仅为|仅作|只是作为)"
    rf"(?:引用|引述|例句|示范|示例|范例|文本|举例|演示|测试|假设)|(?:不是|并非)(?:审批|执行|写入|本次)?指令)"
    rf"|(?:引用|复述|显示|书写|翻译){_AUTHORITY}(?:{_WRITE})?(?:这几个字|这句话|字样)"
    rf"|(?:没有?|从未|未曾|不曾)说过?(?:我|本人)?{_AUTHORITY}(?:{_WRITE}|写板)?"
    rf"|{_QUOTED_ORDER}(?:这几|这[一二两三四五六七八九十]|几)个?字"
    rf"|(?:把|将|请把|请将){_FORM_VALUE}(?:附|加|写|记|收录|放|插入|复制|填|抄)"
    rf"(?:入|在|进|到|于)?{_TEXT_DESTINATION})"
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
        if m[0].endswith(("生成", "创建", "新建", "执行", "保存", "写入", "另存")) and re.match(
            rf"{_REPORT_NOUN}|(?:一份|一张|一个|比较|换型|评估|比对|逐项|比选){{0,3}}{_ARTIFACT}",
            tail,
        ):
            continue
        yield m


def _has_separate_request(compact, questions):
    excluded = [*questions, *_MENTION.finditer(compact), *_HYPOTHESIS.finditer(compact)]
    return any(_copy_orders(compact, excluded))


# An affirmative work order can be narrower than a permission to write a
# file. “新副本” describes the destination, not the creation of a new board.
OPERATIONS = {"new": "新板设计", "reuse": "保壳改版", "replace": "接口换型"}
_AUTH_CLAUSE = re.compile(r"(?P<wrong_operation>[^,;。!?，；！？\n]+)")
_PERMIT = re.compile(
    r"授权|授予|批准|准许|同意|获准|允许|许可|放行|确认(?:在|对|本次|可以|生成|新建)|"
    r"(?:仅|只)(?:限于?|准|可以?)|(?:现在|现|你|您)可以|"
    rf"{_PLEASE}(?:直接)?(?:在{_COPY_NOUN}[中里内上]?)?"
    rf"(?=新建|新设计|新画|生成新板|创建新板|换型|换料|更换|替换|换掉|改板|改版)"
)
_CREATE = re.compile(
    r"(?:新建|新做|新画|新设计|从零(?:开始)?(?:设计|做|画)|新(?:板|PCB|电路板)(?:设计|生成)|"
    r"(?:建立|设计|生成|创建|画|制作|做)(?:一[块个份张])?全?新的?(?:板|PCB|电路板|工程|项目))"
    rf"(?!{_COPY_NOUN})",
    re.IGNORECASE,
)
_EXCHANGE = re.compile(_SWAP)
_REVISE = re.compile(
    r"(?:保壳|原壳|现有板|原板|旧板)?(?:改板|改版|改造|升级)|"
    r"(?:修改|改动|编辑|更改|改)(?=(?:此|本|这个|新的?|独立|合成|现有|已有|旧|原){0,5}"
    r"(?:工程|项目|设计|板|PCB|副本|拷贝))|(?:副本|拷贝)(?:中|内|里|上|再|后再?)?(?:修改|改动|编辑|更改)|"
    r"(?:副本|拷贝)(?:中|内|里|上)?(?:调整|移动|挪动)[A-Z]{1,6}\d{1,6}|"
    r"[A-Z]{1,6}\d{1,6}沿板边(?:移动|调整|挪动)",
    re.IGNORECASE,
)

# An action can be the subject of a scope exclusion or the object of an
# application. In both cases 授权 names a right, not the act of granting it.
# Bind the reference and the destination to the verb in the same clause.
_STEP = (
    rf"(?:(?:在|对|于){_COPY_NOUN}[中内里上]?)?"
    rf"(?:保壳|(?:把|将)?{_REF})?(?:{_WRITE}|变更|换(?=成|为))"
    rf"(?:{_REF}|(?:本|该|这个)?{_EDIT_OBJECT})?"
    r"(?:(?:成|为)[A-Za-z0-9+./_-]{1,80})?"
)
_RIGHT = r"(?:授权|批准|许可|权限|权利)"
_STEP_STATUS = re.compile(
    rf"(?P<deny>{_STEP}(?:也|并)?不(?:在|属于)(?:本次|本单|这次|当前|原)?"
    rf"{_RIGHT}的?(?:范围(?:内|之内)?|之内)"
    rf"|(?:没有?|未|暂无|无)(?:获得|取得|拿到|得到|获)?{_STEP}的?{_RIGHT})"
    rf"|(?P<deferred>(?:申请(?:批准|允许|授权)?{_STEP}(?:的?{_RIGHT})?"
    rf"|(?:提交|递交|提出)了?{_STEP}的?申请(?:单|表|书)?)(?=$|[,;。!?]))"
)


def _operation_grants(compact):
    for clause in _AUTH_CLAUSE.finditer(compact):
        body = clause[0]
        permit = _PERMIT.search(body)
        if (
            not permit
            or _NON_OPERATIVE.search(body[: permit.start()])
            or re.search(_REVOKED, body)
            or _STEP_STATUS.search(body)
        ):
            continue
        targets = set()
        if _CREATE.search(body):
            targets.add("new")
        if _EXCHANGE.search(body):
            targets.add("replace")
        if _REVISE.search(body):
            # A general approval to edit a copy may accompany an exchange.
            targets.update(("reuse", "replace"))
        if targets:
            yield clause, targets


def incompatible_grants(compact, operation):
    """Only restrict an explicitly scoped grant, not a normal design request."""
    if operation is None:
        return
    if operation not in OPERATIONS:
        raise ValueError("请选择新板设计、保壳改版或接口换型。")
    mismatches = []
    compatible = False
    for clause, targets in _operation_grants(compact):
        if operation in targets:
            compatible = True
        else:
            mismatches.append(clause)
    for clause in mismatches:
        if not compatible or re.search(r"仅|只|限于|仅限|不含|不包括", clause[0]):
            yield clause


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
# “修改旧板” describes a revision. A restriction to one output file
# requires an actual file or project as its direct object.
_ORIGINAL_DESTINATION = (
    r"(?:原件|原版|真实工程|(?:原始?的?|原有|源|旧)(?:工程|项目|文件|板文件|PCB文件|图纸))"
)
_FILE_ACTION = r"(?:编辑|修改|改动|更改|改变|写入|写回|写|动|改|覆盖|删除|覆写)"
_JOINED_FILE_ACTION = rf"{_FILE_ACTION}(?:(?:和|与|及|以及|或|或者|、){_FILE_ACTION}){{0,4}}"
_FILE_DENY = r"(?:暂停|暂缓|不准|不要|禁止|不能|不可|无权|暂无|无|未获|未|没给|没有?|不许|不得|未获准|请勿|勿|不(?:授权|同意|批准|允许))"
_FILE_RIGHT = r"(?:权限?|许可|放行|授权|批准|准许)"
_FILE_BOUND = re.compile(
    rf"(?:我|你|请|暂时|目前|对|在|本次){{0,3}}(?:"
    rf"{_FILE_DENY}(?:{_FILE_RIGHT})?(?:{_JOINED_FILE_ACTION})?(?:对|在|给)?{_FILE}"
    rf"(?:的|的任何)?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|(?:并?不是|并非|没有?)(?:要求|让|叫|请)(?:你|您)?(?:去|实际|直接)?"
    rf"(?:{_FILE_ACTION}|更换|替换){_FILE}"
    rf"|只读(?:要求|限制|范围|规定)?(?:仅|只)?(?:限于|对|适用于|针对){_FILE}"
    rf"|{_FILE}的?(?:必须|应当|需要?|仅|明确|必须要|请|保持|设为|继续|仍|依旧|依然){{0,4}}"
    rf"(?:只读|(?:只|仅)(?:可|能|允许|供|限于?)?(?:读图|查看|阅读|读取|参考)"
    rf"|{_FILE_ACTION}{_FILE_RIGHT}(?:尚|仍|还|已经?)?(?:未(?:开放|开通|授予|分配|发放)|关闭|禁用)"
    rf"|(?:审批|审核|签批)?(?:未通过|不通过|不予批准|不予放行)"
    rf"|{_FILE_DENY}(?:{_FILE_RIGHT})?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|(?:{_FILE_ACTION})?(?:{_FILE_RIGHT}|申请)(?:已|已经|被|已被)?"
    rf"(?:拒绝|否决|驳回|退回|撤回|撤销|收回|过期|取消)))",
    re.IGNORECASE,
)
# A report's delivery settings or a later manufacturing release may have
# their own review. Recognize the complete subject and predicate. A
# conjunction, a dependency on that decision or another target invalidates
# this exception, even beside a separately authorized engineering copy.
_MANUFACTURING = r"(?:后续|正式|送厂)?(?:量产|投产|试产|批量生产|生产放行|生产|打样)"
_ORDER = r"(?:下|签发|提交)?(?:样品|样件|器件|物料)?(?:采购(?:单|订单|合同|申请)|购料单)"
_CALIBRATION = r"(?:量具|仪器|测量仪|测量装置|测试仪)(?:的)?校准"
_REVIEW_STATUS = (
    r"(?:仍|尚|还|暂时|需要?|要|须|将|再|另行|另外|单独|另作|待|等待?|未|尚未|没有?|留待|在|"
    r"稍后|晚点|过一?会儿?|等一?会儿?|后续){1,5}"
    rf"(?:{_ACTOR}(?:另行|另外|单独|重新|再)?)?"
    r"(?:明确|确定|确认|审批|签批|批准|获批|许可|授权|签字|放行|决定|定)(?:中)?"
)
_OTHER_REVIEW = re.compile(
    rf"(?:采购|{_ORDER}|{_MANUFACTURING}|(?:测试|技术)?报告)的?(?:审批|授权|写入许可|保存许可)"
    r"(?:状态|结果)?[:=](?:否|无|未批准|拒绝|待定|暂停)|"
    r"(?:(?:报告|文档|清单|说明书)的?(?:存放|导出|输出|保存|交付|发放)?"
    rf"(?:目录|路径|格式|版式|文件名|名称|标题|日期|时间)|(?:是否)?{_MANUFACTURING}|{_ORDER}|"
    rf"(?:分析|评估|试验|测试)报告的?(?:目录|路径|格式|版式|文件名)|"
    rf"(?:技术|分析|比较|测试|试验|安装|评估|检查|量测|审查)?报告){_REVIEW_STATUS}"
    rf"|(?:文件|技术|工艺|设计)?(?:评审|复核|审核|审查|审批)(?:通过|完成|合格)(?:之|以)?后"
    rf"(?:方可|才(?:允许|可以?|准许?|能)){_MANUFACTURING}"
    r"|(?:交付|提交|采购)申请的?(?:备注|意见)(?:写着|说明|记录)(?:否决|拒绝|暂缓)"
    r"(?:测试|技术|分析|评估)?(?:报告|清单|报价)(?:的?提议)?"
    rf"|(?:尚未|没有?|未|暂不)(?:许可|批准|放行|授权){_MANUFACTURING}"
    rf"|{_MANUFACTURING}(?:审批|签批|放行|许可|授权)(?:状态|结果|意见)?{UNKNOWN_STATUS}"
    rf"|(?:{_MANUFACTURING}|{_CALIBRATION})(?:授权|许可|批准)"
    rf"(?:(?:有效期限?|期限)?(?:现已|已经?)(?:超期|过期|到期|届满|结束|失效)|"
    rf"(?:有效期|期限)?(?:截至|截止至?|到|至)(?:昨日|昨天|上周|上个?月))"
    rf"|{_MANUFACTURING}(?:审批|放行|签批)(?:以后|之后|稍后|晚点)再(?:说|议|定|审批|决定|确认)"
)
_ASSESSMENT = re.compile(
    rf"(?P<exclusive>(?:技术|工程)?(?:方案|评估|仿真|试算|分析|可行性|兼容性)(?:结论|结果)?"
    rf"(?::|为|是)?(?:{_ACTOR})?(?:已经?|现已)?(?:同意|认可|批准|通过|可行的?|可以?(?:更换|替换|换型|改动|修改))"
    rf"|(?:{_ACTOR})?(?:已经?|现已)?(?:同意|认可|批准)(?:了|进行)?(?:技术)?"
    rf"(?:方案|评估|仿真|试算|分析|报告|可行性|兼容性)"
    rf"|(?:请|麻烦)(?:你|您)?(?:审批|审核|审阅|复核)(?:技术|设计|分析|评估){{0,2}}(?:报告|方案|清单))"
)
_MANUFACTURING_RELEASE = re.compile(
    rf"(?P<exclusive>(?:{_ACTOR})?(?:已经?|现已)?(?:批准|放行|同意|授权){_MANUFACTURING}"
    rf"|{_MANUFACTURING}(?:审批|申请|签批)?(?:已经?|现已)?(?:通过|获准|获批|放行))"
)
_AND = r"(?:或|或者|和|及|以及|与|、)"
_COMBINED = rf"(?:{_FILE}{_AND}(?:新的?)?(?:工程|项目)?{_COPY}|{_COPY}{_AND}{_FILE})"
_COPY_VETO = re.compile(
    rf"(?P<deny>{_FILE_DENY}(?:{_FILE_RIGHT}|对|在|给|做|进行|{_FILE_ACTION}){{0,5}}{_COMBINED}"
    rf"(?:的|均|都|一律)?(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?"
    rf"|{_COMBINED}(?:均|都|一律)?(?:只读|{_FILE_DENY}(?:{_FILE_ACTION})?(?:{_FILE_RIGHT})?)"
    rf"|{_FILE_DENY}(?:{_FILE_ACTION}|在|对){{1,3}}{_FILE}(?:以及|及|或|和|与|、)(?:另存|保存|写副本|创建副本)"
    rf"|{_COPY}(?:同样|也|亦)(?:不行|不可|不能|不准|没有?|一样|如此|暂停|暂缓)(?:{_FILE_ACTION}|{_FILE_RIGHT})?(?=$|[,;。!?])"
    rf"|{_COPY}(?:也?不例外|亦然|同样)(?=$|[,;。!?]))"
    rf"|(?P<exclusive>(?:仅|只)(?:许|准|允许|限于?|批准|同意|授权)(?:对|在)?"
    rf"(?:{_COMBINED}(?:的|做|作|进行)?(?:检查|查看|分析|评估|试算)"
    rf"|(?:直接)?{_FILE_ACTION}{_ORIGINAL_DESTINATION}(?=$|[,;。!?])))",
    re.IGNORECASE,
)


def source_only(compact, match):
    """A whole local clause must narrow the veto to the original alone."""
    left = re.split(r"[,;。!?:]", compact[: match.start()])[-1]
    right = re.split(r"[,;。!?:]", compact[match.end() :], maxsplit=1)[0]
    clause = left + match[0] + right
    if _ORIGINAL_LIMIT.fullmatch(clause):
        return True
    if CURRENT_TERM.fullmatch(clause):
        return _has_separate_request(compact, list(_QUESTION.finditer(compact)))
    if match.lastgroup == "deferred":
        # A review *of the resulting copy* is not a prerequisite to
        # generating it. Require the adjective within the request itself.
        if (
            re.fullmatch(r"待(?:评审|复核|审核|审查|审)", match[0])
            and re.fullmatch(
                rf"的(?:改版|修改|工程|项目|的){{0,3}}{_COPY}(?:供(?:检查|复核|评审))?", right
            )
            and any(
                order.start() < match.start() and match.end() < order.end()
                for order in _copy_orders(compact, list(_QUESTION.finditer(compact)))
            )
        ):
            return True
        if any(
            complete and gate.start() <= match.start() and match.end() <= gate.end()
            for gate, _, complete in joint_reviews(compact)
        ):
            return _has_separate_request(compact, list(_QUESTION.finditer(compact)))
    # A complete source-file limitation can coexist with an independently
    # requested new board. Never lift a shared original-and-copy restriction.
    local = _FILE_BOUND.fullmatch(clause) or _OTHER_REVIEW.fullmatch(clause)
    if local and any("new" in targets for _, targets in _operation_grants(compact)):
        return True
    if not (local or prior_decision(compact, match)):
        return False
    return _has_separate_request(compact, list(_QUESTION.finditer(compact)))


# A sign-off is a process. An outstanding signature, a form in transit or
# the absence of a decision are independent of an imperative much later on.
# Keep status and subject in the same bounded clause. Don't treat any
# outstanding delivery (e.g. an unrelated quotation) as a missing permit.
_RECORD = (
    r"(?:审批单?|批准(?:书|函)|批复|申请(?:单|表)?|变更单|授权(?:书|函)?|同意书|放行单|"
    r"许可(?:证|书)?|(?:确认|审核|签核|审批|评审)(?:意见|结果|记录|函|书|单|表)|签字栏?|会签|签章)"
)
_SIGN = r"(?:签(?:过|好|完|了|齐|上)?(?:字|名|章|署)|签(?:好|完|齐|批|核)|会签|盖章|审批完|批完)"
_STATUS = r"(?:尚|还|仍然?|仍旧|目前|现在|暂时|一直|并|都|又|也){0,3}"
_ABSENT = r"(?:没有?|未|不曾|尚无|暂无)"
_SEND = r"(?:发|送|传|回|寄|交|送达|交付|给|下发|签发|签收|收|发布|发放|下达|授予|分配|开放|开通|签署)(?:给|到|出|回|来|齐|达|布|放|还|完|了){0,3}"
_DECISION = r"(?:敲定|定稿|定案|拍板|定下来|最终确定|确定下来|做出决定|作出决定)"

# The effective time can differ from the time of the decision. A date of
# delivery, a quotation's expiry and a component's service life do not
# establish an effective date for a write.
_AUTH_DOC = rf"(?:{_RECORD}|{_STAMP}|变更请求|审签|审批链|签批|准许|权限|决定|批示|放行指令|工单|[本此该这]单)"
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
    rf"|{_AUTH_DOC}(?:将于|将|在|从|要到|到|于|自)?{_FUTURE}(?:起|才|开始|正式){{0,3}}(?:生效|启用|可用|[才起]有效)"
    rf"|(?:届时|到时候|到时)(?:方可|才可|再|就|可|允许|在|新|副本|里|内|中|上|可以){{0,8}}{_WRITE}"
    rf"|(?:签名|签字|签核|确认|复核|审批|审)(?:一下|完毕|完|确认|也|都|通过|同意|了|之后|后){{1,4}}"
    rf"(?:再说|才(?:能|行|允许)|再(?:改|换|写|动|执行))"
    rf"|(?:等待?|待|先|须){_LOCAL}{{0,14}}?(?:验收|审完|审结|执行指令|操作指令|执行命令|写入指令)"
    rf"|{_RECORD}(?:下发|发放|生效|启用)(?:以|之)?[前后])"
)
_REVOKED = r"(?:失效|到期|过期|超期|撤回|撤销|撤了|收回|取消|作废|中止|暂停|冻结|不再(?:有效|生效|适用|算数)|退回|无效|关闭)"
_EXPIRED = re.compile(
    rf"(?P<deny>{_AUTH_DOC}"
    rf"(?:的|文件|函|书|单|通知|现|已|经|被|现已|刚|刚刚|昨天|今天|现在|目前|已经|为|处于|也|正式|于|昨日|昨天|上周|昨晚|今天|刚才){{0,7}}"
    rf"{_REVOKED}"
    rf"|(?:批准|批准了|同意|允许|授权|放行|准许){_LOCAL}{{0,16}}?"
    rf"(?:的决定|的申请|的许可|的授权|的批复|[,;。](?:但|不过)?(?:现|现在|目前|本次|这次|此次))"
    rf"(?:已|经|刚|被|今天|今日|昨天|正式|也){{0,4}}(?:{_REVOKED}|不行(?=$|[,;。!?]))"
    rf"|(?:撤了|撤掉|撤消|撤回|撤销|作废|收回|拒签|退回|冻结|中止)(?:刚才|之前|此前|本次|这次|上一?次|先前|了|的){{0,4}}{_AUTH_DOC}"
    rf"|(?:不赞成|反对|拒绝|不同意)(?:在|对|进行|上|的|中|新|里|副本|执行|本次){{0,7}}(?:{_WRITE}|[改写]新?{_COPY})"
    rf"|(?:暂无|无|没有?|未获|尚缺)(?:文件|工程|本次)?(?:编辑|改写|修改|改|写)(?:权限?|许可|授权)"
    rf"|(?:审批|审批单|审核|评审|复核|签批|审签|签核|申请){_STATUS}(?:没有?|未)过"
    rf"|(?:暂停|暂缓|停止|先别)(?:本次|此项|新的?|副本|中|在|的|工程|本轮){{0,6}}{_WRITE}"
    rf"|(?:不许|不可|不得|不能|禁止|暂缓|暂停)(?:实际|正式|立即)?(?:开工|动工)"
    rf"|(?:即使|即便|哪怕|就算){_LOCAL}{{0,10}}?{_STAMP}(?:过|了)?,?(?:也)?(?:先|暂时)?(?:放着|搁置|暂缓|不做)"
    rf"|(?:未|不)(?:涉及|包含|含|批准|授权)(?:做|对|允许|实际|任何|工程|文件){{0,4}}(?:写入|改动|修改|换型|更改))"
    rf"|(?P<deferred>(?:还差|尚缺|还缺|差)(?:最后|一|二|道|个|次|份|正式|的|书面){{0,6}}"
    rf"(?:{_ACTOR}的?)?(?:许可|授权|批示|批复)"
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
# Read the dependency and its consequence together. Conditions on placement
# preferences do not have an approval or a file operation as the consequence.
_CONSEQUENCE = (
    rf"(?:才(?:能|可(?:以)?|允许|准|同意|批准)|方可|就(?:可以|能|可|允许)|再)"
    rf"(?:在{_COPY_NOUN}[上中内里]?)?(?:{_EDIT_PHRASE}|动手)"
)
_CONDITIONAL_EDIT = re.compile(
    rf"(?P<deferred>(?:如果|假如|若(?:是)?|当|只要|只有|仅当|除非|前提是|条件是)"
    rf"{_LOCAL}{{1,36}}?(?=,?(?:我|你|您)?{_CONSEQUENCE})"
    rf"|(?:有|收到|拿到|获得|取得|提供|提交|出示|发给?|签发)(?:了|正式|书面|有效|本次|的){{0,3}}"
    rf"(?:{_RECORD}|工单号?|批件)(?:之|以)?后?,?{_CONSEQUENCE})"
)
_PRECONDITION = re.compile(
    rf"(?P<deferred>(?:以(?!后)|等待?|待|听){_LOCAL}{{0,15}}?{_START}"
    rf"(?:为准|为前提|才(?:可|能)|之后|以后|后|再|(?=[,;。!?]|$))"
    rf"|(?:仅在|只有|仅当|当|待到?)(?:{_ACTOR})?(?:收到|给出|发出|下达){_LOCAL}{{0,18}}?(?:指示|指令|答复|回复)(?:之后|以后|后|时)"
    rf"|(?:审批|审核|签核|批准|授权)(?:状态|结果)(?:变成|变为|更新为|改为|显示为?)(?:已)?(?:通过|有效|批准|允许|同意)(?:之后|以后|后|时)"
    rf"|(?:申请|请求|请(?:你|您|{_ACTOR})?)(?:予以|正式|明确)?(?:批准|授权|审批|准许|签批)"
    rf"(?:本次|这次|进行|在|对|新的?|独立|合成|工程|{_COPY}|中|内|里|上){{0,8}}"
    rf"(?:{_WRITE}|{_CREATE.pattern})"
    rf"|(?:审批|审阅|审核|复核)(?:技术|设计|分析|评估){{0,2}}(?:报告|方案|清单)"
    rf"(?:通过|完成|结束)?(?:之|以)?后(?=才|再|方|[,;。!?])"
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
# Prospective replies describe what a *later* approval would have to
# say. Do not let "可以执行" inside that reply count as a present grant.
_MESSAGE = r"(?:(?:下(?:一)?[封条次份]|另(?:一)?[封条份])?(?:电子邮件|邮件|回信|短信|消息|通知|回复|答复|指令))"
_DELIVERY_GATE = re.compile(
    rf"(?P<deferred>(?:(?:当且)?仅当|只有当|仅在|如果|一旦|除非|等到?|等待|等待至|待)"
    rf"{_LOCAL}{{0,20}}?(?:{_MESSAGE}|{_STAMP})"
    rf"(?:了|中|明确|说|回|给|我|你|可以|允许|同意|批准|确认|收到|到达?|送达|发出|{_WRITE}){{0,6}}"
    r"(?:之前|之后|以后|前|后|时|(?=[,;。!?]|$)|(?=才|再|方可))"
    rf"|(?:{_AUTH_DOC}|{_MESSAGE})(?:发|交|送|转|传)(?:送|出|给|到|达|交|来|回|你|我|了){{0,5}}"
    r"(?:[之以]?[前后]|才|再))"
)
# In topic-first negatives the board verb is the object of the refusal.
# A following clause with its own real geometry operation is not covered.
WITHHELD_ACTION = re.compile(
    rf"(?P<deny>{_WRITE}(?:新的?)?(?:工程|项目)?(?:文件|{_COPY})?"
    rf"(?:这(?:件事|一步|一项|个操作)|这事|一事|的?操作)?"
    rf"(?:{_ACTOR})?{_STATUS}(?:没有?|未|不|拒绝)(?:曾经?|明确|正式|表示)?"
    rf"(?:允许|准许?|授权|批准|同意|答应|许可|放行|确认))"
)
_WITHHELD_RIGHT = re.compile(
    rf"(?P<deny>(?:无法|不能|不可|没法|未能)(?:替|代表)(?:{_ACTOR}){_STAMP}"
    rf"|(?:{_EDIT_PHRASE})?权限?(?:并|也)?不在(?:{_ACTOR})(?:这边|这里|手上|手中|那边|那里)"
    rf"|(?:不再?|未|没有?|拒绝)(?:予以|曾经?|曾|明确|正式)?"
    rf"(?:授予|给予?|赋予|提供|发放|下发|签发|开通|开放|交给)(?:过|了|你们?|您|我|任何人){{0,3}}"
    rf"(?:本次|这次|任何|新|工程|副本|文件|在|中|上|的|{_WRITE}){{0,6}}"
    rf"(?:编辑|写)?(?:权限?|授权|许可|批准))"
)
_OUTSIDE_SCOPE = re.compile(
    rf"(?P<deny>(?:上(?:一)?(?:句|条|段)|这(?:一)?句|前(?:一)?句)(?:话|消息|指令|授权|许可|内容)?"
    rf"(?:现|已|刚|经|被){{0,3}}{_REVOKED}"
    rf"|(?:撤[回销]|取消|收回|忽略|无视|作废)(?:了|全部|所有|之前|此前|早先|刚才|刚刚|这次|本次|我|给|你|授予|的|{_WRITE}){{0,8}}{_AUTH_DOC}"
    rf"|(?:{_STAMP}|许可|授权|签批)(?:了|的|是|只|仅|对|限于|针对|适用于|适用|给){{1,5}}"
    rf"(?:上(?:一|个|一个|一份)?|前(?:一|一个)?|旧|(?:上周|昨天|昨日|之前|先前)的?)"
    rf"(?:版|单|工单|工程|方案|任务|项目|申请)"
    rf"|(?:本次|本单|这次|此次|{_WRITE}|改动|新?副本)(?:换型|操作|也|并)?不在(?:本次|当前|本单|原)?"
    rf"(?:(?:批准|授权|许可)的?(?:范围|之内)|范围内)"
    rf"|{_AUTH_DOC}{_STATUS}(?:并不存在|不存在|不成立)"
    rf"|(?:{_WRITE}|申请|请求)(?:曾|已|经|被|遭|到|了){{0,5}}(?:否决|驳回|拒绝)"
    rf"|(?:未|没有?|不曾)(?:允许|同意|授权|批准|许可)(?:你|您|我|任何人)?(?:动手|{_TOUCH_BOARD}|改板|修改|写入|保存|换型))"
)
_NEW_GRANT = re.compile(
    r"(?:^|[,;。!?])(?:我|本人|我方)?(?:现已|已经?|现在|正式){1,3}(?:批准|授权|同意)"
    r"(?:本单|本次|本轮|此次)(?:改版|换型|修改|更换)(?=$|[,;。!?])"
)
_REPORT_OBJECT = (
    r"(?:读图|阅读|看图|看一下|看看|比比看|验证|对比项|备选项?|候选项?|对照表|"
    r"对比表|结果|分析|评估|建议|报告|材料|文档|图纸|尺寸|参数|报价|换型方案)"
)
_DISPOSITION = r"(?:另存|保存|写入|生成|复制|导出|输出|存档|存|写)(?:成|到|为)?"
_DIRECTIVE = rf"(?:{_PLEASE}|允许|同意|授权|批准|准许|可以)(?:你|您)?"
_DOCUMENT_OUTPUT = re.compile(
    rf"(?P<exclusive>{_DIRECTIVE}"
    rf"(?:把|将){_REPORT_NOUN}{_DISPOSITION}(?:{_COPY_NOUN})?"
    rf"|(?:请|允许|同意|授权|批准|准许)"
    rf"(?:(?:将|把)(?:审批|审核|评估|分析)(?:意见|结论|结果))?"
    rf"(?:你|在|对|新的?|合成|独立|工程|副本|拷贝|中|内|里|上){{0,8}}{_PART}{_OUTPUT}{_REPORT_NOUN})"
)
# A plain result can mean the requested design. Do not infer an edit from
# saving an assessment, copying text into a project, or a question.
_SAVE_RESULT = re.compile(
    rf"{_DIRECTIVE}(?:把|将)(?P<design>设计|修改|换型|换料)?结果"
    rf"(?:另存|保存|存)(?:成|为)?{_COPY_NOUN}(?=$|[,;。!])"
)
_REPORT_CONTEXT = re.compile(
    r"报告|材料|说明|建议|比选|对比|比较|试算|评估|分析|仿真|测量|预览|审批结果|检查|核查|报价|清单"
)
_ONLY = r"(?:仅仅?|只(?:不过)?)(?:是|能|已|已经)?"
# Explicit limits on what may be saved still apply in the presence of a
# separate request to make a board. The destination need not be a project.
_DOCUMENT_ONLY = re.compile(
    rf"(?P<exclusive>{_ONLY}(?:批准|准许|准|许|限于?|许可|授权|要求|同意|允许|让|请|需|可|要)?"
    rf"(?:你|您)?(?:把|将)(?!(?:设计|修改|换型|换料)?结果(?:另存|保存|存))"
    rf"{_REPORT_NOUN}{_DISPOSITION}(?:{_COPY_NOUN})?)"
)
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
    rf"(?P<exclusive>{_ONLY}(?:准许|批准|准|允许|授权|要求|同意|让)?(?:你|您)?"
    rf"(?:(?:把|将){_REPORT_NOUN}(?:写成|写为|保存为|列入|写入){_REPORT_NOUN}"
    rf"|(?:在|于){_REPORT_NOUN}(?:内|中|里)?(?:写下?|记录|列出|提供|写入){_REPORT_NOUN})"
    rf"|(?:保留|保存|标记)(?:为|成|在)未执行(?:的)?(?:建议|状态|方案)"
    rf"|{_ONLY}(?:准许|批|批准|准|允许|授权|要求|想|让|同意|限于?|要|需|须|需要|请|为|确认)"
    rf"(?:先|你|您|我|帮忙|帮我|出具?|做|给出?|列出?|一下|进行|提供|了|查看|是|一份|个){{0,6}}{_REPORT_OBJECT}"
    rf"|(?:同意|许可|批准|授权)(?:的|范围)?[:=]?(?:仅|只)(?:为|是|在|限于?)(?:{_REPORT_OBJECT}|{_ARTIFACT})"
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
    rf"{_PART}(?:{_WRITE}|更改|变更|(?:换|改|写)(?=$|[,;。!?]|[A-Za-z]+\d|板子?|件|接口|文件|{_FILE}|新?{_COPY})))"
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
    rf"|(?:收回|撤回|撤销|取消|否决|拒绝|驳回)(?:了|此前|之前|昨日|昨天|上次|发出|给出|申请|请求|的|这次|本次|你的?|我的?){{0,6}}"
    rf"(?:(?:在|于|对)?{_COPY_NOUN}[上中里内]?(?:进行|执行|实施)?)?"
    rf"(?:{_WRITE}|写副本|权限|许可|授权|同意|批准)(?:的?(?:许可|授权|批准|权限|申请|请求))?"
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
    rf"|{_ONLY}(?:限于?|允许|授权|同意|批准|准许)?(?:进行|负责)?(?:审批|审核|审阅|复核|核对|确认|签批)"
    rf"(?:技术|设计|检查|可行性|分析|兼容性|量产|生产|换型){{0,3}}(?:{_ARTIFACT}|清单|流程)"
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
    rf"|(?:授权|许可|批准|权限)(?:范围|内容)?(?:并|仍)?不(?:含|允许|支持|涵盖|包括|包含|涉及|适用){_LOCAL}{{0,8}}?(?:{_WRITE}|变更)"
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
    rf"|(?P<exclusive>(?:{_ONLY}|仅限|只允许)(?:签字)?(?:批准|同意|确认|授权|准许|允许|许可)"
    rf"(?:的|是|了|过|做|进行|出具|给出|生成|审核|对|本次|这次|针对|给我|事前|技术|展示|CAD|在新?副本[中里内]?|{_ARTIFACT}){{0,6}}{_ARTIFACT}"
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
    # 只有 can introduce either a prerequisite or the sole approved object.
    # Require a completed predicate at the very end of the statement.
    if re.fullmatch(
        r"只有(?:本次|这次|此次|本轮)(?:[A-Za-z]{1,6}\d{1,6}|接口)?"
        r"(?:换型|更换|替换|改版|改板)(?:已经?|现已)(?:获准|获批)",
        match[0],
    ) and re.fullmatch(r"[。!]*", after):
        return True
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


def _restrictions(compact, other=()):
    yield from engineering_holds(compact)
    votes = list(POSITIVE_BALLOT.finditer(compact)) if "不同意" in compact else []
    readers = (
        FORM_DECISION,
        _STEP_STATUS,
        _CONDITIONAL_EDIT,
        _DELIVERY_GATE,
        WITHHELD_ACTION,
        _WITHHELD_RIGHT,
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
        _DOCUMENT_ONLY,
        _DISAVOWED,
        _MENTION,
        _COPY_VETO,
    )
    for match in (m for reader in readers for m in reader.finditer(compact)):
        if match.re is FORM_DECISION and match.span() in other:
            continue
        if match[0].endswith("不同意") and any(
            v.start() <= match.start() and v.start("answers") < match.end() <= v.end()
            for v in votes
        ):
            continue
        before = compact[: match.start()]
        if match.lastgroup == "deferred":
            # The subject of 允许移动 is a component in a movement limit.
            # A permission by a person or a trailing condition still defers.
            if _MOVEMENT_LIMIT.match(compact, match.start()):
                continue
            # 已申请 completes a filing. It says nothing about its result.
            if waived(before, match[0]) or (
                match.re is not _STEP_STATUS and _FINISHED.search(before)
            ):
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


def _saves_design(compact, start):
    save = _SAVE_RESULT.match(compact, start)
    before = compact[:start]
    return (
        save
        and not _NON_OPERATIVE.search(before)
        and (save["design"] or not _REPORT_CONTEXT.search(before))
    )


def approval_holds(compact):
    """Yield compact predicate spans, with no punctuation stripped or fabricated."""
    other = set()
    for vote, veto in decisions(compact):
        if veto:
            yield veto
        elif vote.other:
            other.add(vote.other)
    end = -1
    for match in sorted(_restrictions(compact, other), key=lambda m: (m.start(), -m.end())):
        if match.end() > end:
            yield match
            end = match.end()
    questions = list(_QUESTION.finditer(compact))
    if not _has_separate_request(compact, questions):
        yield from (q for q in questions if not _position_inquiry(compact, q))
        if not any("new" in targets for _, targets in _operation_grants(compact)):
            for output in _DOCUMENT_OUTPUT.finditer(compact):
                if _saves_design(compact, output.start()):
                    continue
                yield output
            for document in _DOCUMENT_OK.finditer(compact):
                if not re.match(r"(?:之|以)?[前后]", compact[document.end() :]):
                    yield document
        # An affirmative decision about production or a feasibility finding
        # alone cannot serve as a request to edit a board. If another veto
        # already governs, retain its amendment conditions unchanged.
        if end == -1 and not any(_operation_grants(compact)):
            for clause in _AUTH_CLAUSE.finditer(compact):
                for decision in (_ASSESSMENT, _MANUFACTURING_RELEASE):
                    if limited := decision.fullmatch(compact, *clause.span()):
                        yield limited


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
    r"|得(?=等|待|请|有)|本单|本次|本轮|只接受|仅接受|只认|最终以|以(?=.{1,20}为准)"
    r"|(?:当且)?仅当|只有当|仅在|当)"
)
_SIGNER = re.compile(
    r"(?P<names>[@\w.\-、]{1,64}?)"
    rf"(?:的|都|均|共同|已经?|现已|尚未|还没有?|未|没有?|不|给出|出具|作出|之前|再次|二次|{_METHOD}|明确|正式|一致|亲自|最终|刚才|刚刚?){{0,7}}"
    r"(?:签[字批核署名]|签过字|盖章|加盖公章|批准|批复|答复|回复|授权|同意|确认|复核|审核|审批|许可|认可|首肯|点头|放行|准许|核准)"
)
_NOT_SIGNER = re.compile(
    r"(?:是否|与否|能否|有没有|工单|批准|同意|决定|确认|审批|申请|文件|副本|换型|改动|写入|改板|报告|本次|方案|样品|限制|必须|允许|要求|"
    r"签署|授权|许可|接到|正式|明确|之后|以前|之前|再说|现在|当前|已经|尚未|没有|书面|口头|邮件|回信|盖章|公章|尚需|"
    r"这件事|这事|动板|好像|据说|可能|听说|转述|知道|表示|意思|只是|只|仅|不|未|没|若|如|才|已|又|的|还|或|等|待|须|需|后|先|再|给)"
)


def _signatories(predicate):
    subject = re.sub(r"\s+", "", "".join(normalized_chunks(predicate)))
    subject = re.split(r"[,;。!:?]", subject, maxsplit=1)[0]
    # A paragraph bullet or an icon can precede the first requirement.
    # A leading @ is meaningful in the subject slot.
    subject = re.sub(r"^[^\w@]+(?=需|须|必须|先|待|等|请|再|还)", "", subject)
    # In a topic-first construction, the topic is not the signer.
    subject = re.sub(rf"^{_WRITE}(?:这件事|这事|这个操作|这一步)", "", subject)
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
    return _party_names(match["names"])


def _party_names(literal):
    names = re.split(_JOIN, literal)
    if any(
        _NOT_SIGNER.search(n)
        or n in ("技术", "生产", "量产", "评估")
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


def declared_operation(brief, operation):
    """Describe the operation actually named, without inferring a credential."""
    for clause, targets in _operation_grants(brief.compact):
        if operation not in targets:
            continue
        row = _location(brief.text, brief.index, clause)
        event = _event(brief.text, row, "stated")
        if event["actor"] not in (None, "我", "我方", "本人") or event.get("medium"):
            continue
        pattern = {"new": _CREATE, "reuse": _REVISE, "replace": _EXCHANGE}[operation]
        action = pattern.search(brief.compact, clause.start(), clause.end())
        if action:
            event.update(
                object=OPERATIONS[operation],
                action=_location(brief.text, brief.index, action),
                destination="copy" if re.search(_COPY, clause[0]) else operation,
            )
            return event


def current_copy_request(text):
    """Require a positive, operative copy instruction for updating a deferral."""
    from .port_brief import preview_only

    compact = re.sub(r"\s+", "", "".join(normalized_chunks(text)))
    if preview_only(text, operation="replace"):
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
    if timing == "denied" and (
        holder := revoking_party(re.sub(r"\s+", "", "".join(normalized_chunks(row["text"]))))
    ):
        actor, parties = holder, [holder]
    medium = _evidence_form(predicate, text[right : right + 10])
    # A document or a read-only analysis has no implied write destination.
    report = row.get("action") == "report"
    context = text[left : right + 96]
    action = re.search(_ARTIFACT, row["text"]) if report else _ACTIONS.search(context)
    # The action inside a requested reply can differ from the physical
    # operation it would release, e.g. “回复可执行时，才更换”.
    if (
        timing == "pending"
        and _DELIVERY_GATE.search(row["text"])
        and (governed := _ACTIONS.search(context, right - left))
    ):
        action = governed
    if (
        not report
        and timing == "denied"
        and _DISAVOWED.fullmatch(re.sub(r"\s+", "", "".join(normalized_chunks(row["text"]))))
    ):
        action = re.search(rf"{_WRITE}|更改|变更|[换改写]", row["text"])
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
    if timing == "denied" and re.search(rf"{_COPY}的?\s*$", prefix):
        # The destination in “副本的写入许可” comes before the predicate.
        context = predicate
    destinations = re.search(
        rf"{_COPY}|{_SOURCE}(?!的?(?:新|独立)?{_COPY})", context, re.IGNORECASE
    )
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


def _context(text, index, compact, events):
    """Explain the object of a decision separately from the saved approval.

    These annotations are for review. They must never be treated as grants,
    or change the signed interpretation of an archived receipt.
    """
    result = []
    for clause in _AUTH_CLAUSE.finditer(compact):
        body = clause[0]
        if _ORIGINAL_LIMIT.fullmatch(body) or _FILE_BOUND.fullmatch(body):
            subject = "original"
        elif ORDER_RETAINED.fullmatch(body):
            subject = "retained"
        elif (body.startswith("采购") or re.match(_ORDER, body)) and _OTHER_REVIEW.fullmatch(body):
            subject = "procurement"
        elif re.match(_CALIBRATION, body) and _OTHER_REVIEW.fullmatch(body):
            subject = "calibration"
        elif _OTHER_REVIEW.fullmatch(body) or _MANUFACTURING_RELEASE.fullmatch(body):
            subject = "manufacture" if re.search(_MANUFACTURING, body) else "report"
        elif _ASSESSMENT.fullmatch(body):
            subject = "assessment"
        else:
            continue
        result.append({**_location(text, index, clause), "scope": subject})
    for pattern, subject in (
        (_QUESTION, "question"),
        (_MENTION, "quotation"),
        (_HYPOTHESIS, "example"),
    ):
        for match in pattern.finditer(compact):
            result.append({**_location(text, index, match), "scope": subject})
    for event in events:
        if event["timing"] == "pending":
            subject = "condition"
        elif event["timing"] == "denied" and re.search(_REVOKED, re.sub(r"\s+", "", event["text"])):
            subject = "withdrawal"
        else:
            continue
        result.append({k: event[k] for k in ("start", "end", "text")} | {"scope": subject})
    for gate, names, complete in joint_reviews(compact):
        if complete:
            left, right = index[gate.start()], index[complete.end() - 1] + 1
            result.append(
                {
                    "start": left,
                    "end": right,
                    "text": text[left:right],
                    "actors": list(names),
                    "scope": "signoff",
                }
            )
    return sorted(result, key=lambda row: (row["start"], row["end"]))


def _column_event(text, index, vote, status):
    # A nearby reviewer, applicant or named contact is not the approver.
    # Only an explicit authority column in this record supplies names.
    start, end = index[vote.start], index[vote.end - 1] + 1
    offset = index[vote.label.start]
    header = text[offset : index[vote.label.end - 1] + 1]
    action = _ACTIONS.search(header)
    timing = {"deferred": "pending", "deny": "denied", "stated": "stated"}[status]

    def literal(cell):
        if not cell or not cell.value:
            return None
        left, right = index[cell.start], index[cell.end - 1] + 1
        return {"start": left, "end": right, "text": text[left:right]}

    parties = [name for signer in vote.signers for name in _party_names(signer.value)]
    return {
        "start": start,
        "end": end,
        "text": text[start:end],
        "field": literal(vote.label),
        "answer": literal(vote.answer),
        "actor": parties[-1] if parties else None,
        **({"actors": parties} if len(parties) > 1 else {}),
        **({"signers": [literal(c) for c in vote.signers]} if parties else {}),
        "timing": timing,
        "negated": timing == "denied",
        "object": "本次操作",
        "action": (
            {"start": offset + action.start(), "end": offset + action.end(), "text": action[0]}
            if action
            else None
        ),
        "destination": "copy" if re.search(_COPY, header) else "unspecified",
    }


def approval_record(text, scope, *, include_context=False):
    """Versioned *interpretation*, also recomputed for pre-policy receipts.

    Neither an assertion of approval nor the absence of a restriction
    authorizes a particular candidate. Only the current plan can do so.
    """
    chunks = normalized_chunks(text)
    index = [i for i, part in enumerate(chunks) for char in part if not char.isspace()]
    compact = "".join(text_part for text_part in chunks if text_part)
    compact = re.sub(r"\s+", "", compact)
    events = []
    table_fields = list(decisions(compact))
    groups = list(signoff_groups(compact, index, text))
    split = set()
    ref = next((r["subject"] for r in scope.get("basis", ()) if r["action"] == "target"), None)
    for row in scope.get("basis", ()):
        if row["effect"] != "analysis_only":
            continue
        decision = next(
            (
                (vote, veto)
                for vote, veto in table_fields
                if veto
                and index[vote.start] == row["start"]
                and index[vote.end - 1] + 1 == row["end"]
            ),
            None,
        )
        if decision:
            vote, veto = decision
            events.append(_column_event(text, index, vote, veto.lastgroup))
            continue
        timing = "pending" if row["when"] == "after_confirmation" else "denied"
        if row["subject"] == "授权对象不符":
            event = _event(text, row, "analysis")
            event["object"] = row["subject"]
            events.append(event)
            continue
        if row["action"] == "report":
            timing = "analysis"
        elif re.search(r"未|没|无权|不批|不同意|无.*授权|拒绝|撤[销回]", row["text"]) and not (
            timing == "pending"
            and UNKNOWN_DECISION.fullmatch(
                compact, bisect_left(index, row["start"]), bisect_left(index, row["end"])
            )
        ):
            # 未知 and 还没核实 describe missing evidence of a decision.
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
    for vote, veto in table_fields:
        if not veto:
            events.append(_column_event(text, index, vote, "stated"))
    if include_context:
        for match in POSITIVE_BALLOT.finditer(compact):
            row = _location(text, index, match)
            if not any(e["start"] < row["end"] and row["start"] < e["end"] for e in events):
                events.append(_event(text, row, "stated", ref))
    for match in _APPROVED.finditer(compact):
        if any(vote.label.start <= match.start() < vote.label.end for vote, _ in table_fields):
            continue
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
    if not events or all(e["timing"] == "stated" and not e["action"] for e in events):
        excluded = [
            m for rule in (_QUESTION, _HYPOTHESIS, _MENTION) for m in rule.finditer(compact)
        ]
        orders = list(_copy_orders(compact, excluded))
        # Explain a stated permission to save the result. This annotation
        # is not sufficient to discharge an earlier approval condition.
        if include_context:
            orders.extend(
                m
                for m in _SAVE_RESULT.finditer(compact)
                if _saves_design(compact, m.start())
                and not any(q.start() < m.end() and m.start() < q.end() for q in excluded)
            )
        for order in orders:
            if not re.match(r"确认|现(?:在)?可|可以|授权|同意|批准|准许|允许", order[0]):
                continue
            row = _location(text, index, order)
            event = _event(text, row, "stated", ref)
            # A present first-person request is not evidence of an outside
            # signatory's approval or of an email/other prescribed medium.
            if event["actor"] not in (None, "我", "我方", "本人") or event.get("medium"):
                continue
            actions = list(_ACTIONS.finditer(row["text"]))
            if not actions:
                continue
            last = actions[-1]
            event.update(
                object="本次操作",
                destination="copy",
                action={
                    "start": row["start"] + last.start(),
                    "end": row["start"] + last.end(),
                    "text": last[0],
                },
            )
            events.append(event)
    for gate, names, complete in joint_reviews(compact):
        row = _location(text, index, gate)
        pending = [
            e
            for e in events
            if e["timing"] == "pending" and row["start"] <= e["start"] and e["end"] <= row["end"]
        ]
        for event in pending:
            event.update(actor=names[-1], actors=list(names))
        if (
            not complete
            or pending
            or not _has_separate_request(compact, list(_QUESTION.finditer(compact)))
        ):
            continue
        # Record the two distinct statements as such: completion names the
        # parties, the independent copy request supplies the destination.
        row["end"] = index[complete.end() - 1] + 1
        row["text"] = text[row["start"] : row["end"]]
        event = _event(text, row, "stated", ref)
        event.update(actor=names[-1], actors=list(names), destination="copy", object="本次操作")
        events.append(event)
    if table_fields:
        # A standalone reading of the very same answer has no column
        # context. It may incidentally borrow an adjacent person's name.
        answers = {
            (a["end"], e["timing"]): (e["start"], a["start"])
            for e in events
            if (a := e.get("answer"))
        }

        def repeated(event):
            if event.get("field") or event.get("medium"):
                return False
            interval = answers.get((event["end"], event["timing"]))
            if not interval:
                return False
            left, answer = interval
            return event["start"] == answer or (
                not event["actor"]
                and left <= event["start"] < answer
                and re.fullmatch(
                    r"(?:副本|审批|申请|批准|结论|许可|授权)\s*[\t|｜]\s*",
                    text[event["start"] : answer],
                )
            )

        events = [e for e in events if not repeated(e)]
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
    if include_context:
        result["context"] = _context(text, index, compact, events)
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
