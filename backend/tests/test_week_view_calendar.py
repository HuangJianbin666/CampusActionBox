"""A screenshot's displayed week must not overwrite the established term."""

from datetime import date, datetime
import json

from campus.ai.drafts import create_draft
from campus.ai.shapes import CalendarPatch, Finding, Findings
from campus.dto import Snapshot


def test_screenshot_week_label_does_not_override_existing_term(plan):
    s = Snapshot.model_validate_json(json.dumps(plan["snapshot"]))
    s.now = datetime.fromisoformat("2026-12-20T22:00:00+08:00")
    course = Finding(
        kind="COURSE",
        title="计算机网络原理",
        evidence="星期一第3-4节 计算机网络原理",
        weekday=1,
        startPeriod=3,
        endPeriod=4,
        weeks=[14],
    )
    for monday in (date(2026, 9, 7), date(2026, 9, 14)):
        d = create_draft(
            Findings(
                items=[course],
                calendar=CalendarPatch(week1Monday=monday, currentWeek=14),
            ),
            s,
            None,
            True,
        )
        assert d.calendar is not None
        assert d.calendar.week1Monday == date(2026, 9, 7)
        assert d.calendar.weekCount == 16
        assert any("已沿用现有学期" in n for n in (d.notices or []))
