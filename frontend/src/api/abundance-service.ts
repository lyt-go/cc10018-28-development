import { request } from './client'

/** 物种丰度导入账：一份账归属一次航次的一个选定站点。 */
export type AbundanceRow = {
  row_no: number
  file_key: string
  file_name: string
  sample_no: string
  sample_identity: string
  station_no: string
  station_name: string
  sea_area: string
  voyage_no: string
  taxon: string
  abundance_raw: string
  abundance: number | null
  unit: string
  unit_canonical: string | null
  zero_measured: boolean
  admission: string
  admission_code: 'accepted' | 'pending_correction' | 'rejected'
  accepted: boolean
  accepted_at: string | null
  accepted_sample_id: string | null
  issue: string
  revision: number
  excluded_from_rechecks: { recheck_id: number; recheck_no: string; station: string; message: string }[]
  cannot_be_used_for_rechecks: string[]
  written?: boolean
  already_accepted?: boolean
  traceable_to_original_row?: boolean
}

export type LedgerSummary = {
  row_count: number
  accepted: number
  pending_correction: number
  rejected: number
  zero_abundance: number
  richness: number
  batch_row_count?: number
  newly_accepted?: number
  already_accepted?: number
  duplicate_skipped?: number
}

export type ImportLedger = {
  id: number
  ledger_no: string
  voyage_no: string
  voyage_id: number | null
  sea_area: string
  station: string
  station_no: string
  file_key: string
  file_name: string
  created_at: string
  updated_at: string
  summary: LedgerSummary
  rows: AbundanceRow[]
  rechecks: { id: number; recheck_no: string; status: string; created_at: string }[]
}

export type BatchResult = {
  ok: boolean
  message: string
  created?: boolean
  reused?: boolean
  ledger?: ImportLedger
  rows?: AbundanceRow[]
  summary?: LedgerSummary
}

export type UsedSample = {
  row_no: number
  sample_no: string
  sample_identity: string
  taxon: string
  abundance: number | null
  abundance_raw: string
  unit: string
  unit_canonical: string | null
  zero_measured: boolean
  file_key: string
  accepted_sample_id: string | null
  traceable_to_original_row: boolean
}

export type Recheck = {
  id: number
  recheck_no: string
  ledger_id: number
  ledger_no: string
  voyage_no: string
  station: string
  station_no: string
  sea_area: string
  assessor: string
  assessment_id: number | null
  created_at: string
  computed_at: string
  status: string
  decision: 'use_accepted_rows' | 'wait_for_correction'
  can_proceed: boolean
  wait_required: boolean
  uses_accepted_only: boolean
  accepted_sample_count: number
  pending_correction_count: number
  rejected_count: number
  excluded_count: number
  richness: number
  species: string[]
  used_samples: UsedSample[]
  excluded_rows: { row_no: number; sample_no: string; taxon: string; admission: string; issue: string; message: string }[]
  pending_corrections: { row_no: number; sample_no: string; taxon: string; unit: string; abundance_raw: string; issue: string }[]
  message: string
}

export type ImportRowInput = {
  row_no?: number
  sample_no: string
  station_no?: string
  station_name?: string
  sea_area?: string
  voyage_no?: string
  taxon?: string
  abundance?: string
  unit?: string
}

async function readJson<T>(response: Response, fallback: string): Promise<T> {
  let data: unknown
  try {
    data = await response.json()
  } catch {
    throw new Error(fallback)
  }
  if (!response.ok) {
    // FastAPI 的错误体是 {detail: "..."}，保留给页面显示。
    const detail = (data as { detail?: string } | null)?.detail
    throw new Error(detail || fallback)
  }
  return data as T
}

type ActionEnvelope<E> = { ok: boolean; message: string; entry: E | null }

/** 动作接口统一返回 {ok,message,entry}，这里摊平成页面直接用的形状。 */
function unwrap<E extends object>(data: ActionEnvelope<E>): { ok: boolean; message: string } & Partial<E> {
  const merged: Record<string, unknown> = { ok: data.ok, message: data.message }
  return Object.assign(merged, data.entry ?? {}) as { ok: boolean; message: string } & Partial<E>
}

export async function importBatch(payload: {
  voyage_no: string
  station: string
  file_name?: string
  file_key?: string
  rows: ImportRowInput[]
}): Promise<BatchResult> {
  const response = await request('/api/abundance-import/batches', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  // 业务失败（ok=false）也是 200，直接交给页面展示。
  const data = await readJson<ActionEnvelope<Omit<BatchResult, 'ok' | 'message'>>>(response, '导入请求失败')
  return unwrap(data)
}

export async function lookupLedgerRow(params: {
  file_key?: string
  file_name?: string
  row_no?: number
  voyage_no?: string
  station?: string
}): Promise<{
  ok: boolean
  message: string
  ledger: ImportLedger | null
  row: AbundanceRow | null
  matches: { ledger_id: number; ledger_no: string; voyage_no: string; station: string; row: AbundanceRow }[]
}> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value))
  }
  return await readJson(await request(`/api/abundance-import/lookup?${query}`), '查已受理结果失败')
}

export async function listImportLedgers(station = ''): Promise<{
  items: ImportLedger[]
  total: number
}> {
  const query = station ? `?station=${encodeURIComponent(station)}` : ''
  return await readJson(await request(`/api/abundance-import/ledgers${query}`), '导入账列表读取失败')
}

export async function correctLedgerRow(
  ledgerId: number,
  rowNo: number,
  payload: { unit?: string; abundance?: string; sample_no?: string },
): Promise<{ ok: boolean; message: string; ledger?: ImportLedger; row?: AbundanceRow; sample_no_preserved?: boolean }> {
  const data = await readJson<ActionEnvelope<{ ledger: ImportLedger; row: AbundanceRow; sample_no_preserved: boolean }>>(
    await request(`/api/abundance-import/ledgers/${ledgerId}/rows/${rowNo}/corrections`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
    '补填单位失败',
  )
  return unwrap(data)
}

export async function retryAcceptance(
  ledgerId: number,
): Promise<{ ok: boolean; message: string; ledger?: ImportLedger; summary?: LedgerSummary }> {
  const data = await readJson<ActionEnvelope<{ ledger: ImportLedger; summary: LedgerSummary }>>(
    await request(`/api/abundance-import/ledgers/${ledgerId}/retry-acceptance`, { method: 'POST' }),
    '重试受理失败',
  )
  return unwrap(data)
}

export async function createRecheck(
  ledgerId: number,
  payload: { assessor?: string; station?: string; assessment_id?: number },
): Promise<{ ok: boolean; message: string; recheck?: Recheck; can_proceed?: boolean; wait_required?: boolean }> {
  const data = await readJson<ActionEnvelope<{ recheck: Recheck; can_proceed: boolean; wait_required: boolean }>>(
    await request(`/api/abundance-import/ledgers/${ledgerId}/rechecks`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
    '发起复核失败',
  )
  return unwrap(data)
}

export async function listRechecks(
  ledgerId: number,
): Promise<{ items: Recheck[]; total: number }> {
  return await readJson(
    await request(`/api/abundance-import/ledgers/${ledgerId}/rechecks`),
    '复核结果读取失败',
  )
}
