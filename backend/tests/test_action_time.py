"""The time of an action and the latest time to finish it are different constraints."""

import json
from datetime import datetime, timedelta

import pytest
from test_partial import empty

from campus.ai.conversation import details, result_text
from campus.ai.drafts import create_draft, initial_request, overlay, refine, refine_context, values
from campus.ai.partial import allow_partial
from campus.ai.shapes import Edit, Finding, Findings, Part, PreferencePatch, Refinement, RulePatch, Three
from campus.boundary import validator
from campus.dto import ChatTurn, Draft, Interval, PlanRequest
from campus.scheduler.solver import solve


def at(when):
    return datetime.fromisoformat("2026-12-" + when + ":00+08:00")


@pytest.fixture
def calendar(plan):
    s = empty(plan)
    s.now = at("26T04:02")
    s.horizonEnd = s.now + timedelta(days=7)
    available = next(r for r in s.preferences.rules if r.kind == "AVAILABLE")
    s.preferences.rules = [available.model_copy(update={"weekday": n}) for n in range(1, 8)]
    return s


def preview(s, f, *, images=False, reference=None):
    d = create_draft(Findings(items=[f]), s, reference, images)
    allow_partial(d, s)
    validator("Draft").validate(d.model_dump(mode="json", exclude_unset=True))
    return d


@pytest.mark.parametrize("stream", [False, True])
def test_submission_then_duration_never_uses_an_earlier_slot(client, monkeypatch, calendar, stream):
    text = "明天上午十点交作业"

    # Reproduce the real model's deadline classification, including an incomplete quote.
    async def ask(schema, *args):
        if schema is Findings:
            estimate = Three(o=5, m=10, p=20)
            return Findings(
                items=[
                    Finding(
                        title="交作业",
                        evidence="交作业" if stream else text,
                        kind="FLEXIBLE",
                        deadlineAt=at("27T10:00"),
                        estimate=estimate,
                        steps=[Part(title="写作业", estimate=estimate)] if stream else [],
                    )
                ]
            )
        assert schema is Refinement
        return Refinement(edits=[Edit(index=1, minutes=15)])

    monkeypatch.setattr(client.app.state.model, "ask", ask)
    monkeypatch.setattr(client.app.state.model, "enabled", lambda vision=False: True)
    snap = calendar.model_dump(mode="json", exclude_unset=True)
    response = client.post(
        "/api/v1/ai/import/analyze",
        json={"requestId": "first", "snapshot": snap, "text": text, "referenceAt": None},
        headers={"accept": "application/x-ndjson"} if stream else {},
    )
    assert response.status_code == 200
    d = json.loads(response.text.splitlines()[-1])["draft"] if stream else response.json()
    validator("Draft").validate(d)
    item = d["operations"][0]["value"]
    assert item["deadlineAt"] is None
    assert item["pendingTime"]["localDate"] == "2026-12-27" and item["pendingTime"]["startMinute"] == 600
    assert not d["plan"] and not any(a["blocking"] for a in d["ambiguities"])
    assert "课表" in d["conversation"][0]["assistant"] and "补充" not in d["conversation"][0]["assistant"]
    result = client.post(
        "/api/v1/ai/draft/refine",
        json={"requestId": "second", "snapshot": snap, "draft": d, "instruction": "任务为15分钟"},
    )
    assert result.status_code == 200
    validator("Draft").validate(result.json())
    revised = Draft.model_validate_json(result.content)
    assert revised.id == d["id"] and len(revised.conversation) == 2
    assert "12月27日 10:00" in revised.conversation[0].assistant
    assert "10:00–10:15" in revised.conversation[1].assistant
    assert details(revised, calendar)["previewSlots"][0]["mobility"] == "IMMUTABLE"
    saved = overlay(calendar, revised)
    assert saved.items[0].id == item["id"] and not saved.items[0].pendingTime
    [block] = saved.blocks
    assert (block.startAt, block.endAt, block.mobility) == (at("27T10:00"), at("27T10:15"), "IMMUTABLE")
    assert revised.plan and not revised.plan.operations
    req = PlanRequest(
        requestId="again",
        reason="APP_RESUMED",
        snapshot=saved,
        baseRevision=saved.revision,
        affectedItemIds=[],
    )
    assert not solve(req).operations


@pytest.mark.parametrize(
    ("text", "title", "clock"),
    [
        ("明天上午十点交作业，预计15分钟", "交作业", "10:00"),
        ("明天上午 10:00 提交作业，任务为15分钟", "提交作业", "10:00"),
        ("明天十点交数学作业，需要十五分钟，提前五分钟提醒", "交数学作业", "10:00"),
        ("明天 10 点准时背单词，预计 15 分钟", "背单词", "10:00"),
        ("明天下午两点半取快递，需要15分钟", "取快递", "14:30"),
        ("明晚七点四十五分交表，持续15分钟", "交表", "19:45"),
        ("明天早上八点抢课，需要十五分钟", "抢课", "08:00"),
        ("明天 16:00 给老师打电话，预计15分钟", "给老师打电话", "16:00"),
        ("明天九点参加升旗仪式，持续15分钟", "参加升旗仪式", "09:00"),
    ],
)
def test_point_reserves_only_supplied_duration(calendar, text, title, clock):
    f = Finding(title=title, kind="FLEXIBLE", evidence=text, autoPlan=True, deadlineAt=at("26T09:00"))
    d = preview(calendar, f)
    [block] = values(d, "BLOCK")
    assert block.startAt == at("27T" + clock)
    assert block.endAt - block.startAt == timedelta(minutes=15)
    assert not values(d, "ITEM")[0].deadlineAt


@pytest.mark.parametrize(
    "text",
    [
        "明天上午十点前交作业",
        "明天 10:00 之前提交作业",
        "交作业，明早十点截止",
        "最晚明天上午十点交作业",
        "明天上午十点前 把作业交上去",
    ],
)
def test_submission_deadline_is_still_flexible(calendar, text):
    f = Finding(title="交作业", kind="FLEXIBLE", evidence=text, minutes=15, deadlineAt=at("27T10:00"))
    d = preview(calendar, f)
    [i] = values(d, "ITEM")
    assert i.deadlineAt == at("27T10:00") and not i.pendingTime and not values(d, "BLOCK")
    [op] = solve(initial_request(calendar, d, "due")).operations
    assert op.block.endAt <= i.deadlineAt


def test_relative_image_reminder_and_duration_edit_preserve_only_supported_facts(calendar):
    f = Finding(
        title="交作业",
        kind="FLEXIBLE",
        evidence="明天上午十点交作业，提前15分钟提醒",
        minutes=15,
        reminderMinutes=15,
        deadlineAt=at("27T10:00"),
    )
    d = preview(calendar, f, images=True)
    [i] = values(d, "ITEM")
    assert i.pendingTime.relativeDay == "明天" and i.pendingTime.localDate is None
    assert i.pendingTime.startMinute == 600 and i.pendingTime.minutes is None
    assert i.reminderMinutes == 15 and not values(d, "BLOCK")
    anchored = preview(calendar, f, images=True, reference=at("27T08:00"))
    assert values(anchored, "ITEM")[0].pendingTime.localDate.isoformat() == "2026-12-28"
    changed = refine(
        anchored,
        calendar,
        Refinement(edits=[Edit(index=1, minutes=15, startAt=at("26T09:00"), endAt=at("26T09:15"))]),
        "任务为15分钟",
    )
    [b] = values(changed, "BLOCK")
    assert (b.startAt, b.endAt) == (at("28T10:00"), at("28T10:15"))


def test_existing_staged_preview_only_repairs_matching_original_clock_on_duration_edit(calendar):
    legacy = Finding(
        title="交作业",
        kind="FLEXIBLE",
        evidence="交作业",
        deadlineAt=at("27T10:00"),
        estimate=Three(o=5, m=10, p=20),
    )
    d = preview(calendar, legacy)
    d.conversation = [ChatTurn(user="明天上午十点交作业", assistant="已整理 1 项日程。")]
    d.plan = solve(initial_request(calendar, d, "old"))
    assert d.plan.operations[0].block.startAt == at("26T09:00")
    calendar.now = at("27T07:00")
    patch = Refinement(edits=[Edit(index=1, minutes=15)])
    updated = refine(d, calendar, patch, "任务为15分钟")
    [fixed] = values(updated, "BLOCK")
    assert (fixed.startAt, fixed.endAt) == (at("27T10:00"), at("27T10:15"))
    assert fixed.itemId == values(d, "ITEM")[0].id
    assert not updated.plan and not values(updated, "ITEM")[0].deadlineAt
    assert values(d, "ITEM")[0].deadlineAt and d.plan.operations
    for other in ("明天十点前交作业", "明天十一点交作业"):
        original = d.model_copy(deep=True)
        original.conversation[0].user = other
        result = refine(original, calendar, patch, "任务为15分钟")
        assert values(result, "ITEM")[0].deadlineAt == at("27T10:00")
    d.draftRevision += 1  # An intervening manual edit wins over old conversation content.
    assert values(refine(d, calendar, patch, "任务为15分钟"), "ITEM")[0].kind == "FLEXIBLE"


def test_explicit_windows_and_later_start_are_not_single_points(calendar):
    f = Finding(
        title="交作业",
        kind="FIXED",
        evidence="明天上午9–10点交作业",
        startAt=at("27T09:00"),
        endAt=at("27T10:00"),
    )
    [window] = values(preview(calendar, f), "BLOCK")
    assert (window.startAt, window.endAt) == (at("27T09:00"), at("27T10:00"))
    flexible = Finding(
        title="交作业",
        kind="FLEXIBLE",
        evidence="明天上午十点以后找空档交作业",
        earliestStartAt=at("27T10:00"),
        minutes=15,
    )
    d = preview(calendar, flexible)
    [op] = solve(initial_request(calendar, d, "later")).operations
    assert op.block.startAt >= flexible.earliestStartAt and op.block.mobility == "MOVABLE"


def test_duration_change_reuses_block_across_midnight_and_no_false_end_from_clock(calendar):
    f = Finding(
        title="交作业",
        kind="FLEXIBLE",
        evidence="明天晚上十一点五十分交作业",
        minutes=50,
        deadlineAt=at("27T23:50"),
    )
    d = preview(calendar, f)
    assert values(d, "ITEM")[0].pendingTime.minutes is None
    updated = refine(d, calendar, Refinement(edits=[Edit(index=1, minutes=15)]), "任务为15分钟")
    [block] = values(updated, "BLOCK")
    assert (block.startAt, block.endAt) == (at("27T23:50"), at("28T00:05"))
    longer = refine(updated, calendar, Refinement(edits=[Edit(index=1, minutes=25)]), "改成25分钟")
    [edited] = values(longer, "BLOCK")
    assert edited.id == block.id and edited.startAt == block.startAt and edited.endAt == at("28T00:15")


@pytest.mark.parametrize(
    "first,follow_up",
    [
        ("交作业", "明天上午十点"),
        ("明天交作业", "上午十点"),
        ("明天取件", "10:00"),
    ],
)
def test_adding_clock_then_duration_is_equivalent_to_one_message(calendar, first, follow_up):
    title = first.removeprefix("明天")
    f = Finding(
        title=title,
        evidence=first,
        kind="FLEXIBLE",
        deadlineAt=at("27T23:59") if "明天" in first else None,
        estimate=Three(o=5, m=10, p=15),
    )
    draft = preview(calendar, f)
    assert not initial_request(calendar, draft, "missing")
    clock = refine(
        draft, calendar, Refinement(edits=[Edit(index=1, deadlineAt=at("26T10:00"))]), follow_up
    )
    [item] = values(clock, "ITEM")
    assert (
        not item.deadlineAt
        and item.pendingTime.startMinute == 600
        and not initial_request(calendar, clock, "clock")
    )
    done = refine(clock, calendar, Refinement(edits=[Edit(index=1, minutes=15)]), "任务为15分钟")
    [block] = values(done, "BLOCK")
    assert (block.startAt, block.endAt) == (at("27T10:00"), at("27T10:15"))
    assert not values(done, "ITEM")[0].pendingTime


def test_point_is_not_a_day_early_and_other_backlog_does_not_leak_into_reply(calendar):
    other = preview(
        calendar,
        Finding(
            title="交表", kind="FLEXIBLE", evidence="昨天截止", minutes=30, deadlineAt=at("25T10:00")
        ),
    )
    calendar = overlay(calendar, other)
    d = preview(
        calendar, Finding(title="交作业", kind="FLEXIBLE", evidence="明天上午10点交作业，持续15分钟")
    )
    d.plan = solve(initial_request(calendar, d, "mixed"))
    assert d.plan.unscheduled[0].itemId == calendar.items[0].id
    assert "待排" not in result_text(d, calendar)
    assert "12月27日 10:00–10:15" in result_text(d, calendar)


def test_point_is_complete_in_mixed_import_and_followup(calendar):
    events = [
        Finding(title="交作业", evidence="明天上午十点交作业", kind="FIXED", startAt=at("27T10:00")),
        Finding(title="夜间签到", evidence="明天零点签到", kind="FIXED", startAt=at("27T00:00")),
        Finding(title="班会", evidence="明天班会", kind="FIXED"),
    ]
    d = create_draft(Findings(items=events), calendar, None, False)
    allow_partial(d, calendar)
    assert "1 项信息待定" in result_text(d, calendar)
    first, midnight, unknown = refine_context(d, calendar)
    assert first["timePoint"] == "2026-12-27T10:00" and "timeUnspecified" not in first
    assert midnight["timePoint"] == "2026-12-27T00:00"
    assert unknown["timeUnspecified"] and "timePoint" not in unknown
    assert not values(d, "BLOCK") and initial_request(calendar, d, "check") is None
    updated = refine(d, calendar, Refinement(edits=[Edit(index=1, location="A302")]), "交作业地点在A302")
    assert refine_context(updated, calendar)[0]["timePoint"] == first["timePoint"]
    assert not values(updated, "BLOCK") and "1 项信息待定" in result_text(updated, calendar, d)


def test_date_alone_can_only_use_that_day_when_asked_to_plan(calendar):
    f = Finding(
        title="取快递",
        kind="FLEXIBLE",
        evidence="明天去取快递，帮我自动安排",
        minutes=15,
        deadlineAt=at("27T23:59"),
        autoPlan=True,
    )
    d = preview(calendar, f)
    [op] = solve(initial_request(calendar, d, "same-day")).operations
    assert op.block.startAt.date() == at("27T09:00").date()


@pytest.mark.parametrize("minutes", [None, 15])
def test_explicit_point_in_raw_note_ignores_prompt_field_names_and_later_planning_day(calendar, minutes):
    original = "明天上午十点交作业" + ("，任务为15分钟" if minutes else "")
    raw = preview(calendar, Finding(title=original, evidence="交作业", kind="FLEXIBLE"))
    saved = overlay(calendar, raw)
    saved.now = at("27T07:00")
    raw.operations[0].expectedRevision = 1
    instruction = (
        "结合原文中的日期、时间段、截止时间、地点、预计用时和关联课程等信息补全第 1 项并自动规划"
    )
    update = Edit(index=1, autoPlan=True, deadlineAt=at("28T10:00"))
    changed = refine(
        raw,
        saved,
        Refinement(edits=[update]),
        instruction + "（原文记录时间：2026-12-26 04:02）：" + original,
    )
    [item] = values(changed, "ITEM")
    assert item.kind == "FIXED" and item.id == saved.items[0].id and not item.deadlineAt
    if minutes:
        [block] = values(changed, "BLOCK")
        assert (block.startAt, block.endAt) == (at("27T10:00"), at("27T10:15"))
    else:
        assert not values(changed, "BLOCK") and item.pendingTime.startMinute == 600
        assert item.pendingTime.localDate == at("27T10:00").date()
    assert saved.items[0].kind == "FLEXIBLE"


def test_preview_edits_switch_between_deadline_and_point_without_stale_fields(calendar):
    d = preview(
        calendar,
        Finding(
            title="交作业",
            kind="FIXED",
            evidence="明天上午十点交作业，持续15分钟",
            location="A102",
            reminderMinutes=10,
        ),
    )
    [original] = values(d, "ITEM")
    due = refine(
        d,
        calendar,
        Refinement(edits=[Edit(index=1, deadlineAt=at("28T16:00"), autoPlan=True)]),
        "把它改成后天下午四点前交，时间由你安排",
    )
    [task] = values(due, "ITEM")
    assert task.kind == "FLEXIBLE" and task.deadlineAt == at("28T16:00")
    assert task.estimatedMinutes == 15 and task.id == original.id and not values(due, "BLOCK")
    due.plan = solve(initial_request(calendar, due, "movable"))
    assert len(due.plan.operations) == 1 and due.plan.operations[0].block.endAt <= task.deadlineAt
    for edit, line in [
        (Edit(index=1, deadlineAt=at("28T16:00"), minutes=15), "改回后天四点整交，不要提前，持续15分钟"),
        (
            Edit(index=1, startClock="16:00", minutes=15, clear=["deadlineAt"]),
            "改成后天下午四点准时交，不是截止时间，还是15分钟",
        ),
    ]:
        fixed = refine(due, calendar, Refinement(edits=[edit]), line)
        [i] = values(fixed, "ITEM")
        assert i.kind == "FIXED" and not i.deadlineAt and not i.estimatedMinutes and not fixed.plan
        assert i.id == original.id and i.location == "A102" and i.reminderMinutes == 10
        [b] = values(fixed, "BLOCK")
        assert (b.startAt, b.endAt) == (at("28T16:00"), at("28T16:15"))
        assert not solve(initial_request(calendar, fixed, "again")).operations
    assert values(d, "BLOCK")[0].startAt == at("27T10:00")


def test_requested_step_minutes_and_inserting_a_meeting_survive_planning(calendar):
    evidence = (
        "明天下午五点截止的数据结构实验报告，先运行实验20分钟，再整理结果30分钟，最后写报告40分钟。"
    )
    steps = [
        Part(title=name, estimate=Three(o=n - 5, m=n, p=n + 12), after=[j] if j else [])
        for j, (name, n) in enumerate([("运行实验", 20), ("整理结果", 30), ("写报告", 40)])
    ]
    task = Finding(
        title="数据结构实验报告",
        kind="FLEXIBLE",
        evidence=evidence,
        deadlineAt=at("27T17:00"),
        steps=steps,
    )
    d = preview(calendar, task)
    assert [x.estimatedMinutes for x in values(d, "STEP")] == [20, 30, 40]
    assert values(d, "ITEM")[0].estimatedMinutes == 90
    meeting = Finding(
        title="班会",
        kind="FIXED",
        evidence="明天上午九点到十点有班会",
        localDate=at("27T09:00").date(),
        startClock="09:00",
        endClock="10:00",
    )
    d = refine(
        d,
        calendar,
        Refinement(edits=[Edit(index=1, earliestStartAt=at("27T09:00"))]),
        "明天早上九点后再做",
    )
    d.plan = solve(initial_request(calendar, d, "before"))
    assert d.plan.operations[0].block.startAt == at("27T09:00")
    revised = refine(
        d, calendar, Refinement(additions=[meeting]), "明天上午九点到十点有班会，请新增并避开这个时间"
    )
    assert values(revised, "BLOCK")[0].startAt == at("27T09:00")
    solution = solve(initial_request(calendar, revised, "after"))
    assert not solution.unscheduled and len(solution.operations) == 3
    assert all(
        at("27T10:00") <= op.block.startAt < op.block.endAt <= at("27T17:00")
        for op in solution.operations
    )
    assert revised.dependencies == d.dependencies


@pytest.mark.parametrize("model_split", [True, False])
def test_do_not_split_blocks_both_suggested_and_automatic_steps(
    calendar, client, monkeypatch, model_split
):
    raw = "自动规划明天13:00到16:00背单词，预计45分钟，不需要拆步骤"

    async def ask(schema, *args):
        assert schema is Findings
        step = Part(title="复习已学单词", estimate=Three(o=20, m=25, p=30))
        return Findings(
            items=[
                Finding(
                    title="背单词",
                    kind="FLEXIBLE",
                    evidence="背单词",
                    minutes=45,
                    steps=[step] if model_split else [],
                    autoPlan=True,
                )
            ]
        )

    monkeypatch.setattr(client.app.state.model, "ask", ask)
    r = client.post(
        "/api/v1/ai/import/analyze",
        json={
            "requestId": "whole",
            "text": raw,
            "referenceAt": None,
            "snapshot": calendar.model_dump(mode="json", exclude_unset=True),
        },
    )
    assert r.status_code == 200
    d = Draft.model_validate_json(r.content)
    assert not values(d, "STEP") and values(d, "ITEM")[0].estimatedMinutes == 45


def test_releasing_an_appointment_reopens_the_original_window(calendar):
    original = Interval(startAt=at("27T13:00"), endAt=at("27T15:00"))
    d = preview(
        calendar,
        Finding(
            title="背单词",
            kind="FLEXIBLE",
            minutes=60,
            evidence="明天下午一点到三点背单词",
            executionWindows=[original],
        ),
    )
    appointment = Finding(
        title="班会",
        kind="FIXED",
        evidence="明天下午一点到两点有班会",
        localDate=at("27T13:00").date(),
        startClock="13:00",
        endClock="14:00",
    )
    # The provider duplicated the same conflict as a task mask and a preference.
    narrowed = Interval(startAt=at("27T14:00"), endAt=at("27T15:00"))
    duplicate = RulePatch(localDate=original.startAt.date(), kind="PROTECTED", start=780, end=840)
    patch = Refinement(
        additions=[appointment],
        edits=[Edit(index=1, executionWindows=[narrowed])],
        temporary=PreferencePatch(rules=[duplicate]),
    )
    busy = refine(d, calendar, patch, "明天下午一点到两点有班会，请新增并避开这个时间")
    assert not busy.temporaryPreferences
    assert values(busy, "ITEM")[0].executionWindows == [original]
    [op] = solve(initial_request(calendar, busy, "avoid")).operations
    assert op.block.startAt == at("27T14:00")
    free = refine(
        busy,
        calendar,
        Refinement(edits=[Edit(index=2, remove=True)]),
        "取消刚才新增的班会，空出的时间重新排",
    )
    [op] = solve(initial_request(calendar, free, "released")).operations
    assert op.block.startAt == at("27T13:00") and not values(free, "BLOCK")
    assert values(free, "ITEM")[0].id == values(d, "ITEM")[0].id


def test_follow_up_duration_does_not_open_night_or_change_a_bounded_window(calendar):
    original = Interval(startAt=at("27T13:00"), endAt=at("27T15:00"))
    d = preview(
        calendar,
        Finding(
            title="背单词",
            kind="FLEXIBLE",
            minutes=60,
            evidence="明天下午一点到三点背单词",
            executionWindows=[original],
        ),
    )
    moved = refine(
        d,
        calendar,
        Refinement(
            edits=[
                Edit(
                    index=1,
                    localDate=original.startAt.date(),
                    startClock="13:00",
                    executionWindows=[original],
                )
            ]
        ),
        "改到后天下午一点至三点之间",
    )
    [window] = values(moved, "ITEM")[0].executionWindows
    assert (window.startAt, window.endAt) == (at("28T13:00"), at("28T15:00"))
    night = RulePatch(localDate=window.startAt.date(), kind="AVAILABLE", start=1260, end=1440)
    patch = Refinement(
        edits=[Edit(index=1, minutes=90, startAt=at("28T21:00"))],
        temporary=PreferencePatch(rules=[night]),
    )
    longer = refine(moved, calendar, patch, "再延长半小时")
    assert not longer.temporaryPreferences and values(longer, "ITEM")[0].executionWindows == [window]
    solution = solve(initial_request(calendar, longer, "longer"))
    assert not solution.unscheduled and all(
        window.startAt <= o.block.startAt < o.block.endAt <= window.endAt for o in solution.operations
    )
    assert sum((o.block.endAt - o.block.startAt).total_seconds() for o in solution.operations) == 90 * 60


@pytest.mark.parametrize("scenario", ["location", "expired", "workload"])
def test_manual_preview_slot_survives_metadata_edit_only_while_valid(
    calendar, client, monkeypatch, scenario
):
    bounds = Interval(startAt=at("27T13:00"), endAt=at("27T17:00"))
    task = Finding(
        title="背单词",
        kind="FLEXIBLE",
        evidence="明天下午一点到五点背单词",
        executionWindows=[bounds],
        minutes=60,
        splittable=False,
    )
    draft = preview(calendar, task)
    draft.plan = solve(initial_request(calendar, draft, "old"))
    manual = draft.plan.operations[0].block
    manual.startAt, manual.endAt = at("27T15:00"), at("27T16:00")
    if scenario == "expired":
        calendar.now = at("27T15:08")

    async def ask(schema, *args):
        assert schema is Refinement
        edit = Edit(index=1, location="图书馆 A102", reminderMinutes=10)
        if scenario == "workload":
            edit.minutes = 30
        return Refinement(edits=[edit])

    monkeypatch.setattr(client.app.state.model, "ask", ask)
    line = "改地点到图书馆 A102，提前10分钟提醒我"
    if scenario == "workload":
        line += "，用时改为30分钟"
    r = client.post(
        "/api/v1/ai/draft/refine",
        json={
            "requestId": "new",
            "instruction": line,
            "draft": draft.model_dump(mode="json", exclude_unset=True),
            "snapshot": calendar.model_dump(mode="json", exclude_unset=True),
        },
    )
    assert r.status_code == 200
    result = Draft.model_validate_json(r.content)
    assert result.plan.requestId == "new"
    [item] = values(result, "ITEM")
    assert item.location == "图书馆 A102" and item.reminderMinutes == 10
    [op] = result.plan.operations
    if scenario == "location":
        assert op.block == manual
        assert "保留原预览" in result.conversation[-1].assistant
    elif scenario == "expired":
        assert op.block.startAt >= calendar.now
    else:
        assert op.block.endAt - op.block.startAt == timedelta(minutes=30)
