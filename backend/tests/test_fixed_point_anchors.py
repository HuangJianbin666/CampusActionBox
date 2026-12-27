"""A precise fixed timepoint blocks soft plans for its minute, but costs no duration."""

from copy import deepcopy
from datetime import date
import json

import pytest

from campus.boundary import Failure
from campus.dto import PlanRequest
from campus.scheduler.problem import Problem
from campus.scheduler.solver import solve
from campus.scheduler.timebox import local, zone
from campus.scheduler.validate import validate_result
from conftest import fixture


def point_request(execution_only: bool = False) -> PlanRequest:
    data = deepcopy(fixture("plan-request"))
    snap = data["snapshot"]
    report = next(item for item in snap["items"] if item["id"] == "report")
    snap["items"] = [report]
    snap["steps"] = []
    snap["dependencies"] = []
    snap["semesters"] = []
    snap["courseRules"] = []
    snap["courseExceptions"] = []
    snap["blocks"] = [deepcopy(next(b for b in snap["blocks"] if b["id"] == "report-b"))]
    snap["blocks"][0]["startAt"] = "2026-11-30T15:00:00+08:00"
    snap["blocks"][0]["endAt"] = "2026-11-30T16:00:00+08:00"
    if execution_only:
        report["executionWindows"] = [
            {"startAt": "2026-11-30T15:00:00+08:00", "endAt": "2026-11-30T16:00:00+08:00"}
        ]
        report["deadlineAt"] = "2026-11-30T16:00:00+08:00"
    seminar = deepcopy(report)
    seminar.update(
        id="seminar",
        kind="FIXED",
        title="研讨会",
        estimatedMinutes=None,
        remainingMinutes=None,
        deadlineAt=None,
        executionWindows=[],
        pendingTime={
            "localDate": "2026-11-30",
            "startMinute": 900,
            "endMinute": None,
            "minutes": None,
            "relativeDay": None,
        },
    )
    snap["items"].append(seminar)
    return PlanRequest.model_validate_json(json.dumps(data))


def test_fixed_point_is_a_forbidden_instant_and_report_moves_without_using_budget():
    request = point_request()
    problem = Problem(request)
    anchor = local(date(2026, 11, 30), 15 * 60, zone("Asia/Shanghai"))
    assert problem.point_anchors == [anchor]
    assert all(not start <= anchor < end for start, end in problem.days[0].free)
    assert problem.days[0].budget == 360

    result = solve(request)
    assert result.solverStatus in ("OPTIMAL", "FEASIBLE")
    moved = [op for op in result.operations if getattr(op, "blockId", None) == "report-b"]
    assert moved
    assert all(getattr(op, "block", None) is None or op.block.itemId != "seminar"
               for op in result.operations)
    validate_result(problem, result)
    starts = [op.startAt for op in result.operations if op.op == "MOVE_BLOCK"]
    ends = [op.endAt for op in result.operations if op.op == "MOVE_BLOCK"]
    assert all(not (start.hour * 60 + start.minute <= 900 < end.hour * 60 + end.minute)
               for start, end in zip(starts, ends, strict=True))


def test_validate_result_rejects_a_plan_that_leaves_the_old_block_on_the_point():
    request = point_request()
    problem = Problem(request)
    result = solve(request)
    bad = result.model_copy(deep=True)
    bad.operations = []
    bad.unscheduled = []
    with pytest.raises(Failure):
        validate_result(problem, bad)


def test_only_a_point_fitting_window_leaves_the_work_unscheduled_instead_of_deleting_it():
    request = point_request(execution_only=True)
    result = solve(request)
    remaining = [row for row in result.unscheduled if row.itemId == "report"]
    assert remaining and remaining[0].remainingMinutes == 60
    assert all(op.op != "CREATE_BLOCK" for op in result.operations)
