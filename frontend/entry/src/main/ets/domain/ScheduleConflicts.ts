import type { Block, Item, Snapshot } from './Contracts'
import { at, courses, live, ms } from './Time'

function isFixedPoint(i:Item):boolean {
  const h=i.pendingTime
  return i.kind==='FIXED' && !!h && !!h.localDate && !h.relativeDay && h.startMinute!==null &&
    h.endMinute===null && h.minutes===null
}

// A strict anchor is either an immutable interval (fixed appointment/course)
// or a precise fixed point in time. The point does not reserve duration or
// daily budget, but it is still a hard boundary for movable task blocks.
export interface StrictAnchor {
  id:string
  itemId:string
  title:string
  start:number
  end:number|null
}

export interface StrictConflict {
  anchor:StrictAnchor
  block:Block
  autoMove:boolean
}

export function strictAnchors(s:Snapshot,from:number,to:number):StrictAnchor[] {
  const out:StrictAnchor[]=[]
  const blocks:Block[]=[]
  for(const b of courses(s,from,to))blocks.push(b)
  for(const b of s.blocks)blocks.push(b)
  for(const b of blocks) {
    if(b.status!=='ACTIVE' || b.mobility!=='IMMUTABLE' || ms(b.endAt)<=from || ms(b.startAt)>=to) continue
    out.push({id:b.id,itemId:b.itemId,title:s.items.find(i=>i.id===b.itemId)?.title ?? '',
      start:ms(b.startAt),end:ms(b.endAt)})
  }
  for(const i of s.items) {
    if(!live(i.status) || !isFixedPoint(i)) continue
    const h=i.pendingTime
    if(!h || !h.localDate || h.startMinute===null) continue
    const t=at(h.localDate,h.startMinute,s.preferences.timezone)
    if(t>=from && t<to) out.push({id:i.id,itemId:i.id,title:i.title,start:t,end:null})
  }
  return out
}

// Only task blocks can be victims. A locked task is reported too, but remains
// for the user to resolve. Half-open intervals mean that a task ending exactly
// at a fixed point is legal; one starting at it is not.
export function strictConflicts(s:Snapshot,from:number,to:number):StrictConflict[] {
  const anchors=strictAnchors(s,from,to)
  const planned=s.blocks.filter(b=>b.status==='ACTIVE' &&
    (b.mobility==='MOVABLE' || b.mobility==='LOCKED') &&
    ms(b.endAt)>from && ms(b.startAt)<to)
  const out:StrictConflict[]=[]
  for(const block of planned) {
    const a=ms(block.startAt),z=ms(block.endAt)
    for(const anchor of anchors) {
      const overlap=anchor.end===null ? a<=anchor.start && anchor.start<z : anchor.start<z && a<anchor.end
      if(overlap) out.push({anchor,block,autoMove:block.mobility==='MOVABLE'})
    }
  }
  return out
}

export function autoConflictItemIds(conflicts:StrictConflict[]):string[] {
  return Array.from(new Set(conflicts.filter(c=>c.autoMove).map(c=>c.block.itemId))).sort()
}
