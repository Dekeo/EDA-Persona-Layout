"""Read the result *of* a change request, including pasted form fields."""

import re

# Compact text retains field separators and a mapping back to the raw order.
# Match both directions ("审批: 待定", "尚在审批中") within the same field.
_HEADER = (
    r"(?:审批|审核|评审|申请|批准|签批|签核|审签|放行|授权|许可|批复|签字|变更单|变更申请|"
    r"工程变更|变更请求|修改申请|写入申请|改板申请|工单|提议|换型|改板|本次变更|该变更|[本此该这]单|"
    r"最终意见|审批人意见|处理意见|回复|答复|副本|(?:写入|保存|改动|操作|修改)决定)"
    r"(?:单据?|文件|表|书)?(?:的)?(?:审批|申请|请求|签批|签核)?"
    r"(?:栏|情况|结果|状态|意见|结论|决定|进度|环节|批注)?"
)
_LINK = (
    r"(?:[:=|/·\-→]|目前|现在|尚|尚未被|均|都|全部|仍|还|暂时|暂|并|是|为|给出|显示|也|处于|"
    r"却|反而|最终|还是|被|遭到|遭|正在|在|当前|已|刚|经|说){0,6}"
)
_WAIT = (
    r"(?:待(?:定|审[批核签]?|复核|签[字批名发署收]?|下发|发放|补签|批复?|批准|授权|处理|办|确认|会签|放行)|"
    r"(?:审批|评审|审核|签批|会签|送审|申请|审查|复核|处理|流转|签核|办理|等待|流程|走流程|过程)中|"
    r"挂起|暂缓|空白|搁置|待补充|进行中|走流程|未填(?:写)?|未签字|(?:未|没有?)(?:做|作)出)"
)
_DENIED = (
    r"(?:(?:未|不)(?:审批|生效|通过|同意|批准|受理|授权|认可|予(?:批准|受理|通过|放行)|准许|可[以]?更换)|"
    r"(?:未|尚未|还没有?|没有?|不予)(?:签发|签署|下发|发放|发出|放行|核准|获(?:通过|批准|准许))|"
    r"拒绝|否决|驳回|退回(?:修改|重审|补充资料)?|拒签|作废|撤单|冻结|失效|取消|反对|撤销|撤回|不再生效)"
)
# Permission columns are a different type of information from approval of
# a design. A bare "无" is a negative result only as a whole field value.
_RIGHTS = (
    r"(?:(?:副本|工程|文件|改板|写入|写盘|操作|换型|改动|修改|保存|编辑|执行|另存|生成){0,3}"
    r"的?(?:权限|授权|许可)|(?:写入|写|改板|编辑|操作|修改|保存|执行|生成)权|"
    r"(?:准许|允许|可否|能否|批准|是否允许)(?:写入|保存|落盘|另存|执行|改板|换型)(?=[:=|]))"
    r"(?:的?(?:栏|情况|结果|状态|结论|决定|进度))?"
)
_MISSING_RIGHT = (
    r"(?:无|没有|否|空白?|留空|未填(?:写)?|未(?:授予|授权|给出|开放|开通|取得|签发|获得|分配|发放)|禁止|关闭|禁用|"
    r"无效|只读|(?:仅可以?)?(?:查看|读取|预览|浏览)|不允许|不具备|0|零|(?i:false|no|none))(?=$|[,;。!?|])"
)
# In a checklist the imperative is a *label*, not an instruction. Keep its
# subject, the selection verb and the value together. In particular, after
# stripping decorative quotes, 勾的是 + 否 ends with the characters 是否.
# Never infer a decision from a bare 否 inside an unrelated question.
_FIELD_ACTION = (
    r"(?:另存|写入|写盘|落盘|保存|编辑|改动|修改|换型|改板|更换|替换|生成|创建|新建|执行)"
    r"(?!测试报告|报告|清单|说明|文档|表格|记录|截图)"
)
_FIELD_LABEL = (
    rf"""[“‘「『"']?(?:(?:是否|能否|可否)?(?:同意|允许|许可|授权|可以|准许|批准|能否|是否|可否)"""
    rf"""[^,;。!?=:|”’」』"']{{0,14}}?{_FIELD_ACTION}[^,;。!?=:|”’」』"']{{0,18}}?"""
    rf"""|{_RIGHTS})[”’」』"']?(?:这|那|该)?(?:一|个)?(?:项|栏|选项|选框|复选框|字段)?"""
)
_MARK = r"(?:勾选?|选择?|打勾|打钩|打了勾|填入?|填写|设置?)"
_FIELD_CHOICE = (
    rf"(?:[:=|→]|[?:,]?(?:被|已|目前|仍|现|最后)?{_MARK}(?:的|结果|值|了)?(?:为|是|成|了)?[:=]?"
    rf"|(?:仍|目前|现已|实际)?(?:为|是))"
)
_NO_CHOICE = (
    r"""(?:[☒☑✔✓√Xx×✗])?[“‘「『"']?(?:否|无|0|拒绝|不同意|不允许|不通过|禁止|不批准|"""
    r"""未授权|不准许|未选择|未勾选|空白|☐|□|(?i:no|false))[”’」』"']?(?=$|[,;。!?|])"""
)
# Checkbox lists are directional. Never let the word 是 alone determine
# polarity. A pair is complete only when exactly one answer is selected.
_EMPTY = r"(?:☐|□|▢|○|\[\]|\(\))"
_TICK = r"(?:☑|☒|√|✓|✔|■|●|\[[xX√✓✔]\]|\([xX√✓✔]\))"


def _answers(yes, no):
    rows = []
    positive, negative = (yes, "(?:是|同意)"), (no, "(?:否|不同意)")
    for left, right in ((positive, negative), (negative, positive)):
        rows.extend(
            (
                left[0] + left[1] + "[,;|]?" + right[0] + right[1],
                left[1] + left[0] + "[,;|]?" + right[1] + right[0],
            )
        )
    return "(?:" + "|".join(rows) + ")(?=$|[,;。!?|])"


# A negative *label* on an unmarked cell is not a second decision.
# Require two complete opposite choices and one mark in the positive cell.
POSITIVE_BALLOT = re.compile(rf"{_FIELD_LABEL}[:=|]?(?P<answers>{_answers(_TICK, _EMPTY)})")


_BLANK_FIELD = (
    rf"{_FIELD_LABEL}(?:[:=|]?{_answers(_EMPTY, _EMPTY)}|[:=|]?{_answers(_TICK, _TICK)}"
    rf"|[,;:]?(?:目前|还|尚|仍|现在|暂时|的|实际|显示|是|为|决定|勾选结果){{0,5}}"
    rf"(?:尚未|未|没有?|取消)(?:勾选?|选(?:中|择)?|打勾|打钩|填(?:写)?)"
    rf"|[,;:]?(?:目前|还|尚|仍|现在|暂时|的|实际|显示|是|为|决定|勾选结果){{0,5}}"
    rf"(?:空着|空的|空白|待定|未定)|{_FIELD_CHOICE}{_EMPTY})(?=$|[,;。!?|])"
)
_FIELD_REFUSAL = (
    rf"{_FIELD_LABEL}(?:[:=|]?{_answers(_EMPTY, _TICK)}|{_FIELD_CHOICE}{_NO_CHOICE}"
    rf"|(?:尚|仍|还|已)?(?:未|没有?|取消){_MARK}(?=$|[,;。!?|]))"
)
# An omitted predicate ("这次没有") can refer to a grant in the previous
# clause. It cannot be inferred from an earlier, unrelated measurement.
_CURRENT = r"(?:这|本|此)(?:一|个|一份)?(?:次|轮|单|份|版(?:本)?|工单|工程|任务)"
_PRIOR = r"(?:上(?:一)?[版次轮]|先前|之前|以前|此前|原来|昨天|昨日|曾经?)"
_VERDICT = r"(?:获准|同意|允许|获批|授权|许可|批准|审批|签批|签字|放行)"
# A question can be incidental. An explicitly unknown answer about the
# authority to write is a hold, even with a separate imperative nearby.
UNKNOWN_STATUS = (
    r"(?:[:=]|仍然?|尚|还|目前|暂时|是|为|现在|当前){0,5}"
    r"(?:未知|不明(?:确)?|不确定|不清楚|不知道|未定|"
    r"(?:有待|待|无法|不能|未|没有?)(?:核实|查明|确认|明确|确定|证实|核准|核对))"
)
_WRITE_DECISION = (
    r"(?:(?:另存|写入|写盘|改板|保存|修改|编辑|生成|换型|创建|更换|执行|新建|改动)"
    r"(?:新?工程|新?副本|改动|文件|项目|板子?)?)"
)
# Typed ledger fields, e.g. "写入副本 | 否". Only read an action at the
# start of its own field. "报告保存" and "原件写入" have other subjects.
_CELL_LABEL = (
    r"(?<![^,;。!?|])(?:但是?|不过|然而|补充|本次|当前|最终)?"
    rf"(?:{_FIELD_LABEL}|(?:工程|文件|副本|项目)?{_FIELD_ACTION}"
    r"(?:新?工程|新?项目|文件|新?副本|工程副本)?(?:决定|许可|授权|状态)?|签字|操作)"
)
_CELL_END = r"(?=$|[,;。!?|])"
_UNFILLED = r"(?:(?i:n/?a|null)|[-—–_]{1,4}|留空|未签|待签|待定|待批|暂停)"
_NEGATIVE_CELL = r"(?:否|禁止|不允许|未批准|拒绝|不通过|不批准|禁用|0|×|❌|❎|(?i:no|false))"
# A trailing bar closes a row. Only two bars enclose an empty column.
_MISSING_CELL = rf"{_CELL_LABEL}(?:[:=]{_UNFILLED}?|\|(?:{_UNFILLED}|(?=\|))){_CELL_END}"
_REFUSED_CELL = (
    rf"{_CELL_LABEL}[:=|](?:(?:暂时|暂且|目前|当前|仍然?)\|?)?{_NEGATIVE_CELL}{_CELL_END}"
)
_DECISION_WORDS = (
    rf"(?:已|已经?|获|取得|通过|给出|收到了?|确认|可否|可以?|能|被|的|本次|{_VERDICT})"
)
_UNKNOWN_DECISION = (
    rf"{_BLANK_FIELD}|{_MISSING_CELL}|(?:{_RIGHTS}|{_HEADER}){_LINK}{UNKNOWN_STATUS}"
    rf"|(?:是否|有没有|能不能|能否)(?={_DECISION_WORDS}{{0,5}}{_VERDICT})"
    rf"{_DECISION_WORDS}{{1,6}}(?:{_WRITE_DECISION})?,?{UNKNOWN_STATUS}"
    rf"|{_VERDICT}{_WRITE_DECISION}与否,?{UNKNOWN_STATUS}"
)
UNKNOWN_DECISION = re.compile(_UNKNOWN_DECISION)
_CLOSED_FIELD = re.compile(
    rf"(?:{_RIGHTS}{_LINK}{_MISSING_RIGHT}|{_FIELD_REFUSAL}|{_BLANK_FIELD}|{_MISSING_CELL}|{_REFUSED_CELL}|{POSITIVE_BALLOT.pattern})$"
)
# A declared expiry describes the grant, not the machine's current date.
# A price, component or manufacturing deadline cannot stand in for this
# field. Local scope is resolved against the complete clause by the caller.
_PAST = r"(?:昨天|昨日|昨晚|前天|上(?:周|星期)[一二三四五六日天]?|上个?月底?|去年|上个季度)"
_AUTHORIZATION = rf"(?:{_RIGHTS}|批准|批复|签批|放行|审批)(?:书|文件|函|单)?"
_VALIDITY = r"(?:有效期限?|有效时间|期限|时限|有效窗口)"
_EXPIRES = r"(?:到期|过期|失效|超期|届满|到头)"
_CANCEL = r"(?:撤回|撤销|撤消|收回|取消|作废|冻结|暂停|中止|废止|终止)"
_END = (
    rf"的?(?:{_VALIDITY}|有效)?[:=]?(?:只|仅)?(?:截止[到至]?|截至|止于|到|至|限于|最后有效日)"
    r"(?:日期|时间|日)?(?:为|是|[=:])?"
)
_DATE = (
    r"(?:(?:\d{2,4}[-./年])?\d{1,2}[-./月]\d{1,2}[日号]?|[本下]?(?:周|星期)[一二三四五六日天]|"
    r"今天|今日|今晚|明天|明日|后天|[本下](?:周末?|月底?|个?月末|年末|季度末?)|\d{1,2}[:点时]\d{0,2})"
)
# An absolute window is a pending condition. Do not evaluate it against
# the machine clock or silently turn it into an indefinite approval.
_WINDOW = (
    rf"{_AUTHORIZATION}{_END}{_DATE}"
    # "从今天起生效" explicitly asserts a current start, unless it is
    # immediately qualified. Do not infer this from a fixed calendar date.
    rf"|{_AUTHORIZATION}(?![自从]今[日天]起(?:生效|有效)(?=$|[。!]))"
    rf"(?:仅|只)?(?:限于|自|于|从|在|有)?{_DATE}(?:起|当日|当天|才)?"
    rf"(?:生效|有效|允许|写入|执行|保存|换型|改板|失效|到期)"
    rf"|{_AUTHORIZATION}的?(?:{_VALIDITY})?(?:已|将|很快)?(?:即将|马上|临近|将要){_EXPIRES}"
    rf"|{_AUTHORIZATION}的?(?:{_VALIDITY}|(?:生效|失效|到期|过期)?(?:日期|时间))"
    rf"(?:还|尚|仍|目前|暂时|暂)?{UNKNOWN_STATUS}"
    rf"|{_AUTHORIZATION}(?:是否|有没有)(?:已经?|仍然?|在){{0,3}}(?:{_EXPIRES}|有效期内|有效|{_CANCEL})"
    rf",?(?:暂|尚|还|仍)?{UNKNOWN_STATUS}"
)
_PRIOR_OBJECT = (
    r"(?:(?:当时|当初|之前|此前|先前)的?(?:那一?)?|旧的?|上一?|前一?)"
    r"(?:次|轮|版本?|工单|项目|申请|订单|工程)"
)
_DURATION = (
    rf"{_AUTHORIZATION}{_END}{_PAST}(?:为止)?"
    rf"|{_AUTHORIZATION}(?:已经?|现已)?于?{_PAST}(?:就|已经?)?{_EXPIRES}"
    rf"|{_AUTHORIZATION}的?(?:{_VALIDITY})?(?:现在|目前|现已|已经?|早已|于|{_PAST}){{0,3}}"
    rf"(?:{_EXPIRES}|(?:超过|过)了?{_VALIDITY})"
    rf"|{_AUTHORIZATION}的?{_VALIDITY}(?:已|现已|已经|早已|{_PAST})?(?:过|结束|终止)"
    rf"|有效期{_END}{_PAST}(?:的|是|为){{0,2}}{_RIGHTS}"
    rf"|(?:{_RIGHTS}|批准|曾(?:经)?(?:准许|同意|批准){_WRITE_DECISION})"
    rf"[,;]?(?:仅|只)(?:适用于|限于|在|对){_PRIOR_OBJECT}(?:有效|适用)?"
)
# When another party controls the credential, or the operator explicitly
# reserves the action, recording the person's name is not a hand-off.
_HOLDER = (
    r"(?:我方?|本人|客户|甲方|管理员|工程师|(?:项目)?负责人|主管|用户|审批人|申请人|(?:项目)?经理|授权人|"
    r"[\u3400-\u9fff]{1,3}?(?:工|总|经理|主任|主管|工程师)|@[\w.-]{1,24}?)"
)
# A right can precede the revoking party, or follow a verb and a recipient.
# Allow just a short status and party slot, never a free-form gap that could
# swallow a negation or the actual object of the revocation.
_WHEN = r"(?:刚刚?|刚才|今天|今日|现已|已经?|现在|现|也|一并|正式|决定|宣布|在此){0,4}"
# Negation of a lapse does not state that every other requirement is met.
# Require the whole predicate. A contrary second fact still governs.
_NOT_LAPSED = (
    rf"{_AUTHORIZATION}(?:虽然|虽|并|仍然?|尚|还|目前|暂时){{0,3}}"
    rf"(?:没有?|未)(?:曾|被|遭到?|正式){{0,2}}(?:{_EXPIRES}|{_CANCEL})"
)
CURRENT_TERM = re.compile(
    rf"(?:{_CURRENT}|当前|这份|书面|本单的|我方|此次|的){{0,4}}{_NOT_LAPSED}的?"
)
_RECALL = rf"{_AUTHORIZATION},?{_WHEN}(?:由|被)?(?P<who>{_HOLDER}){_WHEN}{_CANCEL}了?"
_BY_HOLDER = re.compile(_RECALL)
_ORDER = r"(?:本次|本轮|这个|这份|该|当前|本)?(?:工单|变更单|写入申请|修改申请)"
ORDER_RETAINED = re.compile(
    rf"(?:{_ORDER}(?:并)?(?:没有?|未)(?:(?:被|由){_HOLDER})?{_CANCEL}"
    rf"|{_HOLDER}(?:并)?(?:没有?|未){_CANCEL}过?{_ORDER})"
)
_TRANSITION = (
    rf"(?:{_RIGHTS}|{_HEADER})[:=]?(?:已|已经|现已)?(?:从|由)(?:已经?)?"
    r"(?:通过|批准|放行|同意|允许|有效)(?:更改|调整|变更|变|改)(?:为|成)"
)
_WITHDRAWAL = (
    rf"{_RECALL}"
    rf"|{_ORDER}{_WHEN}(?:被|由){_HOLDER}{_WHEN}{_CANCEL}了?"
    rf"|{_HOLDER}{_WHEN}{_CANCEL}了?{_ORDER}"
    rf"|{_TRANSITION}(?:{_CANCEL}|{_DENIED}|{_NEGATIVE_CELL})"
    rf"|{_AUTHORIZATION}{_WHEN}(?:被)?(?:{_CANCEL}|到此为止)了?"
    rf"|{_NOT_LAPSED}[,;]?(?:但是?|然而|不过|却|但已|可是|只是|可)?"
    rf"(?:现在|现已|已经?|刚刚?|被|仍|也|遭|{_HOLDER}){{0,4}}{_CANCEL}"
    rf"|{_CANCEL}(?:了|之前|此前|刚才|上次|本次|原本|的|曾经|我方?|刚刚?){{0,4}}"
    rf"(?:给|授予|发给|给过|发放给)了?(?:你方?|您|我方?|用户)的?{_RIGHTS}"
    rf"|(?:退回|驳回|否决|拒绝)了?(?:本次|这次|这份|此次|本轮)?{_WRITE_DECISION}的?(?:申请|请求)"
)


def revoking_party(predicate):
    """Report only a party literally situated between the right and its withdrawal."""
    match = _BY_HOLDER.fullmatch(predicate)
    return match["who"] if match else None


_RESERVED = (
    rf"{_RIGHTS}(?:仅|只)?(?:由{_HOLDER}(?:持有|掌握|保管|控制)|在{_HOLDER}手[里中上])"
    rf"|(?:实际)?(?:写入|保存|落盘|改动|改板|操作|执行|换型)(?:由|交给){_HOLDER}"
    rf"(?:自己|本人|亲自|手动){{0,2}}(?:完成|执行|处理|操作|进行|办理)"
)
_CONDITIONAL_RIGHT = (
    rf"(?:如(?:果)?|若|假如|只有|当)[^,;。!?]{{1,24}}?,?(?:才|再|就)?(?:可(?:以)?|能)?"
    rf"(?:签发|开通|授予|发放|开放|下发|分配){_RIGHTS}"
)


def ends_decision_field(line):
    """A completed denial may be followed by a new line without a period."""
    return bool(_CLOSED_FIELD.search(line))


_CURRENT_HOLD = (
    rf"{_CURRENT}(?:仍|尚|还|暂时|也|并){{0,3}}"
    rf"(?:(?:没有?|未)(?:{_VERDICT}|批)(?=$|[,;。!?|])|(?:需要?|须|要)?重新走(?:审批|审核|签批))"
    rf"|{_PRIOR}(?:曾经?|已经?|{_VERDICT}|了|过|可以|写入|改板){{1,6}}[,;。]"
    rf"(?:但|不过)?{_CURRENT}(?:仍|尚|还)?(?:没有?|未)(?=$|[,;。!?|])"
)
# Do not let any adjacent request override a negative decision. The
# 'deferred' group distinguishes pending from an actual rejection in the UI.
FORM_DECISION = re.compile(
    rf"(?P<deferred>{_UNKNOWN_DECISION}|{_HEADER}{_LINK}{_WAIT}|{_CURRENT_HOLD}|{_CONDITIONAL_RIGHT}|{_WINDOW}"
    rf"|{_TRANSITION}{_WAIT}|(?:本次|这个|此次)操作{_LINK}{_WAIT}"
    rf"|(?:尚|仍然?|还|正)?在(?:审批|签批|审核|评审)(?:流程|过程|流转)?中)"
    rf"|(?P<deny>{_REFUSED_CELL}|{_FIELD_REFUSAL}|{_HEADER}{_LINK}{_DENIED}|{_RIGHTS}{_LINK}{_MISSING_RIGHT}"
    rf"|{_DURATION}|{_RESERVED}|{_WITHDRAWAL})"
)
_EARLIER = re.compile(
    rf"(?:上一?[版轮次]|前一?[版轮次]|过去|旧的?|其他项目|另一个项目)的?"
    rf"{_HEADER}{_LINK}(?:{_WAIT}|{_DENIED})"
)
_REPLACED = re.compile(
    r"^(?:[,;。!?]+)(?:本次|本轮|此次|本单|本项目|新的?申请|新版申请)"
    r"(?:修改|换型|更换|写入|申请|改版|改板)?(?:现在|现已|已|已经)?(?:明确|正式)?"
    r"(?:获批|获准|批准|同意|授权|审核通过|审批通过)(?=[,;。!?]|在新?副本)"
)
_EARLIER_VIEW = re.compile(rf"{_PRIOR}(?:只|仅)(?:允许|授权|同意|准许)(?:只读|查看|浏览|阅读|预览)")
_PRESENT_COPY = re.compile(
    r"^[,;。!]+(?:现在|现已|当前)(?:正式|明确)?(?:批准|授权|同意|准许)"
    r"(?:写入|生成|创建|另存为?)(?:独立|新|新的)?(?:工程)?副本(?=$|[,;。!])"
)


def prior_decision(compact, match):
    """A separate new grant can supersede only a whole, explicitly earlier decision."""
    prefix = compact[: match.start()]
    suffix = compact[match.end() :]
    left = re.split(r"[,;。!?]", prefix)[-1]
    right = re.split(r"[,;。!?]", suffix, maxsplit=1)[0]
    whole, rest = left + match[0] + right, suffix[len(right) :]
    return bool(
        (_EARLIER.fullmatch(whole) and _REPLACED.match(rest))
        or (_EARLIER_VIEW.fullmatch(whole) and _PRESENT_COPY.match(rest))
    )
