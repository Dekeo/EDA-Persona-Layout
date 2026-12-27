"""Split consecutive outstanding signatures without losing their source spans.

A shared predicate (A and B must sign) has joint subjects. Two predicates
(A must sign and B must email) have their own subjects and evidence forms.
A collective completion has to refer back to the same exact group. It
never supplies the separate positive request to work on a copy.
"""

import re

_STAMP = (
    r"(?:签字|签名|签署|签批|签核|批准|批复|同意|授权|审批|核准|认可|确认|放行|许可|"
    r"盖章|加盖公章|点头|首肯|回复|答复|审核|复核)"
)
_LINK = (
    r"(?:以及|与|和|、|并且?|且|同时|然后|随后|接着|另(?:外)?|还)"
    r"(?:要|须|需|经|再|等|由|请|得|还){0,4}|再(?:等|由|请|经|征得|取得)|还(?:须|需)经"
)
_NEXT = re.compile(
    rf"(?P<prior>{_STAMP}(?:(?:之|以)?后)?)(?:{_LINK})"
    rf"(?=[@\w.\-、]{{1,48}}?{_STAMP})"
)
_CLAUSE = re.compile(r"[^,;。!?:]+")
# Keep requests for a signature distinct from "X 已批准" and an instruction
# to preserve a file. The latter two don't imply an outstanding sign-off.
NAMED_GATE = re.compile(
    r"(?P<deferred>(?:还需|尚需|必须|需要|需|须|仍要|有待|只要|先征得|再由|并由|才可由|"
    r"再请|随后由|然后由|另请|先请|先拿到|先取得)"
    r"(?:先|经|请|再|由|等|取得|获得|拿到|征得|得到){0,4}"
    rf"(?:(?!已经?|刚|现在|无需|不用|不必|没|未|换型|移动|写入|改板|副本|保留)[@\w.\-、]){{1,38}}?"
    rf"{_STAMP})"
)

_COUNT = r"[二两三四五六七八九双2-9]"
_ORG = r"(?:组|方|部门|团队)"
_GROUP = rf"(?P<count>{_COUNT})个?(?P<unit>{_ORG})"
_REQUIRED = re.compile(
    r"(?:(?:本次|本轮|这次|此次)?(?:换型|更换|改板|改版|修改|写入|替换|保存))?"
    r"(?:需(?:要)?|必须|须)(?:经|由|请)?"
    rf"(?P<parties>[\w\-、]{{3,46}}?){_GROUP}(?:共同)?(?:会签|签字)"
)
_COMPLETED = re.compile(
    rf"[,;。]{_GROUP}(?:均|都|共同|全部|现已|已经?|目前|刚刚?){{1,5}}"
    r"(?:完成会签|签完|签齐|签字|会签完成|会签完毕)(?:了|完毕|完成)?(?=$|[,;。!])"
)
_NUMBER = str.maketrans("二两三四五六七八九双", "2234567892")
_PARTY_SPLIT = re.compile(r"以及|和|与|、|及")
_OTHER_SUBJECT = re.compile(
    r"未|不|没|另|尚|待|已|如果|还要|等待|仅|等到|只|交付|报价|报告|订单|原件|副本|采购|"
    r"写入|保存|生成|审批|同意|盖章|邮件|签字|书面|或"
)


def joint_reviews(compact):
    """Return the named condition and any immediately adjacent, complete result.

    No inference from an unqualified 'signed', a count of individuals instead
    of teams, a partial list, future tense, a question or a different object.
    The original order remains the source of the names for later amendments.
    """
    for gate in _REQUIRED.finditer(compact):
        if gate.start() and compact[gate.start() - 1] not in ",;。!":
            continue
        if gate.end() < len(compact) and compact[gate.end()] not in ",;。!":
            continue
        names = _PARTY_SPLIT.split(gate["parties"])
        if not all(names) or _OTHER_SUBJECT.search(gate["parties"]):
            continue
        count = int(gate["count"].translate(_NUMBER))
        completion = _COMPLETED.match(compact, gate.end())
        if not (
            completion
            and len(set(names)) == len(names) == count
            and completion["count"].translate(_NUMBER) == str(count)
            and gate["unit"] == completion["unit"]
            and re.search(r"已|刚|完|齐", completion[0])
        ):
            completion = None
        yield gate, tuple(names), completion


def signoff_groups(compact, index, text):
    """Map each independent pending predicate to indices in the original text."""
    for clause in _CLAUSE.finditer(compact):
        separators = list(_NEXT.finditer(clause[0]))
        if not separators:
            continue
        boundaries = [
            (clause.start() + m.end("prior"), clause.start() + m.end()) for m in separators
        ]
        start = clause.start()
        rows = []
        for stop, following in [*boundaries, (clause.end(), clause.end())]:
            left, right = index[start], index[stop - 1] + 1
            rows.append({"start": left, "end": right, "text": text[left:right]})
            start = following
        yield rows
