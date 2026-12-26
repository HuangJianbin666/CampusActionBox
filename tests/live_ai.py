"""Opt-in real provider smoke test. Synthetic, labelled inputs only. No credential or body logging."""
import io
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from campus.boundary import validator


def timetable():
    im = Image.new("RGB",(1100,470),"white")
    draw=ImageDraw.Draw(im)
    font=ImageFont.truetype(os.environ.get("CAB_TEST_FONT","/System/Library/Fonts/STHeiti Medium.ttc"),31)
    for y in [14,94,272,450]:
        draw.line((12,y,1088,y),fill="black",width=2)
    for x in [12,220,650,1088]:
        draw.line((x,14,x,450),fill="black",width=2)
    for x,title in [(50,"节次"),(350,"星期一"),(790,"星期三")]:
        draw.text((x,33),title,font=font,fill="black")
    for y,title in [(152,"第 1–2 节"),(328,"第 3–4 节")]:
        draw.text((24,y),title,font=font,fill="black")
    draw.multiline_text((275,108),"高等数学\n林老师  明德楼 A102\n第 1–16 周",font=font,spacing=14,fill="black")
    draw.multiline_text((672,288),"数据结构\n陈老师  实验楼 B305\n第 1–16 周（单周）",font=font,spacing=14,fill="black")
    buf=io.BytesIO()
    im.save(buf,format="PNG")
    return buf.getvalue()


def baseline():
    s=json.loads((ROOT / "contracts/fixtures/plan-request.json").read_text())["snapshot"]
    s.update(items=[],blocks=[],courseRules=[],courseExceptions=[],now="2026-11-30T08:00:00+08:00",
             horizonEnd="2026-12-07T08:00:00+08:00")
    s["semesters"][0]["periods"]=[dict(periodNo=i+1,startMinute=t,endMinute=t+45) for i,t in enumerate([480,535,600,655])]
    s["preferences"]["rules"]=[dict(r,weekday=d) for r in s["preferences"]["rules"] for d in range(1,8)]
    s["preferences"]["breakMinutes"]=10
    return s


def main():
    env=dotenv_values(ROOT/"backend/.env")
    port=int(os.environ.get("CAB_PORT","18733"))
    client=httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1",timeout=130,trust_env=False,
        headers={"Authorization":"Bearer "+env["DEV_ACCESS_TOKEN"]})
    s=baseline()

    def call(path,payload,schema="Draft",image=None):
        payload={"requestId":str(uuid4()),**payload}
        t=time.monotonic()
        if image:
            data={**payload,"snapshot":json.dumps(s,ensure_ascii=False)}
            r=client.post(path,data=data,files=[("images",("course.png",image,"image/png"))])
        else:
            r=client.post(path,json=payload)
        body=r.json()
        print(path,round(time.monotonic()-t,2),r.status_code,body.get("code",""),body.get("message",""),flush=True)
        r.raise_for_status()
        validator(schema).validate(body)
        return body

    def list_of(d,op):
        return [o["value"] for o in d["operations"] if o["op"]=="UPSERT_"+op]

    selected=set(sys.argv[1:] or ["text","image","preference","history"])
    if "text" in selected:
        draft=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,text=
          "明天下午三点到四点在教学楼 A302 开班会。周五下午五点前交计算机网络实验报告。12 月 16 日前完成鸿蒙课程设计。"))
        items=list_of(draft,"ITEM")
        print([(v["title"],v["kind"],v["deadlineAt"],v["estimatedMinutes"]) for v in items],
              "steps",len(list_of(draft,"STEP")),"dependencies",len(draft["dependencies"]),
              "questions",draft["ambiguities"],"plan",draft["plan"] and draft["plan"]["solverStatus"],flush=True)
        assert len(items)==3 and draft["plan"] and list_of(draft,"STEP")
        assert list_of(draft,"BLOCK")[0]["startAt"].startswith("2026-12-01T15:00")
        report=next(i for i in items if "报告" in i["title"])
        assert report["deadlineAt"].startswith("2026-12-04T17:00")
        report["title"]="手工改名的网络实验报告"
        changed=call("ai/draft/refine",dict(snapshot=s,draft=draft,instruction="周末留出来休息，网络实验报告改成两小时。"))
        assert changed["id"]==draft["id"] and changed["draftRevision"]==2
        revised=next(v for v in list_of(changed,"ITEM") if v["id"]==report["id"])
        assert revised["title"]==report["title"] and revised["estimatedMinutes"]==120
        assert {6,7}<={r["weekday"] for r in changed["temporaryPreferences"]["rules"] if r["kind"]=="PROTECTED"
                        and r["startMinute"]==0 and r["endMinute"]==1440}
        print("PASS text, estimates, steps, plan and manual title preservation",flush=True)
    if "image" in selected:
        draft=call("ai/import/analyze",dict(text="另加：明天 18:00–19:00 在食堂开社团例会。",referenceAt=s["now"]),image=timetable())
        rules=list_of(draft,"COURSE_RULE")
        print([(r["weekday"],r["startPeriod"],r["endPeriod"],r["weeks"],r["location"]) for r in rules],
              "questions",draft["ambiguities"],flush=True)
        assert len(list_of(draft,"ITEM"))==3 and len(rules)==2 and draft["plan"]
        assert any(r["weekday"]==1 and r["weeks"]==list(range(1,17)) and r["startPeriod"]==1 for r in rules)
        assert any(r["weekday"]==3 and r["weeks"]==list(range(1,17,2)) and r["startPeriod"]==3 for r in rules)
        changed=call("ai/draft/refine",dict(snapshot=s,draft=draft,instruction="周三的数据结构改为双周上课。"))
        assert any(r["weekday"]==3 and r["weeks"]==list(range(2,17,2)) for r in list_of(changed,"COURSE_RULE"))
        print("PASS timetable, mixed input, odd/even teaching weeks",flush=True)
    if "preference" in selected:
        parsed=call("ai/preferences/parse",dict(text="周日上午八点到十二点要休息，每天安排任务最多四小时。",
            current=s["preferences"]),"PreferenceResult")
        assert parsed["proposed"]["maxDailyTaskMinutes"]==240
        assert any(r["weekday"]==7 and r["startMinute"]==480 and r["endMinute"]==720 and
                   r["kind"]=="PROTECTED" for r in parsed["proposed"]["rules"])
        print("PASS preference extraction",flush=True)
    if "relative" in selected:
        parsed=call("ai/preferences/parse",dict(text="今晚七点到九点休息，只限今晚。",
            referenceAt="2026-12-13T16:35:00Z", current=s["preferences"]),"PreferenceResult")
        assert any(r["localDate"]=="2026-12-14" and r["weekday"] is None and r["startMinute"]==1140
                   and r["endMinute"]==1260 and r["kind"]=="PROTECTED" for r in parsed["proposed"]["rules"])
        assert "19:00" in parsed["conversation"][-1]["assistant"]
        print("PASS relative preference anchored to local date",flush=True)
        draft=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,text="你好，早上好！"))
        assert draft["operations"]==[]
        print("PASS greeting has no actions",flush=True)
    if "history" in selected:
        d=call("ai/recognize/text",dict(text="明天 15:00 在礼堂开会。",snapshot=s,referenceAt="2026-09-01T08:00:00+08:00"))
        assert not any(q["field"]=="endAt" for q in d["ambiguities"])
        [event]=list_of(d,"ITEM")
        assert event["pendingTime"]["localDate"]=="2026-09-02" and event["pendingTime"]["startMinute"]==900
        assert event["pendingTime"]["minutes"] is None and not list_of(d,"BLOCK")
        print("PASS historical point stays on its original date without a fabricated duration",flush=True)
    if "dialogue" in selected:
        d=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,
            text="自动规划周五下午五点前完成的数据结构实验报告，先整理数据，再写报告，最后校对。"))
        original=list_of(d,"STEP")
        assert len(original)>=2 and d["plan"] and d["plan"]["operations"]
        def ask(draft,line):
            answer=call("ai/draft/refine",dict(snapshot=s,draft=draft,instruction=line))
            assert answer["id"]==draft["id"] and answer["draftRevision"]==draft["draftRevision"]+1
            return answer
        d=ask(d,"把第二步拆成两步，分别叫撰写方法和撰写结论，预计各用20分钟。")
        split=list_of(d,"STEP")
        assert len(split)==len(original)+1
        assert [x["estimatedMinutes"] for x in split[1:3]]==[20,20]
        assert split[0]["id"]==original[0]["id"]
        d=ask(d,"刚才拆出的后一步再加10分钟。")
        extended=list_of(d,"STEP")
        assert extended[2]["estimatedMinutes"]==30 and extended[1]["estimatedMinutes"]==20
        assert [x["id"] for x in extended]==[x["id"] for x in split]
        d=ask(d,"把第二步和第三步合并，叫撰写正文。")
        merged=list_of(d,"STEP")
        assert len(merged)==len(original) and merged[1]["estimatedMinutes"]==50
        answer=ask(d,"为什么这么安排？只解释，不要修改任何内容。")
        assert answer.get("replyOnly") and answer["plan"]==d["plan"]
        assert answer["operations"]==d["operations"] and len(answer["conversation"])==5
        print("PASS automatic steps, split, follow-up +10, merge and explanation without replanning",flush=True)
    if "partial" in selected:
        d=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,
            text="明天15:00学院组会，提前15分钟提醒我，结束时间待定。"))
        event=list_of(d,"ITEM")[0]
        assert not list_of(d,"BLOCK") and event["pendingTime"]["startMinute"]==900
        assert event["reminderMinutes"]==15 and not any(q["blocking"] for q in d["ambiguities"])
        assert d["plan"] is None
        done=call("ai/draft/refine",dict(snapshot=s,draft=d,instruction="开45分钟，地点在A205。"))
        block=list_of(done,"BLOCK")[0]
        assert block["startAt"].startswith("2026-12-01T15:00") and block["endAt"].startswith("2026-12-01T15:45")
        assert list_of(done,"ITEM")[0]["location"]=="A205"
        print("PASS incomplete meeting, explicit reminder and later duration and location",flush=True)
    if "action_time" in selected:
        case=baseline()
        case.update(now="2026-12-26T04:02:00+08:00",horizonEnd="2027-01-02T04:02:00+08:00")
        d=call("ai/import/analyze",dict(snapshot=case,referenceAt=None,text="明天上午十点交作业"))
        [item]=list_of(d,"ITEM")
        assert not item["deadlineAt"] and not list_of(d,"BLOCK") and not d["plan"]
        assert item["pendingTime"]["localDate"]=="2026-12-27" and item["pendingTime"]["startMinute"]==600
        assert "课表" in d["conversation"][-1]["assistant"] and "待定" not in d["conversation"][-1]["assistant"]
        located=call("ai/draft/refine",dict(snapshot=case,draft=d,instruction="地点改为 A302，提前十分钟提醒我"))
        [same]=list_of(located,"ITEM")
        assert same["id"]==item["id"] and same["pendingTime"]==item["pendingTime"] and not list_of(located,"BLOCK")
        assert "A302" in same["location"] and same["reminderMinutes"]==10
        assert "补充时长" not in located["conversation"][-1]["assistant"]
        print("PASS point with location and reminder needs no end or plan",flush=True)
        changed=call("ai/draft/refine",dict(snapshot=case,draft=d,instruction="任务为15分钟"))
        [block]=list_of(changed,"BLOCK")
        assert block["itemId"]==item["id"] and block["mobility"]=="IMMUTABLE"
        assert block["startAt"].startswith("2026-12-27T10:00") and block["endAt"].startswith("2026-12-27T10:15")
        assert not changed["plan"]["operations"]
        due=call("ai/import/analyze",dict(snapshot=case,referenceAt=None,text="明天上午十点前交作业，需要15分钟"))
        [task]=list_of(due,"ITEM")
        assert task["deadlineAt"].startswith("2026-12-27T10:00") and not list_of(due,"BLOCK")
        assert due["plan"]["operations"] and all(o["block"]["endAt"]<=task["deadlineAt"] for o in due["plan"]["operations"])
        print("PASS submission fixed at 2026-12-27 10:00–10:15 vs flexible work before 10:00",flush=True)
        pending=call("ai/import/analyze",dict(snapshot=case,referenceAt=None,text="交作业"))
        for line in ("明天上午十点","任务为15分钟"):
            pending=call("ai/draft/refine",dict(snapshot=case,draft=pending,instruction=line))
        [b]=list_of(pending,"BLOCK")
        assert b["startAt"]==block["startAt"] and b["endAt"]==block["endAt"]
        assert "10:00–10:15" in pending["conversation"][-1]["assistant"]
        print("PASS time and duration supplied in separate turns",flush=True)
        mixed=call("ai/import/analyze",dict(snapshot=case,referenceAt=None,
            text="明天8点抢课，持续5分钟。明天10点半去驿站取件，耗时10分钟。明天下午四点给老师打电话，预计15分钟。"))
        assert sorted((b["startAt"][:16],b["endAt"][:16]) for b in list_of(mixed,"BLOCK"))==[
            ("2026-12-27T08:00","2026-12-27T08:05"),("2026-12-27T10:30","2026-12-27T10:40"),
            ("2026-12-27T16:00","2026-12-27T16:15")]
        print("PASS enrollment, parcel pickup and phone call stay on their stated clocks",flush=True)
    if "followup" in selected:
        def update(draft,line):
            result=call("ai/draft/refine",dict(snapshot=s,draft=draft,instruction=line))
            assert result["id"]==draft["id"] and result["draftRevision"]==draft["draftRevision"]+1
            return result

        def single_slot(draft):
            assert not draft["plan"]["unscheduled"]
            [op]=draft["plan"]["operations"]
            return op["block"]["startAt"][:16],op["block"]["endAt"][:16]

        point=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,text="明天上午十点交作业，持续15分钟"))
        adjusted=update(point,"改到后天下午三点")
        adjusted=update(adjusted,"只改地点到明德楼 A102，时间不变，提前十分钟提醒")
        adjusted=update(adjusted,"再延长十分钟")
        [fixed]=list_of(adjusted,"BLOCK")
        assert fixed["startAt"][:16]=="2026-12-02T15:00" and fixed["endAt"][:16]=="2026-12-02T15:25"
        due=update(adjusted,"把它改成后天下午四点前交，时间由你安排")
        [task]=list_of(due,"ITEM")
        assert not list_of(due,"BLOCK") and task["deadlineAt"][:16]=="2026-12-02T16:00"
        assert task["estimatedMinutes"]==25 and due["plan"]["operations"]
        pinned=update(due,"改回后天下午四点整交，不要提前，持续15分钟")
        [item]=list_of(pinned,"ITEM")
        [fixed]=list_of(pinned,"BLOCK")
        assert item["id"]==task["id"] and not item["deadlineAt"] and item["reminderMinutes"]==10
        assert "A102" in item["location"] and fixed["startAt"][:16]=="2026-12-02T16:00"
        assert fixed["endAt"][:16]=="2026-12-02T16:15" and not pinned["plan"]["operations"]
        print("PASS move, reminder, duration, deadline and point round trip",flush=True)

        words=call("ai/import/analyze",dict(snapshot=s,referenceAt=None,
            text="自动规划在明天下午一点到三点背单词，预计60分钟，不要拆步骤"))
        assert not list_of(words,"STEP") and single_slot(words)==("2026-12-01T13:00","2026-12-01T14:00")
        busy=update(words,"明天下午一点到两点有班会，请新增并避开这个时间")
        assert len(list_of(busy,"BLOCK"))==1 and single_slot(busy)==("2026-12-01T14:00","2026-12-01T15:00")
        free=update(busy,"取消刚才新增的班会，空出的时间重新排")
        assert not list_of(free,"BLOCK") and single_slot(free)==single_slot(words)
        moved=update(free,"把背单词改到后天同样的时段")
        assert single_slot(moved)==("2026-12-02T13:00","2026-12-02T14:00")
        print("PASS add and cancel conflict, reuse free time and reschedule without splitting",flush=True)
        slot=moved["plan"]["operations"][0]["block"]
        slot.update(startAt="2026-12-02T13:30:00+08:00",endAt="2026-12-02T14:30:00+08:00")
        details=update(moved,"只把地点改到图书馆 A102，提前十分钟提醒我，其他不变")
        [work]=list_of(details,"ITEM")
        assert "A102" in work["location"] and work["reminderMinutes"]==10
        assert details["plan"]["operations"]==moved["plan"]["operations"]
        print("PASS manual slot survives a location and reminder edit",flush=True)
    if "replan" in selected:
        data=json.loads((ROOT/"contracts/fixtures/plan-request.json").read_text())
        proposal=call("schedule/replan",data,"PlanResult")
        validation=client.post("schedule/validate",json={"snapshot":data["snapshot"],"result":proposal,
            "affectedItemIds":data["affectedItemIds"]})
        validation.raise_for_status()
        assert validation.json()["valid"] and proposal["operations"]
        print("Validated replan mode",proposal["replanMode"],flush=True)
        assert proposal["replanMode"]=="ASSISTED", "Model guidance unavailable, deterministic fallback used"
        print("PASS assisted replan and independent constraint validation",flush=True)
    client.close()


if __name__=="__main__":
    main()
