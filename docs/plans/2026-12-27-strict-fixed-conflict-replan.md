# 固定事项优先的冲突检测与重排 Implementation Plan

> **For Codex:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 严格确定的时间永远保留；任何与它重叠的 AI 规划/可移动时段，在导入预览进入确认前就被检测并重新安排。不会因为新增一个固定事项就悄悄删掉旧计划。

**Architecture:** 在纯领域层新增 `strictAnchors/strictConflicts`，把固定事项分成两类硬边界：不可变的起止时段（`Block` + `mobility=IMMUTABLE`）和精确时间点（`FIXED + isTimePoint()`）。固定时段继续进入占用；固定时间点不占时长、不扣每日额度，但它所在的分钟是不可被软计划覆盖的锚点。在线/离线规划器、可用时段计算和提交后的修复统一使用这套边界。

**Tech Stack:** ArkTS / HarmonyOS ArkUI V2、Node `node:test`（SQLite 内存/no-op 驱动测试）、FastAPI、CP-SAT 求解器与后端 Pydantic/validate。

---

## 0. 现状与根因（先看清规则，不改错层）

当前数据里有三类“未来时段”：

| 类型 | 现状字段 | 谁可以改 |
|---|---|---|
| 严格确定且有开始+结束时间 | `Item.kind=FIXED` + `Block.mobility=IMMUTABLE`；课程同理 | 用户手动编辑，AI 自动排程不可动 |
| 严格确定但只有钟点 | `Item.kind=FIXED` + `pendingTime.localDate/startMinute`，`isTimePoint()` 为真 | 用户可改；**没有 Block**，不占时长 |
| AI 生成的考试复习计划 | `FLEXIBLE/PROJECT` 的 `Block`，通常 `mobility=MOVABLE` | 自动重排可以移动；`LOCKED` 是用户明确锁定，不可自动改 |

已确认的两个缺口：

1. `frontend/entry/src/main/ets/domain/Availability.ts` 的 `freeDays()` 只用 `calendar()` 返回的 Block 计算占用；
   `isTimePoint()` 的固定时间点没有 Block，因此完全不参与冲突检测/避让。
   同时 `Draft.ts` 的 `confirmDraft()` 在 `onlyUntimed(d)`（只含时间点）时直接
   `action.skipReplan=true`，提交后连后台 REPLAN 也不会排队。
   **结果：15:00 的「研讨会」时间点和 15:00–16:00 的「考试复习」会同时存在。**
2. 有起止时间的固定事项已经会驱动求解，但 `Rules.ts` 的 `protectCalendar()` 在事务提交前先把冲突的
   `MOVABLE` 块置为 `INVALIDATED`，之后才由 `Maintenance` 异步重排。
   在重排完成前（或 Maintenance 尚未运行/失败时）旧计划先消失，用户会看到“好像被覆盖了”。
   导入路径应在**预览阶段就把移动结果算好**，确认时原子地完成“新增固定事项 + 移动旧计划”，而不是先删后补。

### 本方案的硬规则

- 固定安排、课程**永不被自动移动**；`LOCKED` 是用户锁定的计划，也不自动移动。
- 固定时间点不作为“时长”扣预算：它只把包含该时刻的可移动计划视为冲突，不自动扩成 15/60 分钟。
- 半开区间判定：`[14:00,15:00)` 不与 15:00 时间点冲突；`[15:00,16:00)` 冲突。
  时间区间照常 `a.start < b.end && b.start < a.end`。
- 固定事项彼此（或与课程）重叠时保留两者，只给提示，不自动改任何一方（沿用现有 BR03）。
- AI 计划被移走后，任务的 `remainingMinutes` 不变；找不到新时段时显式进入 `unscheduled`，不能静默消失。
- AI 导入必须先做冲突预检：有可自动解决的冲突时生成“固定不变、旧计划迁移”的预览并展示；存在不可自动解决的冲突（如与 `LOCKED` 块）时要求用户处理，不偷偷改锁定时段。

---

## Task 1：新增严格时间锚点/冲突纯函数和失败测试

**Files:**

- Create: `frontend/entry/src/main/ets/domain/ScheduleConflicts.ts`
- Create: `tests/native/schedule-conflicts.test.mjs`

### Step 1: 写失败测试

在 `tests/native/schedule-conflicts.test.mjs` 至少覆盖：

```js
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {emptyState,newItem,newBlock} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {at,iso,MINUTE} from '../../frontend/entry/src/main/ets/domain/Time.ts'
import {strictAnchors,strictConflicts} from '../../frontend/entry/src/main/ets/domain/ScheduleConflicts.ts'

test('a fixed timepoint conflicts with the movable block covering its minute',()=>{
  const state=emptyState(Date.parse('2026-12-27T09:00:00+08:00'),'Asia/Shanghai')
  const s=state.schedule
  const fixed=newItem('seminar','研讨会','FIXED',s.preferences)
  fixed.pendingTime={localDate:'2026-12-28',startMinute:900,endMinute:null,minutes:null,relativeDay:null}
  const review=newItem('review','考试复习','FLEXIBLE',s.preferences)
  s.items.push(fixed,review)
  s.blocks.push(newBlock('review-block',review,at('2026-12-28',900,s.preferences.timezone),at('2026-12-28',960,s.preferences.timezone)))
  const conflicts=strictConflicts(s,at('2026-12-28',0,s.preferences.timezone),at('2026-12-29',0,s.preferences.timezone))
  assert.equal(conflicts.length,1)
  assert.equal(conflicts[0].anchor.itemId,'seminar')
  assert.equal(conflicts[0].block.id,'review-block')
})

test('fixed point uses half-open boundary: ending at 15:00 is legal, starting at 15:00 is not',()=>{
  // ...用同一个 fixed 15:00 时间点分别造 14:00–15:00（0个）和 15:00–16:00（1个）
})

test('immutable interval conflict is reported but never listed as a movable victim',()=>{
  // ...新建 FIXED 的 IMMUTABLE Block 15:00–16:00 与另一 FLEXIBLE 的 MOVABLE 15:00–16:00
  // 断言 conflicts 的 block 只有可移动块；固定 Block 自身不在移动候选中
})
```

另加一例：`status='COMPLETED'/'CANCELLED'` 的块、过去块、已完成事项的时间点都不算。

### Step 2: 运行测试确认失败

```powershell
cd E:\CampusActionBox
$env:TZ='Asia/Shanghai'
& 'E:\Huawei\DevEco Studio\tools\node\node.exe' --import ./tests/native/load.mjs --test tests/native/schedule-conflicts.test.mjs
```

期望：`Cannot find module ... ScheduleConflicts.ts`。

### Step 3: 写最小实现

`ScheduleConflicts.ts` 只依赖 Contracts/Time/Pending，不依赖 UI/Planner，避免循环依赖：

```ts
import type { Block, Snapshot } from './Contracts'
import { isTimePoint } from './Pending'
import { at, courses, live, ms, occupied, weekday, DAYS, hm } from './Time'

export interface StrictAnchor {
  id:string; itemId:string; title:string
  start:number; end:number|null     // null 表示固定时间点
}
export interface StrictConflict {
  anchor:StrictAnchor
  block:Block
  autoMove:boolean                   // block.mobility === 'MOVABLE'
}

export function strictAnchors(s:Snapshot,from:number,to:number):StrictAnchor[] {
  const out:StrictAnchor[]=[]
  // 1) 课程的派生实例 + 所有 ACTIVE IMMUTABLE Block（开始/结束时段）
  for(const b of [...courses(s,from,to),...s.blocks]) {
    if(!occupied(b) || b.mobility!=='IMMUTABLE' || ms(b.endAt)<=from || ms(b.startAt)>=to)continue
    out.push({id:b.id,itemId:b.itemId,title:s.items.find(i=>i.id===b.itemId)?.title ?? '',
      start:ms(b.startAt),end:ms(b.endAt)})
  }
  // 2) 精确固定时间点：只有开始时刻，没有 Block
  for(const i of s.items) {
    if(!live(i.status) || !isTimePoint(i))continue
    const h=i.pendingTime!
    const t=at(h.localDate!,h.startMinute!,s.preferences.timezone)
    if(t>=from && t<to)out.push({id:i.id,itemId:i.id,title:i.title,start:t,end:null})
  }
  return out
}

export function strictConflicts(s:Snapshot,from:number,to:number):StrictConflict[] {
  const anchors=strictAnchors(s,from,to)
  const movable=s.blocks.filter(b=>b.status==='ACTIVE' && b.mobility==='MOVABLE' &&
    ms(b.endAt)>from && ms(b.startAt)<to)
  const out:StrictConflict[]=[]
  for(const block of movable){
    const a=ms(block.startAt), z=ms(block.endAt)
    for(const anchor of anchors){
      const overlap=anchor.end===null ? a<=anchor.start && anchor.start<z : anchor.start<z && a<anchor.end
      if(overlap)out.push({anchor,block,autoMove:block.mobility==='MOVABLE'})
    }
  }
  return out
}
```

辅助函数 `autoConflictItemIds(conflicts)` 只返回 `autoMove` 的 `block.itemId`，去重排序。不要用标题/数组下标做身份，统一用 `itemId/block.id`。

### Step 4: 再跑测试

期望该文件全部通过（含边界、固定与固定、过去/完成排除）。

---

## Task 2：时间点锚点进入可用窗口计算，求解器必须绕开

**Files:**

- Modify: `frontend/entry/src/main/ets/domain/Availability.ts`（`freeDays`）
- Modify: `frontend/entry/src/main/ets/domain/Planner.ts`（`problem` / `validatePlan` / `checkManualSlot` 通过 `freeDays` 继承；补最终断言）
- Modify: `frontend/entry/src/main/ets/domain/Rules.ts`（`protectCalendar` 对纯时间点也识别）
- Test: `tests/native/schedule-conflicts.test.mjs` / `planner.test.mjs`

### Step 1: 先写行为测试

1. **可行**：考试复习 12 月 28 日 15:00–16:00（`MOVABLE`，source AI），新增 15:00
   的固定时间点。`offline(previewRequest(...))` 必须产生对 `review-block` 的
   `MOVE_BLOCK`（或 `REMOVE_BLOCK` + `CREATE_BLOCK`），结果中不存在覆盖率 `15:00` 时刻的
   可移动块，固定时间点本身不在任何操作里。
2. **仍可行**：把考试复习改到 14:00–15:00（在 15:00 前结束）不算冲突，求解不移动它。
3. **不可行**：把所有可用窗口限制在 15:00–16:00，或给考试复习设一个只能落在此处的执行窗口。
   重排后 `unscheduled` 必须有该任务的 `remainingMinutes:60`，不得把块直接删掉当作已安排。
4. **预算不被时间点扣掉**：15:00 时间点存在时，考试复习的每日预算仍是原来的数字；
   时间点不变成 `Block`，不增加占用分钟。
5. **冲突保护**：`validatePlan(request,result)` 对“把任务放回 15:00–16:00”的结果必须拒绝。
6. **锁定**：15:00–16:00 的 `LOCKED` 块遇到 15:00 时间点时保留原 id/时间，`protectCalendar()`
   标记为 `BLOCKED`，不进自动移动候选。

### Step 2: 跑测试确认当前失败

```powershell
& 'E:\Huawei\DevEco Studio\tools\node\node.exe' --import ./tests/native/load.mjs --test tests/native/schedule-conflicts.test.mjs tests/native/planner.test.mjs
```

### Step 3: 最小修改

`Availability.freeDays()`：在 `day_free` 的 `valid` 上把固定时间点变成 1 分钟的**不可用瞬时**
（只用于窗口/合法性，不加入 `all`，不参与 `used`/每日 budget）：

```ts
const anchors=strictAnchors(s,start-pad,end+pad)
  .filter(a=>a.end===null)
  .map(a=>({start:a.start,end:a.start+MINUTE}))
// ...
const windows=subtract(valid,busy.concat(anchors))
```

注意：

- 窗口要按绝对时间 `at(localDate,startMinute,zone)` 比较，跨午夜也正确；
- 区间锚点已经在 `calendar()` 的 `busy` 里，不要重复添加；
- 固定时间点不生成 `Block`、不写入 `schedule.blocks`、不改变 `remainingMinutes`；
- `checkManualSlot()` / `eligible()` 自动继承 `freeDays` 的新窗口，任何手动把任务拖到
  覆盖该时刻的位置都会被拒绝；
- `validatePlan()` 在 `check(p,slots)` 前用 `strictConflicts` 的规则断言最终活动计划中
  没有与锚点重叠的可移动块（防止某条路径绕开 `windows` 检查）；
- `protectCalendar()` 在每次命令提交后的兜底里，也要把固定时间点视为 `busy`：
  `LOCKED` 块只标 `BLOCKED`，`MOVABLE` 块才失效；固定事项永远不动。
  这一路径只作为导入预检之外的手工编辑兜底，不能代替 Task 3 的预览重排。

### Step 4: 再跑测试

期望新增行为全部通过；原有维护测试（固定区间冲突→重排、锁定块变 BLOCKED）继续通过。

---

## Task 3：AI 导入预览前预检并生成“保留固定、重排旧计划”的方案

**Files:**

- Modify: `frontend/entry/src/main/ets/app/ImportFlow.ets`（`propose` / `review` / `confirm` / `analyze`）
- Modify: `frontend/entry/src/main/ets/ui/Preview.ets`（冲突提示）
- Test: new/extended `tests/native/schedule-import-conflicts.test.mjs`（可用现有 draft/Repository 测试辅助函数）

### Step 1: 先写失败测试（Repository/Draft 层）

构造与用户案例一致的合成数据：

- 当前已有 `FLEXIBLE` 考试复习，`remainingMinutes=60`，有一个 `ACTIVE/MOVABLE`
  12 月 28 日 15:00–16:00 的 AI Block；
- 导入一份仅含“12 月 28 日 15:00 研讨会”的固定时间点 Draft
  （`FIXED` + `pendingTime`，`onlyUntimed(d)==true`，没有 Block）；
- 经 `confirmDraft` 提交前必须已经产生预览计划：考试复习块不是被静默 `INVALIDATED`，
  而是一个新的 `ACTIVE/MOVABLE` 时段且不覆盖 15:00；固定时间点仍在原时刻。
- 另一例：固定事项带开始+结束（IMMUTABLE Block），同样在预览确认前把冲突的旧计划
  移走，而不是等 `Maintenance.drain()` 后才恢复。
- 新固定事项与 `LOCKED` 计划冲突：提交前保持 `LOCKED` 块的 id/时间不变，预览给出
  “需要你处理”的不可自动解决冲突，不自动移动它。
- 确认后执行 `undo`：固定事项与非冲突计划恢复，考试复习回到原 15:00–16:00；不能留下
  悬空的 INVALIDATED 块或重复块。

### Step 2: 改 `review` / `propose`，不能再用 `onlyUntimed` 绕过规划

在 `ImportFlow.propose(d)` 中：

1. 先用 `previewRequest()` 得到包含新草稿操作（overlay 后）的请求；
2. 调用 `strictConflicts(req.snapshot, ms(req.snapshot.now), ms(req.snapshot.horizonEnd))`；
   不要只检查 `d.operations` 的 Block；
3. 有可自动解决的冲突时：
   - 受影响的 scope = 冲突块所属 itemId（去掉已固定者） + 本次新导入的 FLEXIBLE/PROJECT 项；
   - 用现有 `solveChecked()` + `wider()/improve()`，只把上述 scope 作为
     `affectedItemIds` 的初始范围；不足时沿用现有扩大策略，但不能静默动固定/锁定块；
   - `d.plan` 保存的是重排后的完整操作列表（旧块 `MOVE_BLOCK`/移除，新块创建）。
4. 在 `d.notices` 里追加**可去重的一次性说明**：
   `检测到 1 个时间冲突：固定「研讨会」保持 12月28日 15:00；
   已重新安排「考试复习」原 15:00–16:00 的时段。`
   若找不到可用时段，写明
   `「考试复习」剩余 60 分钟暂无可用时段`，并保留 `unscheduled`。
5. `review(d)` 只有在
   `onlyUntimed(d) && strictConflicts(overlay(...)).length===0` 时才允许走
   “无计划、直接保存”的快捷分支；仍存在冲突时必须进入 `propose(d)`。

**易漏点：** `confirm()` 现在的第一个分支是 `if (onlyUntimed(d)) { action.skipReplan=true ... }`。
必须改成仅当 `onlyUntimed(d) && !d.plan && 没有 auto conflict` 时才跳过；
有 ` d.plan` 的冲突预检结果要进入 `else if (d.plan)`，并在同一 `confirmDraft`
事务里应用新固定事项和旧任务的新时间。确认时再调用一次 `strictConflicts`：
若活动方案仍有未解决的自动冲突，拒绝本次确认并回到 `review()`，不得写入。

### Step 3: 预览可见且可核对

在 `Preview.ets` 的现有 `notices` / `flow.rows` 区块之前，增加一个简单提示区：

```
时间冲突已处理（1）
固定：「研讨会」12月28日 15:00（保持原时间）
重新安排：「考试复习」原 15:00–16:00 → 新 16:00–17:00
```

优先直接使用现有 `flow.rows`（它已经显示 `已有日程 · 考试复习 / 原定 ... / 新时间`）
和 `d.notices` 中的冲突摘要，不新增合同字段或数据库表。若 `strictConflicts` 在
当前 draft overlay 上还有无法自动解决的冲突，则显示红色提示并禁用“确认”：
`「考试复习」已被你锁定，和新固定事项冲突；请先解锁或调整它的时间。`

### Step 4: 回归测试

覆盖：时间点、固定时段、无冲突其它任务不被无故移动、多个冲突、找不到新时段、
已有 LOCKED 冲突、确认后再检测、撤销。至少再跑一遍 `pending.test.mjs` 与
`draft.test.mjs`，因为这些文件包含 `onlyUntimed`、`confirmDraft`、`repairAfterCommand` 的已有行为。

---

## Task 4：后端 CP-SAT / validate 与离线共用同一锚点规则

**Files:**

- Modify: `backend/campus/scheduler/problem.py`（`_init_calendar` 后/初始化阶段把固定时间点加入 `d.free` 的禁区）
- Modify: `backend/campus/scheduler/validate.py`（最终校验不得留下与锚点重叠的活动计划）
- Test: 新增 `backend/tests/test_strict_anchors.py`（或 `test_solver.py` 增补）

### Step 1: 写失败的 FastAPI/Problem 测试

用 `contracts/fixtures/plan-request.json` 的 snapshot 构造 12 月 28 日 15:00 的固定时间点，
把已有 `FLEXIBLE` 的 block 放在 15:00–16:00，其余空档足够。断言：

- `PlanResult` 的 operations 将旧块移走/创建新块；没有任何新块覆盖 15:00；
- 对同一输入的 `/validate` 或 `validate_plan`：把旧块保留在 15:00–16:00 的方案是无效；
- 只留 15:00–16:00 可用时，`unscheduled` 保留 `60` 分钟且 reason 为 `NO_WINDOW`；
- 固定时间点不会生成 `Block`，也不扣 `Day.budget`（每日额度）。

### Step 2: 最小实现

在 `Problem` 内（不依赖 `campus.ai`，避免反向依赖）从 `s.items` 提取：

```python
kind == "FIXED" and live(status) and pendingTime has localDate/startMinute
and no relativeDay and endMinute is None and minutes is None
```

把这些本地时刻转成绝对时刻，在每个 `Day.free` 上减去 `[p, p+1 minute)`。
不要把它们加入 `preserved`/预算/`blocks` 输出。区间固定事项已经由现有
`immutable` 分支处理，不改。

`validate.py` 在最终候选时段检查时同时拒绝与这些锚点重叠的 ACTIVE 可移动块。
如果现有 validator 复用 `Problem` 的 windows，只需补一个明确断言；
否则用与前端相同的半开区间规则补上。

### Step 3: 跑后端测试

```powershell
cd E:\CampusActionBox\backend
$env:PYTHONUTF8='1'
& .venv\Scripts\python.exe -B -X utf8 -m pytest -q 2>&1 | Select-Object -Last 6
```

期望：原有 **142 项**全部通过 + 新增全过。

---

## Task 5：旧数据/后台兜底与验收

**Files:**

- Modify: `frontend/entry/src/main/ets/domain/Maintenance.ts`
- Modify: `frontend/entry/src/main/ets/domain/Rules.ts`（若 Task 2 的兜底未覆盖）

### Step 1: 让已存在的冲突也能被修好

在 `Maintenance` 刷新/恢复前台时，用 `strictConflicts(snapshot)` 找出：
- 与固定点/不可变区间重叠、但仍 ACTIVE 的 MOVABLE 块 → 将其 itemId 加入待规划范围；
- 不能让 `scope()` 只靠 `executionMinutes<remaining` 判断：冲突块仍被算作已安排，
  否则已有数据永远不会触发重排。
- 若当前没有 REPLAN job 但有这类冲突，走现有 `plan()`/outbox 机制安排一次
  `REPLAN`（reason 可用 `FIXED_CHANGED`）。重跑失败时保留原固定事项、把冲突可移动块
  显式留在待排/失败提示里，不静默删除。
- 不要再让 `protectCalendar` 的 INVALIDATED 成为唯一结果：完成重排后，旧块
  应有对应新块（同任务剩余分钟不变）。

补 `maintenance.test.mjs`：带固定时间点的陈旧冲突，经 `Maintenance.drain()` 后
可移动块被移到不覆盖锚点的位置，固定时间点与锁定块不变。

### Step 2: 全量命令

```powershell
cd E:\CampusActionBox
$env:TZ='Asia/Shanghai'
$node='E:\Huawei\DevEco Studio\tools\node\node.exe'
& $node --import ./tests/native/load.mjs --test (Get-ChildItem tests\native\*.test.mjs | ForEach-Object FullName)

cd E:\CampusActionBox\backend
$env:PYTHONUTF8='1'
& .venv\Scripts\python.exe -B -X utf8 -m pytest -q
```

前端期望：原 112 项 + 新增冲突检测/锚点/导入预检测全过；后端期望 142+ 全过。
然后按现有命令 `hvigorw.bat ... assembleHap --daemon` 构建并 `hdc -t 127.0.0.1:5555 install -r ...`。

### Step 3: 用户案例手工验收

1. 已有 12 月 28 日 15:00–16:00 的 AI「考试复习」计划。
2. AI 导入「明天下午 3 点研讨会，时间严格确定」。
3. 预览应该在确认前显示：
   - 固定「研讨会」15:00 保留；
   - 「考试复习」原 15:00–16:00 已重新安排到新时段（或明确显示剩余 60 分钟待排）；
   - 确认后立即只有互不重叠的安排，不需要等待后台；
   - 课表没有出现覆盖在固定事项时间上的复习块。
4. 也可用带 15:00–16:00 明确起止的研讨会测一次；同样保留固定、移动复习。
5. 导入一条与“锁定”的复习计划冲突的固定事项：锁定块仍原时间并显示需核对；
   不自动移动，提示用户先解锁。

### Step 4: 提交

建议把“纯函数 + 测试 / 规划器锚点 / 导入预检 UI / 后端一致性”分成 2–4 个独立提交，
消息示例：

- `fix: 将固定时间点纳入调度锚点`
- `fix: AI 导入确认前预检并重排冲突计划`

不要提交临时截图或调试文件。

---

## 不在本次范围

- 不把只有钟点的固定事项强行延长为一段占用时长（15:00 仍然是时间点，只是成为不可覆盖的锚点）；
- 不自动移动两件固定事项或课程，不改变现有固定/课程可重叠的 BR03；
- 不新增模型接口、数据库表或合同字段；预检在本地最新 snapshot 上完成，后端只补充同样的求解约束。
