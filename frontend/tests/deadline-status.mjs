import assert from 'node:assert/strict'

import { normalizeCase } from '../src/api/index.js'
import { deadlineStatus } from '../src/utils/deadlineStatus.js'


const normalized = normalizeCase({
  recv_date: '2026-07-01 09:30:00',
  created_at: '2026-07-30 10:48:33',
  due_date: '2026-08-06 23:59:59',
  due_left: 5,
  status: '办理中',
})

assert.equal(normalized.intakeTime, '2026-07-01 09:30:00')
assert.deepEqual(deadlineStatus(normalized), {
  text: '还有 5 个工作日截止',
  type: 'warning',
  state: 'countdown',
})
assert.equal(deadlineStatus({ dueLeft: 4, status: '办理中' }).text, '还有 4 个工作日截止')
assert.deepEqual(deadlineStatus({ dueLeft: 0, status: '办理中' }), {
  text: '今日截止',
  type: 'danger',
  state: 'today',
})
assert.deepEqual(deadlineStatus({ dueLeft: -1, status: '办理中' }), {
  text: '已截止',
  type: 'danger',
  state: 'overdue',
})
assert.deepEqual(deadlineStatus({ dueLeft: null, status: '已办结' }), {
  text: '已办结',
  type: 'success',
  state: 'done',
})
assert.deepEqual(deadlineStatus({ dueLeft: 6, status: '办理中' }), {
  text: '办理中',
  type: 'info',
  state: 'normal',
})

console.log('deadline status tests passed')
