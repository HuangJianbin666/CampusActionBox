import {test} from 'node:test'
import assert from 'node:assert/strict'
import {now} from './db.mjs'
import {emptyState,newItem} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {completeWeekView} from '../../frontend/entry/src/main/ets/domain/Draft.ts'
import {removeCourseMeeting} from '../../frontend/entry/src/main/ets/domain/Lifecycle.ts'
import {semester} from '../../frontend/entry/src/main/ets/domain/Settings.ts'

const tz='Asia/Shanghai'
function fixture(){
  const state=emptyState(now,tz)
  state.schedule.semesters.push(semester('term','本学期','2026-09-07','16',
    '08:20-09:05,09:10-09:55,10:10-10:55,11:00-11:45,14:00-14:45,14:50-15:35',tz))
  const item=newItem('c','计算机网络原理','COURSE',state.schedule.preferences)
  state.schedule.items.push(item)
  return {state,item}
}
function rule(id,weekday,weeks){
  return {id,itemId:'c',semesterId:'term',weekday,startPeriod:3,endPeriod:4,weeks,
    teacher:null,location:null,revision:1}
}
function draft(state,items){
  return {id:'d',baseRevision:state.schedule.revision,draftRevision:1,
    operations:items.flatMap(i=>[{op:'UPSERT_ITEM',value:i,expectedRevision:null}]).concat([]),
    dependencies:[],dependencyReplaceItemIds:[],ambiguities:[],plan:null,summary:''}
}

test('a single-week timetable screenshot fills the imported classes to the whole term',()=>{
  const {state,item}=fixture()
  const d=draft(state,[item])
  d.operations.push({op:'UPSERT_COURSE_RULE',value:rule('r1',1,[14]),expectedRevision:null})
  d.operations.push({op:'UPSERT_COURSE_RULE',value:rule('r2',3,[14]),expectedRevision:null})
  assert.equal(completeWeekView(d,state.schedule),2)
  assert.deepEqual(d.operations.filter(o=>o.op==='UPSERT_COURSE_RULE').map(o=>o.value.weeks),
    [Array.from({length:16},(_,i)=>i+1),Array.from({length:16},(_,i)=>i+1)])
  assert.match(d.notices.join(' '),/第 14 周课表/)
  assert.equal(d.plan,null)
})

test('week completion leaves explicitly different weeks and non-course drafts alone',()=>{
  const {state,item}=fixture()
  const d=draft(state,[item])
  d.operations.push({op:'UPSERT_COURSE_RULE',value:rule('r1',1,[14]),expectedRevision:null})
  d.operations.push({op:'UPSERT_COURSE_RULE',value:rule('r2',3,[15]),expectedRevision:null})
  assert.equal(completeWeekView(d,state.schedule),0)
  assert.deepEqual(d.operations.filter(o=>o.op==='UPSERT_COURSE_RULE').map(o=>o.value.weeks),[[14],[15]])
  const other=emptyState(now,tz)
  assert.equal(completeWeekView({...d,operations:[]},other.schedule),0)
})

test('one course meeting can be removed without deleting its sibling meeting',()=>{
  const {state,item}=fixture()
  state.schedule.courseRules.push(rule('r1',1,[1,3,5]),rule('r2',3,[1,3,5]))
  removeCourseMeeting(state,'c','r1',now)
  assert.equal(item.status,'PENDING')
  assert.deepEqual(state.schedule.courseRules.map(r=>r.id),['r2'])
  removeCourseMeeting(state,'c','r2',now)
  assert.equal(item.status,'CANCELLED')
  assert.equal(state.deleted.c,now)
})
