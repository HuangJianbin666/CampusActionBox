import {test} from 'node:test'
import assert from 'node:assert/strict'
import {DB,start,action,now} from './db.mjs'
import {emptyState,newItem,newBlock} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {clearTimetable} from '../../frontend/entry/src/main/ets/domain/TimetableClear.ts'
import {repairAfterCommand} from '../../frontend/entry/src/main/ets/domain/Planner.ts'

const zone='Asia/Shanghai'

test('clearTimetable removes timetable content but keeps term, preferences and profile',()=>{
  const state=emptyState(now,zone),s=state.schedule
  s.preferences.maxDailyTaskMinutes=123
  s.semesters=[{id:'t1',name:'本学期',week1Monday:'2026-09-07',timezone:zone,weekCount:16,
    periods:[{periodNo:1,startMinute:500,endMinute:545}]}]
  state.options.nickname='课堂演示'
  state.options.termId='t1'
  state.options.setupFinished=true
  const i=newItem('x','考试复习','FLEXIBLE',s.preferences)
  i.estimatedMinutes=i.remainingMinutes=60
  s.items.push(i)
  s.blocks.push(newBlock('xb',i,now+60*60*1000,now+120*60*1000))
  state.completions.push({id:'done',operationId:'op',itemId:'x',stepId:null,completedAt:now,revokedAt:null,
    actualMinutes:null,originalEndAt:null})
  state.sources=[{id:'source',hash:'abc',kind:'TEXT',text:'考试复习',images:[],referenceAt:null,time:now}]
  state.sourceIds.x='source'
  state.deleted={old:now}
  state.messages=['旧消息']
  state.missed={x:1}
  state.lastPlan={requestId:'x',baseRevision:0,solverStatus:'FALLBACK',operations:[],unscheduled:[],
    explanation:'x',warnings:[]}
  state.threads=[{key:'thread',turns:[{user:'hi',assistant:'你好'}]}]
  clearTimetable(state)
  assert.equal(s.items.length,0)
  assert.equal(s.steps.length,0)
  assert.equal(s.dependencies.length,0)
  assert.equal(s.blocks.length,0)
  assert.equal(s.courseRules.length,0)
  assert.equal(s.courseExceptions.length,0)
  assert.equal(s.pendingCalendars.length,0)
  assert.equal(s.dailyUsage.length,0)
  assert.equal(state.completions.length,0)
  assert.deepEqual(state.sources,[])
  assert.deepEqual(state.sourceIds,{})
  assert.deepEqual(state.deleted,{})
  assert.deepEqual(state.reminders,[])
  assert.equal(state.lastPlan,null)
  assert.deepEqual(state.messages,[])
  assert.deepEqual(state.missed,{})
  assert.equal(state.options.nickname,'课堂演示')
  assert.equal(state.options.termId,'t1')
  assert.equal(state.options.setupFinished,true)
  assert.equal(s.preferences.maxDailyTaskMinutes,123)
  assert.equal(s.semesters[0].id,'t1')
  assert.equal(state.threads.length,1)
})

test('a clear command persists an empty timetable and leaves semester settings usable',async()=>{
  const db=new DB(),r=await start(db,repairAfterCommand)
  await r.command(action('seed',0,'ADD',now),s=>{
    s.schedule.preferences.maxDailyTaskMinutes=123
    s.schedule.semesters=[{id:'t1',name:'本学期',week1Monday:'2026-09-07',timezone:zone,weekCount:16,
      periods:[{periodNo:1,startMinute:500,endMinute:545}]}]
    s.options.nickname='课堂演示'
    s.options.termId='t1'
    const i=newItem('x','考试复习','FLEXIBLE',s.schedule.preferences)
    i.estimatedMinutes=i.remainingMinutes=60
    s.schedule.items.push(i)
    s.schedule.blocks.push(newBlock('xb',i,now+60*60*1000,now+120*60*1000))
  })
  assert.equal(await r.command(action('clear',r.state.schedule.revision,'CLEAR_TIMETABLE'),(s)=>clearTimetable(s)),true)
  assert.equal(r.state.schedule.items.length,0)
  assert.equal(r.state.schedule.blocks.length,0)
  assert.equal(r.state.schedule.semesters.length,1)
  assert.equal(r.state.schedule.semesters[0].periods.length,1)
  assert.equal(r.state.schedule.preferences.maxDailyTaskMinutes,123)
  const reboot=await start(db,repairAfterCommand)
  assert.equal(reboot.state.schedule.items.length,0)
  assert.equal(reboot.state.schedule.semesters[0].id,'t1')
  assert.equal(reboot.state.schedule.preferences.maxDailyTaskMinutes,123)
  assert.equal(reboot.state.options.nickname,'课堂演示')
})
