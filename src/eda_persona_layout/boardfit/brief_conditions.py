"""Physical checks and handoffs that can gate an otherwise authorized change.

Work in normalized *character* positions. An amendment may cite completion
of the very same event. We cannot inspect a sample or authenticate a report.
"""

import re

from .brief_layout import normalized_chunks

# Neither a reference to a measurement nor a bare test name is a restriction.
# Require a time relation, an explicit dependency, or an incomplete result.
_CHECK = (
    r"(?:试装|试配|试插|试产|试制|装配验证|实测|复测|复验|检验|验收|核验|检测|测试|验证|打样|"
    r"(?:电气|尺寸|机械|结构|安规)(?:复核|检查)|样品|样机|样件|首件|实物|来料|合格证|资料|验收单|"
    r"量测(?:数据|结果|报告)|试验|工程变更通知|采购给出书面答复|评审意见|授权文件|(?<=出具)报告|"
    r"供应商|实装|真机|插头|配合尺寸|样板|样本|机壳|下单|采购单|采购订单|采购合同)"
)
_QUALIFIER = (
    r"(?:(?:新|原|旧|老)?(?:壳体|外壳|老壳|板卡|板子|插深|开孔|焊盘尺寸|尺寸|电气|"
    r"结构|功能|机械|插拔寿命|插拔|实物|样机|来料|供应商|首件|样件|样品|量测|安全|工厂|现场|"
    r"真机|机壳|首批|小批量|第[一二三四五六七八九十\d]+批|工程|耐久性|安规|替换|客户|甲方|样板)){0,3}"
)
_ACTION = (
    r"(?:进行|完成|通过|取得|得到|拿到|收到|补齐|交付|签收|核对|出具|提供|提交|补充|补做|做完)"
)
_OBJECT = rf"(?:{_ACTION})?{_QUALIFIER}(?:{_ACTION})?{_CHECK}"
_END = (
    r"(?:符合(?:要求|标准)|达到要求|复核无误|合格|无误|完成|通过|结束|达标|正确|到位|"
    r"补齐|齐全|齐了|收齐|下来|出来|拿到|归档|关闭|下发|到货|送达|寄到|送到|到手|到场|到|做完|完毕|"
    r"过检|过关|交样|交货|签发|齐套|就绪|寄达|收到|完|(?i:ok))"
)
_TRAIL = r"[^,;。!?:]{0,18}?"
_TIME = (
    r"(?:(?:之|以)?后(?!续)|(?:之|以)前|才(?:可以|能|允许|可|批准)|方可|再说|为前提|"
    r"再(?=在|写|做|给|由|动|对|执行|改|换|更换|另存|保存|创建|生成|授权|放行|允许))"
)
_DEPENDS = (
    r"(?:等到|等待?|待|前提(?:条件)?[是为:]|仅在|仅当|只有|必须(?:先)?|务必先|须先|需先|要先|"
    r"如果|若(?:是|要)?|除非|条件[是为:]|需要?满足|尚需|还需|正在做|先把|"
    r"先(?=完成|通过|验收|拿到|实测|试装|检验|复测))"
)
# Keep the original subject and result, even for two prerequisites in a
# single clause. Exclude the sequencing verb from the completion evidence.
_MILESTONE = re.compile(
    rf"(?P<deferred>(?P<milestone>{_OBJECT}{_TRAIL}{_END}|{_OBJECT}|达标|满足){_TIME})"
)
_WAITING = re.compile(
    rf"(?P<deferred>{_DEPENDS}(?P<waiting>(?:{_OBJECT}|拿到[^,;。!?:]{{1,12}}?{_CHECK}){_TRAIL})"
    rf"(?:(?:之|以)?后(?!续)|(?:之|以)前|(?={_TIME}|就(?:写|改)|的话|这一条件|[,;。!?:]|$)))"
)
_MISSING = re.compile(
    rf"(?P<deferred>(?P<missing>{_OBJECT}(?:的?结果|报告|材料|手续)?(?:还|仍|尚|暂|一直)?"
    rf"(?:没有?|未|不)(?:能)?(?:{_END}|过|做|出(?!现)|好|齐|到|核对|实测|做完))"
    rf"|(?:还|尚|仍)?(?:没有?|未)(?P<undone>{_OBJECT}))"
)
_SUSPENDED = re.compile(
    r"(?P<deny>(?:不要|不能|不得|不可)把[^,;。!?:]{1,18}?(?:当成|当作|视作|视为)(?:批准|许可|授权)"
    r"|(?:还有|尚有|另有)附加条件|(?:先|暂时|现在)?别(?:急着|着急|急于)(?:做|写|动|改)(?:副本|工程|板))"
)
_WAIVER = re.compile(
    r"(?:无须|无需|不需要?|不用|不必|不再需要?|不要求|免于)(?:再|继续|另外|另外再|另行)?$"
)
_PAST = re.compile(
    r"(?:我方?|本人|客户|甲方|双方|主管|负责人)?(?:现已|已经?|刚刚?)(?:正式)?(?:批准|同意|许可|授权)"
)
_COMPLETED = re.compile(r"现已|已经|已")
_SIGNING_ROLE = re.compile(
    r"[\w、]{1,28}?(?:负责人|主管|经理|工程师|审核人|代表|小组|组|部|员|专员|团队|中心)"
    r"(?:的|都|均|共同|明确|书面|邮件|正式|亲自|给出){0,4}"
    r"(?:签字|签名|确认|批准|许可|授权|审批|同意|签批|盖章|签核)"
)


def engineering_holds(compact):
    """Each yielded match has a polarity for the ordinary literal evidence path."""
    for pattern in (_MILESTONE, _WAITING, _MISSING):
        for match in pattern.finditer(compact):
            before = compact[: match.start()]
            if _WAIVER.search(before):
                continue
            if pattern is _MILESTONE:
                if _PAST.match(compact, match.end()):
                    continue
                if re.search(r"(?:无须|无需|不用|不必|不需要?)(?:等待?|等到)$", before):
                    continue
            if pattern is _WAITING:
                if before.endswith(("已", "已经", "现已", "不")):
                    continue
                if re.search(r"的要求(?:已经?|现已)(?:撤销|取消|解除)$", match[0]):
                    continue
            yield match
    yield from _SUSPENDED.finditer(compact)


def prerequisites(compact, index, text):
    """Store compact comparison keys together with unmodified Unicode ranges."""
    result = []
    for match in sorted(engineering_holds(compact), key=lambda m: (m.start(), -m.end())):
        if match.lastgroup != "deferred":
            continue
        group = next(k for k, v in match.groupdict().items() if k != "deferred" and v)
        key = match[group]
        if _SIGNING_ROLE.fullmatch(key):
            # "测试负责人签字" requires a person's signature. It says
            # nothing about whether a physical test must also pass.
            continue
        if group == "missing":
            key = re.sub(r"(?:还|仍|尚|暂|一直)?(?:没有?|未|不)", "", key, count=1)
        start, stop = index[match.start()], index[match.end() - 1] + 1
        if any(
            e["start"] <= start
            and (stop <= e["end"] or (key == e["requirement"] and start < e["end"]))
            for e in result
        ):
            continue
        result.append({"text": text[start:stop], "start": start, "end": stop, "requirement": key})
    return result


def require_completion(previous, text):
    """Accept a standalone present assertion with the original subject and outcome.

    Splitting at sentence boundaries excludes indirect speech, questions,
    partial names and unrelated qualifications. A general approval cannot
    substitute for a recorded check. Ambiguous wording needs manual review.
    """
    if not previous:
        return
    compact = re.sub(r"\s+", "", "".join(normalized_chunks(text)))
    clauses = re.findall(r"(?:^|(?<=[。;!]))([^。;!?]+)(?=[。;!]|$)", compact)
    if re.search(
        r"(?:说法|声明|证据|记录|结果|依据)(?:并非事实|不实|有误|作废|不可信|被撤回)", compact
    ):
        raise ValueError("工程条件的完成说明有冲突，请核对原始记录。")
    stated = set()
    for clause in clauses:
        marker = _COMPLETED.search(clause)
        if not marker or re.search(r"没有?|未|不|假设|如果|待|是否", clause):
            continue
        if marker.start() and not re.match(
            rf"(?:{_END}|{_ACTION}|{_CHECK}|给出|交付|实装|实测|复测|试装|检验|测量|过$)",
            clause[marker.end() :],
        ):
            continue
        stated.add(_COMPLETED.sub("", clause, count=1))
    for item in previous:
        if item["requirement"] not in stated:
            raise ValueError(
                f"缺少与「{item['text']}」对应的完成依据。请保留原条件和结果，单独成句注明已完成，并核对实物或原始材料。"
            )
