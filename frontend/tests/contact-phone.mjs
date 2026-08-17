import assert from 'node:assert/strict'

import { isContactPhone } from '../src/utils/contactPhone.js'


for (const value of ['', '13800138000', '19912345678', '0577-67590053', '010-12345678']) {
  assert.equal(isContactPhone(value), true, `${value || '空值'} 应当通过联系电话校验`)
}

for (const value of ['12800138000', '1380013800', '0577-123456', '0577-123456789', '057712345678']) {
  assert.equal(isContactPhone(value), false, `${value} 不应通过联系电话校验`)
}

console.log('contact phone tests passed')
