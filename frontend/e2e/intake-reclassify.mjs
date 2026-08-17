import assert from 'node:assert/strict'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const HERE = dirname(fileURLToPath(import.meta.url))
const RESULTS = join(HERE, 'results')
const BASE = process.env.YSGK_BASE_URL || 'http://127.0.0.1:8000'
const PASSWORD = process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin'
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'

const intakeText = '申请公开该项目的建设公告。'
const revisedContent = '1、请问该项目建设公告应如何查询；2、申请公开该项目验收报告。'
const span = { document_id: 'D1', page: 1, start: 0, end: intakeText.length }
const classifyInputs = []
const structureInputs = []
const intakeStructure = {
  form_fields: { content: intakeText, purpose: '教学研究' },
  documents: [{ document_id: 'D1', role: 'APPLICATION', page_numbers: [1], confidence: 1, ambiguity: [] }],
  groups: [{
    group_id: 'G1', source_label: '申请事项一', source_span: span, raw_text: intakeText,
    items: [{
      item_id: 'G1-I1', source_span: span, raw_quote: intakeText, normalized_request: intakeText,
      requested_object: '项目建设公告', requested_form: '', time_range: '', agency: '', location: '', document_number: '',
      search_intent: { exact_phrases: ['建设公告'], document_names: [], subjects: ['测试项目'], agencies: [], locations: [], time_ranges: [], document_numbers: [], synonyms: [], negative_terms: [], query_variants: [intakeText] },
      split_reason: '单一信息对象', confidence: 1, ambiguity: [], context_refs: [],
    }],
  }],
  unassigned_spans: [],
  self_check: { coverage_complete: true, possible_missing_spans: [], possible_duplicate_spans: [], possible_over_split_items: [] },
}

function classification(input) {
  const consultation = input.content.includes('如何查询')
  return consultation
    ? {
        topLabel: '咨询', confidence: 82, nature: '工程建设', method: 'synthetic',
        items: [
          { label: '依申请公开件', prob: 14 },
          { label: '咨询', prob: 82 },
          { label: '信访/投诉举报', prob: 4 },
        ],
        reason: '修改后的申请内容是在询问查询方式。',
      }
    : {
        topLabel: '依申请公开件', confidence: 88, nature: '工程建设', method: 'synthetic',
        items: [
          { label: '依申请公开件', prob: 88 },
          { label: '咨询', prob: 8 },
          { label: '信访/投诉举报', prob: 4 },
        ],
        reason: '申请内容指向具体政府信息。',
      }
}

mkdirSync(RESULTS, { recursive: true })
const browser = await chromium.launch({
  headless: true,
  ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
})

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
  page.setDefaultTimeout(15000)

  await page.goto(`${BASE}/`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(PASSWORD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  await page.route('**/api/intake/ocr', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      ok: true,
      available: true,
      text: intakeText,
      ocr_layout: { text: intakeText, pages: [] },
      fields: { applicant: '合成申请人', content: intakeText, purpose: '教学研究' },
      field_status: { applicant: 'reliable', content: 'reliable', purpose: 'review' },
      items: [{ text: intakeText, text_resolved: intakeText, keywords: [] }],
      keywords: [],
      corrections: [],
      orig_ref: 'intake_files/synthetic.png',
    }),
  }))
  await page.route('**/api/workday/due**', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ recv: '2026-07-23', due: '2026-08-20', workdays: 20, covered: true }),
  }))
  await page.route('**/api/intake/structure/propose', route => {
    const input = route.request().postDataJSON()
    structureInputs.push(input)
    const rebuilding = input.rebuild_from_fields === true
    const content = rebuilding ? revisedContent : intakeText
    const purpose = rebuilding ? '政策咨询' : '教学研究'
    const requestItems = rebuilding
      ? [
          { raw_quote: '请问该项目建设公告应如何查询', normalized_request: '请问该项目建设公告应如何查询', search_tags: ['建设公告查询'] },
          { raw_quote: '申请公开该项目验收报告', normalized_request: '申请公开该项目验收报告', search_tags: ['项目验收报告'] },
        ]
      : [{ raw_quote: intakeText, normalized_request: intakeText, search_tags: ['测试项目', '建设公告'] }]
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
      run_id: 'SYNTHETIC-RUN',
      status: 'VALID',
      field_status: { content: 'reliable', purpose: 'review' },
      form_fields: { content, purpose },
      structure: intakeStructure,
      draft: {
        fields: {
          applicant: { value: '合成申请人', status: 'reliable' },
          content: { value: content, status: 'reliable' },
          purpose: { value: purpose, status: 'review' },
        },
        request_items: requestItems,
        request_structure: intakeStructure,
        review: { status: 'READY', missing_fields: [], warnings: [] },
      },
      }),
    })
  })
  await page.route('**/api/intake/classify', async route => {
    const input = route.request().postDataJSON()
    classifyInputs.push(input)
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(classification(input)),
    })
  })

  await page.goto(`${BASE}/#/intake`)
  await page.locator('input[type="file"]').setInputFiles({
    name: 'synthetic.png',
    mimeType: 'image/png',
    buffer: Buffer.from('synthetic'),
  })

  const contentField = page.locator('.ocr-row', { hasText: '申请内容' }).locator('textarea')
  const purposeField = page.locator('.ocr-row', { hasText: '用途描述' }).locator('textarea')
  await page.locator('.classify-box').waitFor()
  assert.equal(
    await page.locator('.detail-card .dc-kw-chip', { hasText: '测试项目' }).count(),
    1,
    '引用项目上下文的细则应显示具体项目标签',
  )
  assert.equal(classifyInputs.length, 1, 'OCR 完成后应自动执行一次 AI 判断')
  assert.deepEqual(classifyInputs[0], {
    content: intakeText,
    purpose: '教学研究',
    applicant: '合成申请人',
  })
  await page.screenshot({ path: join(RESULTS, 'intake-classify-current.png'), fullPage: true })

  await contentField.fill(revisedContent)
  await purposeField.fill('政策咨询')
  await page.locator('.classify-stale').waitFor()
  assert.equal(await page.getByText('结果已过期', { exact: true }).count(), 1)
  assert.equal(
    await page.locator('.ocr-row', { hasText: '申请内容' }).getByText('人工已修改', { exact: true }).count(),
    1,
  )

  await page.setViewportSize({ width: 640, height: 900 })
  await page.waitForTimeout(300)
  const editedTagWidth = await page
    .locator('.ocr-row', { hasText: '申请内容' })
    .locator('.el-tag', { hasText: '人工已修改' })
    .evaluate(element => element.getBoundingClientRect().width)
  assert.ok(editedTagWidth >= 60, '人工修改状态应完整显示')
  const staleLayout = await page.locator('.classify-stale').evaluate(element => {
    const rect = element.getBoundingClientRect()
    return [...element.children].every(child => {
      const childRect = child.getBoundingClientRect()
      return childRect.left >= rect.left - 1 && childRect.right <= rect.right + 1
    })
  })
  assert.equal(staleLayout, true, '窄屏下过期提示内容不应溢出')
  await page.screenshot({ path: join(RESULTS, 'intake-classify-stale-narrow.png'), fullPage: true })

  assert.equal(await page.getByRole('button', { name: '按内容重新拆分' }).count(), 0)
  await page.setViewportSize({ width: 1440, height: 1000 })
  const dateInputs = page.locator('.intake-dates input')
  await dateInputs.nth(0).fill('2026-07-23 09:00:00')
  await dateInputs.nth(0).press('Enter')
  await dateInputs.nth(1).waitFor()
  await page.getByText('我已核对，收件信息完整、录入准确', { exact: true }).click()
  await page.getByRole('button', { name: '收件完整，归入经办池' }).click()
  const staleDialog = page.getByRole('dialog', { name: 'AI 识别结果未更新' })
  await staleDialog.waitFor()
  assert.equal(
    await staleDialog.getByText('当前申请事项、检索标签或分类结果可能与最新内容不一致', { exact: false }).count(),
    1,
  )
  await staleDialog.getByRole('button', { name: '返回重新识别' }).click()
  await staleDialog.waitFor({ state: 'hidden' })

  await page.locator('.classify-stale').getByRole('button', { name: '重新 AI 识别' }).click()
  await page.locator('.classify-stale').waitFor({ state: 'hidden' })
  assert.equal(structureInputs.length, 2, '重新 AI 识别应再次请求申请事项结构')
  assert.equal(structureInputs[1].rebuild_from_fields, true)
  assert.deepEqual(Object.keys(structureInputs[1].fields), [
    'applicant_type', 'applicant', 'work_unit', 'id_type', 'idcard', 'phone', 'email',
    'postcode', 'address', 'content', 'purpose', 'get_way', 'reply_way', 'apply_date',
  ])
  assert.equal(structureInputs[1].fields.applicant, '合成申请人')
  assert.equal(structureInputs[1].fields.content, revisedContent)
  assert.equal(structureInputs[1].fields.purpose, '政策咨询')
  assert.equal(await page.locator('.detail-chip.filled').count(), 2, '修改后应重新拆分申请事项')
  assert.equal(await page.locator('.dc-kw-chip', { hasText: '建设公告查询' }).count(), 1)
  await page.locator('.detail-chip').nth(1).click()
  assert.equal(await page.locator('.dc-kw-chip', { hasText: '项目验收报告' }).count(), 1)
  assert.equal(classifyInputs.length, 2)
  assert.deepEqual(classifyInputs[1], {
    content: revisedContent,
    purpose: '政策咨询',
    applicant: '合成申请人',
  })
  assert.equal(
    await page.locator('.classify-header').getByText('咨询', { exact: true }).count(),
    1,
  )
  assert.equal(await page.locator('.classify-basis').getByText('基于当前核对内容', { exact: false }).count(), 1)
  await page.screenshot({ path: join(RESULTS, 'intake-rerecognized.png'), fullPage: true })
  console.log('收件 AI 重判交互验证通过')
} finally {
  await browser.close()
}
