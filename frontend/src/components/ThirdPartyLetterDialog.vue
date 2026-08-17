<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  downloadCaseThirdPartyLetter,
  getCaseThirdPartyLetter,
  getCaseThirdPartyLetterDraft,
  transferCaseToExternalFeedback,
  updateCaseThirdPartyLetter,
} from '../api/index.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  caseId: { type: String, default: '' },
  canEdit: { type: Boolean, default: false },
  draftMode: { type: Boolean, default: false },
  initialLetter: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved', 'generated'])

const loading = ref(false)
const saving = ref(false)
const generating = ref(false)
const downloading = ref(false)
const dirty = ref(false)
const letter = ref(null)
const recipientVisible = ref(false)
const recipientName = ref('')
const recipientType = ref('个人')

const generated = computed(() => Number(letter.value?.document_id || 0) > 0)

function cloneLetter(value) {
  if (!value) return null
  return {
    ...value,
    title: String(value.title || '征求第三方意见函'),
    body: String(value.body || ''),
    item_nos: Array.isArray(value.item_nos) ? [...value.item_nos] : [],
  }
}

async function loadLetter() {
  if (!props.caseId) return
  const initial = cloneLetter(props.initialLetter)
  if (initial?.body && (!props.draftMode || initial.document_id)) {
    letter.value = initial
    dirty.value = false
    return
  }
  loading.value = true
  try {
    const result = props.draftMode
      ? await getCaseThirdPartyLetterDraft(props.caseId)
      : await getCaseThirdPartyLetter(props.caseId)
    letter.value = cloneLetter(result)
    dirty.value = false
  } catch (error) {
    ElMessage.error('加载征求第三方意见函失败：' + error.message)
    emit('update:modelValue', false)
  } finally {
    loading.value = false
  }
}

watch(() => props.modelValue, (visible) => {
  if (visible) loadLetter()
})

function updateBody(event) {
  if (!letter.value || !props.canEdit) return
  letter.value.body = event.currentTarget.innerHTML
  dirty.value = true
}

async function saveLetter() {
  if (!generated.value || !dirty.value || saving.value) return true
  saving.value = true
  try {
    const saved = await updateCaseThirdPartyLetter(
      props.caseId,
      letter.value.document_id,
      { body: letter.value.body },
    )
    letter.value = cloneLetter(saved)
    dirty.value = false
    ElMessage.success('征求第三方意见函已保存')
    emit('saved', cloneLetter(saved))
    return true
  } catch (error) {
    ElMessage.error('保存征求第三方意见函失败：' + error.message)
    return false
  } finally {
    saving.value = false
  }
}

function openRecipientDialog() {
  if (!letter.value?.body || generating.value) return
  recipientName.value = ''
  recipientType.value = '个人'
  recipientVisible.value = true
}

async function generateAndSuspend() {
  const name = recipientName.value.trim()
  if (!name) {
    ElMessage.warning('请填写第三方姓名或单位名称')
    return
  }
  generating.value = true
  try {
    const result = await transferCaseToExternalFeedback(props.caseId, {
      third_party_name: name,
      third_party_type: recipientType.value,
      third_party_body: letter.value.body,
    })
    letter.value = cloneLetter(result.third_party_letter)
    dirty.value = false
    recipientVisible.value = false
    ElMessage.success('征求第三方意见函已生成，本件已挂起待反馈')
    emit('generated', result)
  } catch (error) {
    ElMessage.error('生成征求第三方意见函失败：' + error.message)
  } finally {
    generating.value = false
  }
}

async function downloadLetter() {
  if (!generated.value || saving.value || downloading.value) return
  if (dirty.value && !(await saveLetter())) return
  downloading.value = true
  try {
    await downloadCaseThirdPartyLetter(props.caseId, letter.value.document_id)
    ElMessage.success('征求第三方意见函已下载')
  } catch (error) {
    ElMessage.error('下载征求第三方意见函失败：' + error.message)
  } finally {
    downloading.value = false
  }
}

async function confirmDiscard() {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('函件正文还有未保存的修改，确认放弃并关闭？', '未保存的修改', {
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
    title="征求第三方意见函"
    width="min(1040px, calc(100vw - 24px))"
    top="4vh"
    class="third-party-letter-dialog"
    :before-close="beforeClose"
    :close-on-click-modal="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="third-party-shell">
      <template v-if="letter">
        <aside class="third-party-meta">
          <div class="third-party-meta-row">
            <span>函件状态</span>
            <el-tag :type="generated ? 'warning' : 'info'" effect="plain" size="small">
              {{ generated ? (letter.status || '已生成') : '待生成' }}
            </el-tag>
          </div>
          <div v-if="generated" class="third-party-meta-row">
            <span>第三方</span>
            <b>{{ letter.recipient_name || '未记录' }}</b>
          </div>
          <div v-if="generated" class="third-party-meta-row">
            <span>第三方类型</span>
            <b>{{ letter.recipient_type || '未记录' }}</b>
          </div>
          <div class="third-party-meta-row">
            <span>申请事项</span>
            <b>{{ letter.item_nos.length ? letter.item_nos.map((no) => `第${no}项`).join('、') : '全部申请事项' }}</b>
          </div>
          <div v-if="generated" class="third-party-meta-row">
            <span>最后修改</span>
            <b>{{ letter.updated_at || letter.created_at || '—' }}</b>
          </div>
          <div v-if="generated" class="third-party-meta-row">
            <span>修改人</span>
            <b>{{ letter.editor || '—' }}</b>
          </div>
        </aside>

        <main class="third-party-editor">
          <div class="third-party-editor-head">
            <span>函件正文</span>
            <div>
              <el-tag v-if="dirty" type="warning" effect="plain" size="small">未保存</el-tag>
              <el-button
                v-if="generated"
                size="small"
                type="primary"
                plain
                :loading="downloading"
                :disabled="saving"
                @click="downloadLetter"
              >
                <el-icon><Download /></el-icon>下载 Word
              </el-button>
            </div>
          </div>
          <div
            class="third-party-paper"
            :class="{ 'is-editable': canEdit }"
            :contenteditable="canEdit"
            :spellcheck="false"
            @input="updateBody"
            v-html="letter.body"
          ></div>
        </main>
      </template>
    </div>

    <template #footer>
      <el-button @click="closeDialog">关闭</el-button>
      <el-button
        v-if="generated && canEdit"
        :disabled="!dirty"
        :loading="saving"
        @click="saveLetter"
      >保存修改</el-button>
      <el-button
        v-else-if="!generated && canEdit"
        type="primary"
        :loading="generating"
        @click="openRecipientDialog"
      >生成并挂起</el-button>
    </template>
  </el-dialog>

  <el-dialog
    v-model="recipientVisible"
    title="填写第三方信息"
    width="min(480px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="false"
  >
    <el-form label-position="top">
      <el-form-item label="第三方类型" required>
        <el-radio-group v-model="recipientType">
          <el-radio-button value="个人">个人</el-radio-button>
          <el-radio-button value="单位">单位</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item :label="recipientType === '个人' ? '第三方姓名' : '第三方单位名称'" required>
        <el-input
          v-model="recipientName"
          maxlength="200"
          :placeholder="recipientType === '个人' ? '请输入第三方姓名' : '请输入第三方单位全称'"
          @keyup.enter="generateAndSuspend"
        />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="recipientVisible = false">取消</el-button>
      <el-button type="primary" :loading="generating" @click="generateAndSuspend">确认生成</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
:global(.third-party-letter-dialog) { display: flex; flex-direction: column; max-height: calc(100vh - 32px); margin-top: 16px !important; margin-bottom: 16px; }
:global(.third-party-letter-dialog .el-dialog__body) { min-height: 0; overflow: auto; }
.third-party-shell { min-height: 520px; display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 20px; }
.third-party-meta { border-right: 1px solid #e5e9f0; padding-right: 18px; }
.third-party-meta-row { display: flex; flex-direction: column; gap: 5px; padding: 10px 0; border-bottom: 1px solid #eef1f5; }
.third-party-meta-row span { font-size: 12px; color: #8a94a6; }
.third-party-meta-row b { font-size: 13px; line-height: 1.5; color: #303846; overflow-wrap: anywhere; }
.third-party-editor { min-width: 0; }
.third-party-editor-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; font-size: 12px; color: #667085; }
.third-party-editor-head > div { display: flex; align-items: center; gap: 10px; }
.third-party-paper { min-height: 470px; max-height: 65vh; overflow: auto; padding: 36px 48px; border: 1px solid #dfe4ec; background: #fff; color: #1f2937; font-family: SimSun, STSong, serif; font-size: 16px; line-height: 1.95; outline: none; }
.third-party-paper.is-editable:focus { border-color: #2f66ff; box-shadow: 0 0 0 2px rgba(47, 102, 255, .1); }
.third-party-paper :deep(.third-party-title) { margin: 0 0 18px; text-align: center; font-size: 26px; }
.third-party-paper :deep(.third-party-number) { margin: 0; text-align: right; }
.third-party-paper :deep(.third-party-recipient) { margin: 0; }
.third-party-paper :deep(.third-party-paragraph) { margin: 0; text-indent: 2em; }
.third-party-paper :deep(.third-party-signature) { margin-top: 36px; text-align: right; }
.third-party-paper :deep(.third-party-signature p) { margin: 3px 0; }
@media (max-width: 760px) {
  :global(.third-party-letter-dialog .el-dialog__body) { padding: 10px 16px; }
  .third-party-shell { min-height: 0; grid-template-columns: 1fr; }
  .third-party-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; border-right: 0; border-bottom: 1px solid #e5e9f0; padding: 0 0 12px; }
  .third-party-paper { padding: 24px 18px; font-size: 14px; }
}
</style>
