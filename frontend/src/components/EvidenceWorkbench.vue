<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  adoptItemEvidence,
  getItemSearchRuns,
  removeItemEvidence,
  runItemSearch,
  saveItemSearchQuery,
} from '../api/index.js'

const props = defineProps({
  caseId: { type: String, required: true },
  item: { type: Object, default: null },
  canHandle: { type: Boolean, default: true },
})
const emit = defineEmits(['item-updated', 'reload'])

const FIELD_NAMES = [
  'exact_phrases', 'document_names', 'subjects', 'agencies', 'locations',
  'time_ranges', 'document_numbers', 'synonyms', 'negative_terms', 'query_variants',
]
const loading = ref(false)
const searching = ref(false)
const changingEvidence = ref('')
const runs = ref([])
const itemVersion = ref(0)
const itemState = ref('')
const query = reactive(Object.fromEntries(FIELD_NAMES.map((field) => [field, ''])))

const ready = computed(() => !!props.item && props.item.state !== 'EXTRACTED')
const latestRun = computed(() => runs.value[0] || null)

function values(text) {
  return String(text || '').split(/[，,；;\n]/).map((value) => value.trim()).filter(Boolean)
}

function displayValues(list) {
  return Array.isArray(list) ? list.join('，') : ''
}

function fallbackQuery(item) {
  return {
    exact_phrases: [item.normalized_request || item.raw_quote].filter(Boolean),
    document_names: [],
    subjects: [item.requested_object].filter(Boolean),
    agencies: [item.agency_hint].filter(Boolean),
    locations: [item.location_hint].filter(Boolean),
    time_ranges: [item.time_range].filter(Boolean),
    document_numbers: [item.document_number].filter(Boolean),
    synonyms: [],
    negative_terms: [],
    query_variants: [item.raw_quote].filter(Boolean),
  }
}

function setQuery(data) {
  const source = data || fallbackQuery(props.item || {})
  FIELD_NAMES.forEach((field) => { query[field] = displayValues(source[field]) })
}

function queryPayload() {
  return Object.fromEntries(FIELD_NAMES.map((field) => [field, values(query[field])]))
}

function updateItem(version, state) {
  itemVersion.value = version
  itemState.value = state
  emit('item-updated', { id: props.item.id, version, state })
}

async function load() {
  if (!props.caseId || !props.item?.id || !ready.value) return
  loading.value = true
  try {
    const result = await getItemSearchRuns(props.caseId, props.item.id)
    runs.value = result.runs || []
    itemVersion.value = result.item_version
    itemState.value = result.item_state
    setQuery(result.query)
  } catch (error) {
    ElMessage.error('加载证据检索记录失败：' + error.message)
  } finally {
    loading.value = false
  }
}

async function search() {
  if (!ready.value || searching.value) return
  searching.value = true
  try {
    const saved = await saveItemSearchQuery(props.caseId, props.item.id, {
      version: itemVersion.value || props.item.version,
      query: queryPayload(),
    })
    updateItem(saved.item_version, saved.item_state)
    const result = await runItemSearch(props.caseId, props.item.id, saved.item_version)
    updateItem(result.item_version, result.item_state)
    await load()
    ElMessage.success(`检索完成，找到 ${(result.evidence || []).length} 条候选`)
    emit('reload')
  } catch (error) {
    ElMessage.error('检索失败：' + error.message)
  } finally {
    searching.value = false
  }
}

async function toggleEvidence(evidence) {
  if (!props.canHandle || changingEvidence.value) return
  changingEvidence.value = evidence.evidence_id
  try {
    const result = evidence.adopted
      ? await removeItemEvidence(props.caseId, props.item.id, evidence.evidence_id, itemVersion.value)
      : await adoptItemEvidence(props.caseId, props.item.id, evidence.evidence_id, itemVersion.value)
    updateItem(result.item_version, result.item_state)
    evidence.adopted = result.adopted
    ElMessage.success(result.adopted ? '已采纳该证据' : '已取消采纳')
    emit('reload')
  } catch (error) {
    ElMessage.error('更新证据采纳失败：' + error.message)
  } finally {
    changingEvidence.value = ''
  }
}

function score(value) {
  const number = Number(value || 0)
  return number >= 1 ? number.toFixed(2) : (number * 100).toFixed(1) + '%'
}

const SOURCE_META = {
  PUBLIC_SITE: { label: '政府公开网站', type: 'primary' },
  PUBLIC_SITE_DIRECTORY: { label: '政府公开网站', type: 'primary' },
  SHARED_LIBRARY: { label: '共享资料库', type: 'success' },
  gov: { label: '政府公开网站', type: 'primary' },
  web: { label: '政府公开网站', type: 'primary' },
  share: { label: '共享资料库', type: 'success' },
  law: { label: '法律法规', type: 'info' },
  material: { label: '内部材料', type: 'warning' },
  history: { label: '历史答复', type: 'info' },
}

function sourceMeta(kind) {
  return SOURCE_META[kind] || { label: kind || '其他来源', type: 'info' }
}

function matchScopeLabel(evidence) {
  const scope = evidence?.metadata?.match_scope
  return ({ body: '正文命中', title: '标题命中', metadata: '项目/标签命中' })[scope] || ''
}

watch(() => [props.caseId, props.item?.id], load)
watch(() => props.item?.version, (value) => {
  if (value && value > itemVersion.value) itemVersion.value = value
})
onMounted(load)
</script>

<template>
  <section v-if="ready" class="evidence-workbench" data-testid="evidence-workbench" v-loading="loading">
    <header class="ew-head">
      <div>
        <h3>证据检索</h3>
        <span class="ew-meta">子项 {{ item.item_order }} · {{ itemState || item.state }}</span>
      </div>
      <el-button
        v-if="canHandle"
        data-testid="run-search"
        type="primary"
        :loading="searching"
        @click="search"
      >
        <el-icon><Search /></el-icon>检索
      </el-button>
    </header>

    <div class="ew-query">
      <label>
        <span>信息主题</span>
        <el-input v-model="query.subjects" data-testid="query-subject" :disabled="!canHandle" placeholder="多个值用逗号分隔" />
      </label>
      <label>
        <span>文件名称</span>
        <el-input v-model="query.document_names" :disabled="!canHandle" placeholder="文件、公告或名录名称" />
      </label>
      <label>
        <span>文号</span>
        <el-input v-model="query.document_numbers" :disabled="!canHandle" placeholder="多个值用逗号分隔" />
      </label>
      <label>
        <span>责任机关</span>
        <el-input v-model="query.agencies" :disabled="!canHandle" placeholder="机关名称" />
      </label>
      <label>
        <span>地域</span>
        <el-input v-model="query.locations" :disabled="!canHandle" placeholder="行政区划或项目地点" />
      </label>
      <label>
        <span>时间范围</span>
        <el-input v-model="query.time_ranges" :disabled="!canHandle" placeholder="年份或日期范围" />
      </label>
      <label class="ew-wide">
        <span>精确短语</span>
        <el-input v-model="query.exact_phrases" :disabled="!canHandle" placeholder="原文中的关键短语" />
      </label>
      <label class="ew-wide">
        <span>同义词</span>
        <el-input v-model="query.synonyms" :disabled="!canHandle" placeholder="补充同义表述" />
      </label>
    </div>

    <div class="ew-runs">
      <section v-for="(run, runIndex) in runs" :key="run.id" class="ew-run">
        <div class="ew-run-head">
          <div>
            <b>{{ runIndex === 0 ? '本次检索' : '历史检索' }}</b>
            <span>{{ run.created_at }} · 索引 {{ run.index_version || '-' }}</span>
          </div>
          <el-tag size="small" effect="plain">{{ (run.evidence || []).length }} 条</el-tag>
        </div>
        <div v-if="run.evidence?.length" class="ew-list">
          <article
            v-for="evidence in run.evidence"
            :key="evidence.evidence_id"
            class="ew-evidence"
            :class="{ adopted: evidence.adopted }"
            :data-evidence-id="evidence.evidence_id"
            :data-adopted="String(!!evidence.adopted)"
          >
            <div class="ew-evidence-main">
              <div class="ew-title-row">
                <a v-if="evidence.url" :href="evidence.url" target="_blank" rel="noreferrer">{{ evidence.title }}</a>
                <strong v-else>{{ evidence.title }}</strong>
                <el-tag size="small" effect="plain" :type="sourceMeta(evidence.source_kind).type">
                  {{ sourceMeta(evidence.source_kind).label }}
                </el-tag>
                <el-tag v-if="matchScopeLabel(evidence)" size="small" effect="plain" class="ew-scope-tag">
                  {{ matchScopeLabel(evidence) }}
                </el-tag>
              </div>
              <p>{{ evidence.excerpt || '无可展示摘要' }}</p>
              <div class="ew-source">
                <span>{{ evidence.source_agency || '来源机关未标注' }}</span>
                <span v-if="evidence.published_at">发布 {{ evidence.published_at }}</span>
                <span v-if="!evidence.published_at">时间未标注</span>
                <span>相关度 {{ score(evidence.retrieval_score) }}</span>
              </div>
            </div>
            <el-button
              v-if="canHandle && runIndex === 0"
              data-testid="adopt-evidence"
              :type="evidence.adopted ? 'success' : 'primary'"
              :plain="!evidence.adopted"
              :loading="changingEvidence === evidence.evidence_id"
              @click="toggleEvidence(evidence)"
            >
              <el-icon><Select /></el-icon>{{ evidence.adopted ? '已采纳' : '采纳' }}
            </el-button>
          </article>
        </div>
        <div v-else class="ew-empty">未找到主动公开候选，不代表信息不存在</div>
      </section>
      <div v-if="!runs.length" class="ew-empty">尚无检索批次</div>
    </div>
  </section>
</template>

<style scoped>
.evidence-workbench { min-height: 160px; }
.ew-head { display: flex; align-items: center; gap: 16px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
.ew-head h3 { margin: 0 0 3px; font-size: 16px; font-weight: 600; letter-spacing: 0; }
.ew-head > .el-button { margin-left: auto; }
.ew-meta { color: var(--text-3); font-size: 12px; }
.ew-query { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 12px; padding: 14px 0; border-bottom: 1px solid var(--border); }
.ew-query label { display: grid; gap: 5px; min-width: 0; }
.ew-query label > span { color: var(--text-2); font-size: 12px; }
.ew-query .ew-wide { grid-column: span 1; }
.ew-runs { display: grid; gap: 18px; padding-top: 16px; }
.ew-run { min-width: 0; }
.ew-run-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.ew-run-head > div { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.ew-run-head b { font-size: 13px; }
.ew-run-head span { color: var(--text-3); font-size: 12px; }
.ew-run-head > .el-tag { margin-left: auto; }
.ew-list { display: grid; gap: 8px; }
.ew-evidence { display: flex; align-items: center; gap: 14px; padding: 12px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); }
.ew-evidence.adopted { border-color: #74b77d; box-shadow: inset 3px 0 #57a463; }
.ew-evidence-main { flex: 1; min-width: 0; }
.ew-title-row { display: flex; align-items: center; gap: 8px; min-width: 0; }
.ew-title-row a, .ew-title-row strong { color: var(--text); font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.ew-title-row a:hover { color: var(--primary); }
.ew-scope-tag { color: #2C63FF; border-color: #C8D7F4; background: #F2F6FF; }
.ew-evidence p { margin: 6px 0; color: var(--text-2); font-size: 12.5px; line-height: 1.6; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.ew-source { display: flex; flex-wrap: wrap; gap: 8px 16px; color: var(--text-3); font-size: 11.5px; }
.ew-empty { padding: 24px 12px; border: 1px dashed var(--border); border-radius: 6px; color: var(--text-3); text-align: center; font-size: 13px; }
@media (max-width: 900px) {
  .ew-query { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 620px) {
  .ew-query { grid-template-columns: 1fr; }
  .ew-evidence { align-items: flex-start; flex-direction: column; }
  .ew-title-row { align-items: flex-start; flex-wrap: wrap; }
}
</style>
