<script setup>
// 查看申请原件：支持详情页右侧直接预览，也保留放大后的原件/录入信息比对。
import { ref, watch, onBeforeUnmount } from 'vue'
import { caseOriginalUrl } from '../api/index.js'

const props = defineProps({
  inline: { type: Boolean, default: false },
  caseData: { type: Object, default: null },
})

const visible = ref(false)
const c = ref({})
const origUrl = ref('')       // 真实原件 blob URL
const origType = ref('')      // mime：image/*、application/pdf 或 Word 预览 HTML
const origLoading = ref(false)
const sourceLocation = ref(null)
let loadSeq = 0

function revoke() {
  if (origUrl.value) { URL.revokeObjectURL(origUrl.value); origUrl.value = ''; origType.value = '' }
}

async function loadOriginal(row, location = null) {
  const seq = ++loadSeq
  c.value = row || {}
  sourceLocation.value = location
  revoke()
  origLoading.value = false
  // 有上传原件引用才去拉真件（orig_file 由收件保存、随 get_case 返回）
  if (c.value.orig_file || c.value.origFile) {
    origLoading.value = true
    try {
      const r = await caseOriginalUrl(c.value.id)
      if (seq !== loadSeq) {
        if (r?.url) URL.revokeObjectURL(r.url)
        return
      }
      if (r?.url) { origUrl.value = r.url; origType.value = r.type || '' }
    } catch { /* 拉取失败 → 回退电子版 */ }
    finally { if (seq === loadSeq) origLoading.value = false }
  }
}
async function open(row, location = null) {
  visible.value = true
  await loadOriginal(row, location)
}
function onClose() {
  if (!props.inline) revoke()
}
watch(() => props.caseData, (row) => {
  if (props.inline) c.value = row || {}
}, { immediate: true })
watch([
  () => props.inline,
  () => props.caseData?.id,
  () => props.caseData?.orig_file || props.caseData?.origFile,
], () => {
  if (props.inline && props.caseData?.id) loadOriginal(props.caseData)
}, { immediate: true })
onBeforeUnmount(() => { loadSeq += 1; revoke() })
defineExpose({ open })

const dash = (v) => (v == null || v === '' ? '—' : v)
</script>

<template>
  <div class="ao-root">
    <section v-if="inline" class="ao-inline" aria-label="申请原件预览">
      <div class="ao-inline-head">
        <div>
          <b>申请原件</b>
          <span class="ao-inline-status">{{ origUrl ? '上传件' : '电子申请表' }}</span>
        </div>
        <el-tooltip content="放大查看并与录入信息比对" placement="top">
          <el-button circle plain size="small" aria-label="放大查看申请原件" @click="visible = true">
            <el-icon><FullScreen /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
      <div class="ao-inline-body">
        <div v-if="origLoading" class="orig-loading">正在加载申请原件…</div>
        <div v-else-if="origUrl" class="orig-real ao-inline-real">
          <img v-if="origType.startsWith('image')" :src="origUrl" alt="申请原件" class="orig-img" @click="visible = true" />
          <iframe v-else :src="origUrl" :sandbox="origType.startsWith('text/html') ? '' : null" class="orig-pdf" title="申请原件"></iframe>
          <div class="orig-real-tag">用户上传原件</div>
        </div>
        <div v-else class="ao-sheet">
          <div class="ao-sheet-title">政府信息公开申请表</div>
          <div class="ao-sheet-row"><span>申请人</span><b>{{ dash(c.applicant) }}</b></div>
          <div class="ao-sheet-row"><span>证件号码</span><b>{{ dash(c.idcard) }}</b></div>
          <div class="ao-sheet-row"><span>联系电话</span><b>{{ dash(c.phoneFull || c.phone) }}</b></div>
          <div class="ao-sheet-row"><span>申请日期</span><b>{{ dash(c.date) }}</b></div>
          <div class="ao-sheet-label">申请内容</div>
          <div class="ao-sheet-content">{{ dash(c.content) }}</div>
          <div class="ao-sheet-sign">申请人（签名）：{{ dash(c.applicant) }}</div>
          <div class="ao-sheet-note">原件未留存 · 依据电子申请信息生成</div>
        </div>
      </div>
    </section>

    <el-dialog v-model="visible" width="min(880px, calc(100vw - 32px))" :show-close="true" append-to-body class="ao-dialog" @closed="onClose">
    <template #header>
      <div class="ao-title">
        <b>申请原件比对 · {{ c.applicant }}</b>
        <el-tag v-if="sourceLocation?.page_no" size="small" effect="plain">
          第 {{ sourceLocation.page_no }} 页 · 字符 {{ sourceLocation.span_start ?? '-' }}–{{ sourceLocation.span_end ?? '-' }}
        </el-tag>
      </div>
    </template>

    <div class="ao-body">
      <!-- 左：真实上传原件（图片/PDF/Word 预览），无则回退电子重构版 -->
      <div class="ao-left">
        <div v-if="origLoading" class="orig-loading">正在加载申请原件…</div>
        <div v-else-if="origUrl" class="orig-real">
          <img v-if="origType.startsWith('image')" :src="origUrl" alt="申请原件" class="orig-img" />
          <iframe v-else :src="origUrl" :sandbox="origType.startsWith('text/html') ? '' : null" class="orig-pdf" title="申请原件"></iframe>
          <div class="orig-real-tag">用户上传原件</div>
        </div>
        <div v-else class="orig-scan">
          <div class="os-title">政府信息公开申请表</div>
          <table class="orig-form">
            <tbody>
              <tr><td class="lb">申请人</td><td>{{ dash(c.applicant) }}</td><td class="lb">类型</td><td>{{ dash(c.type) }}</td></tr>
              <tr><td class="lb">证件号码</td><td>{{ dash(c.idcard) }}</td><td class="lb">联系电话</td><td>{{ dash(c.phoneFull || c.phone) }}</td></tr>
              <tr><td class="lb">申请渠道</td><td>{{ dash(c.channel) }}</td><td class="lb">收到日期</td><td>{{ dash(c.date) }}</td></tr>
              <tr><td class="lb">申请内容</td><td colspan="3" style="line-height:1.9">{{ dash(c.content) }}</td></tr>
              <tr><td class="lb">用途</td><td colspan="3">{{ dash(c.purpose) }}</td></tr>
              <tr><td class="lb">获取/答复</td><td colspan="3">{{ dash(c.getWay) }} · {{ dash(c.replyWay) }}</td></tr>
            </tbody>
          </table>
          <div class="orig-seal">
            <div class="sign">申请人（签名）：{{ c.applicant }}　　{{ c.date }}</div>
            <div class="seal">泰顺县<br />受理专用章</div>
          </div>
        </div>
      </div>

      <!-- 右：电子录入信息核对 -->
      <div class="ao-right">
        <div class="ki-card">
          <div class="ki-head">电子录入信息</div>
          <div class="ki-row"><span class="ki-k">申请人/单位</span><span class="ki-v">{{ dash(c.applicant) }}（{{ dash(c.type) }}）</span></div>
          <div class="ki-row"><span class="ki-k">证件/代码</span><span class="ki-v">{{ dash(c.idcard) }}</span></div>
          <div class="ki-row"><span class="ki-k">联系电话</span><span class="ki-v">{{ dash(c.phoneFull || c.phone) }}</span></div>
          <div class="ki-row"><span class="ki-k">申请渠道</span><span class="ki-v">{{ dash(c.channel) }}</span></div>
          <div class="ki-row"><span class="ki-k">收到日期</span><span class="ki-v">{{ dash(c.date) }}</span></div>
          <div class="ki-row"><span class="ki-k">业务类型</span><span class="ki-v">{{ dash(c.bizType) }}</span></div>
          <div class="ki-row"><span class="ki-k">获取方式</span><span class="ki-v">{{ dash(c.getWay) }}</span></div>
          <div class="ki-row"><span class="ki-k">答复方式</span><span class="ki-v">{{ dash(c.replyWay) }}</span></div>
          <div class="ki-content-lb">申请内容</div>
          <div class="ki-content">{{ dash(c.content) }}</div>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.ao-body { display: flex; gap: 18px; }
.ao-title { display: flex; align-items: center; gap: 10px; }
.ao-left { flex: 1.2; }
.ao-right { flex: 1; }

/* 详情页内嵌预览：右栏与申请信息顶部对齐，真实原件和电子申请表共用同一稳定画布。 */
.ao-root { min-width: 0; }
.ao-inline { display: flex; flex-direction: column; height: 100%; min-height: 460px; overflow: hidden; border: 1px solid var(--border); border-radius: var(--r-md); background: #fff; }
.ao-inline-head { display: flex; align-items: center; justify-content: space-between; min-height: 50px; padding: 0 14px; border-bottom: 1px solid var(--border); color: var(--text); font-size: 14px; }
.ao-inline-head > div { display: flex; align-items: center; min-width: 0; gap: 8px; }
.ao-inline-status { padding: 2px 7px; border-radius: 3px; background: #EEF3FC; color: var(--primary); font-size: 11px; white-space: nowrap; }
.ao-inline-body { display: flex; min-height: 0; flex: 1; padding: 12px; background: #F5F7FA; }
.ao-inline-body > * { width: 100%; }
.ao-inline-real { display: flex; min-height: 420px; align-items: center; justify-content: center; box-shadow: none; }
.ao-inline-real .orig-img { width: 100%; height: 100%; max-height: 620px; cursor: zoom-in; }
.ao-inline-real .orig-pdf { height: 100%; min-height: 520px; }
.ao-sheet { display: flex; flex-direction: column; min-height: 420px; padding: 22px 18px 18px; border: 1px solid #D8DEE8; border-radius: 4px; background: #FCFBF6; color: #29313D; font-family: "SimSun", "宋体", serif; box-shadow: 0 1px 6px rgba(20, 40, 80, .08); }
.ao-sheet-title { margin-bottom: 20px; text-align: center; font-family: "SimHei", "黑体", sans-serif; font-size: 16px; font-weight: 700; }
.ao-sheet-row { display: grid; grid-template-columns: 68px minmax(0, 1fr); gap: 8px; padding: 7px 0; border-bottom: 1px solid #D9DEE6; font-size: 12px; line-height: 1.5; }
.ao-sheet-row span, .ao-sheet-label { color: #606A78; }
.ao-sheet-row b { min-width: 0; overflow-wrap: anywhere; font-weight: 400; }
.ao-sheet-label { margin-top: 14px; font-size: 12px; }
.ao-sheet-content { max-height: 210px; margin-top: 6px; overflow-y: auto; padding: 9px; border: 1px solid #CCD3DE; line-height: 1.7; font-size: 12px; white-space: pre-wrap; }
.ao-sheet-sign { margin-top: auto; padding-top: 18px; text-align: right; font-size: 12px; }
.ao-sheet-note { margin-top: 12px; color: #8A929E; text-align: center; font-family: sans-serif; font-size: 10.5px; }

/* 真实上传原件展示 */
.orig-loading { padding: 40px 0; text-align: center; color: var(--text-3); font-size: 13px; }
.orig-real { position: relative; border: 1px solid #D8DEE8; border-radius: 4px; overflow: hidden; background: #F4F6FA; box-shadow: 0 1px 8px rgba(20, 40, 80, .10); }
.orig-real .orig-img { display: block; width: 100%; height: auto; max-height: 560px; object-fit: contain; }
.orig-real .orig-pdf { display: block; width: 100%; height: 560px; border: 0; }
.orig-real .orig-real-tag { position: absolute; top: 8px; left: 8px; background: rgba(31, 39, 51, .72); color: #fff; font-size: 11px; padding: 2px 8px; border-radius: 3px; }

.orig-scan { background: #FCFBF6; border: 1px solid #D8DEE8; border-radius: 4px; padding: 22px 24px; font-family: "SimSun", "宋体", serif; color: #1F2733; box-shadow: 0 1px 8px rgba(20, 40, 80, .10); }
.orig-scan .os-title { text-align: center; font-family: "SimHei", "黑体", sans-serif; font-size: 17px; font-weight: 700; letter-spacing: 2px; margin-bottom: 16px; }
.orig-form { border-collapse: collapse; width: 100%; font-size: 13px; }
.orig-form td { border: 1px solid #9AA7B8; padding: 8px 10px; line-height: 1.7; vertical-align: top; }
.orig-form td.lb { background: #EEF1F5; width: 78px; color: #333; text-align: center; font-weight: 500; white-space: nowrap; }
.orig-seal { margin-top: 16px; text-align: right; }
.orig-seal .sign { font-size: 13px; }
.orig-seal .seal { display: inline-block; margin-top: 6px; color: #C0272D; border: 2px solid #C0272D; border-radius: 50%; width: 72px; height: 72px; font-size: 11px; line-height: 1.3; text-align: center; transform: rotate(-11deg); opacity: .75; padding-top: 18px; font-family: "SimHei", "黑体", sans-serif; }

.ki-card { background: var(--bg, #F7F9FE); border: 1px solid var(--border); border-radius: var(--r-md); padding: 16px; }
.ki-head { font-size: 14px; font-weight: 600; color: var(--text); margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid var(--border); }
.ki-row { display: flex; font-size: 13px; padding: 5px 0; }
.ki-row .ki-k { width: 88px; color: var(--text-3); flex-shrink: 0; }
.ki-row .ki-v { color: var(--text); flex: 1; }
.ki-content-lb { font-size: 12px; color: var(--text-3); margin: 10px 0 4px; }
.ki-content { font-size: 13px; color: var(--text); line-height: 1.7; background: #fff; border: 1px solid var(--border); border-radius: var(--r-base); padding: 10px; }

@media (max-width: 720px) {
  .ao-body { flex-direction: column; }
  .ao-inline { min-height: 420px; }
  .ao-inline-real, .ao-sheet { min-height: 360px; }
}
</style>
