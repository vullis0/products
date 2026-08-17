<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  text: { type: [String, Number], default: '' },
  label: { type: String, default: '内容' },
})

const summary = ref(null)
const overflowing = ref(false)
const popoverVisible = ref(false)
const displayText = computed(() => {
  const value = String(props.text ?? '').trim()
  return value || '—'
})
let resizeObserver = null

async function measureOverflow() {
  await nextTick()
  const el = summary.value
  overflowing.value = !!el && el.scrollHeight > el.clientHeight + 1
  if (!overflowing.value) popoverVisible.value = false
}

watch(displayText, measureOverflow)
onMounted(() => {
  measureOverflow()
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(measureOverflow)
    if (summary.value) resizeObserver.observe(summary.value)
  }
})
onBeforeUnmount(() => resizeObserver?.disconnect())
</script>

<template>
  <div class="scrollable-text-preview">
    <div ref="summary" class="scrollable-text-summary">{{ displayText }}</div>
    <el-popover
      v-if="overflowing"
      v-model:visible="popoverVisible"
      trigger="hover"
      placement="top-start"
      :width="640"
      :show-arrow="false"
      :hide-after="160"
      popper-class="scrollable-text-popper"
    >
      <template #reference>
        <button
          type="button"
          class="scrollable-text-trigger"
          :aria-label="`查看${label}全文`"
          @click.stop="popoverVisible = !popoverVisible"
        >悬停查看全文 <span aria-hidden="true">›</span></button>
      </template>
      <div class="scrollable-text-full" tabindex="0" :aria-label="`${label}全文`">{{ displayText }}</div>
    </el-popover>
  </div>
</template>

<style scoped>
.scrollable-text-preview { min-width: 0; }
.scrollable-text-summary {
  display: -webkit-box;
  overflow: hidden;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
}
.scrollable-text-trigger {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-top: 8px;
  padding: 0;
  border: 0;
  color: var(--primary);
  background: transparent;
  cursor: pointer;
  font: inherit;
  font-size: 12.5px;
  line-height: 1.5;
}
.scrollable-text-trigger:hover,
.scrollable-text-trigger:focus-visible { text-decoration: underline; }
.scrollable-text-trigger:focus-visible {
  border-radius: 2px;
  outline: 2px solid rgba(44, 99, 255, .3);
  outline-offset: 2px;
}
</style>

<style>
.scrollable-text-popper.el-popover {
  max-width: calc(100vw - 32px);
  padding: 0;
  overflow: hidden;
  border-color: #DDE3EC;
  border-radius: 6px;
  box-shadow: 0 8px 28px rgba(20, 40, 80, .16);
}
.scrollable-text-full {
  max-height: min(52vh, 480px);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding: 18px 20px;
  color: var(--text);
  font-size: 14px;
  line-height: 1.9;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  touch-action: pan-y;
}
.scrollable-text-full:focus { outline: none; }
</style>
