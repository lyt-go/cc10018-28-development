<template>
  <div class="abundance-panel" data-testid="biodiversity-abundance-panel">
    <header class="panel-head">
      <div>
        <h3>物种丰度导入账 · 复核取数</h3>
        <p class="page-desc">
          评估只从导入账中选取「已受理且可追到原文件行」的样本核算丰富度；
          待修正行会标明不能用于哪一次复核。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="biodiversity-abundance-refresh" @click="reload">
          刷新导入账
        </button>
        <RouterLink class="btn primary" to="/abundance-import" data-testid="biodiversity-open-import">
          打开物种丰度导入
        </RouterLink>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="biodiversity-abundance-error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-line" data-testid="biodiversity-abundance-notice">{{ notice }}</p>

    <table class="data-table" data-testid="biodiversity-ledger-table">
      <thead>
        <tr>
          <th>导入账</th><th>航次</th><th>海域</th><th>选定站点</th>
          <th>已受理</th><th>待修正</th><th>已退回</th><th>可算丰富度</th><th>复核</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="ledger in ledgers" :key="ledger.id">
          <tr :data-testid="`biodiversity-ledger-${ledger.id}`">
            <td>{{ ledger.ledger_no }}</td>
            <td>{{ ledger.voyage_no }}</td>
            <td>{{ ledger.sea_area }}</td>
            <td>{{ ledger.station }}<small v-if="ledger.station_no">（{{ ledger.station_no }}）</small></td>
            <td>{{ ledger.summary.accepted }}</td>
            <td>{{ ledger.summary.pending_correction }}</td>
            <td>{{ ledger.summary.rejected }}</td>
            <td>{{ ledger.summary.richness }}</td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :data-testid="`biodiversity-recheck-${ledger.id}`"
                :disabled="busyLedger === ledger.id"
                @click="startRecheck(ledger)"
              >发起复核</button>
              <button
                class="link"
                type="button"
                :data-testid="`biodiversity-detail-${ledger.id}`"
                @click="toggle(ledger)"
              >{{ expanded === ledger.id ? '收起' : '进入资格' }}</button>
            </td>
          </tr>
          <tr v-if="expanded === ledger.id">
            <td colspan="9" class="detail-cell">
              <div v-if="rechecks[ledger.id]" class="recheck-summary" :data-testid="`biodiversity-recheck-result-${ledger.id}`">
                <p>
                  <strong>{{ rechecks[ledger.id].recheck_no }}</strong>
                  <span class="badge" :class="rechecks[ledger.id].can_proceed ? 'badge-ok' : 'badge-warn'">
                    {{ rechecks[ledger.id].status }}
                  </span>
                  {{ rechecks[ledger.id].message }}
                </p>
                <p class="page-desc">
                  实际使用 {{ rechecks[ledger.id].accepted_sample_count }} 条已受理样本，
                  丰富度 {{ rechecks[ledger.id].richness }}，
                  待修正 {{ rechecks[ledger.id].pending_correction_count }} 条不计入。
                </p>
              </div>
              <p v-else class="page-desc">尚未发起复核；发起后这里显示可用行与待修正结果。</p>
              <table class="data-table">
                <thead>
                  <tr>
                    <th>原文件行</th><th>样本编号</th><th>物种</th><th>丰度</th><th>单位</th>
                    <th>进入资格</th><th>说明 / 不能用于哪次复核</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="row in ledger.rows"
                    :key="row.row_no"
                    :data-testid="`biodiversity-row-${ledger.id}-${row.row_no}`"
                    :class="{ 'row-excluded': !row.accepted }"
                  >
                    <td>{{ row.row_no }}</td>
                    <td>{{ row.sample_no || '—' }}</td>
                    <td>{{ row.taxon || '—' }}</td>
                    <td>
                      {{ row.abundance_raw === '' ? '（空白）' : row.abundance_raw }}
                      <small v-if="row.zero_measured" class="zero-tag">实测零保留</small>
                    </td>
                    <td>{{ row.unit || '（缺）' }}</td>
                    <td>{{ row.admission }}</td>
                    <td>
                      <span v-if="row.accepted">可进入复核</span>
                      <span v-else class="excluded-text">{{ row.issue }}</span>
                      <small
                        v-for="(message, index) in row.cannot_be_used_for_rechecks"
                        :key="index"
                        class="excluded-text"
                      >{{ message }}</small>
                    </td>
                  </tr>
                </tbody>
              </table>
            </td>
          </tr>
        </template>
        <tr v-if="!ledgers.length">
          <td colspan="9" class="empty-state">
            还没有可关联的物种丰度导入账，先到「物种丰度导入」导入航次丰度表
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  createRecheck,
  listImportLedgers,
  listRechecks,
  type ImportLedger,
  type Recheck,
} from '@/api/abundance-service'

const ledgers = ref<ImportLedger[]>([])
const rechecks = reactive<Record<number, Recheck>>({})
const expanded = ref<number | null>(null)
const busyLedger = ref<number | null>(null)
const errorMessage = ref('')
const notice = ref('')

async function loadRecheck(ledgerId: number) {
  const payload = await listRechecks(ledgerId)
  if (payload.items.length) rechecks[ledgerId] = payload.items[payload.items.length - 1]
  else delete rechecks[ledgerId]
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listImportLedgers()
    ledgers.value = payload.items
    for (const ledger of payload.items) await loadRecheck(ledger.id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入账读取失败'
  }
}

function toggle(ledger: ImportLedger) {
  expanded.value = expanded.value === ledger.id ? null : ledger.id
}

async function startRecheck(ledger: ImportLedger) {
  errorMessage.value = ''
  notice.value = ''
  busyLedger.value = ledger.id
  try {
    const result = await createRecheck(ledger.id, { station: ledger.station })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    expanded.value = ledger.id
    await loadRecheck(ledger.id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '发起复核失败'
  } finally {
    busyLedger.value = null
  }
}

onMounted(reload)
</script>

<style scoped>
.abundance-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 8px;
}
.panel-head h3 { margin: 0; font-size: 15px; }
.panel-head .btn { text-decoration: none; }
.detail-cell { background: #fafbfc; }
.row-excluded { color: #92400e; background: #fffbeb; }
.excluded-text { display: block; color: #b42318; font-size: 12px; }
.zero-tag { margin-left: 4px; color: #0f766e; }
.badge { border-radius: 999px; padding: 1px 8px; font-size: 12px; margin: 0 4px; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-warn { background: #fef3c7; color: #92400e; }
.notice-line { color: #067647; font-size: 13px; margin: 4px 0 8px; }
</style>
