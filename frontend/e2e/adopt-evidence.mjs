import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '../..')
const PYTHON = process.env.YSGK_PYTHON || join(ROOT, '.venv/bin/python')
const PORT = 8878
const BASE = `http://127.0.0.1:${PORT}`
const CASE_ID = '泰依申〔2026〕330号'
const HIT_TITLE = '征地补偿安置公告〔2023〕14号'
const ADOPTED_KEY = `公开网站库|${HIT_TITLE}`
const ADVICE_REASON = '公开页面完整载明申请信息及获取途径。'
const TARGET_TITLE = '泰顺县人民政府土地征收公告〔2024〕3号'
const TARGET_URL = 'https://www.ts.gov.cn/art/2024/4/24/art_1229246208_4234310.html'
const PASSWORD = process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin'
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const RESULT_DIR = process.env.YSGK_E2E_RESULT_DIR || join(HERE, 'results')
const databaseDir = mkdtempSync(join(tmpdir(), 'ysgk-adopt-evidence-'))
const env = {
  ...process.env,
  YSGK_DB_PATH: join(databaseDir, 'test.db'),
  AUTH_ENFORCE: '1',
    PORT: String(PORT),
    LLM_API_KEY: '',
    DEEPSEEK_API_KEY: '',
  }

const ping = () => new Promise((resolvePing) => {
  http.get(`${BASE}/api/health`, (response) => resolvePing(response.statusCode === 200))
    .on('error', () => resolvePing(false))
})

let server
let browser
try {
  execFileSync('rsync', ['-a', `${join(ROOT, 'frontend/dist')}/`, `${join(ROOT, 'web')}/`], {
    cwd: ROOT,
    stdio: 'ignore',
  })
  execFileSync(PYTHON, ['-c', 'from server import db; db.init_db(force=True)'], {
    cwd: ROOT,
    env,
    stdio: 'ignore',
  })
  const hitJson = JSON.stringify([{
    src: '公开网站库',
    t: HIT_TITLE,
    d: '公告明确载明征地补偿安置方案及获取途径。',
    from: '泰顺县人民政府网',
    url: 'https://example.test/adopt-evidence',
    rel: 96,
    ai_verified: true,
    ai_relevance: 'exact',
  }])
  const nonPublicHits = JSON.stringify([
    JSON.parse(hitJson)[0],
    ...[
      ['WF1', '第三十六条第（四）项', '申请的信息不存在'],
      ['WF2', '第三十六条第（五）项', '不属于本机关公开'],
      ['WF3', '第三十八条', '需加工、分析的信息'],
    ].map(([code, clause, label], index) => ({
      src: '法律法规库',
      t: `中华人民共和国政府信息公开条例 ${clause}`,
      template_selectable: true,
      template_required: index === 0,
      template_condition_code: code,
      template_condition_label: label,
      template_condition_name: label,
      template_doc_type: '无法提供答复函',
      template_open_type: '',
    })),
  ])
  const advice = JSON.stringify({
    doc: '公开类答复函',
    openType: '已主动公开',
    suggest: ADVICE_REASON,
    qingxingCodes: ['GK1'],
    templateVerdict: { code: 'GK1' },
    conditionAnalysis: {
      decision_status: 'ready',
      required_actions: [],
      supporting_facts: ['公开页面包含完整正文'],
      missing_facts: [],
      reason: ADVICE_REASON,
      llm_live: false,
      source: 'test',
    },
    confidence: 0.96,
    llm_live: false,
  })
  execFileSync(PYTHON, ['-c', [
    'import os',
    'import json',
    'from server import db',
    'conn=db.get_conn()',
    "org_id=conn.execute(\"SELECT org_id FROM users WHERE username='admin'\").fetchone()[0]",
    "conn.execute(\"INSERT INTO cases(id,applicant,content,composite,status,handler,ai_state,ai_done,org_id) VALUES(?,?,?,1,'办理中','系统管理员','done',1,?)\", (os.environ['CASE_ID'], '测试申请人', '申请公开多项政府信息', org_id))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,keywords,retrieval_state) VALUES(?,?,?,?, 'done')\", (os.environ['CASE_ID'], 1, '申请公开某地块征地补偿安置方案。', json.dumps(['征地', '补偿', '安置方案'], ensure_ascii=False)))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,keywords,retrieval_state) VALUES(?,?,?,?, 'done')\", (os.environ['CASE_ID'], 2, '申请公开其他机关保存的信息。', json.dumps(['其他机关', '保存信息'], ensure_ascii=False)))",
    "conn.execute(\"UPDATE cases SET ai_state='done', ai_done=1 WHERE id=?\", (os.environ['CASE_ID'],))",
    "conn.execute(\"UPDATE case_items SET type='', open_type='', qingxing_code='', reason='', law='', hits=?, adopted='[]', retrieval_state='done', advise_result=? WHERE case_id=? AND no=1\", (os.environ['HIT'], os.environ['ADVICE'], os.environ['CASE_ID']))",
    "conn.execute(\"UPDATE case_items SET type='无法提供答复函', open_type='', qingxing_code='WF1', hits=?, adopted='[]', retrieval_state='done' WHERE case_id=? AND no=2\", (os.environ['NON_PUBLIC_HITS'], os.environ['CASE_ID']))",
    "public_id=conn.execute(\"INSERT INTO kb_items(kind,name,status,url,meta,published_at,crawled_at) VALUES('gov',?,'已入库',?,?,?,?)\", (os.environ['TARGET_TITLE'], os.environ['TARGET_URL'], '泰顺县人民政府办公室', '2024-04-24', '2024-04-24')).lastrowid",
    "source_id=conn.execute(\"SELECT id FROM public_info_sources ORDER BY id LIMIT 1\").fetchone()[0]",
    "conn.execute(\"INSERT INTO public_info_documents(source_id,url,list_date,list_title,content_hash,active,sync_state,detected_at,last_synced_at) VALUES(?,?,?,?,?,1,'PENDING','2026-07-28 10:00:00','')\", (source_id, 'https://example.test/new-public-page', '2026-07-28', '待同步公开信息', ''))",
    'db.attach_vectors(conn)',
    "conn.execute(\"INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)\", (public_id, os.environ['TARGET_TITLE'], 'gov', 1, '温州泰顺三魁110千伏输变电工程，土地用途为公用设施用地。'))",
    "conn.execute(\"INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)\", (public_id, os.environ['TARGET_TITLE'], 'gov', 2, '三、补偿标准及安置方式。征收土地标准按照有关规定执行。'))",
    'conn.commit()',
  ].join('; ')], {
    cwd: ROOT,
    env: {
      ...env,
      CASE_ID,
      HIT: hitJson,
      NON_PUBLIC_HITS: nonPublicHits,
      ADVICE: advice,
      TARGET_TITLE,
      TARGET_URL,
    },
    stdio: 'ignore',
  })
  server = spawn(
    PYTHON,
    ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  let ready = false
  for (let attempt = 0; attempt < 60; attempt++) {
    if (await ping()) {
      ready = true
      break
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 500))
  }
  assert.equal(ready, true, '隔离测试服务应正常启动')

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
  })
  const page = await browser.newPage({ viewport: { width: 1800, height: 1100 } })
  page.setDefaultTimeout(15000)
  await page.goto(`${BASE}/`)
  await page.waitForLoadState('networkidle')
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(PASSWORD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  await page.goto(`${BASE}/#/case/${encodeURIComponent(CASE_ID)}`)
  const webCategory = page.locator('.cr-cat-h.c-web')
  await webCategory.waitFor()
  assert.equal(
    await page.locator('.cw-col-h', { hasText: 'AI 检索依据' }).getByRole('button', { name: '检索公开信息' }).count(),
    0,
    '检索公开信息不应放在 AI 检索依据总标题栏',
  )
  await webCategory.getByRole('button', { name: '检索公开信息' }).waitFor()
  assert.equal(await page.getByText(/AI核验/).count(), 0, '证据卡不应展示 AI 匹配度标签')
  assert.equal(await page.getByText('最新 AI 建议').count(), 0, '结论卡不应重复展示最新 AI 建议')
  assert.equal(await page.getByText('本地示例').count(), 0, '研判说明不应展示本地示例标签')

  await webCategory.getByRole('button', { name: '检索公开信息' }).click()
  const picker = page.locator('.el-dialog').filter({
    has: page.locator('.el-dialog__title', { hasText: '检索政府公开信息' }),
  })
  await picker.waitFor()
  const publicInformationSearchButton = picker.getByRole('button', { name: '搜索', exact: true })
  assert.equal(await publicInformationSearchButton.count(), 1, '检索框右侧应有独立的搜索按钮')
  assert.equal(
    await publicInformationSearchButton.evaluate((element) => element.classList.contains('el-button--primary')),
    true,
    '搜索应作为弹窗的主操作',
  )
  const publicInformationSyncButton = picker.getByRole('button', { name: '同步 1 条', exact: true })
  await publicInformationSyncButton.waitFor()
  assert.equal(
    await publicInformationSyncButton.evaluate((element) => element.classList.contains('el-button--primary')),
    false,
    '同步新数据应使用次要按钮样式',
  )
  const tags = picker.locator('.public-information-tags .el-tag')
  const initialTagCount = await tags.count()
  assert.ok(initialTagCount >= 2, '弹窗默认把检索词显示为独立标签')
  await tags.first().click()
  const tagEditor = picker.getByLabel('修改检索标签')
  assert.equal(await tagEditor.evaluate((element) => document.activeElement === element), true, '标签编辑框应自动获得焦点')
  assert.equal(await tags.count(), initialTagCount - 1, '编辑框应原位替换当前标签')
  await tagEditor.fill('修改后的检索标签')
  mkdirSync(RESULT_DIR, { recursive: true })
  await page.screenshot({ path: join(RESULT_DIR, 'public-information-picker-edit.png'), fullPage: true })
  await tagEditor.press('Enter')
  assert.equal(await tags.count(), initialTagCount, '保存修改后应恢复为标签')
  assert.equal(await tags.first().textContent(), '修改后的检索标签', '点击标签后可原位修改并回车保存')
  for (let expectedCount = initialTagCount - 1; expectedCount >= 0; expectedCount--) {
    await tags.first().locator('.el-tag__close').click()
    await page.waitForFunction((count) => (
      document.querySelectorAll('.public-information-tags .el-tag').length === count
    ), expectedCount)
  }
  assert.equal(await tags.count(), 0, '所有检索标签均可删除')

  const tagInput = picker.getByLabel('添加检索标签')
  for (const tag of ['补偿标准及安置方式', '温州泰顺三魁110千伏输变电工程']) {
    await tagInput.fill(tag)
    await tagInput.press('Enter')
  }
  assert.equal(await tags.count(), 2, '回车可逐个添加检索标签')
  const pickerResponsePromise = page.waitForResponse((pickerResponse) => {
    const url = new URL(pickerResponse.url())
    return pickerResponse.request().method() === 'GET'
      && decodeURIComponent(url.pathname).endsWith(`/api/cases/${CASE_ID}/items/1/public-information`)
      && url.searchParams.getAll('tag').length === 2
  })
  await publicInformationSearchButton.click()
  const pickerResponse = await pickerResponsePromise
  assert.equal(pickerResponse.ok(), true, '多标签检索请求应成功')
  const pickerRows = await pickerResponse.json()
  assert.equal(pickerRows[0]?.url, TARGET_URL, '跨切片命中两个标签的目标公告应排在首位')
  await picker.locator('.el-table__row').first().getByText(TARGET_TITLE, { exact: true }).waitFor()
  await picker.locator('.el-loading-mask').waitFor({ state: 'hidden' })
  assert.equal(await picker.getByText('正文命中', { exact: true }).count(), 0, '结果列表不再显示正文命中标签')
  const publicInformationTitleLink = picker.locator('.public-information-title a').first()
  assert.equal(await publicInformationTitleLink.getAttribute('href'), TARGET_URL, '可点击标题应链接到公开信息原文')
  assert.equal(
    await publicInformationTitleLink.evaluate((element) => getComputedStyle(element).textDecorationLine.includes('underline')),
    true,
    '可点击标题应展示明确的超链接样式',
  )

  await page.screenshot({ path: join(RESULT_DIR, 'public-information-picker-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 700, height: 900 })
  await page.waitForTimeout(200)
  const pickerLayout = await picker.evaluate((element) => {
    const query = element.querySelector('.public-information-query').getBoundingClientRect()
    const search = element.querySelector('.public-information-search-button').getBoundingClientRect()
    const sync = element.querySelector('.public-information-sync-area')?.getBoundingClientRect()
    return {
      queryLeft: query.left,
      queryRight: query.right,
      queryBottom: query.bottom,
      searchLeft: search.left,
      searchBottom: search.bottom,
      syncTop: sync?.top ?? null,
      viewportWidth: innerWidth,
      overflows: document.documentElement.scrollWidth > innerWidth,
    }
  })
  assert.ok(pickerLayout.queryLeft >= 0 && pickerLayout.queryRight <= pickerLayout.viewportWidth, '窄屏检索标签不得超出视口')
  assert.ok(pickerLayout.searchLeft >= pickerLayout.queryRight, '搜索按钮应独立排列在检索标签框右侧')
  assert.ok(
    pickerLayout.syncTop == null || pickerLayout.syncTop >= Math.max(pickerLayout.queryBottom, pickerLayout.searchBottom),
    '窄屏同步按钮应与搜索区分行展示',
  )
  assert.equal(pickerLayout.overflows, false, '窄屏弹窗不得产生页面级横向滚动')
  await page.screenshot({ path: join(RESULT_DIR, 'public-information-picker-mobile.png'), fullPage: true })
  await page.setViewportSize({ width: 1800, height: 1100 })
  await picker.locator('.el-dialog__headerbtn').click()

  const confirmButton = page.getByRole('button', { name: '确认结论', exact: true })
  await confirmButton.click()
  await page.getByText(
    '确认结论前，请至少采纳一条政府公开网站信息；'
    + '如当前候选均不符合，可点击「检索公开信息」补充依据',
  ).waitFor()

  await webCategory.locator('.cr-cat-toggle').click()
  const hitCard = page.locator('.cr-hit', { hasText: HIT_TITLE })
  const button = hitCard.getByRole('button', { name: '采纳依据', exact: true })
  await button.waitFor()

  const responsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && decodeURIComponent(response.url()).endsWith(`/api/cases/${CASE_ID}/items/1/verdict`)
  ))
  await button.click()
  const response = await responsePromise
  assert.equal(response.ok(), true, '采纳依据的保存请求应成功')
  const saved = await response.json()
  assert.ok(saved.adopted.includes(ADOPTED_KEY), '保存响应应保留当前采纳的公开网站依据')
  await assert.doesNotReject(
    hitCard.getByRole('button', { name: /已采纳/ }).waitFor(),
    '按钮应立即显示为已采纳',
  )
  const confirmResponsePromise = page.waitForResponse((confirmResponse) => (
    confirmResponse.request().method() === 'POST'
    && decodeURIComponent(confirmResponse.url()).endsWith(`/api/cases/${CASE_ID}/items/1/confirm`)
  ))
  await confirmButton.click()
  const confirmResponse = await confirmResponsePromise
  assert.equal(confirmResponse.ok(), true, '采纳政府网站依据后应允许确认结论')
  await page.waitForFunction(() => document.querySelector('.cw2-chip')?.classList.contains('done'))
  await page.reload()
  await page.locator('.cw-adv-s', { hasText: ADVICE_REASON }).waitFor()
  await page.locator('.cw2-chip').nth(1).click()
  await page.getByText('无法提供', { exact: true }).first().waitFor()
  assert.equal(await page.locator('.cr-cat-h.c-law').count(), 1, '非公开结论应保留适用条例情形')
  assert.equal(await page.locator('.cr-cat-h.c-web').count(), 1, '非公开结论应保留政府网站检索依据')
  assert.equal(await page.locator('.cr-cat-h.c-share').count(), 1, '非公开结论应保留共享资料检索依据')
  assert.ok(await page.locator('.cr-hit').count() >= 4, '非公开结论应同时展示检索依据和法律情形')
  console.log('已主动公开会校验政府网站依据，入口位于对应资料分类')
} finally {
  if (browser) await browser.close()
  if (server) server.kill('SIGTERM')
  rmSync(databaseDir, { recursive: true, force: true })
}
