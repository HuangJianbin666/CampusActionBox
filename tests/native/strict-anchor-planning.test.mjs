import {test} from 'node:test'
import assert from 'node:assert/strict'
import {emptyState,newItem,newBlock} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {at,iso,MINUTE} from '../../frontend/entry/src/main/ets/domain/Time.ts'
import {freeDays} from '../../frontend/entry/src/main/ets/domain/Availability.ts'
import {offline,validatePlan,applyPlan} from '../../frontend/entry/src/main/ets/domain/Planner.ts'
import {protectCalendar} from '../../frontend/entry/src/main/ets/domain/Rules.ts'
import {strictConflicts} from '../../frontend/entry/src/main/ets/domain/ScheduleConflicts.ts'

const zone='Asia/Shanghai'
const base=Date.parse('2026-12-27T09:00:00+08:00')
const day='2026-12-28'
const nextDay='2026-12-29'

function setup(){
  const state=emptyState(base,zone),s=state.schedule
  const seminar=newItem('seminar','研讨会','FIXED',s.preferences)
  seminar.pendingTime={localDate:day,startMinute:900,endMinute:null,minutes:null,relativeDay:null}
  const review=newItem('review','考试复习','FLEXIBLE',s.preferences)
  review.estimatedMinutes=review.remainingMinutes=60
  s.items.push(seminar,review)
  s.blocks.push(newBlock('review-block',review,at(day,900,zone),at(day,960,zone)))
  return state
}

function request(state){
  return {snapshot:structuredClone(state.schedule),baseRevision:state.schedule.revision,
    requestId:'anchor-replan',reason:'ITEM_CHANGED',affectedItemIds:[]}
}

test('a fixed point makes the covering movable block replan and not cover the instant',()=>{
  const state=setup()
  const req=request(state)
  assert.equal(strictConflicts(req.snapshot,at(day,0,zone),at(nextDay,0,zone)).length,1)
  const result=offline(req)
  assert.ok(result.operations.some(o=>o.op==='MOVE_BLOCK' || o.op==='REMOVE_BLOCK'))
  assert.ok(!result.operations.some(o=>'block' in o && o.block.itemId==='seminar'))
  validatePlan(req,result)
  applyPlan(state,req,result,base)
  assert.equal(strictConflicts(state.schedule,at(day,0,zone),at(nextDay,0,zone)).length,0)
  assert.equal(state.schedule.items.find(i=>i.id==='seminar').pendingTime.startMinute,900)
  assert.equal(state.schedule.blocks.some(b=>b.itemId==='seminar'),false)
})

test('a task ending exactly at the fixed point is allowed in a free window',()=>{
  const state=emptyState(base,zone),s=state.schedule
  const seminar=newItem('seminar','研讨会','FIXED',s.preferences)
  seminar.pendingTime={localDate:day,startMinute:900,endMinute:null,minutes:null,relativeDay:null}
  s.items.push(seminar)
  const windows=freeDays(s,at(day,0,zone),at(nextDay,0,zone))[0].windows
  assert.ok(windows.some(w=>w.start<=at(day,840,zone) && w.end>=at(day,900,zone)))
  assert.ok(!windows.some(w=>w.start<=at(day,900,zone) && w.end>at(day,900,zone)))
  const budget=freeDays(s,at(day,0,zone),at(nextDay,0,zone))[0].budget
  assert.equal(budget,360)
})

test('without a slot that avoids the fixed point the task remains as unscheduled minutes',()=>{
  const state=setup()
  const review=state.schedule.items.find(i=>i.id==='review')
  review.executionWindows=[{startAt:iso(at(day,900,zone)),endAt:iso(at(day,901,zone))}]
  review.deadlineAt=iso(at(day,901,zone))
  const req=request(state)
  const result=offline(req)
  assert.equal(result.unscheduled.some(u=>u.itemId==='review' && u.remainingMinutes===60),true)
  validatePlan(req,result)
})

test('a locked block stays fixed and is marked blocked when it covers a fixed point',()=>{
  const state=setup()
  state.schedule.blocks[0].mobility='LOCKED'
  const changed=protectCalendar(state,base)
  assert.ok(changed.includes('review'))
  assert.equal(state.schedule.blocks[0].status,'BLOCKED')
  assert.equal(state.schedule.blocks[0].startAt,iso(at(day,900,zone)))
})
