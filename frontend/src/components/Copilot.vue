<script setup>
// 全局泰小助：右下角悬浮球 + 对话面板（对齐 xxgk demo 的全站 Copilot 形态）。
// 优先走真实后端 /api/copilot/chat（RAG + LLM）；后端不可用时降级到内置法规话术，保证离线可演示。
import { ref, nextTick } from 'vue'
import { copilotChat } from '../api/index.js'

const open = ref(false)
const sending = ref(false)
const input = ref('')
const bodyRef = ref(null)
// 消息：{ role:'ai'|'user', html }
const msgs = ref([
  { role: 'ai', html: '你好，我是泰小助 👋 我可以帮你：<br>· 查政府信息公开法规条款<br>· 研判某件申请如何答复<br>· 给出检索与文书建议<br>试试下面的快捷问题 ↓' },
])

const QUICK = [
  { label: '不予公开有哪些情形', q: '“不予公开”有哪些法定情形？' },
  { label: '涉第三方怎么办', q: '第三方信息怎么处理？' },
  { label: '举报类怎么答复', q: '举报类申请怎么答复？' },
  { label: '延期答复规定', q: '延期答复的规定？' },
]

function toggle() {
  open.value = !open.value
  if (open.value) nextTick(scrollBottom)
}

function scrollBottom() {
  const el = bodyRef.value
  if (el) el.scrollTop = el.scrollHeight
}

// HTML 转义用户输入，避免注入
function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
}

// 后端 LLM 纯文本 → 保留换行的安全 HTML
function textToHtml(t) {
  return esc(t).replace(/\n/g, '<br>')
}

// 离线降级话术（搬自 demo copilotReply，保证断网也能答核心法规问题）
function offlineReply(q) {
  if (q.includes('不予公开')) return '「不予公开」法定情形（10 类，《条例》第14-16、32、36、37条）：<br>① 国家秘密　② 商业秘密/个人隐私　③ 三安全一稳定　④ 法律法规禁止公开<br>⑤ 内部事务信息　⑥ 过程性信息　⑦ 行政执法案卷　⑧ 涉及第三方信息<br>⑨ 单行法律另有规定/其他法定查询途径　⑩ 档案信息<br><b style="color:#8A6100">⚠ 定性属高风险，我仅供参考，须经办人员复核担责。</b>'
  if (q.includes('第三方')) return '涉第三方信息处理（《条例》第32条）：<br>应<b>书面征求第三方意见</b>，第三方15个工作日内反馈；<br>逾期未反馈视为同意公开；不同意且理由合理的，可不予公开。<br>我可帮你直接生成「征求第三方意见函」。'
  if (q.includes('举报') || q.includes('信访')) return '举报/信访类：以政府信息公开申请形式进行信访、投诉、举报的，<br>依《条例》第39条<b>不作为政府信息公开申请处理</b>，建议引导走信访渠道。<br>系统在收件判类时会自动识别并提示。'
  if (q.includes('延期')) return '延期答复（《条例》第33条）：<br>一般20个工作日内答复；需延期的<b>经工作机构负责人同意</b>后可再延最长20个工作日，并告知申请人。'
  if (q.includes('主动公开') || q.includes('已公开')) return '若信息已主动公开，依《条例》第36条第(一)项，<br>告知申请人<b>获取的方式和途径</b>即可，无需再提供。系统检索命中公开网站URL会自动建议此口径。'
  return '这个问题建议结合具体申请件研判。你可以在「办件详情」点『开始 AI 检索』，我会跨来源（公开网站/资料共享/法规）给出研判与文书建议。'
}

async function ask(q) {
  if (!q || sending.value) return
  msgs.value.push({ role: 'user', html: esc(q) })
  sending.value = true
  const typingIdx = msgs.value.push({ role: 'ai', typing: true, html: '' }) - 1
  await nextTick(scrollBottom)
  try {
    const res = await copilotChat(q)
    let html = textToHtml(res.reply || '')
    // 附法条引用
    if (res.cites && res.cites.length) {
      const cites = res.cites.map((c) => `${c.law}·${c.article}`).join('　')
      html += `<div class="cop-cite">依据：${esc(cites)}</div>`
    }
    if (!res.live) html += '<div class="cop-cite">（离线知识库应答）</div>'
    msgs.value[typingIdx] = { role: 'ai', html }
  } catch {
    // 后端不可达 → 内置话术兜底
    msgs.value[typingIdx] = { role: 'ai', html: offlineReply(q) }
  } finally {
    sending.value = false
    await nextTick(scrollBottom)
  }
}

function send() {
  const v = input.value.trim()
  if (!v) return
  input.value = ''
  ask(v)
}
</script>

<template>
  <!-- 悬浮球 -->
  <div class="cop-fab" title="泰小助 · AI 辅助" @click="toggle">
    <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z" /></svg>
  </div>

  <!-- 对话面板 -->
  <div class="cop" :class="{ open }">
    <div class="cop-head">
      <div class="av"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z" /></svg></div>
      <div><b>泰小助</b></div>
      <span class="x" @click="toggle">×</span>
    </div>

    <div ref="bodyRef" class="cop-body">
      <div v-for="(m, i) in msgs" :key="i" class="msg" :class="m.role">
        <div v-if="m.role === 'ai'" class="mav"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z" /></svg></div>
        <div class="bubble">
          <span v-if="m.typing" class="typing"><span></span><span></span><span></span></span>
          <span v-else v-html="m.html"></span>
        </div>
      </div>
    </div>

    <div class="cop-quick">
      <button v-for="it in QUICK" :key="it.label" :disabled="sending" @click="ask(it.q)">{{ it.label }}</button>
    </div>

    <div class="cop-input">
      <input v-model="input" placeholder="输入你的问题…" @keydown.enter="send" />
      <button @click="send">发送</button>
    </div>
  </div>
</template>

<style scoped>
.cop-fab {
  position: fixed; right: 24px; bottom: 24px; width: 52px; height: 52px;
  border-radius: var(--r-lg); background: var(--primary);
  box-shadow: 0 4px 12px rgba(20, 40, 80, .18);
  display: flex; align-items: center; justify-content: center;
  cursor: pointer; z-index: 80; transition: .15s;
}
.cop-fab:hover { background: var(--primary-dark); }
.cop-fab svg { width: 24px; height: 24px; color: #fff; }

.cop {
  position: fixed; right: 24px; bottom: 88px; width: 380px;
  max-width: calc(100vw - 48px); height: 540px; max-height: calc(100vh - 130px);
  background: #fff; border-radius: var(--r-lg); box-shadow: var(--shadow-lg);
  z-index: 81; display: none; flex-direction: column; overflow: hidden;
  animation: cop-fade .25s;
}
.cop.open { display: flex; }
@keyframes cop-fade { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }

.cop-head { background: #F4F7FE; color: var(--text); padding: var(--sp-md); display: flex; align-items: center; gap: 10px; border-bottom: 1px solid var(--border); }
.cop-head .av { width: 34px; height: 34px; border-radius: var(--r-base); background: #E9F0FB; color: var(--primary); display: flex; align-items: center; justify-content: center; }
.cop-head .av svg { width: 18px; height: 18px; }
.cop-head b { font-size: 14px; display: block; }
.cop-head .x { margin-left: auto; font-size: 22px; cursor: pointer; color: var(--text-3); line-height: 1; }

.cop-body { flex: 1; overflow-y: auto; padding: var(--sp-md); background: #F7F9FE; }
.msg { margin-bottom: var(--sp-md); display: flex; gap: 8px; max-width: 88%; }
.msg.user { margin-left: auto; flex-direction: row-reverse; }
.msg .bubble { padding: 10px 12px; border-radius: var(--r-md); font-size: 13px; line-height: 1.6; word-break: break-word; }
.msg.ai .bubble { background: #fff; border: 1px solid var(--border); border-top-left-radius: 3px; }
.msg.user .bubble { background: var(--primary); color: #fff; border-top-right-radius: 3px; }
.msg .mav { width: 26px; height: 26px; border-radius: var(--r-base); flex-shrink: 0; display: flex; align-items: center; justify-content: center; background: #E9F0FB; color: var(--primary); }
.msg .mav svg { width: 14px; height: 14px; }
.bubble :deep(.cop-cite) { margin-top: 6px; font-size: 11.5px; color: var(--text-3); border-top: 1px dashed var(--border); padding-top: 5px; }

.cop-quick { padding: var(--sp-sm) var(--sp-md); border-top: 1px solid var(--border); background: #fff; display: flex; gap: 6px; flex-wrap: wrap; }
.cop-quick button { font-size: 12px; border: 1px solid #D8E0FF; color: var(--primary); background: #F5F8FF; padding: 5px 10px; border-radius: var(--r-base); cursor: pointer; transition: .15s; }
.cop-quick button:hover:not(:disabled) { background: var(--primary); color: #fff; }
.cop-quick button:disabled { opacity: .5; cursor: not-allowed; }

.cop-input { display: flex; padding: var(--sp-sm) var(--sp-md); border-top: 1px solid var(--border); gap: 8px; background: #fff; }
.cop-input input { flex: 1; border: 1px solid var(--border); border-radius: var(--r-base); padding: 8px 14px; font-size: 13px; outline: none; }
.cop-input input:focus { border-color: var(--primary); }
.cop-input button { background: var(--primary); color: #fff; border-radius: var(--r-base); padding: 0 16px; font-size: 13px; cursor: pointer; border: none; }

.typing span { display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--text-3); margin: 0 1px; animation: cop-blink 1.2s infinite; }
.typing span:nth-child(2) { animation-delay: .2s; }
.typing span:nth-child(3) { animation-delay: .4s; }
@keyframes cop-blink { 0%, 60%, 100% { opacity: .2; } 30% { opacity: 1; } }
</style>
