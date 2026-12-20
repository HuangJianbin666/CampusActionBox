import {test} from 'node:test'
import assert from 'node:assert/strict'
import {now} from './db.mjs'
import {emptyState,newBlock,newItem} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {layout} from '../../frontend/entry/src/main/ets/domain/Views.ts'
import {dateKey,MINUTE} from '../../frontend/entry/src/main/ets/domain/Time.ts'
import {weekCardStyle,weekAgendaGroups,compressMinute,expandMinute,GAP_CAP} from '../../frontend/entry/src/main/ets/domain/WeekCards.ts'

test('week cards use a title-first density cap instead of squeezing five lines',()=>{
  assert.deepEqual(weekCardStyle(15,false),{font:10,lineHeight:12,lines:1,time:false,place:false,handles:false})
  assert.deepEqual(weekCardStyle(45,false),{font:10,lineHeight:12,lines:2,time:false,place:false,handles:false})
  assert.deepEqual(weekCardStyle(60,false),{font:10,lineHeight:12,lines:3,time:true,place:false,handles:false})
  assert.deepEqual(weekCardStyle(90,false),{font:10,lineHeight:12,lines:2,time:true,place:true,handles:false})
  assert.deepEqual(weekCardStyle(15,true),{font:15,lineHeight:20,lines:1,time:true,place:true,handles:true})
})

test('agenda keeps both overlapping blocks and full titles in start-time order',()=>{
  const state=emptyState(now,'Asia/Shanghai'),s=state.schedule
  const a=newItem('a','检查并提交前两次实验报告','FLEXIBLE',s.preferences)
  const b=newItem('b','整理第三次实验数据与结果','FLEXIBLE',s.preferences)
  s.items.push(a,b)
  s.blocks.push(newBlock('ba',a,now,now+15*MINUTE),newBlock('bb',b,now,now+30*MINUTE))
  const cells=layout(s,dateKey(now,'Asia/Shanghai'),0,false)
  const groups=weekAgendaGroups(s,cells,'Asia/Shanghai')
  assert.equal(groups.length,1)
  assert.equal(groups[0].label,'11月30日 星期一')
  assert.deepEqual(groups[0].items.map(i=>i.title),['检查并提交前两次实验报告','整理第三次实验数据与结果'])
  assert.match(groups[0].items[0].timeText,/08:00.*08:15/)
})

test('agenda omits empty days and carries place text when present',()=>{
  const state=emptyState(now,'Asia/Shanghai'),s=state.schedule
  const a=newItem('a','期中报告','FLEXIBLE',s.preferences)
  a.location='文渊楼 C406'
  s.items.push(a)
  s.blocks.push(newBlock('ba',a,now,now+30*MINUTE))
  const day=dateKey(now,'Asia/Shanghai')
  const groups=weekAgendaGroups(s,layout(s,day,0,false),'Asia/Shanghai')
  assert.equal(groups.length,1)
  assert.equal(groups[0].items[0].place,'文渊楼 C406')
})

test('long meal gaps are compressed but all period minutes and round trips stay exact',()=>{
  const periods=[
    {periodNo:1,startMinute:500,endMinute:545},{periodNo:2,startMinute:550,endMinute:595},
    {periodNo:3,startMinute:610,endMinute:655},{periodNo:4,startMinute:660,endMinute:705},
    {periodNo:5,startMinute:840,endMinute:885},{periodNo:6,startMinute:890,endMinute:935},
    {periodNo:7,startMinute:950,endMinute:995},{periodNo:8,startMinute:1000,endMinute:1045},
    {periodNo:9,startMinute:1140,endMinute:1185},{periodNo:10,startMinute:1190,endMinute:1235}
  ]
  assert.equal(GAP_CAP,24)
  assert.equal(compressMinute(705,periods),705)
  assert.equal(compressMinute(840,periods),729)
  assert.equal(compressMinute(1140,periods),958)
  assert.equal(compressMinute(1235,periods),1053)
  assert.equal(expandMinute(729,periods),840)
  assert.equal(expandMinute(958,periods),1140)
  for(const minute of [500,545,705,840,885,1045,1140,1235]) {
    assert.ok(Math.abs(expandMinute(compressMinute(minute,periods),periods)-minute)<1e-9)
  }
  assert.ok(Math.abs(compressMinute(720,periods)-(705+(720-705)*24/135))<1e-9)
})
