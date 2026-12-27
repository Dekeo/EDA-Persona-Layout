"""Literal restrictions for the B5 teaching board. No inference from model output."""

import re
from decimal import Decimal

from .b5_brief import EDGE_PREFIX, check_limits, normalize_wording
from .brief_dimensions import record_dimensions
from .brief_evidence import Brief
from .planner import DENY, EMPHASIS, ITEM, MOVE
from .port_brief import component_wording, named_models, specified_part

# A numerical limit may qualify a distance ("位移上限"), an action
# ("至多能挪") or both ("位移最多不超过"). Bare “让” is causative
# outside an explicit ceiling. It must never hide a subsequent recipient.
_TRANSLATE = r"(?:位移|移动|偏移|挪动?|平移|移位|补偿|让位)"
_DISTANCE = r"(?:量|距离|幅度)?"
_AT_MOST = r"(?:至多|最多|最大)(?:只)?(?:允许|可以?|能)?"
_COMPARATOR = r"(?:(?:不得|不能|不可|不许|不)(?:超[过出]?|大于|高于|多于)|小于等于|≤|<=)"
_UPPER_BOUND = rf"(?:(?:{_AT_MOST}值?|上限|限值)(?:{_COMPARATOR})?|{_COMPARATOR}|限于)"
_MOTION = rf"(?:{_TRANSLATE}|动|移|让出?(?![A-Z]+\d|这个|该|其|其他))"
_ALONG_EDGE = rf"{EDGE_PREFIX}(?:板边缘?|边缘|边)(?:方向)?"
_BUDGET = re.compile(
    rf"(?:(?:{_TRANSLATE}|移){_DISTANCE}的?[,，]?(?:但|必须|务必|要求)?{_UPPER_BOUND}"
    rf"(?!(?:允许|可以?|能|只能|只可)?{_MOTION})"
    rf"|{_AT_MOST}(?:{_ALONG_EDGE})?{_MOTION}{_DISTANCE}(?:{_COMPARATOR})?"
    rf"|(?:{DENY}|不){_TRANSLATE}(?:超过|超出|大于|高于|多于)"
    rf"|在(?=\d+(?:\.\d+)?(?:mm|毫米)(?:的?上限)?以?内(?:进行)?{_TRANSLATE})"
    rf"|(?:{_TRANSLATE}|移){_DISTANCE}(?:控制在|限制在)?(?=[\d零一二三四五六七八九〇点.]+(?:mm|毫米)以内)"
    rf"|上限(?=(?:为|是|:|=)?\d+(?:\.\d+)?(?:mm|毫米)的?{_TRANSLATE})"
    rf"|限移(?:量)?(?:{_COMPARATOR}|(?=[为是:=(\d]))"
    rf"|允许的?{_TRANSLATE}{_DISTANCE}(?=[(:=]))"
    rf"(?:为|是|=|:)?",
    re.IGNORECASE,
)
# Spelled decimals are unambiguous when read digit by digit with a unit.
# Do not interpret approximate words, Chinese multipliers or mixed scripts.
_SPOKEN_DIGITS = "零一二三四五六七八九〇"
_DECIMAL_TEXT = str.maketrans(_SPOKEN_DIGITS + "点", "01234567890.")
_MM = re.compile(
    rf"(\d+(?:\.\d{{1,6}})?|[{_SPOKEN_DIGITS}]点[{_SPOKEN_DIGITS}]{{1,6}})"
    r"(?:mm|毫米)(?![a-z0-9.]|\d)(?:以内)?",
    re.IGNORECASE,
)
_ZERO = re.compile(
    r"(?:零(?:毫米|mm)?|0(?:\.0{1,6})?)(?=$|[,，。;；、!！?？]|并|且|但|同时|以内)", re.IGNORECASE
)
_REPEATED_CAP = re.compile(
    r"[,。;!](?:(?:请?注意|重申|提醒|再次?强调(?:一次)?)[,:]?)?"
    r"(?P<label>上限|限值)(?:是|为|=|:)?"
)


def _repeated_cap(compact, previous):
    """An adjacent restatement can confirm a cap, never set or change one."""
    if previous.re is not _MM or not (label := _REPEATED_CAP.match(compact, previous.end())):
        return None
    reading = _MM.match(compact, label.end())
    if (
        not reading
        or len(reading[1]) > 16
        or not re.match(r"$|[,。;!]", compact[reading.end() :])
        or _AMBIGUOUS_DIMENSION.match(compact, reading.end())
        or Decimal(reading[1].translate(_DECIMAL_TEXT))
        != Decimal(previous[1].translate(_DECIMAL_TEXT))
    ):
        return None
    return label.start("label"), reading.end()


# A unit on a measurement heading governs only that single reading.
# Reject another suffix, arithmetic and unsupported continuations.
_HEADING_MM = re.compile(
    r"\((?:mm|毫米)\)(?:为|是|[:=]|<=|≤)?(\d{1,9}(?:\.\d{1,6})?)(?:以内)?"
    r"(?=$|[,。;、!?]|并|且|但|同时)",
    re.IGNORECASE,
)
_AMBIGUOUS_DIMENSION = re.compile(
    r"(?:左右|上下|及?以上|每(?:一?[个条]?)?(?:边|侧|轴|次|方向|孔|焊盘)|分别|至|到|平方|立方|"
    r"的(?:[半零一两二三四五六七八九十百千万\d]|倍)|(?:再|需要|然后)?(?:加上?|减去?|乘以?|除以?)"
    r"(?=\d|[半一二三四五六七八九十])|(?:和|或)(?:原来的)?\d|以下或|区间内取|"
    r"[+~～±/^%*×÷−–—<>≤≥-]|[,，]\d+(?!\d|个|页|份|条|项|颗|种|次|片|根|枚|组|对|焊盘|引脚))"
)
_EDGE_DIRECTION = re.compile(
    rf"(?:{_ALONG_EDGE}|板边方向)的?(?:允许|可以?)?$",
    re.IGNORECASE,
)
# A standalone direction and an explicit scalar ceiling can coexist.
# Keep analysing the ceiling. The one-way constraint still vetoes a plan.
# Anchor both ends so another component, a dimension or a board action
# cannot be included in a deferred clause.
_DIRECTION_CLAUSE = re.compile(
    rf"(?:^|(?<=[,。;!?]))(?:(?:只|仅)(?:准|许|能|允许|可|可以)|{DENY}|不|需要)?"
    r"(?:(?:朝|向|往|沿)着?(?:(?:板|壳)?[内外上下左右前后](?:方|侧)?|[XY][+\-−](?:方向)?)"
    r"(?:移动|平移|偏移|挪动?|微调|移位|走)?"
    r"|(?:位移|移动|平移|挪动)方向(?:为|是|[:=])?[XY][+\-−])"
    r"(?=$|[,。;!?])",
    re.IGNORECASE,
)
_POSITION = r"(?:(?:安装|装配|放置|中心|贴装)?(?:位置|[坐座]标|落点)|安装点|(?:安装|封装|器件|元件)中心点?|中心点|定位点|原点)"
_PRIOR_PART = r"(?<!新)(?:原|旧|老)(?:器件|件|料|型号|连接器|接口)"
_ORIGINAL = (
    rf"(?:原位(?!置)|原地(?!址)|原址|(?:原[来有始先]?|现有|当前|现在|旧|老|相?同一?个?)的?(?:{_POSITION}|地方)"
    rf"|{_PRIOR_PART}(?:(?:原来|原先|之前)?所[在处]的?(?:{_POSITION}|地方)|的?(?:安装)?中心点?))"
)
_REFERENCE_SITE = rf"(?:{_ORIGINAL}|{_PRIOR_PART}的?(?:原位|{_POSITION}))"
_RETAIN = r"(?:保持|保留|维持|沿用|固定|锁定)"
_EXCHANGE = r"(?:换件|换型|替换|更换|换料|换掉|代换|替代|改型|换)"
_STILL = (
    rf"(?:(?:保持|维持)?(?:不变|不动|固定|原样|原状|现状|原值|照旧|冻结|锁死|锁定|原封不动)|(?:{DENY}|不)"
    r"(?:(?:与|和|跟|相对)(?:原件|原来|旧件|旧器件))?"
    r"(?:(?:发生|有(?:所)?|产生|出现)(?:任何|丝毫|一点|一丁点|一丝)?)?"
    r"(?:改变|变化|变动|更改|修改|改动?|移动|调整|挪动?|变|动|偏移|平移|偏差))"
)
_RESTRICT = (
    r"(?:(?:只|仅)(?:能|许|准|允许|可|限于?)?|(?<![不无局])(?<!没有)限(?:于|定为?|制在)?|"
    r"必须|(?<!不)(?<!不再)(?<!没有)要求|务必|"
    r"(?<!不)一定要?|(?<!无)须|应当?)"
)
_AXIS_JOIN = r"(?:和|与|及|、|,|/|&)?"
_AXES = (
    rf"(?:X[轴向]?(?:坐标)?{_AXIS_JOIN}Y[轴向]?|Y[轴向]?(?:坐标)?{_AXIS_JOIN}X[轴向]?"
    rf"|横(?:坐标)?{_AXIS_JOIN}纵|纵(?:坐标)?{_AXIS_JOIN}横)"
)
_LOCATION = rf"(?:(?:原有|原来|原先|当前|现在|现有)的?)?(?:{_AXES}(?:的|两个|两轴|两方向)?(?:{_POSITION})?|{_POSITION})"
_SAME = r"(?:完全|严格|绝对|始终|保持|维持|相互|相)?(?:一致|相同|一模一样|一样|重合|不变|相符)"
_OBLIGATION = r"(?:均|都|也|还|要|须|需|得|务必|应当?|必须|一定|仍然?|保持|维持|一律){0,4}"
_PREVIOUS = r"(?:原件|原器件|原连接器|原[来先有始]?|之前|以前|过去|现在|当前|现有|旧件|旧器件|旧型号|换型前|更换前|老(?=的))"
_EQUIVALENT = (
    rf"{_LOCATION}{_OBLIGATION}(?:(?:跟|与|和|同){_PREVIOUS}的?(?:{_LOCATION})?)?"
    rf"{_OBLIGATION}(?:完全|严格)?{_SAME}"
    rf"|(?:跟|与|和|同){_PREVIOUS}的?{_LOCATION}{_OBLIGATION}{_SAME}"
)
_INSTALL = r"(?:安装|落|装|放置|贴装|放|焊接|焊|位|留|固定|保持|复装|换)(?:在|回到?|到|于)"
_ORIGIN_ONLY = re.compile(
    rf"(?:{_RESTRICT})?(?:在|按|于)?(?:{_ORIGINAL}|就地)(?:上|处)?(?:进行|完成|实施|做|直接)?{_EXCHANGE}"
    rf"|(?:{_RESTRICT})?(?:仍然?)?{_INSTALL}{_REFERENCE_SITE}"
    rf"|(?:在|于|按)?{_ORIGINAL}(?:上)?(?:重新)?(?:安装|装配|贴装|放置|装好|焊接)"
    rf"|(?:照|按|沿用|占用){_REFERENCE_SITE}(?:装配|安装|贴装|装)?"
    rf"|(?:在|于|按){_ORIGINAL}(?:上|处)?(?:进行|完成|实施|执行|达成)"
    rf"|{_EQUIVALENT}"
    rf"|{_AXES}(?:两轴|两方向|均|都)?{_OBLIGATION}(?:同时)?{_STILL}"
    rf"|(?:{_RESTRICT}|{_RETAIN})(?:在|按|于|对准)?{_ORIGINAL}"
    rf"|(?:{DENY}|不)(?:离开|偏离|脱离|改变|更改|改动|调整){_ORIGINAL}"
    rf"|(?:{_ORIGINAL}|{_LOCATION})(?:(?:和|与|及|、)(?:角度|朝向|方向|安装面))?"
    rf"(?:都|均|也|绝对?|坚决|必须|务必|应当?|要|须|需|全部|一律|一点|丝毫|一丝|一丁点){{0,3}}{_STILL}"
    rf"|{_ORIGINAL}(?:予以|继续)?(?:保留|维持|保持|固定|锁定)"
    rf"|(?:{_RETAIN}){_POSITION}(?:不变|不动)?"
    rf"|(?:保持|维持)(?:不变|原样|原状|现状)的(?:只有|仅有|是){_LOCATION}"
    rf"|(?:{DENY}|不)(?:改变|变更|改动?|更改|调整|移动?|动|挪动?)(?:任何)?{_POSITION}"
    rf"|(?:{DENY}|不)(?:重新定位|(?:发生|出现|产生)(?:任何)?{_POSITION}(?:变化|改变|变动))"
    rf"|(?:{DENY}|不)(?:移动|挪动?|偏移)(?:哪怕|即使)?(?:一点点?|一丁点|丝毫)(?!\d)"
    rf"|一毫米(?:也|都)(?:{DENY})(?:移动|挪动?|偏移)"
    rf"|(?:零位移|无位移|(?:{DENY}|不)(?:有|发生|产生|出现)(?:任何的?)?(?:位移|偏移|移动))"
    rf"|{_TRANSLATE}(?:量|距离)?(?:必须|要求)?(?:为|是|=)?"
    r"(?:零|0(?:\.0{1,6})?)(?:mm|毫米)?(?=$|[,。;、!?]|并|且|但|同时|以内)",
    re.IGNORECASE,
)
_FIXED = (
    r"开孔|侧孔|孔位|孔口|原孔|窗口|面板|壳体|外壳|机壳|原壳|旧壳|壳子|"
    r"板框|板子|板边|PCB|按键|开关|按钮|灯窗|灯位|指示灯|LED|安装孔|螺丝孔?|支柱|螺柱|"
    r"固定孔|定位孔|其[余他它](?:器件|元件)|焊盘|过孔|线长"
)
_PORT = r"(?:新(?:的)?)?(?:(?:USB(?:-?C)?)?接口|连接器|接插件|插座|端口|USB-?C)|新件|替代件|替代型号|新器件|替换件|新料|新型号"
_UNSPECIFIED = r"(?:那个|某个|某一|某)(?:器件|元件|零件|东西|部件|物体)?|这里|该处|它|其"
_OBJECT = re.compile(
    rf"(?P<subject>{_FIXED}|{_PORT}|(?<![A-Z0-9_])[A-Z]+\d+|{_UNSPECIFIED})"
    r"(?:的|也|都|均|一并|一起|仍然?|一直|始终|依旧|要|须|必须|请|可|可以|允许|只能|只许|保持|保留|维持|限制|原有|原来){0,5}$",
    re.IGNORECASE,
)
_OPTIONAL = re.compile(
    r"(?:无需|无须|不必|不用|不需要|不要求|不强求|不一定|不强制|(?:不|没有|无)(?:局限|限定|限制|限|拘泥)(?:于|在|为)?|"
    r"并非|而非|不是|不再要求|没有要求|没有|没有?必要|允许不|可以不)"
    r"(?:再|让|使|必须|一定|只能|要|在|按|保持|严格){0,3}(?:这[个只枚]|该|此)?$"
)
_NOT_REQUIRED = re.compile(
    r"(?:这[一条个]?(?:限制|条件|要求))?(?:与否不限|不是必须|并非必需|不作要求|不需要|(?:只是)?可选项?|非强制要求|取消|"
    r"(?:无需|不用|不必|无须)(?:保持|保留|维持|固定|锁定))的?"
    r"(?=$|[,，。;；、!！?？]|但|并|且|同时)"
)
_NO_BUDGET = re.compile(
    rf"(?:(?:无需|无须|不必|不用|不需要|不)限制{_TRANSLATE}(?:量|距离)?"
    rf"|{_TRANSLATE}(?:量|距离)?(?:不设上限|不限(?:制)?))"
    r"(?=$|[,。;、!?]|并|且|但|同时)"
)
_MUST_MOVE = re.compile(
    rf"(?<![不无])(?:必须|务必|一定|需要|要求)要?(?:挪动?|平移|移动|偏移|移位|(?:改变|调整){_POSITION})"
)
_UNRESOLVED = re.compile(
    r"(?:\d|[一二三四五六七八九十半两])(?:[.点]\d+)?(?:mm|mil|μm|um|毫米|微米|厘米|公分|英寸|英分|丝(?!毫)|度)"
    r"|(?:[XYZ]|[+-]?[Δδ][XYZ]|[XYZ]方向|偏差|公差|限位|位移|移动|偏移|平移|距离|限高|角度|转角)"
    r"(?:为|是|=|≤|≥|<|>|最多|至多|不得|不能|不超过|限于)?[-+.\d]"
    r"|(?:±|[+][-]|[+]/[-])\d|(?:往|向|朝)(?:内|外|左|右|上|下|前|后)|单向|微移"
    r"|(?:挪动?|平移|移动|偏移|调整|微调)(?:一点|一些|少许|很少|几|小半)"
    r"|(?:必须|务必|一定)要?(?:挪动?|平移|移动|偏移)|只考虑偏移"
    r"|(?:公差|容差|余量)(?:加倍|减半|放宽|增大|缩小|取消|改|调|放大)"
    rf"|(?:改变|放大|放宽|缩小|调整)(?:公差|容差|余量)|(?:焊盘|过孔|线长)(?:位置)?(?:{DENY}|不)(?:变化?|更?改|动)",
    re.IGNORECASE,
)
_CODE = r"[a-zA-Z0-9_+./-]{2,80}"
_SELECT = re.compile(
    rf"(?P<deny>(?:{DENY}|排除|不|禁用|拒绝)(?:直接|擅自|自行|马上|立即)?"
    rf"(?:(?:把|将)(?P<recipient>[A-Z]+\d+))?)?"
    rf"(?:换成|换为|更换成|更换为|改为|改用|替换成|替换为|指定|选用|只接受|仅接受|限定|只用|仅用|选"
    rf"|(?:目标|新|替换件)?(?:型号|料号)(?:必须|只能|限定)(?:用|为|是)?"
    rf"|(?(deny)(?:使用|用|换用)|(?!))"
    rf"|(?<=(?:排除|禁用|拒绝)))"
    rf"(?:[：:=])?[「“‘]?(?:型号|料号)?(?P<code>{_CODE})",
    re.IGNORECASE,
)
_ADDITIONAL_MODEL = re.compile(rf"(?:以及|和|与|及|或|、)(?P<code>{_CODE})")


def _models(text, ref, nets, brief):
    targets = set(named_models(text, ref))
    omitted = set()
    explicit = set()
    board_names = {ref.casefold(), *(n.casefold() for n in nets)}

    def model(part):
        return (
            re.search(r"[A-Za-z]", part)
            and re.search(r"\d", part)
            and not re.fullmatch(r"\d+(?:\.\d+)?(?:mm|mil|in)", part, re.IGNORECASE)
            and part.casefold() not in board_names
        )

    for match in _SELECT.finditer(brief.compact):
        part = match["code"].rstrip(".")
        if not model(part) or (match["recipient"] or ref).casefold() != ref.casefold():
            continue
        if match["deny"]:
            if (match["deny"] == "不能" and brief.compact[: match.start()].endswith("能")) or (
                match["deny"] == "不可以" and brief.compact[: match.start()].endswith("可")
            ):
                # A yes/no question such as “能不能用 X” contains a
                # negative word, but no instruction to exclude X.
                continue
            omitted.add(part)
            brief.record(match.span(), part, "model", "exclude_model", prohibited=True)
            end = match.end()
            while following := _ADDITIONAL_MODEL.match(brief.compact, end):
                other = following["code"].rstrip(".")
                if not model(other):
                    break
                omitted.add(other)
                end = following.end()
                brief.record((match.start(), end), other, "model", "exclude_model", prohibited=True)
        else:
            explicit.add(part)
            brief.record(match.span(), part, "model", "select_model")
    if {v.casefold() for v in explicit} & {v.casefold() for v in omitted}:
        raise ValueError("同一型号同时被指定和排除，请明确换型要求")
    return sorted((targets - omitted) | explicit), sorted(omitted)


def _owner(prefix, ref, refs, *, new_action=False):
    """Resolve the nearest noun at the predicate, never the whole sentence."""
    found = _OBJECT.search(prefix)
    if not found:
        return "implicit"
    noun = found["subject"]
    if noun.casefold() == ref.casefold() or re.fullmatch(_PORT, noun, re.IGNORECASE):
        return "port"
    previous = prefix[: found.start()]
    if re.fullmatch(_FIXED, noun, re.IGNORECASE) or noun.upper() in refs:
        if re.search(rf"(?:{re.escape(ref)}|{_PORT})[,;](?:与|和|及)$", previous, re.IGNORECASE):
            return "port"
        group = re.search(
            rf"(?:{re.escape(ref)}|{_PORT})(?:(?:和|与|以及|及|、)(?:{_FIXED}))*(?:和|与|以及|及|、)$",
            previous,
            re.IGNORECASE,
        )
        if group and not re.search(rf"(?:{_EXCHANGE}|换掉)$", previous[: group.start()]):
            return "port"
        if new_action and re.search(
            rf"(?:{_RETAIN}|适配|适应|匹配|兼容|配合|共用|合用|复用|限于|受制于|考虑到|由于|因为|为了?|基于|受)"
            r"(?:不改动?|沿用|装得?回|装入|装进)?(?:该|这个|现有|现成|当前|原有|原装|原始|原来|原先|旧有|已有|原|旧)?的?"
            r"(?:(?:外壳|机壳|原壳|旧壳|壳体|面板)上?的?)?$",
            previous,
        ):
            # The shell is the object of the preceding condition. A second
            # predicate can only govern the part being exchanged.
            return "implicit"
        return "fixed"
    if noun in ("它", "其"):
        # In a follow-up sentence, prefer a freshly named port over an
        # earlier explanation about the enclosure. An intervening switch
        # or board reference still makes the pronoun uncertain.
        mentions = list(
            re.finditer(
                rf"{_FIXED}|{_PORT}|(?<![A-Z0-9_])[A-Z]+\d+(?![A-Z0-9_])", previous, re.IGNORECASE
            )
        )
        if (
            not mentions
            or mentions[-1][0].casefold() == ref.casefold()
            or re.fullmatch(_PORT, mentions[-1][0], re.IGNORECASE)
        ):
            return "implicit"
    return "unclear"


def _position_terms(compact, ref):
    """Yield the location predicates separately from part and copper locks."""
    target = rf"(?:{re.escape(ref)}(?![A-Za-z0-9_])|{_PORT})"
    # A causative verb can put the part and its determiner between the
    # prohibition and a spatial predicate. Keep the complete span as evidence.
    departure = (
        rf"(?:{DENY}|不)(?:再)?(?:让|使|令)?(?:这|那|该|此)?(?:个|只|种|枚)?"
        rf"(?P<departing>{target}|它|其)(?:的?(?:安装)?(?:位置|中心|坐标))?"
        rf"(?:再|有所|明显)?(?:偏离|脱离|离开){_ORIGINAL}"
    )
    # In “保留 J1 的位置” the object is inside the predicate. Include the
    # verb too, so the generic move planner cannot turn it into a part lock.
    named = (
        rf"(?:{_RETAIN}|(?:{DENY}|不)(?:改变|变更|更改|调整|移动|挪动?|改动?))"
        rf"(?P<object>{target}|它|其)(?:在(?:原板|PCB|板子?|电路板)上)?的?(?:板上)?"
        rf"(?:{_ORIGINAL}|{_POSITION})(?:不变|不动)?"
        rf"|(?:安装|装|放置|贴装)(?:在|于){target}的?{_ORIGINAL}"
        rf"|(?:{DENY}|不)(?:再)?(?:对|让|使|将|把)?(?P<moving>(?:位号)?{target}|它|其)?"
        r"(?:相对(?:于)?(?:原件|旧件|原器件|旧器件))?"
        r"(?:进行|作出?|做出?|发生|产生|有|出现)?(?:任何|丝毫|一点|一丁点)"
        r"(?:形式|方向|大小|程度)?的?(?:位置改变|位置变化|位移|移动|挪动|偏移|移位|平移)"
        rf"|(?:{DENY}|不)对(?P<acted>(?:位号)?{target}|它|其)(?:进行|作出?|做出?)?(?:位移|平移|移位|移动|挪动|偏移)"
    )
    # An explicit replacement with a separate travel prohibition can still
    # change the part. A standalone component lock stays with the planner.
    motion = r"(?:移动|平移|挪动?|挪走|偏移|移位|移走)"
    move = rf"(?:{DENY}|不){motion}"
    end = r"(?=$|[,，。;；、!！?？]|并|且|但|同时|也|再)"
    # The board edge describes the axis of travel, not an independent
    # structure lock. A comparator after the verb belongs to the budget pass.
    edge = (
        rf"(?:{_ALONG_EDGE}{_OBLIGATION}(?:{DENY}|不)(?:再)?|(?:{DENY}|不)(?:再)?{_ALONG_EDGE})"
        rf"(?:{motion}|动|位移|补偿){end}"
    )
    # Distinguish a displacement predicate from a general part lock. The
    # right boundary leaves "偏移超过 0.3 mm" for the numeric parser.
    named += (
        rf"|(?:{DENY}|不)(?P<translated>(?:位号)?{target})(?:位移|移位|偏移|平移){end}"
        rf"|(?P<aligned>{target})的?(?:安装|贴装|装配)?中心(?:点|坐标|位置)?{_OBLIGATION}"
        rf"(?:跟|与|和|同){_PRIOR_PART}的?(?:安装|贴装|装配)?中心(?:点|坐标|位置)?"
        rf"{_OBLIGATION}{_SAME}"
    )
    bare = rf"(?:^|(?<=[,，。;；、!！?？])){move}{end}"
    if re.search(rf"{_EXCHANGE}(?!前)", compact):
        # “都不能动” can qualify files as well as physical parts. A shared
        # position veto must actually name the port in its subject list.
        group = rf"{target}(?:(?:和|与|及|以及|、)(?:{_FIXED}|{target}|[A-Z]{{1,12}}\d{{1,8}}))*"
        bare = (
            rf"{move}(?:(?:这|该|此)(?:个|枚|只)?)?(?P<recipient>{target}|它)?{end}"
            rf"|(?P<grouped>{group})[均都](?:{DENY}|不)动{end}"
            rf"|(?:{DENY}|不)(?:把|将)(?P<moved>{target}|它){motion}{end}"
            rf"|(?:{DENY}|不)(?:让|使)(?P<actor>{target}){motion}{end}"
        )
    # A zero-displacement prerequisite constrains the replacement. Quantity
    # intensifiers such as “一毫米也不许动” do not specify a nonzero allowance.
    condition = (
        rf"(?:条件|前提)(?:是|为)(?:无需|不用|不必|不需要){motion}(?:它|{target})?{end}"
        rf"|(?:如果|倘若|若|要是)(?:必须|需要?|要|得)(?:{motion}|动{_POSITION})"
        rf"(?:就|则)(?:{DENY}|不){_EXCHANGE}{end}"
        rf"|(?:{DENY}|不)换(?:安装)?(?:位置|坐标|落点)"
        rf"|(?:放|装|焊)(?:回)?{_REFERENCE_SITE}(?=就好|即可|就行)"
        rf"|(?:{_LOCATION}|前后左右|上下左右)?(?:一点点?|一丝一毫|一毫米|一丁点)(?:都|也)"
        rf"(?:{DENY}|不)(?:往旁边|向旁边)?(?:{motion}|动|变|改变|改动?){end}"
        rf"|新旧(?:两)?(?:款|件|个|器件|元件|型号)?的?(?:安装)?中心(?:点|坐标|位置)?{_OBLIGATION}"
        rf"(?:(?:跟|与|和|同){_PREVIOUS}的?(?:{_LOCATION})?)?{_OBLIGATION}{_SAME}"
        rf"|(?:跟|与|和|同){_PREVIOUS}{_OBLIGATION}(?:安装|放|装)?在(?:同一|相同)个?{_POSITION}上?"
    )
    # A position prohibition may name a protected object between the verb
    # and the datum. Keep the object in the quoted evidence as well.
    local = (
        rf"(?:{DENY}|不)(?:改变|改动?|调整|移动|挪动?|更改|变更)"
        rf"(?P<structure>{_FIXED})的?{_POSITION}"
        rf"|(?P<others>其[它他余]){_POSITION}{_OBLIGATION}{_STILL}"
    )
    waived = rf"{_ORIGINAL}(?={_NOT_REQUIRED.pattern})"
    inquiry = rf"(?P<inquiry>{_ORIGINAL}(?:能不能|是否可以|能否|可不可以){_EXCHANGE})"
    stated = rf"(?:还|仍然?)?在{_ORIGINAL}{end}"
    # A chosen option fixes the part, while a bare proposal remains
    # unresolved. Never choose a position from a question or a proposal list.
    chosen = (
        rf"(?:已经?|现已|正式|明确)?(?:确认|批准|同意|采用|选定|决定采用|敲定)(?:了|过|采用)?"
        rf"(?:本次|这个|该)?{_ORIGINAL}(?:{_EXCHANGE})?(?:方案|选项|方式){end}"
    )
    # A single coordinate is not a radial limit. Keep both the noun and
    # the predicate in one span so “横坐标不动” never becomes “坐标不动”.
    coord = r"(?:(?<![A-Z_])[XY](?:轴|方向|向)?(?:坐标)?(?![A-Z0-9_])|[横纵]坐标)"
    fix = rf"(?:锁定|冻结|固定|(?:{DENY}|不)(?:改变|修改|变更|移动|更改|改动?|动|调整))"
    pair = rf"{fix}(?:(?P<both_owner>{target})的?)?{_AXES}(?:坐标|两轴|两方向)?"
    axis = (
        rf"(?P<axis>{coord}{_OBLIGATION}(?:{_STILL}|保持原位)"
        rf"|{fix}(?:(?P<axis_owner>{target})的?)?{coord})"
    )
    # A bare noun is evidence only if an adjacent modal explicitly waives it.
    phrases = (
        rf"{departure}|{named}|{pair}|{local}|{condition}|{inquiry}|{chosen}|{edge}|{_ORIGIN_ONLY.pattern}|{axis}|{bare}|"
        rf"{waived}|{stated}|(?P<bare>{_ORIGINAL})"
    )
    return (
        term
        for term in re.finditer(phrases, compact, re.IGNORECASE)
        if not term["bare"] or _OPTIONAL.search(compact[: term.start()])
    )


def _max_shift(text, ref, refs, brief):
    """Return the tightest cap, unconsumed instructions and unresolved scope.

    The generic planner interprets a fixed position as an immutable part.
    Only remove spans already bound to a position predicate on this port.
    Keep whitespace and separators elsewhere, especially between net names.
    """
    if re.search(r"\d\s+\d", text):
        raise ValueError("数字中含空格，请用一项明确的毫米数指定上限")
    indices = [i for i, ch in enumerate(text) if not ch.isspace()]
    compact = brief.compact
    caps = []
    pending = []
    axes = []
    consumed = list(brief.file_actions)
    consumed.extend(record_dimensions(brief, ref))
    for term in _position_terms(compact, ref):
        prefix = _EDGE_DIRECTION.sub("", compact[: term.start()])
        if term["structure"] or term["others"]:
            subject = term["structure"] or term["others"] + "位置"
            brief.record(
                term.span(), subject, "shift", "preserve", scope="structure", prohibited=True
            )
            consumed.append(term.span())
            continue
        if term["inquiry"]:
            brief.record(
                term.span(), ref, "shift", "hypothetical", scope="analysis", explicit=False
            )
            consumed.append(term.span())
            continue
        subject = (
            term[term.lastgroup]
            if term.lastgroup and term.lastgroup not in {"bare", "axis"}
            else None
        )
        if term["axis_owner"] or (subject and subject not in ("它", "其")):
            owner = "port"
        else:
            owner = _owner(
                prefix + (subject or ""),
                ref,
                refs,
                new_action=bool(re.search(rf"{_EXCHANGE}$|^{_RESTRICT}", term[0])),
            )
        noun = _OBJECT.search(prefix)
        start = term.start()
        # "原件位置固定，新件允许补偿" explicitly distinguishes the frozen
        # baseline and the proposed part. An unqualified J1 lock still wins.
        if (
            not subject
            and (prior := re.search(r"(?:旧(?:件|料|器件)|原件)的?$", prefix))
            and re.match(
                r"[,;。]?(?:而|但)?(?:新件|新料|新器件|替代件)(?:可|允许|能|最多)",
                compact[term.end() :],
            )
        ):
            brief.record(
                (prior.start(), term.end()),
                "原件",
                "shift",
                "preserve",
                scope="original",
                prohibited=True,
            )
            consumed.append(term.span())
            continue
        if noun and not subject and owner in ("fixed", "port"):
            start = noun.start()
        if owner == "fixed":
            brief.record(
                (start, term.end()),
                noun["subject"],
                "shift",
                "preserve",
                scope="structure",
                prohibited=True,
            )
            continue
        consumed.append(term.span())
        # A modal may govern the predicate through its subject, as in
        # “不要求 J1 原位替换”. Never cross a clause or an unrelated action.
        modal = prefix
        if (
            noun
            and not subject
            and (owner == "port" or (owner == "implicit" and noun["subject"] in ("它", "其")))
        ):
            modal = prefix[: noun.start()]
        optional = _OPTIONAL.search(modal)
        waiver = _NOT_REQUIRED.match(compact, term.end())
        if optional or waiver:
            brief.record(
                (optional.start() if optional else start, waiver.end() if waiver else term.end()),
                ref,
                "shift",
                "not_required",
            )
            continue
        # A reported question about the direct state is a hypothesis. It
        # cannot waive an earlier imperative, even in the same paragraph.
        if (question := re.search(r"(?:能否|是否可以|可不可以|能不能)$", modal)) and any(
            row["effect"] == "analysis_only" for row in brief.basis
        ):
            brief.record(
                (question.start(), term.end()),
                ref,
                "shift",
                "hypothetical",
                scope="analysis",
                explicit=False,
            )
            continue
        if owner == "unclear":
            pending.append(f"无法确定“{term[0]}”限制的是哪个对象，请明确 {ref} 的位置要求。")
        elif re.search(rf"(?:{DENY}|不|避免)$", modal):
            pending.append(f"“{term[0]}”被否定，不能推断 {ref} 必须移动的方向或距离。")
        elif term["axis"]:
            # Resolve the owner and negation before joining separate axes.
            axes.append(
                (start, term.end(), "X" if re.search(r"[X横]", term[0], re.IGNORECASE) else "Y")
            )
            continue
        else:
            caps.append(0.0)
            brief.record((start, term.end()), ref, "shift", "limit", prohibited=True, value=0.0)
            if re.search(r"角度|朝向|方向|安装面", term[0]) and not re.search(r"任何方向", term[0]):
                brief.record((start, term.end()), ref, "orientation", "preserve", prohibited=True)
            elif orientation := re.match(
                r"(?:与|及|、|和)(?:板面|朝向|方向|角度|安装面)", compact[term.end() :]
            ):
                brief.record(
                    (start, term.end() + orientation.end()),
                    ref,
                    "orientation",
                    "preserve",
                    prohibited=True,
                )
            continue
        brief.record((start, term.end()), "待确认", "shift", "pending", explicit=False)

    if axes:
        if {axis for _, _, axis in axes} == {"X", "Y"}:
            caps.append(0.0)
        for start, end, axis in axes:
            if 0 in caps:
                brief.record((start, end), ref, "shift", "limit", prohibited=True, value=0.0)
            else:
                brief.record((start, end), ref, "shift", "pending", explicit=False)
                pending.append(
                    f"“{compact[start:end]}”仅约束 {axis} 轴。请确认 {ref} 是否须保持原位，或说明沿板边允许的最大位移。"
                )

    # An explicit waiver describes this predicate only. It cannot clear a
    # separate numeric ceiling, position lock or request to wait.
    for waiver in _NO_BUDGET.finditer(compact):
        if _owner(compact[: waiver.start()], ref, refs) in ("port", "implicit"):
            brief.record(waiver.span(), ref, "shift", "not_required")
            consumed.append(waiver.span())

    # Named movement after a verb has an explicit recipient ("补偿 J1 至多…").
    budget = re.compile(
        rf"{_TRANSLATE}{re.escape(ref)}(?:的?距离)?{_UPPER_BOUND}(?:为|是|=|:)?|{_BUDGET.pattern}",
        re.IGNORECASE,
    )
    for match in budget.finditer(compact):
        # Only zero is independent of units. Require a complete token so a
        # missing unit, decimal comma or unsupported range cannot round to zero.
        value = (
            _MM.match(compact, match.end())
            or _ZERO.match(compact, match.end())
            or _HEADING_MM.match(compact, match.end())
        )
        if not value and (
            unresolved := re.match(
                r"(?:待|未|尚未|暂未|还没(?:有)?)(?:定|给出|确定|确认|提供|明确|决定|测量|测好|测完)",
                compact[match.end() :],
            )
        ):
            stop = match.end() + unresolved.end()
            brief.record((match.start(), stop), ref, "shift", "pending", explicit=False)
            pending.append(f"{ref} 的位移上限尚未确定。请补充非负毫米数或明确要求原位。")
            consumed.append((match.start(), stop))
            continue
        if (
            not value
            or (value.re is _MM and len(value[1]) > 16)
            or _AMBIGUOUS_DIMENSION.match(compact, value.end())
        ):
            raise ValueError("请用非负毫米数给出位移上限，例如“位移不超过 0.30 mm”")
        prefix = _EDGE_DIRECTION.sub("", compact[: match.start()])
        # “沿用壳体\n位移上限…” and “受限于旧壳最多移动…” start a
        # new predicate. A bare heading like “壳体位移上限” does not.
        line_break = match.start() > 0 and re.search(
            r"[\r\n]", text[indices[match.start() - 1] + 1 : indices[match.start()]]
        )
        predicate = line_break or re.match(rf"(?:{_UPPER_BOUND}|{DENY})", match[0])
        owner = _owner(prefix, ref, refs, new_action=bool(predicate))
        if owner in {"fixed", "unclear"} or _OPTIONAL.search(prefix):
            suggestion = (
                f"若限制的是接口，请写“{ref} 沿板边位移上限 {value[0]}”。"
                if prefix.endswith("板边")
                else "请明确对象和范围。"
            )
            pending.append(f"无法将“{match[0]}{value[0]}”确认为 {ref} 的位移上限。{suggestion}")
            brief.record((match.start(), value.end()), "待确认", "shift", "pending", explicit=False)
        else:
            caps.append(0.0 if value.re is _ZERO else float(value[1].translate(_DECIMAL_TEXT)))
            brief.record(
                (match.start(), value.end()),
                ref,
                "shift",
                "limit",
                prohibited=caps[-1] == 0,
                value=caps[-1],
            )
            if repeated := _repeated_cap(compact, value):
                brief.record(
                    repeated, ref, "shift", "limit", prohibited=caps[-1] == 0, value=caps[-1]
                )
                consumed.append(repeated)
        consumed.append((match.start(), value.end()))

    if 0 in caps:
        for match in _MUST_MOVE.finditer(compact):
            value = _MM.match(compact, match.end())
            if not value or float(value[1].translate(_DECIMAL_TEXT)) != 0:
                pending.append(f"{ref} 既要求原位又要求移动，请明确是否允许补偿。")
            consumed.append((match.start(), value.end() if value else match.end()))

    remaining = []
    start = 0
    for left, right in sorted(consumed):
        if start <= indices[left]:
            remaining.append(text[start : indices[left]])
        start = max(start, indices[right - 1] + 1)
    remaining.append(text[start:])
    wording = "；".join(remaining)
    # A consumed position command must not leave its subject as the
    # last member of an earlier comma-separated lock list.
    wording = re.sub(
        rf"[,，、](?=\s*(?:{re.escape(ref)}|{_PORT})\s*的?\s*；)",
        "；",
        wording,
        flags=re.IGNORECASE,
    )
    # An unconsumed dimension, direction or tolerance is a separate requirement.
    # Never silently treat '<' as '<=', or an explicit translation as a cap.
    if _UNRESOLVED.search(re.sub(r"\s+", "", wording)):
        raise ValueError(
            "未能安全解释尺寸、方向或焊盘约束。目前只接受“位移不超过 0.30 mm”式上限或“原位换型”"
        )
    return min(caps, default=None), wording, pending


def same_land_limits(text, ref, refs):
    """Use the same displacement reader even without the ten-pad fixture.

    The original B3 command still goes through the ordinary lock reader.
    A budget does not cancel an explicit instruction to keep a part locked.
    """
    brief = Brief(text)
    cap, _, pending = _max_shift(brief.normalized, ref, refs, brief)
    return {"max_shift_mm": cap, "clarifications": pending, "basis": brief.ordered()}


def _verbs(text, ref):
    """Express common prohibitions in the existing planner's vocabulary."""
    text = re.sub(r"切忌|切勿", "禁止", text)
    text = re.sub(r"锁住", "锁定", text)
    text = re.sub(r"原封不动", "保持不变", text)
    text = re.sub(r"铜线路|线路", "走线", text)
    text = re.sub(r"重拉|重画走线", "重布", text)
    text = re.sub(rf"({DENY}|不)(?:重新)?拉线", r"\1改线", text)
    text = re.sub(r"绝(?=不能)|丝毫(?=不能)|千万(?=别)", "", text)
    text = re.sub(rf"({DENY}|不)\s*(?:触碰|碰)", r"\1动", text)
    text = re.sub(rf"({DENY}|不)\s*动线(?!宽|长|距)", r"\1改线", text)
    text = re.sub(rf"(?:^|(?<=[，,。!！;；\n]))\s*(?:绝对|绝)(?={DENY})", "", text)
    noun = rf"(?:{re.escape(ref)}(?![A-Za-z0-9])|接口|接插件|连接器)"
    action = r"(?:移位|挪动?|偏移?|移|调|动)(?!动|整|超过|大于|线)"
    for pattern in (
        rf"({noun})\s*(?:必须|一定|也)?\s*(?:锁定|(?:{DENY}|不){action})(?=\s*[,，。;；!！\n]|$)",
        rf"(?:{DENY}|不){action}\s*({noun})",
    ):
        text = re.sub(pattern, r"禁止移动 \1", text, flags=re.IGNORECASE)
    return text


def _movement_phrases(text, ref):
    """Separate two complete instructions without dropping a second designator."""
    text = re.sub(rf"(?:(?:允许|可以){MOVE}的?只有|(?:移动|改动)范围仅限(?:于)?)", "只能移动", text)
    text = re.sub(r"(安装孔|指示灯|按键)(?:必须|务必|一定)不变", r"\1禁止移动", text)
    # Only an unqualified translation ban is a lock. A destination or
    # displacement after the verb still goes to the shared conflict check.
    text = re.sub(
        rf"(安装孔|指示灯|按键)\s*{DENY}\s*平移(?=\s*[,，。；;！!\n]|$)",
        r"\1禁止移动",
        text,
    )
    target = rf"(?<![A-Za-z0-9_]){re.escape(ref)}(?![A-Za-z0-9_])"
    # An excluded model has its own object. Do not also turn the topic
    # ("J1 禁止换成 …") into a ban on all exchanges by the legacy planner.
    text = re.sub(
        rf"({DENY}|不)\s*(?:把|将)\s*({target})\s*(?=(?:更换|替换|换)[成用为])",
        r"\2；\1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"({target})\s*(?=(?:{DENY}|不)\s*(?:更换|替换|换)[成为用])",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )
    # The preceding designator is a topic when the verb has its own
    # explicit object. “J1 先别改动 PCB 文件” cannot imply a lock on J1.
    text = re.sub(
        rf"({target}(?:\s*(?:和|与|及|、)\s*(?:{_FIXED}))*\s*(?:都|均)?)\s*(?=(?:暂时|暂且|暂|先)?\s*(?:{DENY}|不)\s*"
        rf"(?:改动?|修改|调整|移动|动)\s*(?:{_FIXED}|板厚|电路板|原理图|工程|项目|文件|副本))",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )
    # The shared parser reads comma-separated objects as a single list.
    # Use a hard boundary only when the second list has its own lock verb.
    frozen = rf"{ITEM}(?:\s*(?:以及|和|与|、|,)\s*{ITEM})*\s*(?:的?{_POSITION})?{EMPHASIS}(?:{DENY}|不|锁定|固定)"
    return re.sub(
        rf"((?:只|仅)(?:允许|可|能|准|许)?\s*{MOVE}\s*{target})\s*,(?=\s*{frozen})",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )


def _network_phrases(text, nets):
    # Only resolve separators for complete identifiers known on the board.
    names = {n.casefold(): n for n in nets}
    token = re.compile(r"[A-Za-z0-9_+./-]+")

    def split_group(found):
        value = found[0].rstrip(".")
        if value.casefold() in names:
            return found[0]
        pieces = re.split(r"[/+]", value)
        if len(pieces) > 1 and any(p.casefold() in names for p in pieces):
            unknown = [p for p in pieces if p.casefold() not in names]
            if unknown:
                raise ValueError("未能确定网络名称 " + "、".join(unknown))
            return "和".join(pieces)
        return found[0]

    text = token.sub(split_group, text)
    text = re.sub(
        rf"(?:暂时|暂且|暂|先)(?=\s*(?:{DENY}|不)\s*(?:重布|改线|改动?|动|修改)\s*(?:走线|铜线|布线))",
        "",
        text,
    )
    # In a protected list, a structure before “布线” does not narrow that
    # noun to just some of the board's traces.
    text = re.sub(
        rf"((?:{DENY}|不)(?:移动|改动?|变更|修改|更改|改变|动|调整)"
        rf"(?:(?:{_FIXED})(?:、|与|和|及))+)(?:布线|走线|铜线)(?=[、与和及,，。;；]|$)",
        r"\1；禁止改线；",
        text,
    )
    name = (
        r"(?<![A-Za-z0-9_+./-])(?:"
        + "|".join(re.escape(n) for n in sorted(nets, key=lambda n: (-len(n), n)))
        + r")(?![A-Za-z0-9_+./-])"
    )
    # The document reader already saw the original list. Split only a
    # prohibition shared by a document and complete, board-known nets so
    # that the route reader can still preserve each named trace.
    document = (
        r"(?:新的?|当前|本次)?(?:工程|项目|PCB|原理图|电路板|板子|文件|副本|拷贝)(?:文件|副本)?"
    )
    join = r"\s*(?:和|及|与|以及|、)\s*"
    wire = rf"(?:网络\s*)?{name}(?:\s*的?(?:网络|走线|铜线|线路|布线))?"
    wires = rf"{wire}(?:{join}{wire})*"
    ban = rf"(?:{DENY}|不)\s*(?:修改|改动?|更改|动|碰)"
    text = re.sub(
        rf"(?P<verb>{ban})\s*(?P<doc>{document}){join}(?P<nets>{wires})"
        r"(?=\s*[,，。;；!！\n]|$)",
        r"\g<verb>\g<doc>；保护\g<nets>",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?P<nets>{wires}){join}(?P<doc>{document})\s*(?:均|都|一律)?\s*(?P<verb>{ban})"
        r"(?=\s*[,，。;；!！\n]|$)",
        r"保护\g<nets>；\g<doc>\g<verb>",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?P<doc>{document}){join}(?P<nets>{wires})\s*(?:均|都|一律)?\s*(?P<verb>{ban})"
        r"(?=\s*[,，。;；!！\n]|$)",
        r"\g<doc>\g<verb>；保护\g<nets>",
        text,
        flags=re.IGNORECASE,
    )
    if re.search(rf"(只|仅)[^,，。;；\n]*{name}\s*或\s*{name}", text, re.IGNORECASE):
        raise ValueError("限定重布范围不能包含未决选项，请列明可以改动的完整网名")
    text = re.sub(rf"({name})\s*或\s*(?={name})", r"\1和", text, flags=re.IGNORECASE)
    # Reject unsupported exceptions and open-ended enumerations before an
    # ordinary two-name prefix could be consumed as a complete declaration.
    if re.search(
        rf"{name}\s*(?:和|或|及|与|以及|、|还有)\s*(?:其[他它余]|未知|未命名|未定义|不存在|外部)"
        rf"|(?:只|仅)(?:许|能|可|允许)?(?:改动?|重布|动)除"
        rf"|(?:不|{DENY})移动和重布|未定义网|未命名网|(?:器件|元件)和线"
        rf"|(?:不|{DENY})(?:剪|切)断|(?:不|{DENY})移动任何支线",
        text,
        re.IGNORECASE,
    ):
        raise ValueError("无法确定走线保护范围，请用板上完整网名或明确说明禁止改线")
    # Separate a second prohibition after an allowlist first. Otherwise
    # “只改 VBUS，CC1 禁止动” could be misinterpreted as permission for CC1.
    text = re.sub(
        rf"((?:仅|只)(?:允许|能|许|准)?(?:重布|动|调整|改动?|修改|改变)\s*{name}"
        rf"(?:\s*(?:和|及|与|、|[,，])\s*{name})*?)\s*[,，](?=\s*{name}\s*(?:{DENY}|不动|保护|必须))",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"({name})(?:\s*[/+、&及,，]\s*|\s+)(?={name})", r"\1和", text, flags=re.IGNORECASE
    )
    text = re.sub(
        rf"({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:都|必须)?保护(?=\s*[,，。;；\n！!]|$)",
        r"保护 \1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?:保留|保持)\s*(?={name}(?:\s*(?:和|与|以及)\s*{name})*\s*(?:[,，。;；\n！!]|$))",
        "保护 ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?:不|{DENY})(?:修改|改动?|重布|动)\s*除(?:了)?\s*"
        rf"({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:之|以)?外的?(?:任何|其他|其余)?(?:走线|网络|铜线)",
        r"除了\1外其他走线不变",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(?:[一二两三四五六七八九十]|\d+)\s*个\s*网络", "网络", text)
    # An unrelated noun may not be mapped to GND or VBUS by convention.
    if re.search(
        rf"(?:电源|信号|接地|(?<!原)地|屏蔽)(?:线路|走线|线|网(?:络)?)?\s*(?:必须|都|一律)?\s*(?:保持|保护|{DENY}|不动)"
        rf"|(?:(?:{DENY}|不)?(?:动|修改|改|重布)|保护|锁定)\s*(?:全部|所有)?(?:电源|信号|接地|地|屏蔽)(?:线路|走线|线|网(?:络)?|(?=[，,。;；\n！!]|$))",
        text,
    ):
        raise ValueError("请用原板上的具体网名列出需保留的铜线，不能猜测电源、地线或屏蔽网络")
    text = re.sub(rf"(?:坚决|绝对|一定要)(?=\s*{DENY})", "", text)
    text = re.sub(r"(?<=走线)照旧", "保持不变", text)
    text = re.sub(
        rf"(?:保持(?:铜线|布线|走线)不动|(?:走线|铜线|布线){DENY}变|(?:{DENY}|不)对(?:走线|布线|铜线)做任何改动)",
        "所有走线保持不变",
        text,
    )
    text = re.sub(
        rf"(^|[，,。;；\n])\s*(?:保护(?:所有)?(?:走线|铜线|布线)|(?:走线|铜线|布线)一概{DENY}调整)"
        r"(?=\s*[,，。;；\n！!]|$)",
        r"\1所有走线保持不变",
        text,
    )
    text = re.sub(r"必须保护(?=\s*[,，。;；\n！!]|$)", "保持不变", text)
    text = re.sub(
        rf"除(?:了)?\s*({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:之|以)?外\s*[,，]?\s*"
        rf"(?:不|{DENY})(?:改动?|动|重布)(?:任何|其他|其它|其余)(?:走线|网络|铜线)",
        r"除了\1外其他走线不变",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<=\w)[，,](?=\s*[A-Za-z0-9_+./-]+\s*(?:不可以|不准|严禁|必须|禁止))", "；", text
    )
    return text


def _reserve_directions(text, brief, ref):
    if not _BUDGET.search(brief.compact):
        return text, []
    pending = []
    residual = list(text)
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    for match in _DIRECTION_CLAUSE.finditer(brief.compact):
        brief.record(match.span(), ref, "shift", "pending", explicit=False)
        pending.append(
            f"“{match[0]}”限定了移动方向。当前仅核对双向上限，请确认 {ref} 是否允许沿板边双向补偿。"
        )
        # Preserve compact source indices used by the independent bounds.
        for i in positions[match.start() : match.end()]:
            residual[i] = ";"
    return "".join(residual), pending


def constraints(text, ref, refs, nets):
    """Keep the original instruction for display and identify explicit exclusions."""
    if not isinstance(text, str) or len(text) > 4000:
        raise ValueError("请输入不超过 4000 字的设计要求")
    brief = Brief(text)
    text = brief.normalized
    spaced = r"\s*".join(map(re.escape, ref))
    text = re.sub(rf"(?<![a-z0-9_]){spaced}(?![a-z0-9_])", ref, text, flags=re.IGNORECASE)
    specified_part(text, ref, refs)
    read_only = brief.permissions(ref, refs)
    compact = brief.compact
    text, directions = _reserve_directions(text, brief, ref)
    identified = check_limits(
        text, ref, refs, allow_analysis=read_only or bool(_ORIGIN_ONLY.search(compact))
    )
    targets, omitted = _models(text, ref, nets, brief)
    cap, wording, pending = _max_shift(text, ref, refs, brief)
    pending.extend(directions)
    pending.extend(
        f"“{entry['text']}”仍需核实。请确认本次换型是否已取得写入许可，再重新比选。"
        for entry in brief.basis
        if entry["effect"] == "pending" and entry["action"] == "write"
    )
    if not identified:
        pending.append(f"原文未指明换型对象。仅展示当前 {ref} 的分析，请明确位号后重新比选。")
    if re.search(rf"(?:{DENY}|不)(?:更换|换掉|替换|换)它", compact):
        pending.append(f"请用位号明确禁止更换的对象，当前不能批准 {ref} 换型。")
    unspecified = r"(?:部分|有些|某些|几条|未指定的?|没(?:有)?指明的?|没说的?|不确定的?)(?:敏感|重要|关键)?(?:走线|布线|铜线|网络|线)"
    negative = rf"(?:{DENY}|不)(?:随便|随意|乱|擅自)?(?:改动?|调整|动|碰|重布|修改)"
    imprecise = (
        rf"{negative}{unspecified}|{unspecified}(?:都|一律)?{negative}"
        rf"|(?:{DENY}|不)(?:随便|随意|乱|擅自)(?:改动?|调整|动|碰)(?:走线|布线|铜线|网络)"
    )
    for found in re.finditer(imprecise, compact):
        brief.record(
            found.span(), "待确认网络", "route", "pending", explicit=False, prohibited=True
        )
        pending.append(f"“{found[0]}”未明确可变更的网络。请写明禁止改线，或列出允许重布的网名。")
    wording = re.sub(imprecise, "；禁止改线", wording)
    wording = normalize_wording(component_wording(_verbs(wording, ref), ref), ref)
    wording = _movement_phrases(wording, ref)
    wording = _network_phrases(wording, nets)
    return wording, {
        "requested_models": targets,
        "excluded_models": omitted,
        "preview_only": read_only,
        "max_shift_mm": cap,
        "clarifications": pending,
        "basis": brief.ordered(),
    }


def check_trace_scope(wording, intent, nets):
    """A partly parsed list is not a permission. Check coverage after extraction."""
    known = {n.casefold(): n for n in nets}
    classified = {
        n.casefold() for n in [*intent.protected_nets, *intent.only_route, *intent.preferred_nets]
    }
    for clause in re.split(r"[，,;；。!！\n]", wording):
        names = {
            word.rstrip(".").casefold()
            for word in re.findall(_CODE, clause)
            if word.rstrip(".").casefold() in known
        }
        unresolved = names - classified
        if unresolved and not intent.protect_all:
            # A neighbouring sentence such as “CC1 保留，VBUS 可以改” is
            # redundant permission, except when an allowlist excludes it.
            if not intent.only_route and re.fullmatch(
                rf"\s*{_CODE}\s*(?:可以|可|允许)(?:动|改动?|重布)?\s*", clause
            ):
                continue
            raise ValueError(
                "无法确认要求涉及的网络 "
                + "、".join(sorted(known[n] for n in unresolved))
                + "。请用“保护 VBUS”或“只改 CC1 和 CC2”明确范围"
            )
        if names or intent.protect_all:
            continue
        label = re.sub(r"\s+", "", clause)
        if not re.search(r"网络|走线|铜线|布线|改线|重布|线段|过孔", label):
            continue
        if re.search(r"不相关|无关", label):
            continue  # Always protected by the project, with or without prose.
        if intent.only_route and re.search(r"其[它他余]", label):
            continue
        if re.search(rf"(?:{DENY}|不|锁定|保护|保持|保留|禁止|冻结|固定)", label):
            raise ValueError("走线限制不明确。请写明“禁止改线”或列出原板上允许改动的网名")


def check_mandatory_traces(text, protected, allowed):
    """A positive command cannot undo a lock or authorize an unrelated trace."""
    for m in re.finditer(
        rf"(?:必须|务必|需要|要求|一定要)(?:重布|改动|重走|重画|重新布线)\s*(?:网络)?\s*({_CODE})",
        text,
        re.IGNORECASE,
    ):
        net = m[1].rstrip(".")
        if net.casefold() in {n.casefold() for n in protected} or net.casefold() not in {
            n.casefold() for n in allowed
        }:
            raise ValueError(f"要求重画 {net} 与铜线保护或允许范围冲突")
        raise ValueError(f"当前仅重画确有必要的走线，不能指定必须重布 {net}")
