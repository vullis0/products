<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  downloadAllCaseAssistLetters,
  downloadCaseAssistLetter,
  getCaseAssistLetters,
  updateCaseAssistLetter,
} from '../api/index.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  caseId: { type: String, default: '' },
  canEdit: { type: Boolean, default: false },
  initialLetters: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const loading = ref(false)
const saving = ref(false)
const downloadingId = ref('')
const downloadingAll = ref(false)
const letters = ref([])
const activeId = ref('')
const dirtyIds = ref(new Set())

const activeLetter = computed(() => (
  letters.value.find((letter) => String(letter.document_id) === String(activeId.value))
  || letters.value[0]
  || null
))
const dirtyCount = computed(() => dirtyIds.value.size)

function cloneLetters(values) {
  return (values || []).map((letter) => ({
    ...letter,
    title: String(letter.title || '协助查询函'),
    body: String(letter.body || ''),
    item_nos: Array.isArray(letter.item_nos) ? [...letter.item_nos] : [],
  }))
}

function useLetters(values) {
  letters.value = cloneLetters(values)
  activeId.value = letters.value[0]?.document_id ?? ''
  dirtyIds.value = new Set()
}

async function loadLetters() {
  if (!props.caseId) return
  const initial = cloneLetters(props.initialLetters)
  if (initial.length && initial.every((letter) => letter.body)) {
    useLetters(initial)
    return
  }
  loading.value = true
  try {
    const result = await getCaseAssistLetters(props.caseId)
    useLetters(result.letters || [])
  } catch (error) {
    ElMessage.error('加载协助查询函失败：' + error.message)
  } finally {
    loading.value = false
  }
}

watch(() => props.modelValue, (visible) => {
  if (visible) loadLetters()
})

function markDirty(letter = activeLetter.value) {
  if (!props.canEdit || !letter) return
  dirtyIds.value = new Set([...dirtyIds.value, letter.document_id])
}

function updateBody(event) {
  if (!activeLetter.value || !props.canEdit) return
  activeLetter.value.body = event.currentTarget.innerHTML
  markDirty(activeLetter.value)
}

async function saveLetters(targets) {
  const pending = targets.filter((letter) => dirtyIds.value.has(letter.document_id))
  if (!pending.length || saving.value) return true
  saving.value = true
  try {
    for (const letter of pending) {
      const saved = await updateCaseAssistLetter(props.caseId, letter.document_id, {
        title: letter.title,
        body: letter.body,
      })
      Object.assign(letter, saved)
      const next = new Set(dirtyIds.value)
      next.delete(letter.document_id)
      dirtyIds.value = next
    }
    ElMessage.success(pending.length > 1 ? `已保存 ${pending.length} 份协助查询函` : '协助查询函已保存')
    emit('saved', cloneLetters(letters.value))
    return true
  } catch (error) {
    ElMessage.error('保存协助查询函失败：' + error.message)
    return false
  } finally {
    saving.value = false
  }
}

function saveCurrent() {
  return activeLetter.value ? saveLetters([activeLetter.value]) : Promise.resolve(true)
}

function saveAll() {
  return saveLetters(letters.value)
}

async function downloadCurrent() {
  const letter = activeLetter.value
  if (!letter || saving.value || downloadingId.value || downloadingAll.value) return
  if (dirtyIds.value.has(letter.document_id) && !(await saveLetters([letter]))) return
  downloadingId.value = String(letter.document_id)
  try {
    await downloadCaseAssistLetter(props.caseId, letter.document_id)
    ElMessage.success('当前协助查询函已下载')
  } catch (error) {
    ElMessage.error('下载协助查询函失败：' + error.message)
  } finally {
    downloadingId.value = ''
  }
}

async function downloadAll() {
  if (!letters.value.length || saving.value || downloadingId.value || downloadingAll.value) return
  if (dirtyCount.value && !(await saveLetters(letters.value))) return
  downloadingAll.value = true
  try {
    await downloadAllCaseAssistLetters(props.caseId)
    ElMessage.success(`已打包下载 ${letters.value.length} 份协助查询函`)
  } catch (error) {
    ElMessage.error('打包下载协助查询函失败：' + error.message)
  } finally {
    downloadingAll.value = false
  }
}

async function confirmDiscard() {
  if (!dirtyCount.value) return true
  try {
    await ElMessageBox.confirm('尚有未保存的函件修改，确认放弃并关闭？', '未保存的修改', {
      type: 'warning',
      confirmButtonText: '放弃修改',
      cancelButtonText: '继续编辑',
    })
    return true
  } catch {
    return false
  }
}

async function closeDialog() {
  if (await confirmDiscard()) emit('update:modelValue', false)
}

async function beforeClose(done) {
  if (await confirmDiscard()) done()
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="协助查询函"
    width="min(1120px, calc(100vw - 24px))"
    top="4vh"
    class="assist-letter-dialog"
    :before-close="beforeClose"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="assist-letter-shell">
      <template v-if="letters.length">
        <div class="assist-letter-summary">
          <div>
            <strong>本件共 {{ letters.length }} 份协助查询函</strong>
            <span>按协助单位组合分别生成，同一组单位涉及的诉求已合并。</span>
          </div>
          <div class="assist-letter-summary-actions">
            <el-tag v-if="dirtyCount" type="warning" effect="plain">{{ dirtyCount }} 份未保存</el-tag>
            <el-button
              size="small"
              plain
              :loading="downloadingAll"
              :disabled="saving || !!downloadingId"
              @click="downloadAll"
            >
              <el-icon><Files /></el-icon>全部下载
            </el-button>
          </div>
        </div>

        <el-tabs v-model="activeId" class="assist-letter-tabs">
          <el-tab-pane
            v-for="(letter, index) in letters"
            :key="letter.document_id"
            :name="letter.document_id"
          >
            <template #label>
              <span class="assist-letter-tab-label">
                函件{{ index + 1 }} · {{ letter.target_name || letter.title }}
                <i v-if="dirtyIds.has(letter.document_id)"></i>
              </span>
            </template>
          </el-tab-pane>
        </el-tabs>

        <div v-if="activeLetter" class="assist-letter-content">
          <aside class="assist-letter-meta">
            <div class="assist-meta-row">
              <span>协助单位</span>
              <b>{{ activeLetter.target_name || '未记录' }}</b>
            </div>
            <div class="assist-meta-row">
              <span>对应诉求</span>
              <b>{{ activeLetter.item_nos.length ? activeLetter.item_nos.map((no) => `第${no}项`).join('、') : '历史函件未记录' }}</b>
            </div>
            <div class="assist-meta-row">
              <span>函件状态</span>
              <el-tag type="warning" effect="plain" size="small">{{ activeLetter.status || '已生成' }}</el-tag>
            </div>
            <div class="assist-meta-row">
              <span>生成时间</span>
              <b>{{ activeLetter.created_at || '—' }}</b>
            </div>
            <div class="assist-meta-row">
              <span>最后修改</span>
              <b>{{ activeLetter.updated_at || activeLetter.created_at || '—' }}</b>
            </div>
            <div class="assist-meta-row">
              <span>修改人</span>
              <b>{{ activeLetter.editor || '—' }}</b>
            </div>
          </aside>

          <main class="assist-letter-editor">
            <label class="assist-letter-title-label" for="assist-letter-title">函件名称</label>
            <el-input
              id="assist-letter-title"
              v-model="activeLetter.title"
              :readonly="!canEdit"
              maxlength="200"
              @input="markDirty(activeLetter)"
            />
            <div class="assist-letter-editor-head">
              <span>函件正文</span>
              <div class="assist-letter-editor-actions">
                <span v-if="canEdit">可直接点击正文修改</span>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="String(downloadingId) === String(activeLetter.document_id)"
                  :disabled="saving || downloadingAll"
                  @click="downloadCurrent"
                >
                  <el-icon><Download /></el-icon>下载当前
                </el-button>
              </div>
            </div>
            <div
              :key="activeLetter.document_id"
              class="assist-letter-paper"
              :class="{ 'is-editable': canEdit }"
              :contenteditable="canEdit"
              :spellcheck="false"
              @input="updateBody"
              v-html="activeLetter.body"
            ></div>
          </main>
        </div>
      </template>
      <el-empty v-else-if="!loading" description="本件尚未生成协助查询函" />
    </div>

    <template #footer>
      <el-button @click="closeDialog">关闭</el-button>
      <template v-if="canEdit && letters.length">
        <el-button :disabled="!activeLetter || !dirtyIds.has(activeLetter.document_id)" :loading="saving" @click="saveCurrent">保存当前</el-button>
        <el-button type="primary" :disabled="!dirtyCount" :loading="saving" @click="saveAll">保存全部修改</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<style scoped>
:global(.assist-letter-dialog) { display: flex; flex-direction: column; max-height: calc(100vh - 32px); margin-top: 16px !important; margin-bottom: 16px; }
:global(.assist-letter-dialog .el-dialog__body) { min-height: 0; overflow: auto; }
:global(.assist-letter-dialog .el-dialog__footer) { flex: 0 0 auto; }
.assist-letter-shell { min-height: 460px; }
.assist-letter-summary { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 0 0 14px; }
.assist-letter-summary > div { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.assist-letter-summary > .assist-letter-summary-actions { flex-direction: row; align-items: center; flex: 0 0 auto; gap: 10px; }
.assist-letter-summary strong { font-size: 15px; color: var(--text, #1f2937); }
.assist-letter-summary span { font-size: 12.5px; color: var(--text-3, #8a94a6); }
.assist-letter-tabs { margin-bottom: 14px; }
.assist-letter-tab-label { display: inline-flex; align-items: center; gap: 7px; max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.assist-letter-tab-label i { width: 7px; height: 7px; border-radius: 50%; background: #e6a23c; flex: 0 0 auto; }
.assist-letter-content { display: grid; grid-template-columns: 210px minmax(0, 1fr); gap: 20px; align-items: start; }
.assist-letter-meta { border-right: 1px solid #e5e9f0; padding-right: 18px; }
.assist-meta-row { display: flex; flex-direction: column; gap: 5px; padding: 10px 0; border-bottom: 1px solid #eef1f5; }
.assist-meta-row span { font-size: 12px; color: #8a94a6; }
.assist-meta-row b { font-size: 13px; line-height: 1.5; color: #303846; overflow-wrap: anywhere; }
.assist-letter-editor { min-width: 0; }
.assist-letter-title-label { display: block; margin-bottom: 6px; font-size: 12px; color: #667085; }
.assist-letter-editor-head { display: flex; justify-content: space-between; gap: 12px; margin: 15px 0 8px; font-size: 12px; color: #667085; }
.assist-letter-editor-actions { display: flex; align-items: center; justify-content: flex-end; gap: 10px; }
.assist-letter-editor-actions > span { color: #2f66ff; }
.assist-letter-paper { min-height: 430px; max-height: 56vh; overflow: auto; padding: 36px 48px; border: 1px solid #dfe4ec; background: #fff; color: #1f2937; font-family: SimSun, STSong, serif; font-size: 16px; line-height: 1.95; outline: none; }
.assist-letter-paper.is-editable:focus { border-color: #2f66ff; box-shadow: 0 0 0 2px rgba(47, 102, 255, .1); }
.assist-letter-paper :deep(.assist-query-title) { margin: 0 0 18px; text-align: center; font-size: 26px; }
.assist-letter-paper :deep(.assist-query-number) { margin: 0; text-align: right; }
.assist-letter-paper :deep(.assist-query-recipient) { margin: 0; }
.assist-letter-paper :deep(.assist-query-paragraph) { margin: 0; text-indent: 2em; }
.assist-letter-paper :deep(.assist-query-item) { display: inline; }
.assist-letter-paper :deep(.assist-query-signature) { margin-top: 36px; text-align: right; }
.assist-letter-paper :deep(.assist-query-signature p) { margin: 3px 0; }
@media (max-width: 760px) {
  :global(.assist-letter-dialog .el-dialog__header) { padding-bottom: 10px; }
  :global(.assist-letter-dialog .el-dialog__body) { padding: 10px 16px; }
  :global(.assist-letter-dialog .el-dialog__footer) { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; padding: 10px 16px 14px; }
  :global(.assist-letter-dialog .el-dialog__footer .el-button) { margin-left: 0; }
  .assist-letter-shell { min-height: 0; }
  .assist-letter-summary { align-items: flex-start; }
  .assist-letter-summary > .assist-letter-summary-actions { flex-wrap: wrap; justify-content: flex-end; }
  .assist-letter-content { grid-template-columns: 1fr; }
  .assist-letter-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; border-right: 0; border-bottom: 1px solid #e5e9f0; padding: 0 0 12px; }
  .assist-letter-paper { padding: 24px 18px; font-size: 14px; }
}
</style>
