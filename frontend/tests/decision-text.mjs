import assert from 'node:assert/strict'

import { humanizeDecisionText } from '../src/utils/decisionText.js'

const advice = {
  qingxingCodes: ['WF2'],
  templateVerdict: { code: 'WF2', name: '不属于本机关公开' },
}

assert.equal(
  humanizeDecisionText('根据职责归属研判，故适用WF2', advice),
  '根据职责归属研判，故适用不属于本机关公开',
)
assert.equal(
  humanizeDecisionText('内部结果为BK6', {}),
  '内部结果为相应法定情形',
)
assert.equal(
  humanizeDecisionText('候选KB1386-C6659完全匹配申请对象。', {
    groups: [{
      src: '公开网站库',
      items: [{
        candidate_id: 'KB1386-C6659',
        t: '征收土地预公告〔2023〕14号',
      }],
    }],
  }),
  '候选《征收土地预公告〔2023〕14号》完全匹配申请对象。',
)
assert.equal(
  humanizeDecisionText('征收土地预公告〔2023〕14号（KB1386-C6659）可答复。', {
    groups: [{
      src: '公开网站库',
      items: [{
        candidate_id: 'KB1386-C6659',
        t: '征收土地预公告〔2023〕14号',
      }],
    }],
  }),
  '征收土地预公告〔2023〕14号可答复。',
)
assert.equal(humanizeDecisionText('', advice), '')

console.log('decision text tests passed')
