"""Keep date-only appointments importable without silently making up a clock."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from ..dto import Block, Draft, Interval, Item, PendingTime, Snapshot, UpsertBlock, UpsertItem, UpsertStep
from ..scheduler.timebox import check, exact, local, zone
from .semantics import _explicit_dates, relative_day, uid, date_clause
from .shapes import Edit, Finding
from .time_evidence import CLOCK, DEADLINE_CUE, action_clock, clock_range, duration_only, fixed_time_evidence


def _source_text(item: Item) -> str:
    if item.description and item.title in item.description:
        return item.description
    return f"{item.title}\n{item.description}".strip()

_RELATIVE = re.compile(
    r"大后天|后天|今天|今晚|今日|明天|明晚|明早|明日|月底|月末|本月结束|"
    r"(?:\d{1,3}|[一二两三四五六七八九十])天后|(?:本|这|下下?)?(?:周|星期)[一二三四五六日天]"
)


def minute(clock: str | None, stamp: datetime | None, tz) -> int | None:
    if clock:
        h, m = clock.split(":")
        return 60 * int(h) + int(m)
    if stamp:
        v = stamp.astimezone(tz)
        return v.hour * 60 + v.minute
    return None


def time_point(item: Item) -> datetime | None:
    """An exact local clock, independent of whether the item reserves an interval."""
    h = item.pendingTime
    if (
        item.kind == "FIXED"
        and h
        and h.localDate
        and not h.relativeDay
        and h.startMinute is not None
        and h.endMinute is None
        and h.minutes is None
    ):
        return datetime.combine(h.localDate, time(*divmod(h.startMinute, 60)))
    return None


def pending_window(hint: PendingTime | None, tz) -> Interval | None:
    if not hint or not hint.localDate:
        return None
    start_minute = hint.startMinute if hint.startMinute is not None else 0
    if hint.endMinute is not None:
        if hint.startMinute is not None and hint.endMinute < hint.startMinute:
            end_day, end_minute = hint.localDate + timedelta(days=1), hint.endMinute
        elif hint.endMinute > start_minute:
            end_day, end_minute = hint.localDate, hint.endMinute
        else:
            start_minute, end_day, end_minute = 0, hint.localDate + timedelta(days=1), 0
    else:
        end_day, end_minute = hint.localDate + timedelta(days=1), 0
    return Interval(
        startAt=exact(local(hint.localDate, start_minute, tz), tz),
        endAt=exact(local(end_day, end_minute, tz), tz),
    )


def text_hint(text: str, today: date) -> tuple[PendingTime | None, bool]:
    """Extract an unambiguous single-date hint from raw text (and whether it is a deadline cue)."""
    raw = text.strip()
    if not raw:
        return None, False
    dates = _explicit_dates(raw, today)
    day = next(iter(dates)) if len(dates) == 1 else (relative_day(raw, today) if not dates else None)
    if not day:
        return None, False
    start_min, end_min = clock_range(raw)
    hint = PendingTime(
        localDate=day,
        startMinute=start_min if start_min != 1440 else 0,
        endMinute=end_min if end_min != 1440 else None,
        minutes=None,
        relativeDay=None,
    )
    return hint, bool(DEADLINE_CUE.search(raw))


def activate_pending(
    item: Item,
    tz,
    today: date | None = None,
    deadline: datetime | None = None,
    earliest: datetime | None = None,
) -> None:
    hint = item.pendingTime
    if not hint:
        return
    is_deadline = False
    if not hint.localDate and today and not item.executionWindows and not item.deadlineAt and not item.earliestStartAt:
        raw = _source_text(item)
        inferred, is_deadline = text_hint(raw, today)
        if inferred:
            hint = inferred
    if is_deadline and hint.localDate and not item.deadlineAt and not deadline:
        due_min = hint.endMinute if hint.endMinute is not None else hint.startMinute if hint.startMinute is not None else 23 * 60 + 59
        item.deadlineAt = exact(local(hint.localDate, min(due_min, 23 * 60 + 59), tz), tz)
    elif not item.executionWindows:
        window = pending_window(hint, tz)
        if (
            window
            and (not deadline or window.startAt < deadline)
            and (not earliest or earliest < window.endAt)
        ):
            item.executionWindows = [window]
    if not item.estimatedMinutes and hint.minutes:
        item.estimatedMinutes = item.remainingMinutes = hint.minutes
    item.pendingTime = None


def facts(f: Finding, s: Snapshot, ref: datetime | None, images: bool) -> PendingTime:
    tz = zone(s.preferences.timezone)
    anchor = ref or f.publishedAt or (None if images else s.now)
    day = (anchor or s.now).astimezone(tz).date()
    evidence = date_clause(f.evidence, f.originalTitle or f.title, f.kind)
    dates = _explicit_dates(evidence, day)
    rel = _RELATIVE.search(evidence)
    unresolved = not anchor and rel and not dates
    date_value = f.startAt.astimezone(tz).date() if f.startAt else f.localDate
    if unresolved:
        date_value = None
    elif not date_value:
        date_value = next(iter(dates)) if len(dates) == 1 else relative_day(evidence, day)
    return PendingTime(
        localDate=date_value,
        relativeDay=rel[0] if unresolved else None,
        startMinute=minute(f.startClock, f.startAt, tz),
        endMinute=minute(f.endClock, f.endAt, tz),
        minutes=f.minutes if f.minutes and f.minutes <= 1440 else None,
    )


def _old_hint(d: Draft, item: Item, s: Snapshot) -> PendingTime:
    raw = next(
        (
            q.proposedValue
            for q in d.ambiguities
            if q.targetId == item.id and q.field == "endAt" and q.proposedValue
        ),
        None,
    )
    try:
        source = datetime.fromisoformat(raw) if raw else None
        when = source.astimezone(zone(s.preferences.timezone)) if source and source.tzinfo else None
    except (ValueError, OverflowError):
        when = None
    return PendingTime(
        localDate=when.date() if when else None,
        startMinute=when.hour * 60 + when.minute if when else None,
        endMinute=None,
        minutes=None,
        relativeDay=None,
    )


def resolve_time(
    d: Draft, item: Item, s: Snapshot, e: Edit | None = None, published: datetime | None = None
):
    tz = zone(s.preferences.timezone)
    block = next(
        (o.value for o in d.operations if isinstance(o, UpsertBlock) and o.value.itemId == item.id), None
    )
    if block:
        if not e:
            return
        duration = int((block.endAt - block.startAt).total_seconds() / 60)
        hint = PendingTime(
            localDate=block.startAt.astimezone(tz).date(),
            startMinute=minute(None, block.startAt, tz),
            endMinute=None,
            minutes=duration if 0 < duration <= 1440 else None,
            relativeDay=None,
        )
    else:
        hint = item.pendingTime or _old_hint(d, item, s)
    if published and hint.relativeDay:
        hint.localDate = relative_day(hint.relativeDay, published.astimezone(tz).date())
        hint.relativeDay = None
    if e:
        if e.startAt or e.localDate:
            hint.localDate = e.startAt.astimezone(tz).date() if e.startAt else e.localDate
            hint.relativeDay = None
        if e.startAt or e.startClock:
            hint.startMinute = minute(e.startClock, e.startAt, tz)
        if e.minutes:
            check(e.minutes <= 1440, "请为较长活动提供完整的起止日期和时间。")
            hint.minutes, hint.endMinute = e.minutes, None
        if e.endAt or e.endClock:
            hint.endMinute = minute(e.endClock, e.endAt, tz)
            hint.minutes = None
    if (
        hint.startMinute is None
        and hint.endMinute is not None
        and hint.minutes
        and hint.minutes <= hint.endMinute
    ):
        hint.startMinute = hint.endMinute - hint.minutes
    if hint.localDate is None or hint.startMinute is None:
        check(block is None, "请核对开始日期和时间。")
        item.pendingTime = hint
        return
    start = exact(local(hint.localDate, hint.startMinute, tz), tz)
    if e and e.endAt:
        end = e.endAt
    elif hint.endMinute is not None:
        end_day = hint.localDate + timedelta(days=int(hint.endMinute < hint.startMinute))
        end = exact(local(end_day, hint.endMinute, tz), tz)
    elif hint.minutes:
        end = start + timedelta(minutes=hint.minutes)
    else:
        # A point in time is useful even without a duration. It is not an interval.
        item.pendingTime = hint
        return
    if not e and (end <= s.now or start >= end):
        item.pendingTime = hint
        return
    check(start < end and end > s.now, "结束应晚于开始，且安排不能已经结束。")
    if not block:
        block = Block(
            id=uid(),
            itemId=item.id,
            stepId=None,
            startAt=start,
            endAt=end,
            mobility="IMMUTABLE",
            source="AI",
            status="ACTIVE",
            revision=1,
        )
        d.operations.append(UpsertBlock(op="UPSERT_BLOCK", value=block, expectedRevision=None))
    else:
        block.startAt, block.endAt = start, end
    item.pendingTime = None
    d.ambiguities = [
        q for q in d.ambiguities if q.targetId != item.id or q.field not in ("startAt", "endAt")
    ]


def allow_partial(d: Draft, s: Snapshot, published: datetime | None = None):
    """Run only for a user-facing import preview, never weaken edits to existing appointments."""
    for op in list(d.operations):
        if not isinstance(op, UpsertItem):
            continue
        i = op.value
        old = next((x for x in s.items if x.id == i.id), None)
        if old and not old.pendingTime and not old.pendingCourses:
            continue
        if i.kind == "FIXED":
            expired = next(
                (
                    o
                    for o in d.operations
                    if isinstance(o, UpsertBlock)
                    and o.value.itemId == i.id
                    and o.expectedRevision is None
                    and o.value.endAt <= s.now
                ),
                None,
            )
            if expired:
                b = expired.value
                tz = zone(s.preferences.timezone)
                i.pendingTime = PendingTime(
                    localDate=b.startAt.astimezone(tz).date(),
                    startMinute=minute(None, b.startAt, tz),
                    endMinute=minute(None, b.endAt, tz),
                    minutes=None,
                    relativeDay=None,
                )
                d.operations.remove(expired)
            resolve_time(d, i, s, published=published)
            if i.pendingTime:
                d.ambiguities = [
                    q for q in d.ambiguities if q.targetId != i.id or q.field not in ("startAt", "endAt")
                ]
        if i.kind in ("FLEXIBLE", "PROJECT"):
            if i.pendingTime and not i.estimatedMinutes:
                d.ambiguities = [
                    q for q in d.ambiguities if q.targetId != i.id or q.field != "estimatedMinutes"
                ]
            elif not i.estimatedMinutes:
                i.estimatedMinutes = i.remainingMinutes = min(s.preferences.preferredSessionMinutes, 30)
                d.notices = [
                    *(d.notices or []),
                    f"「{i.title}」暂按 {i.estimatedMinutes} 分钟规划，可调整。",
                ]
                d.ambiguities = [
                    q for q in d.ambiguities if q.targetId != i.id or q.field != "estimatedMinutes"
                ]
            for q in d.ambiguities:
                if q.targetId == i.id and q.field == "deadlineAt" and not i.deadlineAt:
                    q.blocking = False
        for q in d.ambiguities:
            if q.targetId == i.id and q.field in ("review", "duplicate"):
                q.blocking = False


def recover_action_start(previous: Draft, item: Item, e: Edit, instruction: str, s: Snapshot) -> None:
    """Repair a pre-fix, unconfirmed one-action draft when the user supplies its duration."""
    history = previous.conversation or []
    if not (
        e.minutes
        and not e.step
        and item.kind == "FLEXIBLE"
        and item.deadlineAt
        and not (item.earliestStartAt or item.executionWindows or item.pendingTime)
        and len(previous.operations) == 1
        and previous.operations[0].expectedRevision is None
        and not previous.wholePlan
        and history
        and previous.draftRevision == len(history)
    ):
        return
    # Do not reinterpret a manual correction, a different deadline or a later time instruction.
    if not all(duration_only(line) for line in [t.user for t in history[1:]] + [instruction]):
        return
    clock = action_clock(history[0].user)
    wall = item.deadlineAt.astimezone(zone(s.preferences.timezone))
    if (
        not clock
        or clock.deadline
        or clock.minute_of_day != wall.hour * 60 + wall.minute
        or wall <= s.now
    ):
        return
    # Use the original resolved date, even when the draft was reopened on another day.
    item.kind = "FIXED"
    item.deadlineAt = item.estimatedMinutes = item.remainingMinutes = None
    item.pendingTime = PendingTime(
        localDate=wall.date(),
        startMinute=clock.minute_of_day,
        endMinute=None,
        minutes=None,
        relativeDay=None,
    )


def _change_time_role(e: Edit, item: Item, proof: str, day: date | None, s: Snapshot, d: Draft) -> bool:
    """An explicit correction may change the time role of one *new* simple action."""
    if (
        item.kind not in ("FIXED", "FLEXIBLE")
        or e.step
        or e.replaceSteps
        or e.remove
        or any(isinstance(op, UpsertStep) and op.value.itemId == item.id for op in d.operations)
        or any(x.itemId == item.id for x in s.steps)
    ):
        return False
    timing = action_clock(proof, item.title, follow_up=True)
    if not timing:
        return False
    stored = any(i.id == item.id for i in s.items)
    block = next(
        (op for op in d.operations if isinstance(op, UpsertBlock) and op.value.itemId == item.id),
        None,
    )
    tz = zone(s.preferences.timezone)
    prior = block.value.startAt if block else item.deadlineAt
    if not day and prior:
        day = prior.astimezone(tz).date()
    if not day and item.pendingTime:
        day = item.pendingTime.localDate
    minute_of_day = timing.minute_of_day
    if (
        prior
        and minute_of_day < 720
        and prior.astimezone(tz).hour == minute_of_day // 60 + 12
        and not re.search(r"上午|早晨|早上|明早|凌晨|中午|下午|晚上|今晚|明晚|傍晚|(?<!\d)0\d", proof)
    ):
        # “下午四点前” → “改回四点整” inherits the period from the current draft.
        minute_of_day += 720
    if timing.deadline:
        if item.kind != "FIXED" or not day:
            return False
        check(
            not stored and (not block or block.expectedRevision is None),
            "已有固定日程不能直接改为截止任务，请先核对原日程。",
        )
        old_minutes = item.pendingTime.minutes if item.pendingTime else None
        if block:
            old_minutes = int((block.value.endAt - block.value.startAt).total_seconds() // 60)
            d.operations.remove(block)
        item.kind = "FLEXIBLE"
        item.pendingTime = None
        item.estimatedMinutes = item.remainingMinutes = timing.duration or old_minutes or e.minutes
        e.deadlineAt = exact(local(day, minute_of_day, tz), tz)
        e.startAt = e.startClock = e.localDate = e.endAt = e.endClock = None
        e.earliestStartAt = e.executionWindows = e.minutes = None
        e.autoPlan = True
    else:
        if item.kind != "FLEXIBLE":
            return False
        if not item.pendingTime:
            if stored or not re.search(
                r"准时|整交|定点|固定|按时交|不要提前|不是截止|改回|点交|点提交", proof
            ):
                return False
            # Never retain the old deadline on a fixed block that starts at that instant.
            item.kind = "FIXED"
            e.minutes = timing.duration or e.minutes or item.estimatedMinutes
            item.deadlineAt = item.earliestStartAt = None
            item.executionWindows = []
            item.estimatedMinutes = item.remainingMinutes = None
        elif timing.duration:
            e.minutes = timing.duration
        elif not fixed_time_evidence(CLOCK.sub("", proof))[1]:
            e.minutes = None
        e.deadlineAt = e.earliestStartAt = e.executionWindows = None
        e.startAt = e.endAt = e.endClock = e.autoPlan = None
        e.localDate = day
        e.startClock = "%02d:%02d" % divmod(minute_of_day, 60)
    # Only the mutually exclusive timing fields are implicit in this switch.
    e.clear = [k for k in e.clear if k not in ("deadlineAt", "earliestStartAt", "executionWindows")]
    return True


def normalize_edit_time(
    e: Edit, item: Item, instruction: str, items: list[Item], s: Snapshot, d: Draft
) -> Edit:
    """Anchor a date to its own clause, never to another item's date in the preview."""
    if e.minutes and duration_only(instruction):
        return Edit(index=e.index, step=e.step, minutes=e.minutes)
    if (
        (item.kind == "FIXED" or item.pendingTime)
        and e.minutes
        and not (
            CLOCK.search(instruction)
            or _RELATIVE.search(instruction)
            or _explicit_dates(instruction, s.now.date())
            or re.search(r"改到|改至|挪到|推迟|提前|顺延|延后|往[前后]", instruction)
        )
    ):
        # Recompute the end from the saved start. A duration alone cannot move the event.
        e = e.model_copy(deep=True)
        e.localDate = e.startAt = e.endAt = e.startClock = e.endClock = None
        e.deadlineAt = e.earliestStartAt = e.executionWindows = None
    if item.kind == "FIXED" and e.reminderMinutes is not None:
        clock_range, length = fixed_time_evidence(instruction)
        e = e.model_copy(deep=True)
        if not length:
            e.minutes = None
            if not clock_range and not re.search(r"结束|持续|开到|截止|到\s*\d", instruction):
                e.endClock = e.endAt = None
    if item.kind == "COURSE" or not (
        e.startAt
        or e.endAt
        or e.deadlineAt
        or e.earliestStartAt
        or e.localDate
        or e.startClock
        or e.executionWindows
        or e.autoPlan
    ):
        return e
    tz = zone(s.preferences.timezone)
    today = s.now.astimezone(tz).date()
    clauses = [c.strip() for c in re.split(r"[。！？；;\n]", instruction) if c.strip()]
    matching = [
        c
        for c in clauses
        if item.title in c
        and not any(
            other.title in c for other in items if other.id != item.id and other.title != item.title
        )
    ]
    proof = e.evidence if e.evidence and e.evidence in instruction else ""
    if len(matching) == 1:
        proof = matching[0]
    elif not proof and len(items) == 1:
        proof = instruction
    elif not proof and e.deadlineAt:
        deadlines = [c for c in clauses if re.search("截止|之前|提交|交表", c)]
        if len(deadlines) == 1:
            proof = deadlines[0]
    # The app's “结合原文…截止时间…自动规划” wrapper names fields to extract.
    # It is not evidence that the original text contained a deadline.
    if item.pendingTime and "原文" in instruction and len(items) == 1:
        source = _source_text(item)[:1500]
        if source and instruction.endswith(source) and CLOCK.search(source):
            proof = source
            reference = re.search(
                r"(?:通知发布|原文记录)时间[：:]\s*(\d{4}-\d\d-\d\d)", instruction[: -len(source)]
            )
            if reference:
                try:
                    today = date.fromisoformat(reference[1])
                except ValueError:
                    pass
    proof = date_clause(proof, item.title, item.kind)
    days = {relative_day(m[0], today) for m in _RELATIVE.finditer(proof)}
    days.discard(None)
    dates = _explicit_dates(proof, today)
    day = (
        next(iter(dates))
        if len(dates) == 1
        else next(iter(days))
        if len(days) == 1 and not dates
        else None
    )
    updated = e.model_copy(deep=True)
    if (day or not (dates or days)) and _change_time_role(updated, item, proof, day, s, d):
        return updated
    if day:
        if e.localDate:
            updated.localDate = day
        if e.executionWindows and not e.deadlineAt:
            # A date change may arrive as a window with a stale date from the prior turn.
            starts = {window.startAt.astimezone(tz).date() for window in e.executionWindows}
            if len(starts) == 1:
                shift = day - next(iter(starts))
                for window in updated.executionWindows:
                    window.startAt = window.startAt.astimezone(tz) + shift
                    window.endAt = window.endAt.astimezone(tz) + shift
        for field in ("deadlineAt", "earliestStartAt", "startAt", "endAt"):
            stamp = getattr(e, field)
            if stamp:
                wall = stamp.astimezone(tz)
                anchor = e.startAt.astimezone(tz) if field == "endAt" and e.startAt else wall
                setattr(updated, field, wall + (day - anchor.date()))
    elif item.kind == "FIXED" and not dates and not days and not e.localDate:
        # A clock-only change inherits its own meeting date, including a date
        # the user supplied before this turn. A missing date stays missing.
        existing = next(
            (o.value for o in d.operations if isinstance(o, UpsertBlock) and o.value.itemId == item.id),
            None,
        )
        old_day = (
            existing.startAt.astimezone(tz).date()
            if existing
            else item.pendingTime.localDate
            if item.pendingTime
            else None
        )
        if proof and not re.search(r"\d{1,2}[月./-]\d{1,2}|次日|跨天|次晨", proof):
            for field, clock in (("startAt", "startClock"), ("endAt", "endClock")):
                stamp = getattr(e, field)
                if not stamp:
                    continue
                wall = stamp.astimezone(tz)
                if old_day:
                    setattr(updated, field, wall + (old_day - wall.date()))
                else:
                    setattr(updated, field, None)
                    setattr(updated, clock, wall.strftime("%H:%M"))
    return updated
