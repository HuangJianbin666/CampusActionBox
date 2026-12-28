import type { State } from './State'

// Clear timetable content while retaining the user's semester periods,
// availability preferences, profile, appearance and server connection.
export function clearTimetable(state:State):void {
  const s=state.schedule
  s.items=[]
  s.steps=[]
  s.dependencies=[]
  s.blocks=[]
  s.courseRules=[]
  s.courseExceptions=[]
  s.pendingCalendars=[]
  s.dailyUsage=[]
  state.completions=[]
  state.sources=[]
  state.sourceIds={}
  state.deleted={}
  state.reminders=[]
  state.lastPlan=null
  state.messages=[]
  state.missed={}
}
