<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadDocument, getResponseDocument } from '../api/index.js'
import { mergeItemResponseParagraphs } from '../utils/documentBody.js'
import { decorateDocumentPreviewLink, openDocumentPreviewLink } from '../utils/documentLinks.js'
import { confirmReplyDownload } from '../utils/replyDownload.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  caseId: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})
const loading = ref(false)
const downloading = ref(false)
const documentData = ref(null)
const canDownload = computed(() => documentData.value?.status === '定稿')

const previewBody = computed(() => mergeItemResponseParagraphs(documentData.value?.body))

async function load() {
  if (!props.caseId) return
  loading.value = true
  documentData.value = null
  try {
    documentData.value = await getResponseDocument(props.caseId)
  } catch (error) {
    ElMessage.error('加载答复函失败：' + (error.message || '请重试'))
    visible.value = false
  } finally {
    loading.value = false
  }
}

async function download() {
  if (!canDownload.value || downloading.value) return
  if (!(await confirmReplyDownload())) return
  downloading.value = true
  try {
    await downloadDocument(props.caseId)
    ElMessage.success('答复函已下载')
  } catch (error) {
    ElMessage.error('下载失败：' + (error.message || '请重试'))
  } finally {
    downloading.value = false
  }
}

watch(() => [props.modelValue, props.caseId], ([open]) => {
  if (open) load()
})
</script>

<template>
  <el-dialog v-model="visible" title="查看答复函" width="min(880px, calc(100vw - 24px))" top="5vh">
    <div v-loading="loading" class="response-document-shell">
      <template v-if="documentData">
        <div class="document-meta">
          <span>{{ documentData.title || '答复函' }}</span>
          <el-tag :type="canDownload ? 'success' : 'info'" size="small" effect="plain">
            {{ documentData.status || '草稿' }}
          </el-tag>
          <span v-if="documentData.version" class="version">版本 {{ documentData.version }}</span>
        </div>
        <article class="document-paper">
          <h2>{{ documentData.title || '答复函' }}</h2>
          <div
            class="document-body"
            @click="openDocumentPreviewLink"
            @pointerover="decorateDocumentPreviewLink"
            v-html="previewBody"
          ></div>
        </article>
        <div v-if="documentData.attach?.length" class="attachments">
          <b>随函附件</b>
          <div v-for="(item, index) in documentData.attach" :key="item" class="attachment-row">
            <el-icon><Paperclip /></el-icon>
            <span>附件{{ index + 1 }}. {{ item }}</span>
          </div>
        </div>
      </template>
    </div>
    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
      <el-button v-if="canDownload" type="primary" :loading="downloading" @click="download">
        <el-icon><Download /></el-icon> 下载答复函
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.response-document-shell { min-height: 320px; }
.document-meta { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; color: var(--text-2); }
.document-meta > span:first-child { color: var(--text); font-weight: 600; }
.version { color: var(--text-3); font-size: 12px; }
.document-paper { min-height: 480px; padding: 34px 42px; border: 1px solid var(--border); border-radius: 6px; background: #fff; color: #1f2733; font-family: "SimSun", "宋体", serif; }
.document-paper h2 { margin: 0 0 26px; text-align: center; font-size: 24px; letter-spacing: 0; }
.document-body { white-space: pre-wrap; font-size: 15px; line-height: 2; }
.document-body :deep(.letter-number) { text-align: right; }
.document-body :deep(.letter-recipient) { text-indent: 0; }
.document-body :deep(.letter-intro),
.document-body :deep(.letter-item-heading),
.document-body :deep(.letter-paragraph),
.document-body :deep(.letter-remedy) { text-indent: 2em; }
.document-body :deep(.letter-signature) { margin-top: 26px; text-align: right; }
.document-body :deep(a[href]) { color: #1d5fd1; overflow-wrap: anywhere; text-decoration: underline; text-underline-offset: 3px; }
.attachments { margin-top: 14px; padding: 14px 16px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg); }
.attachment-row { display: flex; align-items: center; gap: 8px; margin-top: 8px; color: var(--text-2); }
@media (max-width: 720px) {
  .document-paper { min-height: 0; padding: 24px 18px; }
}
</style>
