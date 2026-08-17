<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getSettings, saveSettings } from '@/api/index.js'

const manualReview = ref(true)
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const s = await getSettings()
    manualReview.value = !!s.manual_review
  } catch (e) {
    ElMessage.error('加载配置失败：' + e.message)
  } finally {
    loading.value = false
  }
}
onMounted(load)

// 单开关即时持久化（后端 upsert，前端乐观更新，失败回滚）
async function save(key, val) {
  try {
    await saveSettings({ [key]: val })
    ElMessage.success('已保存')
  } catch (e) {
    ElMessage.error('保存失败：' + e.message)
    load()   // 回滚到服务端真值
  }
}
</script>

<template>
  <div class="page">

    <el-card shadow="never" class="main-card" v-loading="loading">
      <div class="cfg-row">
        <div class="cfg-txt">
          <b>启用人工复核（AI 研判辅助校验）
            <el-tooltip placement="right" effect="dark">
              <template #content>
                开启：逐条 AI 研判结论下提供人工复核，可确认或调整答复类型。<br>
                关闭：直接采信泰小助 AI 研判结论，不再人工逐条校验（随 AI 精度提升逐步过渡到全 AI 研判）。
              </template>
              <span class="cfg-help">?</span>
            </el-tooltip>
          </b>
        </div>
        <el-switch v-model="manualReview" @change="v => save('manual_review', v)" />
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
.page-head { margin-bottom: var(--sp-lg); }
.page-title { font-size: 20px; font-weight: 600; margin-bottom: var(--sp-xs); }

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }

.cfg-row { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 8px 2px; }
.cfg-txt b { font-size: 14px; font-weight: 600; color: var(--text); display: inline-flex; align-items: center; }
.cfg-help {
  display: inline-flex; align-items: center; justify-content: center;
  width: 15px; height: 15px; margin-left: 7px; border-radius: 50%;
  background: #C3CCD9; color: #fff; font-size: 11px; font-weight: 600; cursor: help;
}
.cfg-help:hover { background: var(--primary); }
.cfg-note {
  margin-top: 18px; padding-top: 14px; border-top: 1px dashed var(--border);
  font-size: 12px; color: var(--text-3); line-height: 1.7;
}
</style>
