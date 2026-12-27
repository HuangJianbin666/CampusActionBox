"""Read clock evidence independently of model-proposed schedule fields."""

from __future__ import annotations

import re
from typing import NamedTuple

_DURATION = (
    r"(?:\d+(?:\.\d+)?|[一二三四五六七八九十两半]+)\s*(?:个半|个)?"
    r"(?:小时|分钟|刻钟|分(?!之)|mins?\b|h(?:ours?)?\b)"
)


def _without_reminders(text: str) -> str:
    """A reminder offset cannot give an activity an end time."""
    return re.sub(
        rf"(?:提前|开始前|会前|课前)\s*{_DURATION}|{_DURATION}\s*(?:前|后)?(?:提醒|通知)",
        "",
        text,
        flags=re.IGNORECASE,
    )


def fixed_time_evidence(text: str) -> tuple[bool, bool]:
    raw = _without_reminders(text)
    clocks = re.findall(
        r"(?:[0-2]?\d|[一二三四五六七八九十两]+)\s*(?:[:：]\d{1,2}|点|时(?!间)|[ap]m\b)",
        raw,
        re.IGNORECASE,
    )
    compact_range = re.search(
        r"(?<![\d-])[一二三四五六七八九十两\d]{1,3}\s*(?:点|时|[:：]\d\d)?\s*"
        r"[-~—–～至到]\s*(?:上午|中午|下午|晚上)?\s*[一二三四五六七八九十两\d]{1,3}"
        r"(?:点|时|[:：]\d\d)",
        raw,
    )
    return len(clocks) >= 2 or bool(compact_range), bool(re.search(_DURATION, raw, re.IGNORECASE))


DEADLINE_CUE = re.compile(
    r"截止|截至|最迟|最晚|不晚于|之前|以前|前\s*(?:交|提交|完成)|ddl", re.IGNORECASE
)
_DIGITS = "零一二三四五六七八九"
_NUM = r"(?:\d{1,2}|[一二三四五]?十[一二三四五六七八九]?|[零〇]?[一二三四五六七八九两零])"
_CLOCK = (
    rf"(?:(上午|早上|早晨|中午|下午|晚上|傍晚|明晚|今晚|凌晨)\s*)?(?<![\d周期])({_NUM})\s*"
    rf"(?:[:：](\d{{2}})(?!\d)|(?:点钟?|时(?!间))(半|一刻|三刻|{_NUM}分?)?)"
)
CLOCK = re.compile(_CLOCK)
_CLOCK_RANGE = re.compile(_CLOCK + r"\s*[-~—–～至到]\s*" + _CLOCK)


def _number(text: str) -> int:
    if text.isdecimal():
        return int(text)
    if "十" in text:
        tens, units = text.split("十")
        return 10 * _DIGITS.index(tens or "一") + _DIGITS.index(units or "零")
    return _DIGITS.index(text[-1].replace("两", "二"))


def _clock_minute(
    period: str | None, hour_text: str, colon_min: str | None, dian_min: str | None
) -> int | None:
    hour = _number(hour_text)
    if colon_min is not None:
        mins = int(colon_min)
    elif dian_min in ("半", "一刻", "三刻"):
        mins = {"半": 30, "一刻": 15, "三刻": 45}[dian_min]
    elif dian_min:
        mins = _number(dian_min.removesuffix("分"))
    else:
        mins = 0
    if not (0 <= hour <= 24 and 0 <= mins <= 59):
        return None
    if period in ("下午", "晚上", "傍晚", "明晚", "今晚") and 1 <= hour <= 11:
        hour += 12
    elif period == "凌晨" and hour == 12:
        hour = 0
    elif period == "中午" and 1 <= hour <= 5:
        hour += 12
    total = hour * 60 + mins
    return total if 0 <= total <= 1440 else None


class ActionClock(NamedTuple):
    minute_of_day: int
    deadline: bool
    duration: int | None


_ACTION = re.compile(
    r"提交|上交|递交|补交|交(?!流|换|通|易)[\w ]{0,20}?(?:作业|报告|表|材料|论文|试卷|申请)"
    r"|交上去|交给|取件|取快递|领取|还书|签到|打卡|抢课|抢票|报到|接人|打电话|准时|定在|安排在"
)


def stated_step_minutes(text: str, title: str) -> int | None:
    """Only a duration attached to this exact step can overrule a three-point estimate."""
    name = title.strip()
    if not name or text.count(name) != 1:
        return None
    tail = text.partition(name)[2].lstrip()
    match = re.match(
        rf"(?:需要|预计|用时|耗时|持续|约|用|[（(：:])*\s*(\d{{1,4}}|{_NUM})\s*分钟(?!后|前|提醒)",
        tail,
    )
    if match:
        value = _number(match[1])
        if value > 0:
            return value
    return None


def duration_only(text: str) -> bool:
    """A bare change in elapsed minutes carries no permission to change availability."""
    return bool(
        re.fullmatch(
            rf"(?:任务|时长|用时|预计|需要|为|再|改成|改为|调整为|缩短|延长|增加|加|减|到|是)*"
            rf"{_DURATION}(?:[，,]?(?:其余|其他|开始时间)不变)?[。！]?",
            re.sub(r"\s+", "", text),
        )
    )


def day_only_action(text: str) -> bool:
    """An action on a named day is not automatically due at the end of that day."""
    return bool(
        _ACTION.search(text)
        and not CLOCK.search(text)
        and not DEADLINE_CUE.search(text)
        and not re.search(r"前(?!往)|完成|写完|做完|准备|拆解|步骤", text)
    )


def action_clock(text: str, title: str = "", *, follow_up: bool = False) -> ActionClock | None:
    """Only enforce an unambiguous single action. Ranges and multi-stage goals keep their own rules."""
    if not (title or _ACTION.search(text)) or fixed_time_evidence(text)[0]:
        return None
    matches = list(CLOCK.finditer(text))
    if len(matches) != 1:
        return None
    clock = matches[0]
    when = _clock_minute(*clock.groups())
    if when is None or when >= 1440:
        return None
    tail = text[clock.end() :].lstrip()
    if re.search(
        r"最早|不早于|任意|找空档|随时|完成后|写完|做完|写好|做好|分步|拆解|准备好|腾出|有空|先.+再", text
    ) or re.match(r"(?:整)?(?:以后|之后|后|起|左右|上下|前后|提醒|通知)", tail):
        return None
    positive = re.sub(r"(?:不是|不要|不算|取消|去掉|不再是|不作为)(?:按)?截止(?:时间)?", "", text)
    due = bool(DEADLINE_CUE.search(positive) or re.match(r"(?:整)?前(?!往)", tail))
    # A clock immediately followed by the whole action is also evidence, even
    # when the verb is not in the handoff vocabulary. Never borrow a nearby clock.
    before = re.split(r"[，,。；;\n]", text[: clock.start()])[-1]
    after = re.split(r"[，,。；;\n]", tail)[0]
    direct = title and after.removeprefix("整").strip(" ！!") == title.strip()
    if not due and (
        re.match(r"(?:准时)?(?:完成|结束|交完|做完|写完|弄完)", after)
        or re.search(r"结束|提醒时间|结束时间", before)
    ):
        return None
    known_action = follow_up and _ACTION.search(title)
    if not (
        direct
        or known_action
        or _ACTION.search(before + after)
        or ((due or not after) and _ACTION.search(text))
    ):
        return None
    # Ignore both “提前十五分钟提醒” and the minute part of “十点十五分”.
    rest = _without_reminders(CLOCK.sub("", text))
    lengths = re.findall(_DURATION, rest, re.IGNORECASE)
    minutes = None
    if len(lengths) == 1 and (match := re.fullmatch(rf"(\d{{1,4}}|{_NUM})\s*分钟", lengths[0])):
        value = _number(match[1])
        if 0 < value <= 1440:
            minutes = value
    return ActionClock(when, due, minutes)


def clock_range(raw: str) -> tuple[int | None, int | None]:
    start_min: int | None = None
    end_min: int | None = None
    if m := _CLOCK_RANGE.search(raw):
        p1, p2 = m[1], m[5] or m[1]
        start_min = _clock_minute(p1, m[2], m[3], m[4])
        end_min = _clock_minute(p2, m[6], m[7], m[8])
        if (
            start_min is not None
            and end_min is not None
            and end_min <= start_min
            and not m[5]
            and end_min + 720 <= 1440
        ):
            end_min += 720
    else:
        clocks = [_clock_minute(m[1], m[2], m[3], m[4]) for m in CLOCK.finditer(raw)]
        clocks = [c for c in clocks if c is not None]
        if len(clocks) == 1:
            start_min = clocks[0]
    return start_min, end_min
