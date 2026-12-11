/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  receipt?: ReleaseReceipt | null
}

export type ReceiptChange = {
  id: number
  reason?: string
  matched_fields?: string[]
  consumed_by_request_id?: string
  [field: string]: unknown
}

export type ReleaseReceipt = {
  request_id: string
  receipt_no: string
  plan_id: number
  plan_version: string
  covered_fields: string[]
  status: '阻塞' | '已生效'
  consumed_changes: ReceiptChange[]
  blocking_changes: ReceiptChange[]
  out_of_scope_changes: ReceiptChange[]
  already_consumed_changes: ReceiptChange[]
  attempts: { attempt: number; status: string; blocking_change_ids: number[]; consumed_change_ids: number[]; at: string }[]
  [field: string]: unknown
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
