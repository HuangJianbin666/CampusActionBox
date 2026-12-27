import {test} from 'node:test'
import assert from 'node:assert/strict'
import {emptyState,newItem,newBlock} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {at,iso} from '../../frontend/entry/src/main/ets/domain/Time.ts'
import {strictAnchors,strictConflicts,autoConflictItemIds} from '../../frontend/entry/src/main/ets/domain/ScheduleConflicts.ts'

const zone='Asia/Shanghai'
const today=Date.parse('2026-12-27T09:00:00+08:00')
const day='2026-12-28'
const from=at(day,0,zone),to=at('2026-12-29',0,zone)

function setup(){
  const state=emptyState(today,zone),s=state.schedule
  const seminar=newItem('seminar','研讨会','FIXED',s.preferences)
  seminar.pendingTime={localDate:day,startMinute:900,endMinute:null,minutes:null,relativeDay:null}
  const review=newItem('review','考试复习','FLEXIBLE',s.preferences)
  s.items.push(seminar,review)
  s.blocks.push(newBlock('review-block',review,at(day,900,zone),at(day,960,zone)))
  return s
}

test('a fixed timepoint conflicts with the movable plan covering its minute',()=>{
  const s=setup()
  const anchors=strictAnchors(s,from,to)
  assert.equal(anchors.length,1)
  assert.equal(anchors[0].itemId,'seminar')
  assert.equal(anchors[0].end,null)
  const conflicts=strictConflicts(s,from,to)
  assert.equal(conflicts.length,1)
  assert.equal(conflicts[0].anchor.itemId,'seminar')
  assert.equal(conflicts[0].block.id,'review-block')
  assert.equal(conflicts[0].autoMove,true)
  assert.deepEqual(autoConflictItemIds(conflicts),['review'])
})

test('a fixed point uses the half-open boundary: ending at 15:00 is legal, starting at 15:00 is not',()=>{
  const before=setup()
  before.blocks[0].startAt=iso(at(day,840,zone))
  before.blocks[0].endAt=iso(at(day,900,zone))
  assert.deepEqual(strictConflicts(before,from,to),[])
  const inside=setup()
  assert.equal(strictConflicts(inside,from,to).length,1)
  const after=setup()
  after.blocks[0].startAt=iso(at(day,960,zone))
  after.blocks[0].endAt=iso(at(day,1020,zone))
  assert.deepEqual(strictConflicts(after,from,to),[])
})

test('an immutable fixed interval is an anchor and only the movable task is a victim',()=>{
  const s=setup()
  s.items=s.items.filter(i=>i.id!=='seminar')
  const meeting=newItem('meeting','固定会议','FIXED',s.preferences)
  s.items.push(meeting)
  s.blocks.push(newBlock('meeting-block',meeting,at(day,900,zone),at(day,960,zone)))
  const conflicts=strictConflicts(s,from,to)
  assert.equal(conflicts.length,1)
  assert.equal(conflicts[0].anchor.id,'meeting-block')
  assert.equal(conflicts[0].anchor.end,at(day,960,zone))
  assert.equal(conflicts[0].block.id,'review-block')
  assert.deepEqual(autoConflictItemIds(conflicts),['review'])
})

test('a locked task collision is reported but is not an automatic move candidate',()=>{
  const s=setup()
  s.blocks[0].mobility='LOCKED'
  const conflicts=strictConflicts(s,from,to)
  assert.equal(conflicts.length,1)
  assert.equal(conflicts[0].autoMove,false)
  assert.deepEqual(autoConflictItemIds(conflicts),[])
})

test('completed and cancelled fixed points are not active anchors',()=>{
  const done=setup()
  done.items[0].status='COMPLETED'
  assert.deepEqual(strictConflicts(done,from,to),[])
  const cancelled=setup()
  cancelled.blocks[0].status='CANCELLED'
  assert.deepEqual(strictConflicts(cancelled,from,to),[])
  const past=setup()
  past.items[0].status='CANCELLED'
  past.blocks[0].status='COMPLETED'
  assert.deepEqual(strictConflicts(past,from,to),[])
})
