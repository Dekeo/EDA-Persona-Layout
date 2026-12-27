"""Read the result *of* a change request, including pasted form fields."""

import re

# Compact text retains field separators and a mapping back to the raw order.
# Match both directions ("审批: 待定", "尚在审批中") within the same field.
_HEADER = (
    r"(?:审批|审核|评审|申请|批准|签批|签核|审签|放行|授权|许可|批复|签字|变更单|变更申请|"
    r"工程变更|变更请求|修改申请|写入申请|改板申请|工单|提议|换型|改板|本次变更|该变更|这单|"
    r"最终意见|审批人意见|处理意见|回复|答复|副本)"
    r"(?:单据?|文件|表|书)?(?:的)?(?:审批|申请|签批|签核)?"
    r"(?:栏|情况|结果|状态|意见|结论|决定|进度|环节|批注)?"
)
_LINK = (
    r"(?:[:=|/·\-→]|目前|现在|尚|尚未被|均|都|全部|仍|还|暂时|暂|并|是|为|给出|显示|也|处于|"
    r"被|遭到|遭|正在|在|当前|已|刚|经|说){0,6}"
)
_WAIT = (
    r"(?:待(?:定|审[批核签]?|复核|签[字批名]?|补签|批复?|批准|授权|处理|办|确认|会签|放行)|"
    r"(?:审批|评审|审核|签批|会签|送审|申请|审查|复核|处理|流转|签核|办理|等待|流程|走流程|过程)中|"
    r"挂起|暂缓|空白|搁置|待补充|进行中|走流程|未填写|未签字)"
)
_DENIED = (
    r"(?:(?:未|不)(?:审批|生效|通过|同意|批准|受理|授权|认可|予(?:批准|受理|通过|放行)|准许|可[以]?更换)|"
    r"拒绝|否决|驳回|退回(?:修改|重审|补充资料)?|拒签|作废|撤单|冻结|失效|取消|反对|撤销|撤回)"
)
# Do not let any adjacent request override a negative decision. The
# 'deferred' group distinguishes pending from an actual rejection in the UI.
FORM_DECISION = re.compile(
    rf"(?P<deferred>{_HEADER}{_LINK}{_WAIT}"
    rf"|(?:尚|仍然?|还|正)?在(?:审批|签批|审核|评审)(?:流程|过程|流转)?中)"
    rf"|(?P<deny>{_HEADER}{_LINK}{_DENIED})"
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


def prior_decision(compact, match):
    """A separate new grant can supersede only a whole, explicitly earlier decision."""
    prefix = compact[: match.start()]
    suffix = compact[match.end() :]
    left = re.split(r"[,;。!?]", prefix)[-1]
    right = re.split(r"[,;。!?]", suffix, maxsplit=1)[0]
    return bool(
        _EARLIER.fullmatch(left + match[0] + right) and _REPLACED.match(suffix[len(right) :])
    )
