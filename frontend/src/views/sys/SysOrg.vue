<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { EditPen } from '@element-plus/icons-vue'
import { getOrgDirectory, syncOrgDirectory, getOrgSyncStatus, updateOrgName, updateOrgDocumentProfile } from '@/api/index.js'

// 机构名录来自政府门户爬取（GET /api/org-directory）
const orgs = ref([])
const loading = ref(false)
const kw = ref('')
const activeType = ref('工作部门')   // 左侧分类：工作部门 / 直属机构 / 乡镇。默认工作部门
const syncing = ref(false)
const syncStatus = ref(null)

async function load() {
  loading.value = true
  try { orgs.value = await getOrgDirectory() }
  catch (e) { ElMessage.error('加载机构名录失败：' + e.message) }
  finally { loading.value = false }
}
async function loadStatus() {
  try { syncStatus.value = await getOrgSyncStatus() } catch { /* 静默 */ }
}
onMounted(() => { load(); loadStatus() })

// 左侧分类导航（贴政府门户三栏目：工作部门 / 直属机构 / 乡镇），type 已按栏目落库
const NAV = [
  { key: '工作部门', label: '县政府工作部门' },
  { key: '直属机构', label: '县政府直属机构' },
  { key: '乡镇', label: '乡镇人民政府' },
]
const counts = computed(() => {
  const c = {}
  orgs.value.forEach(o => { c[o.type] = (c[o.type] || 0) + 1 })
  return c
})

const rows = computed(() =>
  orgs.value.filter(o =>
    o.type === activeType.value &&
    (!kw.value || o.name.includes(kw.value) || (o.address || '').includes(kw.value))
  )
)

async function onSync() {
  syncing.value = true
  try {
    const r = await syncOrgDirectory()
    if (r.ok) { ElMessage.success(`同步完成，共 ${r.count} 个机构`); await load() }
    else ElMessage.warning(r.msg || '同步未完成')
  } catch (e) { ElMessage.error('同步失败：' + e.message) }
  finally { syncing.value = false; loadStatus() }
}

// 查看机构职责（职责全文）
const dutyVisible = ref(false)
const dutyCur = ref(null)
function openDuty(row) { dutyCur.value = row; dutyVisible.value = true }

const nameSavingId = ref(null)
async function editName(row) {
  let value
  try {
    const result = await ElMessageBox.prompt('', '编辑机构名称', {
      inputValue: row.name,
      inputPlaceholder: '请输入机构名称',
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValidator: (input) => {
        const name = (input || '').trim()
        if (!name) return '机构名称不能为空'
        if (name.length > 100) return '机构名称不能超过100字'
        return true
      },
    })
    value = result.value.trim()
  } catch {
    return
  }
  if (value === row.name) return
  nameSavingId.value = row.id
  try {
    const saved = await updateOrgName(row.id, value)
    Object.assign(row, saved)
    ElMessage.success('机构名称已保存')
  } catch (e) {
    ElMessage.error('保存失败：' + e.message)
  } finally {
    nameSavingId.value = null
  }
}

const profileVisible = ref(false)
const profileSaving = ref(false)
const profileCur = ref(null)
const profileForm = ref({ document_name: '', contact_department: '', review_org: '', litigation_court: '' })
function openProfile(row) {
  profileCur.value = row
  profileForm.value = {
    document_name: row.document_name || row.name || '',
    contact_department: row.contact_department || '',
    review_org: row.review_org || '',
    litigation_court: row.litigation_court || '',
  }
  profileVisible.value = true
}
async function saveProfile() {
  if (!profileCur.value || profileSaving.value) return
  profileSaving.value = true
  try {
    const saved = await updateOrgDocumentProfile(profileCur.value.id, profileForm.value)
    Object.assign(profileCur.value, saved)
    profileVisible.value = false
    ElMessage.success('机构文书配置已保存')
  } catch (e) {
    ElMessage.error('保存失败：' + e.message)
  } finally {
    profileSaving.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="org-layout" v-loading="loading">
      <!-- 左：竖排分类导航 -->
      <aside class="org-nav">
        <div class="nav-title">政府机构</div>
        <button
          v-for="n in NAV" :key="n.key"
          class="nav-item" :class="{ on: activeType === n.key }"
          @click="activeType = n.key"
        >
          {{ n.label }}
          <span class="nav-count">{{ counts[n.key] || 0 }}</span>
        </button>
      </aside>

      <!-- 右：机构清单（去表格化，纯行列表） -->
      <section class="org-main">
        <div class="main-head">
          <h3 class="main-title">{{ NAV.find(n => n.key === activeType)?.label }}</h3>
          <div class="head-tools">
            <el-input v-model="kw" placeholder="搜索机构 / 地址" clearable size="small" style="width: 200px" />
            <el-button type="primary" size="small" :loading="syncing" @click="onSync">
              {{ syncing ? '同步中…' : '同步机构' }}
            </el-button>
          </div>
        </div>
        <div v-if="syncStatus?.last_at" class="sync-tip">
          上次同步 {{ syncStatus.last_at }}
          <span :class="syncStatus.last_ok ? 'ok' : 'fail'">{{ syncStatus.last_ok ? '成功' : '失败' }}</span>
          · 每日自动同步
        </div>

        <div v-if="rows.length" class="org-thead">
          <span>机构名称</span>
          <span>机构简称</span>
          <span>机构职责</span>
          <span>文书配置</span>
          <span>联系电话</span>
          <span>办公地址</span>
        </div>
        <ul class="org-list">
          <li v-for="o in rows" :key="o.id" class="org-row">
            <div class="org-name">
              <span class="org-name-text">{{ o.name }}</span>
              <el-tooltip content="编辑机构名称" placement="top">
                <el-button
                  class="org-name-edit"
                  text
                  circle
                  size="small"
                  :icon="EditPen"
                  :loading="nameSavingId === o.id"
                  aria-label="编辑机构名称"
                  @click.stop="editName(o)"
                />
              </el-tooltip>
            </div>
            <div class="org-short-col"><span v-if="o.short" class="org-short">{{ o.short }}</span><span v-else>—</span></div>
            <button class="org-gk" :disabled="!o.duty" @click="openDuty(o)">机构职责</button>
            <button class="org-gk" @click="openProfile(o)">配置</button>
            <div class="org-phone">{{ o.phone || '—' }}</div>
            <div class="org-addr">{{ o.address || '—' }}</div>
          </li>
          <li v-if="!rows.length" class="org-empty">暂无机构数据，点「同步机构」从政府门户获取</li>
        </ul>
      </section>
    </div>

    <!-- 机构职责（职责全文；电话/地址已在列表，不重复） -->
    <el-dialog v-model="dutyVisible" :title="dutyCur?.name" width="720px" top="6vh">
      <div v-if="dutyCur" class="duty-modal">
        <div class="duty-lb">主要职责</div>
        <div class="duty-full">{{ dutyCur.duty }}</div>
        <a v-if="dutyCur.gaikuang_url" :href="dutyCur.gaikuang_url" target="_blank" class="src-link">查看政府网原页 ↗</a>
      </div>
      <template #footer><el-button type="primary" @click="dutyVisible = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="profileVisible" :title="`${profileCur?.name || ''} · 文书配置`" width="560px">
      <el-form label-position="top">
        <el-form-item label="正式文书落款全称">
          <el-input v-model="profileForm.document_name" />
        </el-form-item>
        <el-form-item label="联系科室">
          <el-input v-model="profileForm.contact_department" />
        </el-form-item>
        <el-form-item label="行政复议机关">
          <el-input v-model="profileForm.review_org" />
        </el-form-item>
        <el-form-item label="行政诉讼管辖法院">
          <el-input v-model="profileForm.litigation_court" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="profileVisible = false">取消</el-button>
        <el-button type="primary" :loading="profileSaving" @click="saveProfile">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
.page-head { margin-bottom: var(--sp-lg); }
.page-title { font-size: 20px; font-weight: 600; margin-bottom: var(--sp-xs); }

/* 两栏布局 */
.org-layout { display: flex; gap: 24px; align-items: flex-start; }

/* 左侧分类导航（贴政府网蓝底竖排） */
.org-nav { flex: 0 0 220px; }
.nav-title {
  background: var(--primary); color: #fff;
  font-size: 16px; font-weight: 600; padding: 16px 18px; border-radius: var(--r-base) var(--r-base) 0 0;
}
.nav-item {
  width: 100%; text-align: left; background: #F4F7FC; border: none; cursor: pointer;
  padding: 15px 18px; font-size: 14px; color: var(--text); border-bottom: 1px solid #E8EDF5;
  display: flex; align-items: center; justify-content: space-between; transition: .15s;
}
.nav-item:hover { background: #E9F0FB; }
.nav-item.on { background: #D9E5FA; color: var(--primary-dark, #1E47CC); font-weight: 600; box-shadow: inset 3px 0 0 var(--primary); }
.nav-count { font-size: 12px; color: var(--text-3); background: #fff; border-radius: 10px; padding: 1px 8px; }

/* 右侧清单区（大留白、无表格边框） */
.org-main { flex: 1; min-width: 0; background: var(--surface, #fff); border-radius: var(--r-lg); box-shadow: var(--shadow); padding: 8px 28px 24px; }
.main-head { display: flex; align-items: center; justify-content: space-between; padding: 18px 0 12px; border-bottom: 2px solid var(--primary); }
.main-title { font-size: 17px; font-weight: 600; color: var(--text); position: relative; padding-left: 12px; }
.main-title::before { content: ''; position: absolute; left: 0; top: 2px; bottom: 2px; width: 4px; background: var(--primary); border-radius: 2px; }
.head-tools { display: flex; gap: 10px; align-items: center; }
.sync-tip { font-size: 12px; color: var(--text-3); padding: 8px 0 0; }
.sync-tip .ok { color: #2E7D32; } .sync-tip .fail { color: #C62828; }

/* 纯行列表：一行铺开、细分隔线、无斑马纹 */
.org-list { list-style: none; margin: 0; padding: 0; }
.org-thead {
  display: grid; grid-template-columns: minmax(160px, 1.3fr) 110px 88px 72px minmax(150px, 1fr) minmax(200px, 1.5fr);
  gap: 16px; padding: 12px 4px; margin-top: 4px;
  border-bottom: 1px solid #E3E8F0;
  font-size: 12.5px; font-weight: 600; color: var(--text-3); letter-spacing: .5px;
}
.org-row {
  display: grid; grid-template-columns: minmax(160px, 1.3fr) 110px 88px 72px minmax(150px, 1fr) minmax(200px, 1.5fr);
  align-items: center; gap: 16px;
  padding: 16px 4px; border-bottom: 1px solid #EEF1F5; font-size: 14px;
}
.org-row:hover { background: #FAFBFE; }
.org-name { display: flex; align-items: flex-start; gap: 4px; min-width: 0; font-weight: 500; color: var(--text); }
.org-name-text { min-width: 0; overflow-wrap: anywhere; }
.org-name-edit { flex: 0 0 28px; width: 28px; height: 28px; margin-top: -4px; color: var(--primary); }
.org-short-col { color: var(--text-2); font-size: 13px; }
.org-short { font-size: 12px; color: var(--primary); background: #EEF3FF; border-radius: 4px; padding: 1px 7px; }
.org-gk {
  justify-self: start; background: none; border: 1px solid var(--primary); color: var(--primary);
  font-size: 12px; padding: 3px 12px; border-radius: var(--r-base); cursor: pointer; transition: .15s; white-space: nowrap;
}
.org-gk:hover { background: var(--primary); color: #fff; }
.org-gk:disabled { border-color: var(--border); color: var(--text-3); cursor: not-allowed; background: none; }
.org-addr, .org-phone { color: var(--text-2); font-size: 13px; }
.org-empty { text-align: center; color: var(--text-3); padding: 48px 0; font-size: 13px; }

/* 概况弹窗 */
.duty-modal { max-height: 66vh; overflow-y: auto; }
.duty-meta { display: flex; gap: 24px; flex-wrap: wrap; font-size: 13px; color: var(--text-2); padding-bottom: 12px; border-bottom: 1px solid var(--border); }
.duty-lb { margin: 14px 0 8px; font-size: 13px; font-weight: 600; color: var(--text); }
.duty-full { font-size: 13.5px; line-height: 1.9; color: var(--text); white-space: pre-wrap; }
.src-link { display: inline-block; margin-top: 16px; font-size: 12px; color: var(--primary); text-decoration: none; }
.src-link:hover { text-decoration: underline; }
</style>
