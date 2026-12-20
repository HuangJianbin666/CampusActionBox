# 课表周视图可读性与视觉整理 Implementation Plan

> **For Codex:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 让第 16 周这类“长标题 + 15–45 分钟短任务 + 七天七列”的周视图不再靠极小字号硬塞文字：网格用来看时间分布，点击便利；完整标题、时间与地点通过可一键切换的「本周清单」完整阅读。

**Architecture:** 保留现有分钟坐标、节次轴、拖动/缩放/重叠/冲突检测不变。新增一个纯展示层：`WeekCards.ts` 统一计算卡片密度和清单分组；`Timetable.ets` 按它渲染。周视图中的卡片只保留最重要的 1–3 行标题，完整的可读清单单独成页内模式（`清单`）。

**Tech Stack:** HarmonyOS ArkUI V2（ArkTS）、PWA 无新依赖、Node `node:test` 原生逻辑测试、hvigor HAP 构建、hdc 模拟器验收。

**基线:** 当前工作树（含尚未提交的周视图片段与 `Editor.ets` 回填修复）。开始前先 `git status` 确认当前改动；本轮只改课表展示层，不修改排程、AI 或数据结构。

---

## 0. 先看结论：为什么上一轮“多显示几行”仍不够

以第 16 周截图（1280×2832，约 426vp 宽）为例：

- 周视图 7 列，节次轴 56vp，剩约 350vp；每列约 **49vp**，文字可用宽度约 **40vp**。
- 10fp 中文字体一列每行只能放约 **3 个汉字**。
- 自动规划把很多任务切成 **15–30 分钟**：卡片高度约 **17–28vp**，只够 1 行标题。
- 标题却常是 10–14 个汉字（如「检查并提交前两次实验报告」）。在不改时间/不改变七列的前提下，**数学上不可能完整显示**；继续把字号降到 7–8fp 或硬堆到 5 行只会更拥挤、更难看。

因此本次不再继续在周网格里挤字，而采用：

1. **网格负责“什么时候忙”**：颜色、位置、时间轴、少量标题字，触摸区域不变；
2. **清单负责“具体做什么”**：同一周所有课次/任务的完整标题、起止时间、地点，一屏可读；
3. 保留现有「日视图」看单天详细时间线，三者共享同一份 `cells`，不复制数据。

### 明确不做

- 不改排程算法、任务切分、估时，也不把长任务拉长来塞字；
- 不把七列周视图改成横向滚动/三天视图（会丢失“一眼看一周”的主功能）；
- 不把字号降到 9fp 以下；不把标题排到 5 行后仍然截断；
- 不默认把「周视图」改成「日视图」；不新增任何依赖。

### 验收目标（可量化）

- 第 16 周所有出现在网格里的事项，都能在「本周清单」里看到**完整标题**（允许 2 行内换行，不被省略号截断）。
- 周网格内标题字号统一 ≥ 9.5fp；标题行数 ≤ 3；不再出现右图这种“每个卡片只剩开头 2–4 个字”的视觉。
- 网格里的卡片不再在无操作时显示上下两条拖动把手；长按拖动/拖边缘改时长仍可用。
- 点击清单条目能进入对应事项详情；左右切周、回到今天、点空白新增、点网格块打开快捷编辑仍正常。
- 现有 102 项原生测试全过，新增展示层测试至少 4 项；HAP 构建并在模拟器通过。

---

## Task 1：展示层纯函数与失败测试

**Files:**

- Create: `frontend/entry/src/main/ets/domain/WeekCards.ts`
- Create: `tests/native/week-cards.test.mjs`

### Step 1: 写失败测试

创建 `tests/native/week-cards.test.mjs`，覆盖以下行为：

```js
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {weekCardStyle, weekAgendaGroups} from '../../frontend/entry/src/main/ets/domain/WeekCards.ts'
import {emptyState,newBlock,newItem} from '../../frontend/entry/src/main/ets/domain/State.ts'
import {layout} from '../../frontend/entry/src/main/ets/domain/Views.ts'
import {now} from './db.mjs'

test('week cards use a title-first density cap instead of squeezing five lines',()=>{
  assert.deepEqual(weekCardStyle(15,false),{font:10,lineHeight:12,lines:1,time:false,place:false,handles:false})
  assert.deepEqual(weekCardStyle(45,false),{font:10,lineHeight:12,lines:2,time:false,place:false,handles:false})
  assert.deepEqual(weekCardStyle(90,false),{font:10,lineHeight:12,lines:2,time:true,place:true,handles:false})
  assert.deepEqual(weekCardStyle(15,true),{font:15,lineHeight:20,lines:1,time:true,place:true,handles:true})
})

test('agenda groups contain every overlapping block once, sorted by start time, with full title',()=>{
  const s=emptyState(now,'Asia/Shanghai')
  const a=newItem('a','检查并提交前两次实验报告','FLEXIBLE',s.schedule.preferences)
  const b=newItem('b','整理第三次实验数据与结果','FLEXIBLE',s.schedule.preferences)
  a.estimatedMinutes=a.remainingMinutes=15
  b.estimatedMinutes=b.remainingMinutes=30
  s.items.push(a,b)
  s.blocks.push(newBlock('ba',a,now,now+15*60000),newBlock('bb',b,now,now+30*60000))
  const cells=layout(s,new Date(now).toISOString().slice(0,10),0,false)
  const groups=weekAgendaGroups(s,cells,'Asia/Shanghai')
  assert.equal(groups.flatMap(g=>g.items).length,2)
  assert.deepEqual(groups[0].items.map(i=>i.title),['检查并提交前两次实验报告','整理第三次实验数据与结果'])
  assert.equal(groups[0].items[0].timeText,'09:00–09:15') // 以测试 now 为准
})
```

> 时间的断言以 fixture 的 `now` 为准；实现时如 `now` 值不同，用 `hm(minuteOf(...))` 生成期望值，不硬编码。

### Step 2: 运行测试确认失败

```powershell
cd E:\CampusActionBox
$env:TZ='Asia/Shanghai'
& 'E:\Huawei\DevEco Studio\tools\node\node.exe' --import ./tests/native/load.mjs --test tests/native/week-cards.test.mjs
```

期望：`Cannot find module ... WeekCards.ts`（当前为红）。

### Step 3: 写最小实现

`WeekCards.ts` 中放两个纯函数（不引用 UI 状态，便于测试）：

```ts
import type { Block, Snapshot } from './Contracts'
import type { Cell } from './Views'
import { hm, minuteOf, ms } from './Time'
import { locationOf, timeLabel, title, weekday, DAYS, md } from './Views'

export interface WeekCardStyle {
  font:number; lineHeight:number; lines:number
  time:boolean; place:boolean; handles:boolean
}

export function weekCardStyle(minutes:number, single:boolean):WeekCardStyle {
  if (single) return {font:15,lineHeight:20,lines:1,time:true,place:true,handles:true}
  if (minutes<30) return {font:10,lineHeight:12,lines:1,time:false,place:false,handles:false}
  if (minutes<60) return {font:10,lineHeight:12,lines:2,time:false,place:false,handles:false}
  if (minutes<85) return {font:10,lineHeight:12,lines:3,time:true,place:false,handles:false}
  return {font:10,lineHeight:12,lines:2,time:true,place:true,handles:false}
}

export interface WeekAgendaItem {
  cellId:string; itemId:string; title:string; timeText:string; place:string; color:number
}
export interface WeekAgendaGroup { day:string; label:string; items:WeekAgendaItem[] }

export function weekAgendaGroups(s:Snapshot, cells:Cell[], zone:string):WeekAgendaGroup[] {
  const days=new Map<string,WeekAgendaItem[]>()
  for (const c of [...cells].sort((a,b)=>a.day.localeCompare(b.day) || a.start-b.start || a.end-b.end || a.id.localeCompare(b.id))) {
    const list=days.get(c.day) ?? []
    list.push({cellId:c.id,itemId:c.block.itemId,title:title(s,c.block),
      timeText:timeLabel(c.block,zone),place:locationOf(s,c.block),color:c.color})
    days.set(c.day,list)
  }
  return Array.from(days,([day,items])=>({day,label:md(day)+' 星期'+DAYS[weekday(day)-1],items}))
}
```

- 颜色值仍取 `Cell.color`，UI 用现有 `this.color(c)` 查资源色，不新增主题色。
- `weekAgendaGroups` 必须使用全部 `this.cells`（不是 `visibleCells`），这样被重叠折叠的项也全部出现在清单中。

### Step 4: 再跑测试

期望 `week-cards.test.mjs` 通过。

---

## Task 2：新增「本周清单」阅读模式

**Files:**

- Modify: `frontend/entry/src/main/ets/ui/Timetable.ets`（`Timetable` 组件的本地状态、header、build）

### Step 1: UI 状态和入口

- 新增 `@Local agenda:boolean=false`。
- 在 `header()` 的 `日视图` 按钮旁增加一个同规格的文本按钮 `清单` / `网格`（只在周视图出现）。点击 `清单` 设置 `agenda=true`；点击 `网格` 设置 `agenda=false`。
- 点击 `日视图` 时同时设置 `agenda=false` 和 `vm.single=true`；在 `日视图` 返回周视图时保持 `agenda=false`（默认网格）。确保 header 在 375–430vp 宽度不换行；必要时把两个按钮的 padding 缩到 8/11，而不是缩字号。
- 清单模式下数字「上一页/下一页」仍调用 `change(7)`（因为 `vm.single=false`）；`清单` 是同一周的不同展示，不改变 `focusDay`。

### Step 2: 渲染清单

新增 `@Builder weekAgenda()`：

- 外层 `Scroll`，用 `this.cells` → `weekAgendaGroups`；
- 每一天一个小标题：`周一 · 12月21日` + `N 项`；没有安排的天不显示。
- 每条一张白卡片（`CARD`，圆角 14，padding 12–14）：
  - 左侧 4vp 色条或圆点，颜色来自已有 `Cell.color`（复用 `this.color(c)`）；
  - 标题 `fontSize(15)`, `fontWeight(Medium)`, `maxLines(2)`, `maxFontScale(1.5)`，**不截断**，自然换行；
  - 第二行 `timeText`，存在 `place` 时加 ` · place`；
  - 整行点击 `this.vm.go('detail', item.itemId, item.cellId)`（若 `itemId` 已删除则返回忽略）。
- 空状态：「本周还没有安排。可以在日视图中查看具体时段，或点空白时间添加。」并用现有空态样式。
- 清单模式的底部中央提示改为「点击条目查看详情」，不再显示「点选空白时间添加安排」（因为清单不可点空白新增）。
- 切换 `agenda` 的按钮必须可被屏幕阅读器读到，`accessibilityText('本周清单')` / `accessibilityText('返回时间网格')`。

### Step 3: build 中的互斥

```ts
if (this.agenda && !this.vm.single) {
  this.weekAgenda()
} else {
  // 原 Scroll 网格与底部 pointer 文案
}
```

底部左右按钮和 `onTouch` 手势在清单模式不启用横向翻页手势（`if (!this.agenda)` 再挂滚动手势），但保留上一周/下一周按钮。

### Step 4: 手动验收

- 第 16 周：点 `清单`，确认「检查并提交前两次实验报告」「完成期中作业实验报告」等标题完整显示；计数与网格卡片一致（包含重叠块）。
- 点击任一条能进入详情；返回仍在清单模式。
- 上一周/下一周切换后清单内容跟着变（仍 `vm.single=false`）。
- 切回 `网格` / `日视图` 后行为与现在一致。

---

## Task 3：收紧周网格卡片密度、去掉让画面变挤的因素

**Files:**

- Modify: `frontend/entry/src/main/ets/ui/Timetable.ets`（`titleFont` / `titleLineHeight` / `titleLines`、`cell()`、`handle` 绘制）

### Step 1: 用 `weekCardStyle` 取代继续加行

删除/替换上一轮的 `titleFont()`, `titleLineHeight()`, `titleLines()` 三个动态规则。`cell()` 中：

- 周视图卡片：`fontSize(style.font)`, `lineHeight(style.lineHeight)`, `maxLines(style.lines)`；
- `style.time` 为真才显示开始时间；`style.place` 为真才显示地点；
- `style.handles` 为真才显示拖动把手（周视图一律不常显）；
- 单日视图继续使用当前大字号与完整信息（`single` 分支不回归）。
- `maxFontScale` 周视图统一 1.1（3–4 字/行仍可读），不把 15 分钟块的字压到 8.5fp。

> 目的不是“让所有字都塞进网格”，而是让网格**变得干净、可扫读**；完整字词由清单承担。短块只显示 `标题…`，但不再使用极小字号硬塞。具体数值以 Task 1 的 `weekCardStyle` 为准。

### Step 2: 视觉整理

- 周视图中单卡片圆角保持 8，左右 padding 2/1；避免大圆角吃掉窄列。
- **不再常显上下两条拖动把手**：`if(this.vm.single || this.dragging===currentCell.id)` 才显示；长按进入拖动时仍显示。周视图仅靠点按与时间位置扫读，使短卡看起来干净。
- 长按/拖动/边缘缩放逻辑不改（`startDrag` 已按 localY 判断边缘）；手动验证拖动后仍能改时间。
- 检查 15 分钟卡（最大 17vp 高）在 `weekCardStyle` 下不显示时间/地点；点击仍打开快捷面板。
- 可用性保底：给卡片保留现有完整 `accessibilityText`（标题 + timeLabel），不因视觉截断而丢无障碍信息。

### Step 3: 现有数字口径回归

确保没有改 `SCALE=1`、节次轴 `AXIS=56`、`dayHeight`、节次网格计算。小屏幕仍能滚动到 20:35。

---

## Task 4：测试、设备验收、提交

**Files:**

- `tests/native/week-cards.test.mjs`
- `tests/native/*.test.mjs`（全量 102+）

### Step 1: 跑全量原生测试

```powershell
cd E:\CampusActionBox
$env:TZ='Asia/Shanghai'
& 'E:\Huawei\DevEco Studio\tools\node\node.exe' --import ./tests/native/load.mjs --test (Get-ChildItem tests\native\*.test.mjs | ForEach-Object FullName)
```

期望：全部通过，新增 `week-cards` 通过。

### Step 2: 构建安装

```powershell
cd E:\CampusActionBox\frontend
$env:DEVECO_SDK_HOME='E:\Huawei\DevEco Studio\sdk'
$env:JAVA_HOME='E:\Huawei\DevEco Studio\jbr'
$env:PATH='E:\Huawei\DevEco Studio\tools\node;E:\Huawei\DevEco Studio\sdk\default\openharmony\toolchains;E:\Huawei\DevEco Studio\tools\hvigor\bin;E:\Huawei\DevEco Studio\tools\ohpm\bin;' + $env:JAVA_HOME + '\bin;' + $env:PATH
& 'E:\Huawei\DevEco Studio\tools\hvigor\bin\hvigorw.bat' --mode module -p product=default -p module=entry@default -p buildMode=debug assembleHap --daemon
& 'E:\Huawei\DevEco Studio\sdk\default\openharmony\toolchains\hdc.exe' -t 127.0.0.1:5555 install -r entry\build\default\outputs\default\entry-default-unsigned.hap
```

期望：`BUILD SUCCESSFUL`，`install bundle successfully`。安装前确认 127.0.0.1:5555 已连接；重启模拟器后要先 `hdc -t 127.0.0.1:5555 rport tcp:18733 tcp:18733`（若 AI 服务需要）。

### Step 3: 截图验收

用模拟器打开第 16 周，逐项确认：

1. `周视图` 网格中，短任务不再像之前一样显示 5 行密集小字；常显拖动把手消失；
2. 顶部 `清单` 一键可达；清单中逐条看到完整标题、时间、地点；
3. 快捷新增、点块编辑、长按拖动、右边缘改时长仍可用（至少各测一次并返回）；
4. 切到 `日视图` 后文字完整，不是把日视图的字体也变小；
5. 字体放大（若系统开启）不出现清单文字溢出卡片，`maxLines(2)` 仍能截断并可点详情。

### Step 4: 提交

```powershell
cd E:\CampusActionBox
git add frontend/entry/src/main/ets/domain/WeekCards.ts frontend/entry/src/main/ets/ui/Timetable.ets tests/native/week-cards.test.mjs
git commit -m "feat: 周视图增加清单阅读并收紧卡片密度"
```

先提交当前已验证的未推送修复作为 baseline，再单独提交本轮，便于回滚。

---

## 风险与兜底

| 风险 | 处理 |
|---|---|
| 清单与网格数量不一致（重叠块丢失） | 清单用全部 `this.cells`，测试两个重叠块都出现 |
| 列表太长影响性能 | 清单只渲染当前周 `cells`，通常一二十条；用普通 `ForEach` 即可；不要为它新增虚拟列表 |
| 隐藏把手后用户不知道能拖动 | 长按开始拖动时把手出现；日视图继续常显；保留拖动手势原逻辑 |
| `weekAgenda` 点击与滑动手势冲突 | 清单模式不挂网格的左右翻页手势，只用上一周/下一周按钮 |
| 极窄屏/系统字体放大导致清单溢出 | 标题 `maxLines(2)`、行高 22、`maxFontScale(1.5)`；完整文本在详情/编辑页 |
| 回滚 | 所有展示改动限制在 `WeekCards.ts` 和 `Timetable.ets`，不动排程/数据；回退本轮提交即恢复 |

## 最终画面预期

- **网格**：六张干净的时间块，像课程表；不再全是省略号与小字。
- **清单**：一屏可读的“周一 → 周日”完整事项列表，带色条、时间、地点。
- **日视图**：保持不变，继续承担精细编辑/时间线查看。
