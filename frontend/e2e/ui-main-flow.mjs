/**
 * ysgk UI 自动化回归套件 (Playwright, headless)
 *   套件A · 主流程：未登录跳转 → 登录 → 办件列表 → 办件详情 → 角色权限矩阵 → 退出
 *   套件B · 多角色权限差异(UI层)：admin/经办人/综合岗 看到的菜单·tab·按钮不同
 *   全程捕获未捕获 JS 异常(pageerror)→ 直接判红；录屏 + 分步截图存 e2e/results/
 * 隔离：临时库(YSGK_DB_PATH=/tmp) + AUTH_ENFORCE=1 + 备用端口，serve 当前 web/。绝不碰 live app.db。
 * 用法：npm run test:ui   (前端改了先 npm run build)
 */
import { chromium } from 'playwright'
import { spawn, execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync, mkdirSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import http from 'node:http'

const HERE = dirname(fileURLToPath(import.meta.url))
const RESULTS = join(HERE, 'results')
const PROD = resolve(HERE, '../..')
const PY = process.env.YSGK_PYTHON || join(PROD, '.venv/bin/python')
const PORT = 8878
const BASE = `http://127.0.0.1:${PORT}`
const PWD = process.env.YSGK_TEST_PASSWORD || 'ts@2026'
const ADMIN_PWD = process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin'
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const DBDIR = mkdtempSync(join(tmpdir(), 'ysgk-ui-'))
const DB = join(DBDIR, 'ui.db')
const env = { ...process.env, YSGK_DB_PATH: DB, AUTH_ENFORCE: '1', PORT: String(PORT), LLM_API_KEY: '', DEEPSEEK_API_KEY: '' }

const results = []
const ok = (name, cond, detail = '') => { results.push({ name, cond, detail }); console.log(`  ${cond ? '✓' : '✗ FAIL'} ${name}${!cond && detail ? '  [' + detail + ']' : ''}`) }
const ping = () => new Promise((r) => { http.get(`${BASE}/api/health`, (x) => r(x.statusCode === 200)).on('error', () => r(false)) })

// 诊断：收集未捕获 JS 异常 + console error（异常判红，console error 仅列出）
function diag(page, tag) {
  const errs = []; const cerr = []
  page.on('pageerror', (e) => errs.push(`${tag}: ${e.message}`))
  page.on('console', (m) => { if (m.type() === 'error') cerr.push(`${tag}: ${m.text()}`) })
  return { errs, cerr }
}
async function login(page, user) {
  await page.goto(`${BASE}/`); await page.waitForLoadState('networkidle')
  await page.getByPlaceholder('请输入用户名').fill(user)
  await page.getByPlaceholder('请输入密码').fill(user === 'admin' ? ADMIN_PWD : PWD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'), { timeout: 15000 }).catch(() => {})
}

let server, browser
try {
  mkdirSync(RESULTS, { recursive: true })
  console.log(`[setup] 临时库 ${DB}`)
  execFileSync(PY, ['-c', 'from server import db; db.init_db(force=True)'], { cwd: PROD, env, stdio: 'ignore' })
  execFileSync(PY, ['-c', [
    'from server import db',
    'c=db.get_conn(); db.attach_vectors(c)',
    "k=c.execute(\"INSERT INTO kb_items(kind,name,meta,category,status,url) VALUES('gov','测试项目建设公告','县发展和改革局·2026-06-01','重大项目','有效','https://example.test/project')\").lastrowid",
    "c.execute(\"INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?, '测试项目建设公告','gov',0,'测试项目建设公告正文及批复内容')\",(k,))",
    'c.commit()',
  ].join('; ')], { cwd: PROD, env, stdio: 'ignore' })
  console.log('[setup] 启动服务(预热约30s)…')
  server = spawn(PY, ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)], { cwd: PROD, env, stdio: 'ignore' })
  let up = false
  for (let i = 0; i < 60; i++) { if (await ping()) { up = true; break } await new Promise((r) => setTimeout(r, 1000)) }
  if (!up) throw new Error('服务未就绪')
  console.log('[setup] 就绪\n')

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
  })
  const allErrs = []

  // ========== 套件A · 主流程(admin) ==========
  console.log('══ 套件A · 主流程 ══')
  const ctxA = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const pA = await ctxA.newPage(); pA.setDefaultTimeout(15000)
  const dA = diag(pA, 'A')

  console.log('── 1 未登录跳转 ──')
  await pA.goto(`${BASE}/`); await pA.waitForLoadState('networkidle')
  await pA.waitForFunction(() => location.hash.includes('/login'), { timeout: 15000 }).catch(() => {})
  ok('未登录访问 → 落到登录页', pA.url().includes('/login'), pA.url())

  console.log('── 2 登录 ──')
  await login(pA, 'admin')
  ok('admin 登录成功 → 离开登录页', !pA.url().includes('/login'), pA.url())

  console.log('── 3 办件列表 ──')
  await pA.goto(`${BASE}/#/list`); await pA.waitForLoadState('networkidle')
  await pA.waitForSelector('.el-table__row, .el-table__empty-text', { timeout: 15000 }).catch(() => {})
  const rows = await pA.locator('.el-table__row').count()
  ok('办件列表渲染且有数据行', rows > 0, `rows=${rows}`)
  await pA.screenshot({ path: join(RESULTS, 'A1-list.png') })

  console.log('── 4 办件详情 ──')
  await pA.locator('.el-table__row').first().getByRole('button', { name: /去办理|查看/ }).first().click()
  await pA.waitForFunction(() => location.hash.includes('/case/'), { timeout: 15000 }).catch(() => {})
  ok('点「去办理/查看」→ 进入办件详情', pA.url().includes('/case/'), pA.url())
  await pA.waitForLoadState('networkidle')
  await pA.screenshot({ path: join(RESULTS, 'A2-detail.png') })

  console.log('── 5 角色权限矩阵 ──')
  await pA.goto(`${BASE}/#/sys/role`); await pA.waitForLoadState('networkidle')
  await pA.waitForSelector('.perm-xls', { timeout: 15000 }).catch(() => {})
  ok('角色权限矩阵渲染', (await pA.locator('.perm-xls').count()) > 0)
  ok('per-tab 子权限点「待我处理」可见', (await pA.getByText('待我处理', { exact: false }).count()) > 0)
  await pA.screenshot({ path: join(RESULTS, 'A3-role.png') })

  console.log('── 6 退出登录 ──')
  await pA.locator('.user .el-dropdown, .el-dropdown').first().click().catch(() => {})
  await pA.waitForTimeout(500)
  await pA.locator('.el-dropdown-menu__item', { hasText: '退出登录' }).click({ timeout: 8000 })
    .catch(() => pA.getByText('退出登录', { exact: false }).first().click({ timeout: 5000 }).catch(() => {}))
  await pA.waitForFunction(() => location.hash.includes('/login'), { timeout: 10000 }).catch(() => {})
  ok('退出登录 → 回到登录页', pA.url().includes('/login'), pA.url())
  allErrs.push(...dA.errs); if (dA.cerr.length) console.log('  (控制台error:', dA.cerr.slice(0, 3), ')')
  await ctxA.close()

  // ========== 套件B · 多角色权限差异(UI层) ==========
  console.log('\n══ 套件B · 多角色权限差异(UI) ══')
  async function roleView(user) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
    const p = await ctx.newPage(); p.setDefaultTimeout(15000)
    const d = diag(p, 'B:' + user)
    await login(p, user)
    await p.goto(`${BASE}/#/list`); await p.waitForLoadState('networkidle')
    await p.waitForSelector('.el-table__row, .el-table__empty-text', { timeout: 15000 }).catch(() => {})
    const v = {
      menuModel: await p.locator('.sidebar').getByText('模型管理', { exact: true }).count(),
      tabTodo: await p.getByRole('tab', { name: '未办结' }).count(),
      tabExternal: await p.getByRole('tab', { name: '待外部反馈' }).count(),
      tabDone: await p.getByRole('tab', { name: '已办结' }).count(),
      tabReview: await p.getByRole('tab', { name: '待我复核' }).count(),
      btnGo: await p.locator('.el-table__row').getByRole('button', { name: '去办理' }).count(),
    }
    await p.screenshot({ path: join(RESULTS, `B-${user}.png`) })
    allErrs.push(...d.errs)
    await ctx.close()
    return v
  }
  const A = await roleView('admin')
  const G = await roleView('wanng')     // 经办人：系统管理无、list.todo办理
  const Z = await roleView('shoujian')  // 综合岗：list.* 仅查看
  console.log(`  [admin] 模型管理菜单=${A.menuModel} 三状态tab=${A.tabTodo + A.tabExternal + A.tabDone} 去办理按钮=${A.btnGo}`)
  console.log(`  [经办人] 模型管理菜单=${G.menuModel} 三状态tab=${G.tabTodo + G.tabExternal + G.tabDone} 去办理按钮=${G.btnGo}`)
  console.log(`  [综合岗] 模型管理菜单=${Z.menuModel} 三状态tab=${Z.tabTodo + Z.tabExternal + Z.tabDone} 去办理按钮=${Z.btnGo}`)
  ok('admin 见「模型管理」菜单', A.menuModel > 0)
  ok('经办人 不见「模型管理」菜单(系统管理无权)', G.menuModel === 0)
  ok('综合岗 不见「模型管理」菜单', Z.menuModel === 0)
  ok('admin 仅见「未办结 / 待外部反馈 / 已办结」三个状态tab', A.tabTodo === 1 && A.tabExternal === 1 && A.tabDone === 1 && A.tabReview === 0)
  ok('经办人 不单列「待我复核」tab', G.tabReview === 0)
  ok('经办人 有「去办理」按钮(list.todo办理)', G.btnGo > 0)
  ok('综合岗 无「去办理」按钮(仅查看)', Z.btnGo === 0)

  // ========== 套件C · v2 结构与证据快照 ==========
  console.log('\n══ 套件C · v2 结构与证据快照 ══')
  const ctxC = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const pC = await ctxC.newPage(); pC.setDefaultTimeout(15000)
  const dC = diag(pC, 'C')
  await login(pC, 'admin')
  const caseId = await pC.evaluate(async ({ base }) => {
    const token = localStorage.getItem('ts_token') || ''
    const text = '申请公开测试项目建设公告。'
    const span = { document_id: 'D1', page: 1, start: 0, end: text.length }
    const structure = {
      form_fields: { content: text, purpose: '' },
      documents: [{ document_id: 'D1', role: 'APPLICATION', page_numbers: [1], confidence: 1, ambiguity: [] }],
      groups: [{
        group_id: 'G1', source_label: '申请事项一', source_span: span, raw_text: text,
        items: [{
          item_id: 'G1-I1', source_span: span, raw_quote: text, normalized_request: text,
          requested_object: '测试项目建设公告', requested_form: '', time_range: '', agency: '', location: '', document_number: '',
          search_intent: { exact_phrases: ['测试项目建设公告'], document_names: ['测试项目建设公告'], subjects: ['测试项目'], agencies: [], locations: [], time_ranges: [], document_numbers: [], synonyms: [], negative_terms: [], query_variants: [text] },
          split_reason: '单一信息对象', confidence: 1, ambiguity: [],
        }],
      }],
      unassigned_spans: [],
      self_check: { coverage_complete: true, possible_missing_spans: [], possible_duplicate_spans: [], possible_over_split_items: [] },
    }
    const response = await fetch(`${base}/api/cases`, {
      method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ applicant: '合成测试申请人', content: text, recv_date: '2026-07-21 09:00:00', due_date: '2026-07-22 17:00:00', structure }),
    })
    if (!response.ok) throw new Error(await response.text())
    return (await response.json()).id
  }, { base: BASE })
  await pC.goto(`${BASE}/#/case/${encodeURIComponent(caseId)}`); await pC.waitForLoadState('networkidle')
  await pC.waitForSelector('[data-testid="structure-editor"]')
  ok('v2 办件显示结构核对器', await pC.locator('[data-testid="structure-editor"]').count() === 1)
  const located = pC.locator('[data-testid="structure-item"]').first()
  ok('申请子项保存原文位置', !!(await located.getAttribute('data-page')) && !!(await located.getAttribute('data-span-start')))
  await pC.locator('[data-testid="confirm-structure"]').click()
  await pC.waitForSelector('[data-testid="evidence-workbench"]')
  await pC.locator('[data-testid="query-subject"]').fill('测试项目')
  await pC.locator('[data-testid="run-search"]').click()
  const evidence = pC.locator('[data-evidence-id]').first()
  await evidence.waitFor()
  const evidenceId = await evidence.getAttribute('data-evidence-id')
  ok('检索候选使用稳定 evidence_id', !!evidenceId)
  await evidence.locator('[data-testid="adopt-evidence"]').click()
  await pC.reload(); await pC.waitForLoadState('networkidle')
  await pC.waitForSelector(`[data-evidence-id="${evidenceId}"][data-adopted="true"]`)
  ok('刷新后证据采纳仍保留', true)
  await pC.screenshot({ path: join(RESULTS, 'C1-evidence-workbench.png'), fullPage: true })
  allErrs.push(...dC.errs)
  await ctxC.close()

  // ========== 套件D · 收件结果原子展示 ==========
  console.log('\n══ 套件D · 收件结果原子展示 ══')
  const ctxD = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const pD = await ctxD.newPage(); pD.setDefaultTimeout(15000)
  const dD = diag(pD, 'D')
  await login(pD, 'admin')
  const intakeText = '申请公开该项目的建设公告。'
  const intakeResolvedText = '申请公开测试项目的建设公告。'
  const intakeSpan = { document_id: 'D1', page: 1, start: 0, end: intakeText.length }
  const intakeStructure = {
    form_fields: { content: intakeText, purpose: '教学研究' },
    documents: [{ document_id: 'D1', role: 'APPLICATION', page_numbers: [1], confidence: 1, ambiguity: [] }],
    groups: [{
      group_id: 'G1', source_label: '申请事项一', source_span: intakeSpan, raw_text: intakeText,
      items: [{
        item_id: 'G1-I1', source_span: intakeSpan, raw_quote: intakeText, normalized_request: intakeResolvedText,
        requested_object: '测试项目建设公告', requested_form: '', time_range: '', agency: '', location: '', document_number: '',
        search_intent: { exact_phrases: ['建设公告', '建设批复'], document_names: [], subjects: ['测试项目'], agencies: [], locations: [], time_ranges: [], document_numbers: [], synonyms: [], negative_terms: [], query_variants: [intakeResolvedText, intakeText] },
        split_reason: '单一信息对象', confidence: 1, ambiguity: [], context_refs: [],
      }],
    }],
    unassigned_spans: [],
    self_check: { coverage_complete: true, possible_missing_spans: [], possible_duplicate_spans: [], possible_over_split_items: [] },
  }
  let releaseStructure
  let markStructureRequested
  const structureRequested = new Promise((resolve) => { markStructureRequested = resolve })
  await pD.route('**/api/intake/ocr', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true, available: true, text: intakeText,
        ocr_layout: { text: intakeText, pages: [{ page_no: 1, text: intakeText, start: 0, end: intakeText.length, lines: [] }] },
        fields: { applicant: '合成申请人', content: '所需信息的', purpose: '' },
        field_status: { applicant: 'review', content: 'review', purpose: 'missing' },
        items: [{ text: '所需信息的', text_resolved: '所需信息的', keywords: [] }],
        keywords: [], corrections: [], orig_ref: 'intake_files/synthetic.png',
      }),
    })
  })
  await pD.route('**/api/intake/structure/propose', async (route) => {
    markStructureRequested()
    await new Promise((resolve) => { releaseStructure = resolve })
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        run_id: 'SYNTHETIC-RUN', status: 'VALID', model: 'synthetic', call_count: 1,
        errors: [], prompt_version: 'structure-v2',
        form_fields: { content: intakeText, purpose: '教学研究' },
        field_status: { content: 'reliable', purpose: 'review' },
        structure: intakeStructure,
        draft: {
          fields: {
            applicant: { value: '合成申请人', status: 'reliable' },
            content: { value: intakeText, status: 'reliable' },
            purpose: { value: '教学研究', status: 'review' },
          },
          request_items: [{ raw_quote: intakeText, normalized_request: intakeResolvedText, search_tags: ['测试项目', '建设公告', '建设批复'] }],
          request_structure: intakeStructure,
          review: { status: 'READY', missing_fields: [], warnings: [] },
        },
      }),
    })
  })
  await pD.goto(`${BASE}/#/intake`); await pD.waitForLoadState('networkidle')
  await pD.locator('input[type="file"]').setInputFiles({ name: 'synthetic.png', mimeType: 'image/png', buffer: Buffer.from('synthetic') })
  await structureRequested
  ok('模型返回前不展示可编辑申请字段', await pD.locator('.ocr-row').count() === 0)
  releaseStructure()
  await pD.waitForSelector('.ocr-row')
  const contentField = pD.locator('.ocr-row', { hasText: '申请内容' }).locator('textarea')
  const purposeField = pD.locator('.ocr-row', { hasText: '用途描述' }).locator('textarea')
  ok('模型返回后一次性展示正确申请内容', await contentField.inputValue() === intakeText, await contentField.inputValue())
  ok('模型返回后一次性展示用途描述', await purposeField.inputValue() === '教学研究', await purposeField.inputValue())
  const detailText = await pD.locator('.detail-card textarea').inputValue()
  ok('申请细则编辑框保留证据原文', detailText === intakeText, detailText)
  const detailTags = await pD.locator('.detail-card .dc-kw').allTextContents()
  ok(
    '申请细则显示多个内容标签和上下文标签',
    ['建设公告', '建设批复', '测试项目'].every((tag) => detailTags.some((value) => value.includes(tag))),
    detailTags.join(' | '),
  )
  ok(
    '结构校验通过的申请内容标为识别可信',
    await pD.locator('.ocr-row', { hasText: '申请内容' }).getByText('识别可信', { exact: true }).count() === 1,
  )
  ok(
    '非空用途不再仅因有值就标为可信',
    await pD.locator('.ocr-row', { hasText: '用途描述' }).getByText('存疑请核对', { exact: true }).count() === 1,
  )
  allErrs.push(...dD.errs)
  await ctxD.close()

  // ========== 全局：未捕获 JS 异常守卫 ==========
  console.log('\n══ 全局 · JS 异常守卫 ══')
  ok('全程无未捕获 JS 异常', allErrs.length === 0, allErrs.slice(0, 3).join(' | '))

  // ---- 汇总 ----
  console.log('\n' + '='.repeat(52))
  const passed = results.filter((r) => r.cond).length
  console.log(`UI 回归：${passed}/${results.length} 通过` + (passed === results.length ? '  ✅ 全绿' : '  ❌ 有失败'))
  results.filter((r) => !r.cond).forEach((r) => console.log(`   ✗ ${r.name}  [${r.detail}]`))
  console.log(`产物(截图/录屏)：${RESULTS}`)
  process.exitCode = passed === results.length ? 0 : 1
} catch (e) {
  console.error('测试异常：', e.stack || e.message)
  process.exitCode = 1
} finally {
  if (browser) await browser.close().catch(() => {})
  if (server) { server.kill('SIGTERM'); await new Promise((r) => setTimeout(r, 1500)); server.kill('SIGKILL') }
  try { rmSync(DBDIR, { recursive: true, force: true }) } catch {}
  console.log('[teardown] 服务已停、临时库已清')
}
