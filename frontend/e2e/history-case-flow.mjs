import { chromium } from 'playwright'
import { execFileSync, spawn } from 'node:child_process'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '../..')
const RESULTS = join(HERE, 'results')
const PYTHON = process.env.YSGK_PYTHON || join(ROOT, '.venv/bin/python')
const CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const PORT = 8879
const BASE = `http://127.0.0.1:${PORT}`
const tempRoot = mkdtempSync(join(tmpdir(), 'ysgk-history-ui-'))
const env = {
  ...process.env,
  AUTH_ENFORCE: '1',
  CASE_ANALYSIS_AUTOSTART: '0',
  DEEPSEEK_API_KEY: '',
  EMBEDDING_PROVIDER: 'http',
  EMBEDDING_MODEL: 'e2e-embedding',
  EMBEDDING_DIMENSION: '8',
  LLM_API_KEY: '',
  VECTOR_STORE_PROVIDER: 'sqlite',
  YSGK_DATA_ROOT: join(tempRoot, 'data'),
  YSGK_DB_BACKEND: 'sqlite',
  YSGK_DB_PATH: join(tempRoot, 'history.db'),
  YSGK_DEMO_SEED: '0',
  YSGK_RUNTIME_ROLE: 'standalone',
  YSGK_VEC_DB_PATH: join(tempRoot, 'vectors.db'),
  YSGK_WEB_ROOT: join(ROOT, 'frontend', 'dist'),
}

let serverLog = ''

function ping() {
  return new Promise(resolvePing => {
    http.get(`${BASE}/api/health`, response => resolvePing(response.statusCode === 200))
      .on('error', () => resolvePing(false))
  })
}

async function waitForServer() {
  for (let attempt = 0; attempt < 60; attempt += 1) {
    if (await ping()) return
    await new Promise(resolveWait => setTimeout(resolveWait, 500))
  }
  throw new Error(`临时历史件服务未就绪\n${serverLog}`)
}

function historicalCaseCount() {
  return Number(execFileSync(
    PYTHON,
    ['-c', "from server import db; c=db.get_conn(); print(c.execute('SELECT COUNT(*) FROM historical_cases').fetchone()[0]); c.close()"],
    { cwd: ROOT, env, encoding: 'utf8' },
  ).trim())
}

let server
let browser
let embeddingServer
try {
  mkdirSync(RESULTS, { recursive: true })
  const replyPath = join(tempRoot, 'reply.docx')
  const invalidReplyPath = join(tempRoot, 'invalid-reply.jpg')
  const attachmentPath = join(tempRoot, 'attachment.txt')
  writeFileSync(invalidReplyPath, 'invalid reply fixture')
  writeFileSync(attachmentPath, '合成附件材料，仅用于历史件界面自动化测试。')
  execFileSync(
    PYTHON,
    [
      '-c',
      "from docx import Document; import sys; d=Document(); d.add_heading('政府信息公开答复函', 0); d.add_paragraph('泰公答〔2025〕12号'); d.add_paragraph('答复结果：予以公开'); d.save(sys.argv[1])",
      replyPath,
    ],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  embeddingServer = http.createServer((request, response) => {
    if (request.method !== 'POST' || request.url !== '/v1/embeddings') {
      response.writeHead(404).end()
      return
    }
    let raw = ''
    request.on('data', chunk => { raw += chunk })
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
  await new Promise(resolveListen => embeddingServer.listen(0, '127.0.0.1', resolveListen))
  env.EMBEDDING_BASE_URL = `http://127.0.0.1:${embeddingServer.address().port}`
  execFileSync(
    PYTHON,
    ['-c', 'from server import db; db.init_db(force=True)'],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  server = spawn(
    PYTHON,
    ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] },
  )
  for (const stream of [server.stdout, server.stderr]) {
    stream.on('data', chunk => { serverLog = `${serverLog}${chunk}`.slice(-20_000) })
  }
  await waitForServer()

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(CHROME) ? { executablePath: CHROME } : {}),
  })
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))

  await page.goto(`${BASE}/#/login`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill('admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))
  await page.goto(`${BASE}/#/kb/history`)
  await page.locator('.history-page').waitFor()
  await page.getByRole('button', { name: '上传历史件' }).click()
  await page.locator('.organize-stage').waitFor()
  if (historicalCaseCount() !== 0) throw new Error('仅打开历史件整理页时不应创建草稿')

  const replyInput = page.locator('input[accept=".pdf,.doc,.docx"]')
  await replyInput.setInputFiles(invalidReplyPath)
  await page.getByText(/答复函仅支持PDF、Word/).waitFor()
  if (historicalCaseCount() !== 0) throw new Error('首次上传失败后不应保留空草稿')
  await replyInput.setInputFiles(replyPath)
  await page.getByText('reply.docx', { exact: true }).waitFor()
  if (historicalCaseCount() !== 1) throw new Error('首份文件上传成功后应创建一条历史件草稿')

  await page.getByTestId('manual-application-open').click()
  await page.getByTestId('manual-application-form').waitFor()
  const applicantInput = page.locator('[data-testid="manual-applicant"] input, input[data-testid="manual-applicant"]').first()
  await applicantInput.fill('测试申请人')
  await page.getByLabel('工作单位').fill('测试单位')
  await page.getByLabel('联系电话').fill('13800000000')
  await page.getByLabel('通信地址').fill('浙江省测试县测试路1号')
  await page.locator('[data-testid="manual-request-content"] textarea, textarea[data-testid="manual-request-content"]').first().fill(
    '1. 申请公开项目批准文件。\n2. 申请公开项目补偿方案。',
  )
  await page.getByText('电子文档', { exact: true }).last().click()
  await page.getByText('电子邮件', { exact: true }).last().click()
  const applyDate = page.getByPlaceholder('选择日期')
  await applyDate.fill('2025-03-04')
  await applyDate.press('Enter')
  await page.screenshot({ path: join(RESULTS, 'history-manual-application-form.png'), fullPage: true })

  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForTimeout(300)
  await page.screenshot({ path: join(RESULTS, 'history-manual-application-mobile.png'), fullPage: true })
  const formOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  if (formOverflow > 1) throw new Error(`手填申请函移动端横向溢出 ${formOverflow}px`)
  await page.setViewportSize({ width: 1440, height: 900 })

  await page.getByTestId('manual-application-submit').click()
  await page.getByText('手动填写申请函.docx', { exact: true }).waitFor()
  if (historicalCaseCount() !== 1) throw new Error('生成申请函时不应重复创建历史件草稿')
  await page.getByRole('button', { name: /重新填写/ }).click()
  const reopenedApplicant = page.locator('[data-testid="manual-applicant"] input, input[data-testid="manual-applicant"]').first()
  await reopenedApplicant.waitFor()
  if (await reopenedApplicant.inputValue() !== '测试申请人') {
    throw new Error('手填申请函重新打开后未回显申请人')
  }
  await page.getByRole('button', { name: '取消' }).last().click()
  await page.locator('input[multiple]').setInputFiles(attachmentPath)
  await page.getByText('attachment.txt', { exact: true }).waitFor()
  await page.waitForTimeout(3500)
  await page.screenshot({ path: join(RESULTS, 'history-organize.png'), fullPage: true })

  await page.getByRole('button', { name: /开始识别/ }).click()
  await page.locator('.review-stage').waitFor()
  await page.getByText('识别失败', { exact: true }).first().waitFor()
  await page.waitForTimeout(3500)
  await page.screenshot({ path: join(RESULTS, 'history-review.png'), fullPage: true })

  const values = [
    '泰依申〔2025〕12号',
    '测试申请人',
    '2025-03-04',
    '申请公开某项政府信息。',
    '泰公答〔2025〕12号',
    '2025-03-20',
    '予以公开',
  ]
  const fields = page.locator('.field-row')
  for (let index = 0; index < values.length; index += 1) {
    const input = fields.nth(index).locator('input, textarea').first()
    await input.fill(values[index])
    if (index === 2 || index === 5) await input.press('Enter')
    await fields.nth(index).locator('.el-checkbox').click()
  }
  await page.getByRole('button', { name: /生成归档预览/ }).click()
  await page.locator('.archive-stage').waitFor()
  await page.waitForTimeout(3500)
  await page.screenshot({ path: join(RESULTS, 'history-archive-preview.png'), fullPage: true })

  await page.locator('.archive-stage').getByRole('button', { name: /完成归档/ }).click()
  await page.locator('.archive-stage').getByText('已归档', { exact: true }).waitFor()
  const downloadPromise = page.waitForEvent('download')
  await page.locator('.archive-stage').getByRole('button', { name: /下载完整档案/ }).click()
  const download = await downloadPromise
  if (!download.suggestedFilename().endsWith('.zip')) throw new Error('完整档案下载文件名无效')

  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForTimeout(3500)
  await page.screenshot({ path: join(RESULTS, 'history-archive-mobile.png'), fullPage: true })
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  if (overflow > 1) throw new Error(`移动端页面横向溢出 ${overflow}px`)

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.getByRole('button', { name: '返回历史件列表' }).click()
  await page.getByRole('button', { name: '上传历史件' }).click()
  await page.locator('.organize-stage').waitFor()
  if (historicalCaseCount() !== 1) throw new Error('再次仅打开整理页时不应新增草稿')
  await page.getByTestId('manual-application-open').click()
  await page.locator('[data-testid="manual-applicant"] input, input[data-testid="manual-applicant"]').first().fill('手填首次创建测试')
  await page.locator('[data-testid="manual-request-content"] textarea, textarea[data-testid="manual-request-content"]').first().fill('申请公开手填首次创建测试信息。')
  const manualFirstDate = page.getByPlaceholder('选择日期')
  await manualFirstDate.fill('2025-04-01')
  await manualFirstDate.press('Enter')
  await page.getByTestId('manual-application-submit').click()
  await page.getByText('手动填写申请函.docx', { exact: true }).waitFor()
  if (historicalCaseCount() !== 2) throw new Error('首次手填申请函成功后应新增一条草稿')

  if (pageErrors.length) throw new Error(`页面脚本异常：${pageErrors.join('; ')}`)
  console.log('历史件 UI 流程通过：手填申请函 + Word 答复函 + 附件 -> 人工核对 -> 归档下载')
  await context.close()
} finally {
  if (browser) await browser.close()
  if (server && !server.killed) server.kill('SIGTERM')
  if (embeddingServer) await new Promise(resolveClose => embeddingServer.close(resolveClose))
  rmSync(tempRoot, { recursive: true, force: true })
}
