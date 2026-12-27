"""Split consecutive outstanding signatures without losing their source spans.

A shared predicate (A and B must sign) has joint subjects. Two predicates
(A must sign and B must email) have their own subjects and evidence forms.
Do not expand a grant here. Only a pending event can acquire more duties.
"""

import re

_STAMP = (
    r"(?:签字|签名|签署|签批|签核|批准|批复|同意|授权|审批|核准|认可|确认|放行|许可|"
    r"盖章|加盖公章|点头|首肯|回复|答复|审核)"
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
