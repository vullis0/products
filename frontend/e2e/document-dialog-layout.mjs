import { chromium } from 'playwright'
import { spawn, execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import http from 'node:http'

const HERE = dirname(fileURLToPath(import.meta.url))
const PROD = resolve(HERE, '../..')
const RESULTS = join(HERE, 'results')
const PY = process.env.YSGK_PYTHON || join(PROD, '.venv/bin/python')
const PORT = 8879
const BASE = `http://127.0.0.1:${PORT}`
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const DBDIR = mkdtempSync(join(tmpdir(), 'ysgk-document-dialog-'))
const DB = join(DBDIR, 'layout.db')
const VEC_DB = join(DBDIR, 'vectors.db')
const env = {
  ...process.env,
  YSGK_DB_PATH: DB,
  YSGK_VEC_DB_PATH: VEC_DB,
  YSGK_RUNTIME_ROLE: 'standalone',
  YSGK_DB_BACKEND: 'sqlite',
  AUTH_ENFORCE: '1',
  PORT: String(PORT),
  LLM_API_KEY: '',
  DEEPSEEK_API_KEY: '',
  EMBEDDING_PROVIDER: 'http',
  EMBEDDING_MODEL: 'e2e-embedding',
  EMBEDDING_DIMENSION: '8',
  VECTOR_STORE_PROVIDER: 'sqlite',
}

const ping = () => new Promise((resolvePing) => {
  http.get(`${BASE}/api/health`, (response) => resolvePing(response.statusCode === 200))
    .on('error', () => resolvePing(false))
})
const assert = (condition, message, detail = '') => {
  if (!condition) throw new Error(`${message}${detail ? `: ${detail}` : ''}`)
  console.log(`  PASS ${message}`)
}

async function login(page) {
  await page.goto(`${BASE}/`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))
}

let server
let browser
let embeddingServer
let serverLog = ''
try {
  mkdirSync(RESULTS, { recursive: true })
  embeddingServer = http.createServer((request, response) => {
    if (request.method !== 'POST' || request.url !== '/v1/embeddings') {
      response.writeHead(404).end()
      return
    }
    let raw = ''
    request.on('data', (chunk) => { raw += chunk })
    request.on('end', () => {
      const payload = JSON.parse(raw || '{}')
      const inputs = Array.isArray(payload.input) ? payload.input : [payload.input]
      response.setHeader('Content-Type', 'application/json')
      response.end(JSON.stringify({
        model: 'e2e-embedding',
        data: inputs.map((_, index) => ({
          index,
          embedding: [1, 0, 0, 0, 0, 0, 0, 0],
        })),
      }))
    })
  })
  await new Promise((resolveListen) => embeddingServer.listen(0, '127.0.0.1', resolveListen))
  env.EMBEDDING_BASE_URL = `http://127.0.0.1:${embeddingServer.address().port}`
  execFileSync(PY, ['-c', 'from server import db; db.init_db(force=True)'], {
    cwd: PROD,
    env,
    stdio: 'ignore',
  })
  server = spawn(PY, ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)], {
    cwd: PROD,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  for (const stream of [server.stdout, server.stderr]) {
    stream.on('data', (chunk) => {
      serverLog = `${serverLog}${chunk}`.slice(-20_000)
    })
  }
  let ready = false
  for (let attempt = 0; attempt < 60; attempt += 1) {
    if (await ping()) { ready = true; break }
    await new Promise((resolveWait) => setTimeout(resolveWait, 1000))
  }
  if (!ready) throw new Error(`隔离服务未就绪\n${serverLog}`)
  const [publicInformationId, publicChunkId] = execFileSync(PY, ['-c', [
    'from server import db',
    'conn=db.get_conn()',
    'db.attach_vectors(conn)',
    "admin_org_id=conn.execute(\"SELECT org_id FROM users WHERE username='admin'\").fetchone()['org_id']",
    "conn.execute(\"INSERT INTO wenhao(no,org_id,org,alias) VALUES('泰依复〔2026〕',?,'测试机关','测试机关')\", (admin_org_id,))",
    "source=conn.execute(\"SELECT id FROM public_info_sources WHERE category='公告' ORDER BY id LIMIT 1\").fetchone()",
    "kb_id=conn.execute(\"INSERT INTO kb_items(kind,name,status,url,meta,source_id) VALUES('gov','测试项目公开公告','已入库','https://example.test/layout','测试机关',?)\", (source['id'],)).lastrowid",
    "chunk_id=conn.execute(\"INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,'gov',1,?)\", (kb_id,'测试项目公开公告','测试项目建设及验收公告')).lastrowid",
    'conn.commit()',
    "print(f'{kb_id},{chunk_id}')",
  ].join('; ')], {
    cwd: PROD,
    env,
    encoding: 'utf8',
  }).trim().split(',').map(Number)

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
  })
  const page = await browser.newPage({ viewport: { width: 996, height: 639 } })
  page.setDefaultTimeout(15_000)
  await login(page)

  const singleCaseId = await page.evaluate(async (base) => {
    const token = localStorage.getItem('ts_token') || ''
    const response = await fetch(`${base}/api/cases`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        applicant: '单细则页面测试申请人',
        content: '申请公开单项测试信息',
        recv_date: '2026-07-23 09:00:00',
        due_date: '2026-08-20 17:00:00',
        items: [{ text: '申请公开单项测试信息', keywords: ['单项测试'] }],
      }),
    })
    if (!response.ok) throw new Error(await response.text())
    return (await response.json()).id
  }, BASE)
  await page.goto(`${BASE}/#/case/${encodeURIComponent(singleCaseId)}`)
  await page.getByText(/已复核\s+0\/1/).waitFor()
  assert(await page.locator('.cw').count() === 1, '单细则使用逐项研判办理台')
  assert(await page.getByText('诉求一', { exact: true }).count() === 1, '单诉求显示诉求一书签')

  const caseId = await page.evaluate(async ({ base, publicInformationId, publicChunkId }) => {
    const token = localStorage.getItem('ts_token') || ''
    const itemTexts = ['申请公开测试项目建设公告', '申请公开测试项目验收公告']
    const text = `${itemTexts[0]}；${itemTexts[1]}。`
    let offset = 0
    const groups = itemTexts.map((itemText, index) => {
      const span = { document_id: 'D1', page: 1, start: offset, end: offset + itemText.length }
      offset += itemText.length + 1
      return {
        group_id: `G${index + 1}`,
        source_label: `申请事项${index + 1}`,
        source_span: span,
        raw_text: itemText,
        items: [{
          item_id: `G${index + 1}-I1`, source_span: span, raw_quote: itemText, normalized_request: itemText,
          requested_object: index === 0 ? '测试项目建设公告' : '测试项目验收公告',
          requested_form: '', time_range: '', agency: '', location: '', document_number: '',
          search_intent: { exact_phrases: [itemText], document_names: [index === 0 ? '测试项目建设公告' : '测试项目验收公告'], subjects: ['测试项目'], agencies: [], locations: [], time_ranges: [], document_numbers: [], synonyms: [], negative_terms: [], query_variants: [itemText] },
          split_reason: '单一信息对象', confidence: 1, ambiguity: [],
        }],
      }
    })
    const structure = {
      form_fields: { content: text, purpose: '' },
      documents: [{ document_id: 'D1', role: 'APPLICATION', page_numbers: [1], confidence: 1, ambiguity: [] }],
      groups,
      unassigned_spans: [],
      self_check: { coverage_complete: true, possible_missing_spans: [], possible_duplicate_spans: [], possible_over_split_items: [] },
    }
    const send = async (path, body) => {
      const response = await fetch(`${base}/api/${path}`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!response.ok) throw new Error(await response.text())
      return response.json()
    }
    const created = await send('cases', {
      applicant: '弹窗布局测试申请人',
      content: text,
      recv_date: '2026-07-23 09:00:00',
      due_date: '2026-08-20 17:00:00',
      structure,
    })
    await send(`cases/${encodeURIComponent(created.id)}/structure/confirm`, {})
    for (const no of [1, 2]) {
      await send(`cases/${encodeURIComponent(created.id)}/items/${no}/verdict`, {
        type: '公开类答复函',
        open_type: '已主动公开',
        qingxing_code: 'GK1',
        reason: '已主动公开',
        law: '第三十六条第（一）项',
        adopted: [],
      })
      await send(
        `cases/${encodeURIComponent(created.id)}/items/${no}/public-information/${publicInformationId}`,
        { source_chunk_id: publicChunkId },
      )
      await send(`cases/${encodeURIComponent(created.id)}/items/${no}/confirm`, { confirmed: true })
    }
    return created.id
  }, { base: BASE, publicInformationId, publicChunkId })

  execFileSync(PY, ['-c', [
    'import os',
    'from server import db',
    'conn=db.get_conn()',
    "conn.execute('UPDATE cases SET workflow_version=1 WHERE id=?', (os.environ['CASE_ID'],))",
    'conn.commit()',
  ].join('; ')], { cwd: PROD, env: { ...env, CASE_ID: caseId }, stdio: 'ignore' })
  await page.goto(`${BASE}/#/case/${encodeURIComponent(caseId)}`)
  await page.getByText(/全部\s+2\s+项已复核确认/).waitFor()
  await page.getByRole('button', { name: '生成答复函' }).click()
  const legacyDocumentDialog = page.locator('.el-dialog:visible', { hasText: '答复函' })
  await legacyDocumentDialog.waitFor()
  const legacyNumberInput = legacyDocumentDialog.locator('.ki-number-input input')
  const legacyDocumentBody = legacyDocumentDialog.locator('.doc-body')
  assert(
    await legacyNumberInput.count() === 1 && await legacyNumberInput.isEditable(),
    '旧工作流生成答复函时答复文号可编辑',
  )
  assert(await legacyDocumentBody.isEditable(), '旧工作流生成答复函时答复函正文可编辑')
  await legacyDocumentDialog.locator('.el-dialog__headerbtn').click()
  execFileSync(PY, ['-c', [
    'import os',
    'from server import db',
    'conn=db.get_conn()',
    "conn.execute('DELETE FROM documents WHERE case_id=?', (os.environ['CASE_ID'],))",
    "conn.execute(\"UPDATE cases SET workflow_version=2,doc='',confirmed_type='' WHERE id=?\", (os.environ['CASE_ID'],))",
    'conn.commit()',
  ].join('; ')], { cwd: PROD, env: { ...env, CASE_ID: caseId }, stdio: 'ignore' })

  await page.reload()
  await page.getByText(/全部\s+2\s+项已复核确认/).waitFor()
  await page.getByRole('button', { name: '生成答复函' }).click()
  const documentDialog = page.locator('.el-dialog', {
    has: page.locator('.el-dialog__title', { hasText: '答复函编辑 · 核对提交' }),
  })
  await documentDialog.waitFor()
  assert(await page.getByText('逐项复核清单', { exact: true }).count() === 0, '生成答复函时不再弹出逐项复核清单')
  const numberInput = documentDialog.locator('.ki-number-input input')
  const documentBody = documentDialog.locator('.doc-body')
  assert(await numberInput.isEditable(), '生成答复函时答复文号可编辑')
  assert(await documentBody.isEditable(), '生成答复函时答复函正文可编辑')
  const inlineNumberEditable = (
    await documentBody.locator('.letter-number').getAttribute('contenteditable')
  ) !== 'false'
  const generatedNumber = await numberInput.inputValue()
  const unsavedNumber = '未保存文号'
  const unsavedBodyMarker = 'UNSAVED_BODY_MARKER'
  await numberInput.fill(unsavedNumber)
  await documentBody.locator('.letter-recipient').click()
  await page.keyboard.press('End')
  await page.keyboard.type(unsavedBodyMarker)
  assert((await documentBody.innerText()).includes(unsavedBodyMarker), '答复函正文支持连续键盘输入')
  await documentDialog.getByRole('button', { name: '取消', exact: true }).click()
  await documentDialog.waitFor({ state: 'hidden' })
  await page.getByRole('button', { name: '生成答复函' }).click()
  await documentDialog.waitFor()
  assert(await numberInput.inputValue() === generatedNumber, '取消后重新进入恢复生成时答复文号')
  assert(
    !(await documentBody.innerText()).includes(unsavedBodyMarker),
    '取消后重新进入丢弃未保存正文',
  )
  assert(!inlineNumberEditable, '正文中的答复文号不可直接输入')
  const generatedItemResponseFlow = await documentDialog.locator('.doc-body').evaluate((body) => ({
    headings: [...body.querySelectorAll('.letter-item-heading')].map((item) => item.textContent),
    standaloneResponses: [...body.children]
      .filter((item) => item.classList.contains('letter-paragraph')).length,
  }))
  assert(
    generatedItemResponseFlow.headings.length === 2
      && generatedItemResponseFlow.headings.every((text) => text.includes('主动公开')),
    '生成答复函与查看答复函使用相同的逐项排版',
    JSON.stringify(generatedItemResponseFlow),
  )
  assert(
    generatedItemResponseFlow.standaloneResponses === 0,
    '生成答复函时下一条细则才另起一行',
    JSON.stringify(generatedItemResponseFlow),
  )

  const desktop = await documentDialog.evaluate((element) => {
    const footer = element.querySelector('.el-dialog__footer').getBoundingClientRect()
    const right = element.querySelector('.dm-right')
    const rightRect = right.getBoundingClientRect()
    return {
      footerTop: footer.top,
      rightBottom: rightRect.bottom,
      clientHeight: right.clientHeight,
      scrollHeight: right.scrollHeight,
      overflowY: getComputedStyle(right).overflowY,
    }
  })
  assert(desktop.rightBottom <= desktop.footerTop + 1, '桌面右栏不穿过 footer', JSON.stringify(desktop))
  assert(
    desktop.scrollHeight > desktop.clientHeight && desktop.overflowY === 'auto',
    '桌面右栏长内容独立滚动',
    JSON.stringify(desktop),
  )
  const editedNumber = '泰依复〔2026〕88号'
  const editedContact = '（联系单位及科室：测试机关政务公开科，联系电话：0577-12345678）'
  assert(await numberInput.inputValue() === '泰依复〔2026〕1号', '首次生成自动领取文号序号1')
  await numberInput.fill(editedNumber)
  await documentDialog.locator('.doc-body').evaluate((body, contact) => {
    body.querySelector('.letter-contact').textContent = contact
    body.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }))
  }, editedContact)
  await documentDialog.getByRole('button', { name: '保存草稿' }).click()
  await page.getByText(/草稿已保存为版本/).waitFor()
  await documentDialog.getByRole('button', { name: '取消', exact: true }).click()
  await documentDialog.waitFor({ state: 'hidden' })
  await page.getByRole('button', { name: '生成答复函' }).click()
  await documentDialog.waitFor()
  assert(await numberInput.inputValue() === editedNumber, '保存草稿后重新进入保留答复文号')
  assert((await documentBody.innerText()).includes(editedContact), '保存草稿后重新进入保留正文修改')
  await page.screenshot({ path: join(RESULTS, 'document-dialog-desktop.png') })

  await page.setViewportSize({ width: 390, height: 844 })
  const mobile = await documentDialog.evaluate((element) => {
    const content = element.querySelector('.doc-modal')
    const paper = element.querySelector('.doc-paper').getBoundingClientRect()
    const annex = element.querySelector('.doc-annex')?.getBoundingClientRect()
    const right = element.querySelector('.dm-right').getBoundingClientRect()
    const contentEnd = Math.max(paper.bottom, annex?.bottom || paper.bottom)
    return {
      display: getComputedStyle(content).display,
      overflowY: getComputedStyle(content).overflowY,
      clientHeight: content.clientHeight,
      scrollHeight: content.scrollHeight,
      contentEnd,
      rightTop: right.top,
    }
  })
  assert(mobile.display === 'block', '移动端切换为顺序布局', JSON.stringify(mobile))
  assert(
    mobile.scrollHeight > mobile.clientHeight && mobile.overflowY === 'auto',
    '移动端由弹窗正文统一滚动',
    JSON.stringify(mobile),
  )
  assert(mobile.rightTop >= mobile.contentEnd + 17, '移动端核对区排在文书之后', JSON.stringify(mobile))
  await page.screenshot({ path: join(RESULTS, 'document-dialog-mobile.png') })

  await page.setViewportSize({ width: 1440, height: 900 })
  await documentDialog.locator('.el-dialog__headerbtn').click()
  await page.goto(`${BASE}/#/list`)
  await page.waitForLoadState('networkidle')
  const tabLabels = await page.locator('.list-tabs .el-tabs__item').allTextContents()
  assert(
    tabLabels.length === 3 && tabLabels.every((label) => /（\d+）/.test(label)),
    '未办结、待外部反馈、已办结页签均显示数量',
    tabLabels.join(' | '),
  )
  const todoRow = page.locator('.el-table__row', { hasText: '弹窗布局测试申请人' })
  await todoRow.waitFor()
  assert(
    await todoRow.getByRole('button', { name: '查看答复函' }).count() === 1,
    '答复函草稿保存后列表显示查看入口',
  )
  await page.screenshot({ path: join(RESULTS, 'response-document-list.png') })

  await todoRow.getByRole('button', { name: '去办理' }).click()
  await page.waitForFunction(() => location.hash.includes('/case/'))
  const detailViewButton = page.getByRole('button', { name: '查看答复函' }).first()
  await detailViewButton.waitFor()
  assert(await detailViewButton.count() === 1, '答复函草稿保存后详情显示查看入口')
  await detailViewButton.click()
  const viewer = page.locator('.el-dialog:visible', { hasText: '查看答复函' })
  await viewer.waitFor()
  await viewer.getByText('草稿', { exact: true }).waitFor()
  assert(await viewer.getByText('草稿', { exact: true }).count() === 1, '查看入口打开已保存的草稿')
  assert(await viewer.getByText(editedNumber, { exact: true }).count() === 1, '编辑后的文号已保存并回显')
  assert(await viewer.getByText(editedContact, { exact: true }).count() === 1, '编辑后的联系信息已保存并回显')
  const itemResponseFlow = await viewer.locator('.document-body').evaluate((body) => ({
    headings: [...body.querySelectorAll('.letter-item-heading')].map((item) => item.textContent),
    standaloneResponses: [...body.children]
      .filter((item) => item.classList.contains('letter-paragraph')).length,
  }))
  assert(
    itemResponseFlow.headings.length === 2
      && itemResponseFlow.headings.every((text) => text.includes('主动公开')),
    '查看答复函时答复内容紧跟对应细则',
    JSON.stringify(itemResponseFlow),
  )
  assert(
    itemResponseFlow.standaloneResponses === 0,
    '查看答复函时下一条细则才另起一行',
    JSON.stringify(itemResponseFlow),
  )
  await page.waitForTimeout(350)
  await page.screenshot({ path: join(RESULTS, 'response-document-view.png') })
  await viewer.locator('.el-dialog__headerbtn').click()

  await page.getByRole('button', { name: '生成答复函' }).click()
  await documentDialog.waitFor()
  for (const checkbox of await documentDialog.locator('.el-checkbox').all()) await checkbox.click()
  await documentDialog.getByRole('button', { name: '确认答复并办结' }).click()
  await page.waitForFunction(() => location.hash.includes('/list'))
  await page.getByRole('tab', { name: '已办结' }).click()
  const doneRow = page.locator('.el-table__row', { hasText: '弹窗布局测试申请人' })
  await doneRow.waitFor()
  const packageButton = doneRow.getByRole('button', { name: '打包下载' })
  assert(await packageButton.count() === 1, '已办结列表每行显示打包下载入口')
  await page.screenshot({ path: join(RESULTS, 'case-list-package-download.png') })
  const packageDownloadPromise = page.waitForEvent('download')
  await packageButton.click()
  const packagePrompt = page.locator('.el-message-box', { hasText: '下载答复函提示' })
  await packagePrompt.waitFor()
  await packagePrompt.getByRole('button', { name: '继续下载' }).click()
  const packageDownload = await packageDownloadPromise
  assert(packageDownload.suggestedFilename().endsWith('.zip'), '已办结列表可下载 ZIP 材料包')
  await doneRow.getByRole('button', { name: '查看答复函' }).click()
  await viewer.waitFor()
  await viewer.getByRole('button', { name: '下载答复函' }).click()
  const downloadPrompt = page.locator('.el-message-box', { hasText: '下载答复函提示' })
  await downloadPrompt.waitFor()
  assert(
    await downloadPrompt.getByText(/建议尽量待上级复核后/).count() === 1,
    '下载答复函前显示上级复核建议',
  )
  await page.waitForTimeout(350)
  await page.screenshot({ path: join(RESULTS, 'response-document-download-prompt.png') })
  await downloadPrompt.getByRole('button', { name: '暂不下载' }).click()
} finally {
  if (browser) await browser.close().catch(() => {})
  if (server) {
    server.kill('SIGTERM')
    await new Promise((resolveWait) => setTimeout(resolveWait, 1500))
    server.kill('SIGKILL')
  }
  if (embeddingServer) {
    await new Promise((resolveClose) => embeddingServer.close(resolveClose))
  }
  rmSync(DBDIR, { recursive: true, force: true })
}
