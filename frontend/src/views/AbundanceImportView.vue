<template>
  <section class="page" data-module="abundance_import">
    <header class="page-head">
      <div>
        <h2>物种丰度导入</h2>
        <p class="page-desc">
          把整份航次丰度表整理成物种丰度导入账：一份账只归某次航次和该航次下的一个选定站点，
          逐行判定受理资格，生物多样性评估只从已受理且可追到原文件行的样本复核。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="abundance-fill-sample" type="button" @click="fillSample">
          填入黄海示例
        </button>
        <button class="btn" data-testid="abundance-refresh" type="button" @click="reloadLedgers">
          刷新导入账
        </button>
      </div>
    </header>

    <div v-if="errorMessage" class="error-banner" data-testid="abundance-error">{{ errorMessage }}</div>
    <div v-if="notice" class="notice-banner" data-testid="abundance-notice">{{ notice }}</div>

    <form class="filter-bar" data-testid="abundance-import-form" @submit.prevent="submitImport">
      <label class="filter-item">
        <span>航次</span>
        <select v-model="form.voyage_no" data-testid="abundance-voyage">
          <option value="">选择航次</option>
          <option v-for="voyage in voyages" :key="voyage.id" :value="voyage.航次编号">
            {{ voyage.航次编号 }} · {{ voyage.调查海域 }} · {{ voyage.航次状态 }}
          </option>
        </select>
      </label>
      <label class="filter-item">
        <span>选定站点</span>
        <select v-model="form.station" data-testid="abundance-station">
          <option value="">选择站点</option>
          <option v-for="station in stations" :key="station.id" :value="station.站点名称">
            {{ station.站点名称 }} · {{ station.所属海域 }} · {{ station.站点编号 }}
          </option>
        </select>
      </label>
      <label class="filter-item">
        <span>原件文件名</span>
        <input v-model="form.file_name" data-testid="abundance-file-name" placeholder="如：黄海夏季丰度表.xlsx" />
      </label>
      <button class="btn primary" data-testid="abundance-import" type="submit" :disabled="importing">
        {{ importing ? '导入中…' : '导入丰度表' }}
      </button>
    </form>

    <label class="filter-item abundance-rows">
      <span>原文件数据行（制表符/逗号分隔，首行为表头；也可粘贴 JSON 数组）</span>
      <textarea
        v-model="form.rowsText"
        data-testid="abundance-rows"
        rows="6"
        spellcheck="false"
        placeholder="行号	样本编号	站号	海域	物种	丰度	单位"
      />
    </label>

    <div v-if="lastBatch" class="result-block" data-testid="abundance-import-result">
      <h3>本次导入结果 · {{ lastBatch.ledger_no }}</h3>
      <p class="page-desc">{{ lastBatch.message }}</p>
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">本批行数</span>
          <strong class="stat-value">{{ lastBatch.summary?.batch_row_count ?? 0 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已受理</span>
          <strong class="stat-value" data-testid="abundance-accepted-count">{{ lastBatch.summary?.accepted ?? 0 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待修正</span>
          <strong class="stat-value" data-testid="abundance-pending-count">{{ lastBatch.summary?.pending_correction ?? 0 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已退回</span>
          <strong class="stat-value">{{ lastBatch.summary?.rejected ?? 0 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">实测零丰度</span>
          <strong class="stat-value">{{ lastBatch.summary?.zero_abundance ?? 0 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">本次补写 / 已受理未重写</span>
          <strong class="stat-value">{{ lastBatch.summary?.newly_accepted ?? 0 }} / {{ lastBatch.summary?.already_accepted ?? 0 }}</strong>
        </article>
      </div>
      <p class="page-desc">
        重发同一原件只写入尚未受理的有效样本；已受理行按原文件行号返回，不会重复写入。
      </p>
    </div>

    <div class="result-block">
      <h3>物种丰度导入账</h3>
      <table class="data-table" data-testid="abundance-ledger-table">
        <thead>
          <tr>
            <th>导入账</th><th>航次</th><th>海域</th><th>选定站点</th><th>原件</th>
            <th>行数</th><th>已受理</th><th>待修正</th><th>已退回</th><th>丰富度</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="ledger in ledgers"
            :key="ledger.id"
            :data-testid="`abundance-ledger-${ledger.id}`"
            :class="{ 'row-selected': selectedLedger?.id === ledger.id }"
          >
            <td>{{ ledger.ledger_no }}</td>
            <td>{{ ledger.voyage_no }}</td>
            <td>{{ ledger.sea_area }}</td>
            <td>{{ ledger.station }}<small v-if="ledger.station_no">（{{ ledger.station_no }}）</small></td>
            <td>{{ ledger.file_name || ledger.file_key }}</td>
            <td>{{ ledger.summary.row_count }}</td>
            <td>{{ ledger.summary.accepted }}</td>
            <td>{{ ledger.summary.pending_correction }}</td>
            <td>{{ ledger.summary.rejected }}</td>
            <td>{{ ledger.summary.richness }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`abundance-open-${ledger.id}`" @click="selectLedger(ledger)">
                查看行
              </button>
            </td>
          </tr>
          <tr v-if="!ledgers.length">
            <td colspan="11" class="empty-state">还没有导入账，先导入一份丰度表</td>
          </tr>
        </tbody>
      </table>
    </div>

    <template v-if="selectedLedger">
      <div class="result-block">
        <h3>{{ selectedLedger.ledger_no }} · {{ selectedLedger.station }} 行级受理</h3>
        <table class="data-table" data-testid="abundance-row-table">
          <thead>
            <tr>
              <th>原文件行</th><th>样本编号</th><th>站号/海域</th><th>物种</th><th>丰度</th>
              <th>单位</th><th>受理状态</th><th>说明</th><th>补填单位</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in selectedLedger.rows"
              :key="row.row_no"
              :data-testid="`abundance-row-${row.row_no}`"
              :data-admission="row.admission_code"
            >
              <td>{{ row.row_no }}</td>
              <td>{{ row.sample_no || '—' }}</td>
              <td>{{ row.station_no || '—' }} / {{ row.sea_area || selectedLedger.sea_area }}</td>
              <td>{{ row.taxon || '—' }}</td>
              <td>
                {{ row.abundance_raw === '' ? '（空白）' : row.abundance_raw }}
                <small v-if="row.zero_measured" class="badge-zero">实测零</small>
              </td>
              <td>{{ row.unit || '（缺）' }}</td>
              <td>
                <span class="badge" :class="`badge-${row.admission_code}`">{{ row.admission }}</span>
              </td>
              <td>
                <span>{{ row.issue || '可进入复核' }}</span>
                <small
                  v-for="(message, index) in row.cannot_be_used_for_rechecks"
                  :key="index"
                  class="excluded-note"
                >{{ message }}</small>
              </td>
              <td>
                <template v-if="row.admission_code !== 'accepted'">
                  <input
                    v-model="corrections[row.row_no]"
                    :data-testid="`abundance-correct-input-${row.row_no}`"
                    placeholder="如 cells/L"
                  />
                  <button
                    class="link"
                    type="button"
                    :data-testid="`abundance-correct-${row.row_no}`"
                    @click="submitCorrection(row.row_no)"
                  >补填</button>
                </template>
                <span v-else>—</span>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button
            class="btn"
            data-testid="abundance-retry"
            type="button"
            @click="submitRetry"
          >重试受理核验</button>
        </div>
        <p class="page-desc">
          补填时一律沿用原有样本编号；空白丰度不会被当作零，无法识别的单位会继续留待修正。
        </p>

        <form class="filter-bar" @submit.prevent="submitRecheck">
          <label class="filter-item">
            <span>复核评估员</span>
            <input v-model="recheckAssessor" data-testid="abundance-assessor" placeholder="评估人" />
          </label>
          <label class="filter-item">
            <span>关联评估记录 ID（可选）</span>
            <input v-model="recheckAssessmentId" data-testid="abundance-assessment-id" placeholder="如 1" />
          </label>
          <button class="btn primary" data-testid="abundance-recheck" type="submit" :disabled="rechecking">
            发起该站复核
          </button>
        </form>
      </div>

      <div v-if="rechecks.length" class="result-block" data-testid="abundance-recheck-result">
        <h3>生物多样性评估复核</h3>
        <article v-for="recheck in rechecks" :key="recheck.id" class="recheck-card" :data-testid="`abundance-recheck-${recheck.id}`">
          <header class="recheck-head">
            <strong>{{ recheck.recheck_no }} · {{ recheck.station }}</strong>
            <span class="badge" :class="recheck.can_proceed ? 'badge-accepted' : 'badge-pending_correction'">
              {{ recheck.status }}
            </span>
          </header>
          <p :data-testid="`abundance-recheck-message-${recheck.id}`">{{ recheck.message }}</p>
          <p class="page-desc">
            实际使用 {{ recheck.accepted_sample_count }} 条已受理且可追溯样本，
            丰富度 {{ recheck.richness }}，待修正 {{ recheck.pending_correction_count }} 条，
            退回 {{ recheck.rejected_count }} 条；同一次复核只计算明确受理的样本。
          </p>
          <table class="data-table" :data-testid="`abundance-used-${recheck.id}`">
            <thead>
              <tr><th>原文件行</th><th>样本编号</th><th>物种</th><th>丰度</th><th>单位</th><th>零丰度</th><th>受理样本号</th></tr>
            </thead>
            <tbody>
              <tr v-for="sample in recheck.used_samples" :key="sample.row_no">
                <td>{{ sample.row_no }}</td>
                <td>{{ sample.sample_no }}</td>
                <td>{{ sample.taxon }}</td>
                <td>{{ sample.abundance }}</td>
                <td>{{ sample.unit_canonical || sample.unit }}</td>
                <td>{{ sample.zero_measured ? '是' : '否' }}</td>
                <td>{{ sample.accepted_sample_id }}</td>
              </tr>
              <tr v-if="!recheck.used_samples.length">
                <td colspan="7" class="empty-state">没有可用于本次复核的已受理样本</td>
              </tr>
            </tbody>
          </table>
          <div v-if="recheck.excluded_rows.length" class="excluded-block">
            <h4>不能用于本次复核的行</h4>
            <ul>
              <li v-for="row in recheck.excluded_rows" :key="row.row_no" class="excluded-item">
                第{{ row.row_no }}行 {{ row.taxon || row.sample_no || '' }}：{{ row.message }}
              </li>
            </ul>
          </div>
        </article>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  correctLedgerRow,
  createRecheck,
  importBatch,
  listImportLedgers,
  listRechecks,
  retryAcceptance,
} from '@/api/abundance-service'
import type { ImportLedger, ImportRowInput, LedgerSummary, Recheck } from '@/api/abundance-service'
import { fetchJson } from '@/api/client'

type VoyageRow = { id: number; 航次编号: string; 调查海域: string; 航次状态: string }
type StationRow = { id: number; 站点名称: string; 站点编号: string; 所属海域: string }
type BatchView = {
  ledger_no: string
  message: string
  summary: LedgerSummary
}

const voyages = ref<VoyageRow[]>([])
const stations = ref<StationRow[]>([])
const ledgers = ref<ImportLedger[]>([])
const selectedLedger = ref<ImportLedger | null>(null)
const rechecks = ref<Recheck[]>([])
const corrections = reactive<Record<number, string>>({})
const recheckAssessor = ref('')
const recheckAssessmentId = ref('')
const errorMessage = ref('')
const notice = ref('')
const importing = ref(false)
const rechecking = ref(false)
const lastBatch = ref<BatchView | null>(null)

const form = reactive({
  voyage_no: '',
  station: '',
  file_name: '',
  rowsText: '',
})

const SAMPLE_ROWS = [
  '行号\t样本编号\t站号\t海域\t物种\t丰度\t单位',
  '1\tHH-2026-001\tBH-001\t黄海\t圆筛藻\t1250\tcells/L',
  '2\tHH-2026-002\tBH-001\t黄海\t骨条藻\t0\tcells/L',
  '3\tHH-2026-003\tBH-001\t黄海\t夜光藻\t860\tcells/L',
  '4\tHH-2026-004\tBH-001\t黄海\t中华哲水蚤\t350\t',
].join('\n')

function fillSample() {
  form.voyage_no = 'VOY-2026001'
  form.station = '黄海监测站'
  form.file_name = '黄海夏季浮游生物丰度表.xlsx'
  form.rowsText = SAMPLE_ROWS
  notice.value = '已填入黄海示例：前三行正常，第四行缺单位。'
}

const HEADER_ALIASES: Record<string, keyof ImportRowInput> = {
  行号: 'row_no',
  row_no: 'row_no',
  样本编号: 'sample_no',
  样本号: 'sample_no',
  sample_no: 'sample_no',
  站号: 'station_no',
  站点编号: 'station_no',
  station_no: 'station_no',
  站点: 'station_name',
  站点名称: 'station_name',
  海域: 'sea_area',
  所属海域: 'sea_area',
  sea_area: 'sea_area',
  航次编号: 'voyage_no',
  物种: 'taxon',
  物种名称: 'taxon',
  taxon: 'taxon',
  丰度: 'abundance',
  个体密度: 'abundance',
  abundance: 'abundance',
  单位: 'unit',
  unit: 'unit',
}

function parseRows(text: string): ImportRowInput[] {
  const trimmed = text.trim()
  if (!trimmed) return []
  if (trimmed.startsWith('[')) {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>[]
    return parsed.map((raw, index) => {
      const row: ImportRowInput = { sample_no: '' }
      for (const [key, value] of Object.entries(raw)) {
        const field = HEADER_ALIASES[key] ?? (key as keyof ImportRowInput)
        if (field === 'row_no') row.row_no = Number(value)
        else (row as Record<string, unknown>)[field] = value === null ? '' : String(value)
      }
      if (!row.row_no) row.row_no = index + 1
      return row
    })
  }
  const lines = trimmed.split(/\r?\n/).filter((line) => line.trim() !== '')
  const delimiter = lines[0].includes('\t') ? '\t' : ','
  const headers = lines[0].split(delimiter).map((cell) => cell.trim().replace(/^﻿/, ''))
  return lines.slice(1).map((line, index) => {
    const cells = line.split(delimiter)
    const row: ImportRowInput = { sample_no: '', row_no: index + 1 }
    headers.forEach((header, cellIndex) => {
      const field = HEADER_ALIASES[header]
      if (!field) return
      const value = (cells[cellIndex] ?? '').trim()
      if (field === 'row_no') {
        row.row_no = value ? Number(value) : index + 1
      } else {
        ;(row as Record<string, unknown>)[field] = value
      }
    })
    return row
  })
}

async function submitImport() {
  errorMessage.value = ''
  notice.value = ''
  let rows: ImportRowInput[]
  try {
    rows = parseRows(form.rowsText)
  } catch {
    errorMessage.value = '数据行格式无法解析，请使用制表符分隔或 JSON 数组'
    return
  }
  if (!rows.length) {
    errorMessage.value = '请先粘贴原文件数据行'
    return
  }
  importing.value = true
  try {
    const result = await importBatch({
      voyage_no: form.voyage_no,
      station: form.station,
      file_name: form.file_name,
      rows,
    })
    if (!result.ok || !result.ledger || !result.summary) throw new Error(result.message)
    lastBatch.value = {
      ledger_no: result.ledger.ledger_no,
      message: result.message,
      summary: result.summary,
    }
    notice.value = result.message
    await reloadLedgers()
    const ledger = ledgers.value.find((item) => item.id === result.ledger?.id)
    if (ledger) await selectLedger(ledger)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function selectLedger(ledger: ImportLedger) {
  const latest = await fetchJson<ImportLedger>(`/api/abundance-import/ledgers/${ledger.id}`)
  selectedLedger.value = latest
  const payload = await listRechecks(latest.id)
  rechecks.value = payload.items
}

async function reloadLedgers() {
  errorMessage.value = ''
  try {
    const payload = await listImportLedgers(form.station)
    ledgers.value = payload.items
    if (selectedLedger.value) {
      const still = payload.items.find((item) => item.id === selectedLedger.value?.id)
      if (still) await selectLedger(still)
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入账读取失败'
  }
}

async function submitCorrection(rowNo: number) {
  if (!selectedLedger.value) return
  errorMessage.value = ''
  notice.value = ''
  const unit = (corrections[rowNo] ?? '').trim()
  if (!unit) {
    errorMessage.value = '请填写要补填的单位'
    return
  }
  try {
    const result = await correctLedgerRow(selectedLedger.value.id, rowNo, { unit })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    corrections[rowNo] = ''
    await reloadLedgers()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补填单位失败'
  }
}

async function submitRetry() {
  if (!selectedLedger.value) return
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await retryAcceptance(selectedLedger.value.id)
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    await reloadLedgers()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重试受理失败'
  }
}

async function submitRecheck() {
  if (!selectedLedger.value) return
  errorMessage.value = ''
  notice.value = ''
  rechecking.value = true
  try {
    const assessmentId = recheckAssessmentId.value.trim()
    const result = await createRecheck(selectedLedger.value.id, {
      assessor: recheckAssessor.value.trim(),
      station: selectedLedger.value.station,
      assessment_id: assessmentId ? Number(assessmentId) : undefined,
    })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    await selectLedger(selectedLedger.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '发起复核失败'
  } finally {
    rechecking.value = false
  }
}

onMounted(async () => {
  try {
    const voyagePayload = await fetchJson<{ items: VoyageRow[] }>('/api/research_voyage?size=200')
    voyages.value = voyagePayload.items
    const stationPayload = await fetchJson<{ items: StationRow[] }>('/api/station_register?size=200')
    stations.value = stationPayload.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '基础数据读取失败'
  }
  await reloadLedgers()
})
</script>

<style scoped>
.abundance-rows {
  display: block;
  margin-bottom: 12px;
}
.abundance-rows textarea {
  width: 100%;
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
}
.result-block {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
}
.result-block h3 {
  margin: 0 0 8px;
  font-size: 15px;
}
.row-selected {
  background: #eff6ff;
}
.badge {
  display: inline-block;
  border-radius: 999px;
  padding: 1px 8px;
  font-size: 12px;
}
.badge-accepted {
  background: #dcfce7;
  color: #166534;
}
.badge-pending_correction {
  background: #fef3c7;
  color: #92400e;
}
.badge-rejected {
  background: #fee2e2;
  color: #991b1b;
}
.badge-zero {
  color: #0f766e;
  margin-left: 4px;
}
.excluded-note {
  display: block;
  color: #b42318;
  font-size: 11px;
}
.excluded-item {
  color: #b42318;
  font-size: 12px;
}
.recheck-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px;
  margin-bottom: 10px;
}
.recheck-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.notice-banner {
  background: #ecfdf3;
  border: 1px solid #a6f4c5;
  color: #067647;
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 13px;
  margin-bottom: 12px;
}
.error-banner {
  background: #fef3f2;
  border: 1px solid #fecdca;
  color: #b42318;
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 13px;
  margin-bottom: 12px;
}
</style>
