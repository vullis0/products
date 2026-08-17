export function deadlineStatus(row) {
  if (row?.status === '已办结') {
    return { text: '已办结', type: 'success', state: 'done' }
  }
  if (row?.dueLeft === null || row?.dueLeft === undefined || row?.dueLeft === '') {
    return { text: '未设置', type: 'info', state: 'unknown' }
  }
  const remaining = Number(row.dueLeft)
  if (!Number.isFinite(remaining)) {
    return { text: '未设置', type: 'info', state: 'unknown' }
  }
  if (remaining < 0) {
    return { text: '已截止', type: 'danger', state: 'overdue' }
  }
  if (remaining === 0) {
    return { text: '今日截止', type: 'danger', state: 'today' }
  }
  if (remaining <= 5) {
    return {
      text: `还有 ${remaining} 个工作日截止`,
      type: 'warning',
      state: 'countdown',
    }
  }
  return { text: '办理中', type: 'info', state: 'normal' }
}
