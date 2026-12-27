import {test} from 'node:test'
import assert from 'node:assert/strict'
import {DB,start,action,now} from './db.mjs'
import {newItem,newBlock} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {iso,ms,MINUTE,DAY} from '../../frontend/entry/src/main/ets/domain/Time.ts'
import {onlyUntimed,previewRequest,confirmDraft} from '../../frontend/entry/src/main/ets/domain/Draft.ts'
import {emptyTime,partialDraft} from '../../frontend/entry/src/main/ets/domain/Pending.ts'
import {offline,repairAfterCommand} from '../../frontend/entry/src/main/ets/domain/Planner.ts'
import {strictConflicts} from '../../frontend/entry/src/main/ets/domain/ScheduleConflicts.ts'

test('a timepoint import preflights the conflict and confirmDraft applies its move in one transaction',async()=>{
  const db=new DB(),r=await start(db,repairAfterCommand)
  const reviewStart=now+7*60*MINUTE, reviewEnd=now+8*60*MINUTE
  await r.command(action('seed',0,'ADD',now),s=>{
    s.schedule.preferences.breakMinutes=0
    const review=newItem('review','考试复习','FLEXIBLE',s.schedule.preferences)
    review.estimatedMinutes=review.remainingMinutes=60
    s.schedule.items.push(review)
    s.schedule.blocks.push(newBlock('review-block',review,reviewStart,reviewEnd))
  })
  const fixed=newItem('seminar','研讨会','FIXED',r.state.schedule.preferences)
  fixed.pendingTime={...emptyTime(),localDate:'2026-11-30',startMinute:900}
  const d=partialDraft(r.state,[fixed],'point-conflict')
  for(const op of d.operations)op.expectedRevision=null
  assert.equal(onlyUntimed(d),true)
  const req=previewRequest(r.state,d,now,'point-conflict')
  const conflicts=strictConflicts(req.snapshot,ms(req.snapshot.now),ms(req.snapshot.now)+30*DAY)
  assert.equal(conflicts.length,1)
  assert.equal(conflicts[0].anchor.itemId,'seminar')
  assert.equal(conflicts[0].block.itemId,'review')
  d.plan=offline(req)
  assert.ok(d.plan.operations.length>0)
  const rec={id:'point-conflict',version:1,hash:'hash-point-conflict',text:'文字',images:[],
    referenceAt:null,previous:null,status:'READY',createdAt:now,updatedAt:now,draft:d}
  await r.saveDraft(rec,0)
  const ok=await r.command({...action('point-conflict',r.state.schedule.revision,'IMPORT'),
    draftId:rec.id,draftVersion:rec.version},(s,a)=>confirmDraft(s,a,rec))
  assert.equal(ok,true)

  const after=r.state.schedule
  assert.equal(after.items.find(i=>i.id==='seminar').pendingTime.startMinute,900)
  assert.equal(after.blocks.some(b=>b.itemId==='seminar'),false)
  assert.equal(strictConflicts(after,ms(after.now),ms(after.now)+30*DAY).length,0)
  const moved=after.blocks.filter(b=>b.itemId==='review' && b.status==='ACTIVE')
  assert.equal(moved.length,1)
  assert.notEqual(moved[0].startAt,iso(reviewStart))
  assert.equal(after.items.find(i=>i.id==='review').remainingMinutes,60)

  const undone=await r.undo(action('undo-point-conflict',after.revision,'UNDO'),'point-conflict')
  assert.equal(undone,true)
  assert.equal(r.state.schedule.items.find(i=>i.id==='seminar').status,'CANCELLED')
  const restored=r.state.schedule.blocks.find(b=>b.itemId==='review' && (b.status==='ACTIVE'||b.status==='BLOCKED'))
  assert.equal(restored.startAt,iso(reviewStart))
})

test('when a conflict plan is unavailable a saved timepoint still queues the repair',async()=>{
  const db=new DB(),r=await start(db,repairAfterCommand)
  const reviewStart=now+7*60*MINUTE, reviewEnd=now+8*60*MINUTE
  await r.command(action('seed',0,'ADD',now),s=>{
    s.schedule.preferences.breakMinutes=0
    const review=newItem('review','考试复习','FLEXIBLE',s.schedule.preferences)
    review.estimatedMinutes=review.remainingMinutes=60
    s.schedule.items.push(review)
    s.schedule.blocks.push(newBlock('review-block',review,reviewStart,reviewEnd))
  })
  const oldJobs=await r.claim('REPLAN',now)
  await r.settle(oldJobs,'',now)
  const fixed=newItem('seminar','研讨会','FIXED',r.state.schedule.preferences)
  fixed.pendingTime={...emptyTime(),localDate:'2026-11-30',startMinute:900}
  const d=partialDraft(r.state,[fixed],'point-deferred')
  for(const op of d.operations)op.expectedRevision=null
  assert.equal(d.plan,null)
  const rec={id:'point-deferred',version:1,hash:'hash-point-deferred',text:'文字',images:[],
    referenceAt:null,previous:null,status:'READY',createdAt:now,updatedAt:now,draft:d}
  await r.saveDraft(rec,0)
  const ok=await r.command({...action('point-deferred',r.state.schedule.revision,'IMPORT'),
    draftId:rec.id,draftVersion:rec.version},(s,a)=>confirmDraft(s,a,rec))
  assert.equal(ok,true)
  assert.equal(r.state.schedule.blocks.find(b=>b.id==='review-block').status,'INVALIDATED')
  const jobs=await r.claim('REPLAN',now)
  assert.ok(jobs.some(j=>j.affected.includes('review')))
})
