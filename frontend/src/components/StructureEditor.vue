<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmCaseStructure, getCaseStructure, saveCaseStructure } from '../api/index.js'

const props = defineProps({
  caseId: { type: String, required: true },
  canHandle: { type: Boolean, default: true },
})
const emit = defineEmits(['confirmed', 'select-item', 'reload'])

const loading = ref(false)
const saving = ref(false)
const structure = ref(null)
const activeItemId = ref('')
const dirty = ref(false)

const confirmed = computed(() => !!structure.value?.confirmed)
const groups = computed(() => structure.value?.groups || [])
const activeItem = computed(() => {
  for (const group of groups.value) {
    const item = (group.items || []).find((row) => row.id === activeItemId.value)
    if (item) return item
  }
  return groups.value[0]?.items?.[0] || null
})

function safeText(value) {
  return String(value || '')
    .replace(/<[A-Z_]+_\d+>/g, '已脱敏信息')
    .replace(/\s+/g, ' ')
    .trim()
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function selectItem(item) {
  activeItemId.value = item.id
  emit('select-item', clone(item))
}

function publishCurrent() {
  const item = activeItem.value
  if (item) emit('select-item', clone(item))
}

async function load() {
  if (!props.caseId) return
  loading.value = true
  try {
    structure.value = await getCaseStructure(props.caseId)
    const currentStillExists = groups.value.some((group) =>
      (group.items || []).some((item) => item.id === activeItemId.value),
    )
    if (!currentStillExists) activeItemId.value = groups.value[0]?.items?.[0]?.id || ''
    dirty.value = false
    publishCurrent()
    if (structure.value.confirmed) emit('confirmed', clone(structure.value))
  } catch (error) {
    ElMessage.error('加载申请结构失败：' + error.message)
  } finally {
    loading.value = false
  }
}

function touch() {
  dirty.value = true
}

function normalizeOrders() {
  groups.value.forEach((group, groupIndex) => {
    group.source_order = groupIndex + 1
    ;(group.items || []).forEach((item, itemIndex) => { item.item_order = itemIndex + 1 })
  })
}

function moveGroup(index, delta) {
  const target = index + delta
  if (target < 0 || target >= groups.value.length) return
  const [group] = groups.value.splice(index, 1)
  groups.value.splice(target, 0, group)
  normalizeOrders()
  touch()
}

function moveItem(group, index, delta) {
  const target = index + delta
  if (target < 0 || target >= group.items.length) return
  const [item] = group.items.splice(index, 1)
  group.items.splice(target, 0, item)
  normalizeOrders()
  touch()
}

function splitPoint(text) {
  const value = String(text || '')
  const middle = Math.floor(value.length / 2)
  const candidates = []
  for (const match of value.matchAll(/[；;。\n]/g)) {
    if (match.index > 0 && match.index < value.length - 1) candidates.push(match.index + 1)
  }
  if (!candidates.length) return -1
  return candidates.sort((a, b) => Math.abs(a - middle) - Math.abs(b - middle))[0]
}

function splitItem(group, index) {
  const item = group.items[index]
  const point = splitPoint(item.raw_quote || item.normalized_request)
  if (point < 0) {
    ElMessage.warning('当前内容没有可用的分隔位置，请先在原文中补充分号或换行')
    return
  }
  const raw = String(item.raw_quote || '')
  const normalized = String(item.normalized_request || raw)
  const firstRaw = raw.slice(0, point).trim()
  const secondRaw = raw.slice(point).trim()
  const firstNormalized = normalized.slice(0, Math.min(point, normalized.length)).trim() || firstRaw
  const secondNormalized = normalized.slice(Math.min(point, normalized.length)).trim() || secondRaw
  if (!firstRaw || !secondRaw) return
  const originalEnd = item.span_end
  const firstEnd = item.span_start == null ? originalEnd : Number(item.span_start) + point
  item.raw_quote = firstRaw
  item.normalized_request = firstNormalized
  item.span_end = firstEnd
  const next = {
    ...clone(item),
    id: '',
    raw_quote: secondRaw,
    normalized_request: secondNormalized,
    requested_object: '',
    span_start: firstEnd,
    span_end: originalEnd,
    split_reason: '人工拆分',
    split_confidence: null,
    ambiguity_json: {},
  }
  group.items.splice(index + 1, 0, next)
  normalizeOrders()
  touch()
}

function mergePrevious(group, index) {
  if (index <= 0) return
  const previous = group.items[index - 1]
  const current = group.items[index]
  previous.raw_quote = [previous.raw_quote, current.raw_quote].filter(Boolean).join('')
  previous.normalized_request = [previous.normalized_request, current.normalized_request].filter(Boolean).join('；')
  previous.span_end = current.span_end ?? previous.span_end
  previous.split_reason = '人工合并'
  group.items.splice(index, 1)
  activeItemId.value = previous.id
  normalizeOrders()
  touch()
  publishCurrent()
}

function addItem(group) {
  const last = group.items[group.items.length - 1] || {}
  const item = {
    id: '',
    item_order: group.items.length + 1,
    raw_quote: '待补充申请子项',
    normalized_request: '待补充申请子项',
    requested_object: '',
    requested_form: '',
    time_range: '',
    agency_hint: '',
    location_hint: '',
    document_number: '',
    page_no: last.page_no ?? group.page_no ?? null,
    span_start: last.span_end ?? group.span_start ?? null,
    span_end: last.span_end ?? group.span_end ?? null,
    split_reason: '人工新增',
    split_confidence: null,
    ambiguity_json: {},
  }
  group.items.push(item)
  activeItemId.value = item.id
  normalizeOrders()
  touch()
}

function payloadGroups() {
  return groups.value.map((group) => ({
    ...clone(group),
    items: (group.items || []).map((item) => {
      const value = clone(item)
      if (!value.id) delete value.id
      return value
    }),
  }))
}

async function save({ quiet = false } = {}) {
  if (!structure.value || saving.value) return structure.value
  saving.value = true
  try {
    structure.value = await saveCaseStructure(props.caseId, {
      version: structure.value.version,
      groups: payloadGroups(),
    })
    dirty.value = false
    if (!groups.value.some((group) => group.items.some((item) => item.id === activeItemId.value))) {
      activeItemId.value = groups.value[0]?.items?.[0]?.id || ''
    }
    publishCurrent()
    if (!quiet) ElMessage.success('申请结构已保存')
    emit('reload')
    return structure.value
  } catch (error) {
    ElMessage.error('保存申请结构失败：' + error.message)
    throw error
  } finally {
    saving.value = false
  }
}

async function confirm() {
  if (saving.value || confirmed.value) return
  try {
    if (dirty.value) await save({ quiet: true })
    saving.value = true
    structure.value = await confirmCaseStructure(props.caseId)
    dirty.value = false
    publishCurrent()
    emit('confirmed', clone(structure.value))
    emit('reload')
    ElMessage.success('申请结构已确认，可以逐项检索证据')
  } catch (error) {
    ElMessage.error('确认申请结构失败：' + error.message)
  } finally {
    saving.value = false
  }
}

watch(() => props.caseId, load)
onMounted(load)
</script>

<template>
  <section class="structure-editor" data-testid="structure-editor" v-loading="loading">
    <header class="se-head">
      <div>
        <h3>申请事项结构</h3>
        <span class="se-meta">版本 {{ structure?.version || '-' }} · {{ confirmed ? '已确认' : '待确认' }}</span>
      </div>
      <div v-if="canHandle && !confirmed" class="se-actions">
        <el-button :loading="saving" :disabled="!dirty" @click="save()">
          <el-icon><DocumentChecked /></el-icon>保存
        </el-button>
        <el-button data-testid="confirm-structure" type="primary" :loading="saving" @click="confirm">
          <el-icon><CircleCheck /></el-icon>确认结构
        </el-button>
      </div>
      <el-tag v-else-if="confirmed" type="success" effect="plain">结构已确认</el-tag>
    </header>

    <div v-if="structure" class="se-groups">
      <section v-for="(group, groupIndex) in groups" :key="group.id" class="se-group">
        <div class="se-group-head">
          <el-input
            v-model="group.source_label"
            class="se-group-label"
            :disabled="confirmed || !canHandle"
            aria-label="父项名称"
            @input="touch"
          />
          <span class="se-origin">第 {{ group.page_no || '-' }} 页 · {{ group.span_start ?? '-' }}–{{ group.span_end ?? '-' }}</span>
          <div v-if="canHandle && !confirmed" class="se-icon-actions">
            <el-button text circle title="上移父项" :disabled="groupIndex === 0" @click="moveGroup(groupIndex, -1)"><el-icon><ArrowUp /></el-icon></el-button>
            <el-button text circle title="下移父项" :disabled="groupIndex === groups.length - 1" @click="moveGroup(groupIndex, 1)"><el-icon><ArrowDown /></el-icon></el-button>
          </div>
        </div>

        <div class="se-items">
          <article
            v-for="(item, itemIndex) in group.items"
            :key="item.id || `new-${itemIndex}`"
            class="se-item"
            :class="{ active: activeItem === item }"
            data-testid="structure-item"
            :data-page="item.page_no ?? ''"
            :data-span-start="item.span_start ?? ''"
            :data-span-end="item.span_end ?? ''"
            @click="selectItem(item)"
          >
            <div class="se-item-top">
              <span class="se-order">{{ groupIndex + 1 }}.{{ itemIndex + 1 }}</span>
              <span class="se-location"><el-icon><Location /></el-icon>第 {{ item.page_no || '-' }} 页</span>
              <el-tag v-if="item.split_confidence != null" size="small" effect="plain" :type="item.split_confidence >= .8 ? 'success' : 'warning'">
                {{ Math.round(item.split_confidence * 100) }}%
              </el-tag>
              <span class="se-spacer"></span>
              <div v-if="canHandle && !confirmed" class="se-icon-actions" @click.stop>
                <el-button text circle title="上移子项" :disabled="itemIndex === 0" @click="moveItem(group, itemIndex, -1)"><el-icon><ArrowUp /></el-icon></el-button>
                <el-button text circle title="下移子项" :disabled="itemIndex === group.items.length - 1" @click="moveItem(group, itemIndex, 1)"><el-icon><ArrowDown /></el-icon></el-button>
                <el-button text circle title="拆分子项" @click="splitItem(group, itemIndex)"><el-icon><Scissor /></el-icon></el-button>
                <el-button text circle title="与上一项合并" :disabled="itemIndex === 0" @click="mergePrevious(group, itemIndex)"><el-icon><Connection /></el-icon></el-button>
              </div>
            </div>
            <el-input
              v-model="item.normalized_request"
              type="textarea"
              :rows="2"
              resize="none"
              :disabled="confirmed || !canHandle"
              aria-label="规范化申请事项"
              @click.stop
              @input="touch"
            />
            <div class="se-quote" :title="safeText(item.raw_quote)">{{ safeText(item.raw_quote) }}</div>
            <div class="se-fields">
              <el-input v-model="item.requested_object" :disabled="confirmed || !canHandle" placeholder="信息对象" @input="touch" />
              <el-input v-model="item.document_number" :disabled="confirmed || !canHandle" placeholder="文号" @input="touch" />
              <el-input v-model="item.agency_hint" :disabled="confirmed || !canHandle" placeholder="可能掌握机关" @input="touch" />
              <el-input v-model="item.time_range" :disabled="confirmed || !canHandle" placeholder="时间范围" @input="touch" />
            </div>
            <div v-if="Array.isArray(item.ambiguity_json) && item.ambiguity_json.length" class="se-ambiguity">
              <el-icon><Warning /></el-icon>{{ item.ambiguity_json.join('；') }}
            </div>
          </article>
          <el-button v-if="canHandle && !confirmed" text class="se-add" @click="addItem(group)">
            <el-icon><Plus /></el-icon>增加子项
          </el-button>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.structure-editor { min-height: 160px; }
.se-head { display: flex; align-items: center; gap: 16px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
.se-head h3 { margin: 0 0 3px; font-size: 16px; font-weight: 600; letter-spacing: 0; }
.se-meta, .se-origin { color: var(--text-3); font-size: 12px; }
.se-actions { display: flex; gap: 8px; margin-left: auto; }
.se-head > .el-tag { margin-left: auto; }
.se-groups { display: grid; gap: 18px; padding-top: 16px; }
.se-group { border-left: 3px solid #3f6ed7; padding-left: 14px; }
.se-group-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; min-width: 0; }
.se-group-label { width: min(320px, 50%); }
.se-origin { white-space: nowrap; }
.se-icon-actions { display: flex; align-items: center; margin-left: auto; }
.se-icon-actions :deep(.el-button) { width: 30px; height: 30px; margin: 0; }
.se-items { display: grid; gap: 10px; }
.se-item { padding: 12px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); cursor: pointer; transition: border-color .15s, box-shadow .15s; }
.se-item.active { border-color: #6e91df; box-shadow: 0 0 0 2px rgba(63, 110, 215, .08); }
.se-item-top { display: flex; align-items: center; gap: 8px; min-height: 30px; margin-bottom: 8px; }
.se-order { min-width: 34px; color: #315fbf; font-weight: 700; font-size: 13px; }
.se-location { display: inline-flex; align-items: center; gap: 3px; color: var(--text-2); font-size: 12px; }
.se-spacer { flex: 1; }
.se-quote { margin-top: 7px; color: var(--text-3); font-size: 12px; line-height: 1.55; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.se-fields { display: grid; grid-template-columns: 1.3fr .8fr 1fr .8fr; gap: 8px; margin-top: 10px; }
.se-ambiguity { display: flex; align-items: center; gap: 5px; margin-top: 8px; color: #9b6709; font-size: 12px; }
.se-add { justify-self: start; }
@media (max-width: 900px) {
  .se-head, .se-group-head { align-items: flex-start; flex-wrap: wrap; }
  .se-actions { width: 100%; margin-left: 0; }
  .se-group-label { width: 100%; }
  .se-fields { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 560px) {
  .se-fields { grid-template-columns: 1fr; }
  .se-origin { white-space: normal; }
}
</style>
