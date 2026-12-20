import type { Period, Snapshot } from './Contracts'
import type { Cell } from './Views'
import { DAYS, locationOf, md, timeLabel, title } from './Views'
import { weekday } from './Time'

// Display-only values for one week-view card. Keep the type rhythm readable:
// longer titles are read in the week agenda instead of pushing the grid to tiny text.
export interface WeekCardStyle {
  font:number
  lineHeight:number
  lines:number
  time:boolean
  place:boolean
  handles:boolean
}

export function weekCardStyle(minutes:number,single:boolean):WeekCardStyle {
  if(single)return {font:15,lineHeight:20,lines:1,time:true,place:true,handles:true}
  if(minutes<30)return {font:10,lineHeight:12,lines:1,time:false,place:false,handles:false}
  if(minutes<60)return {font:10,lineHeight:12,lines:2,time:false,place:false,handles:false}
  if(minutes<85)return {font:10,lineHeight:12,lines:3,time:true,place:false,handles:false}
  return {font:10,lineHeight:12,lines:2,time:true,place:true,handles:false}
}

// Timetable rows use real clock minutes, but long meal breaks should not take
// three class periods of vertical space. Keep every intra-day gap up to
// GAP_CAP minutes; only the excess of larger gaps is removed from the plot.
// The mapping is continuous and invertible, so blank-tap and drag still use
// real minutes.
export const GAP_CAP:number=24

function periodGaps(periods:Period[]):Array<[number,number]> {
  const gaps:Array<[number,number]>=[]
  for(let i=1;i<periods.length;i++) {
    const before=periods[i-1].endMinute,after=periods[i].startMinute
    if(after-before>GAP_CAP)gaps.push([before,after])
  }
  return gaps
}

export function compressMinute(minute:number,periods:Period[]):number {
  let removed=0
  for(const [before,after] of periodGaps(periods)) {
    if(minute<=before)break
    if(minute>=after)removed+=after-before-GAP_CAP
    else {
      removed+=(minute-before)*(1-GAP_CAP/(after-before))
      break
    }
  }
  return minute-removed
}

export function expandMinute(value:number,periods:Period[]):number {
  let removed=0
  for(const [before,after] of periodGaps(periods)) {
    const from=before-removed
    const to=from+GAP_CAP
    if(value<from)break
    if(value<=to)return before+(value-from)*(after-before)/GAP_CAP
    removed+=after-before-GAP_CAP
  }
  return value+removed
}

export interface WeekAgendaItem {
  cellId:string
  itemId:string
  title:string
  timeText:string
  place:string
  color:number
}

export interface WeekAgendaGroup {
  day:string
  label:string
  items:WeekAgendaItem[]
}

// Use every cell, including blocks hidden behind an overlap summary in the grid.
export function weekAgendaGroups(s:Snapshot,cells:Cell[],zone:string):WeekAgendaGroup[] {
  const days=new Map<string,WeekAgendaItem[]>()
  const ordered=[...cells].sort((a,b)=>a.day.localeCompare(b.day) || a.start-b.start ||
    a.end-b.end || a.id.localeCompare(b.id))
  for(const c of ordered) {
    const items=days.get(c.day) ?? []
    items.push({cellId:c.id,itemId:c.block.itemId,title:title(s,c.block),
      timeText:timeLabel(c.block,zone),place:locationOf(s,c.block),color:c.color})
    days.set(c.day,items)
  }
  return Array.from(days,([day,items])=>({day,label:md(day)+' 星期'+DAYS[weekday(day)-1],items}))
}
