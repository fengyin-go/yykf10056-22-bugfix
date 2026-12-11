import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  options: { requestId?: string; operator?: string } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({
      action,
      request_id: options.requestId,
      operator: options.operator,
    }),
  })
  return await response.json()
}

/** 按原发布申请号取回核验回执；响应丢失后用同一个申请号继续办理。 */
export async function fetchReleaseReceipt(requestId: string): Promise<Record<string, unknown>> {
  const response = await request(`/api/business/release-receipt/${encodeURIComponent(requestId)}`)
  const payload = await response.json()
  if (!response.ok) throw new Error(String(payload.detail ?? '核验回执读取失败'))
  return payload
}

export async function continueRelease(requestId: string, operator?: string): Promise<Record<string, unknown>> {
  const query = operator ? `?${new URLSearchParams({ operator })}` : ''
  const response = await request(
    `/api/business/release-receipt/${encodeURIComponent(requestId)}/continue${query}`,
    { method: 'POST' },
  )
  const payload = await response.json()
  if (!response.ok) throw new Error(String(payload.detail ?? '原发布继续办理失败'))
  return payload
}

/** 变更核验回执：这笔签收被哪次发布消费，还是归下次发布。 */
export async function fetchChangeVerification(changeId: number): Promise<Record<string, unknown>> {
  const response = await request(`/api/business/change-verify/${changeId}`)
  const payload = await response.json()
  if (!response.ok) throw new Error(String(payload.detail ?? '变更核验回执读取失败'))
  return payload
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

/** 跨模块业务 API */
export async function fetchBusinessApi(endpoint: string): Promise<Record<string, unknown>> {
  const response = await request(`/api/business/${endpoint}`)
  if (!response.ok) throw new Error('跨模块数据加载失败')
  return response.json()
}

/** 跨模块路由映射：当前页面关联哪些跨模块接口 */
export const CROSS_MODULE_MAP: Record<string, Array<{ label: string; endpoint: string }>> = {
  field: [
    { label: '土壤检测匹配', endpoint: 'field-soil' },
    { label: '灌溉水源匹配', endpoint: 'field-water' },
  ],
  seed: [
    { label: '种植计划关联', endpoint: 'seed-seaplan' },
  ],
  fertilize: [
    { label: '肥力质检建议', endpoint: 'fertilize-quality' },
  ],
  pesticide: [
    { label: '药残检测建议', endpoint: 'pesticide-quality' },
  ],
  harvest: [
    { label: '仓储入库建议', endpoint: 'harvest-storage' },
  ],
  drying: [
    { label: '水分质检建议', endpoint: 'drying-quality' },
  ],
  task: [
    { label: '农机调配匹配', endpoint: 'task-machine' },
  ],
  change: [
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
    { label: '变更核验回执', endpoint: 'change-verify' },
  ],
  progress: [
    { label: '全模块看板', endpoint: 'progress-dashboard' },
  ],
  handover: [
    { label: '未完成项冻结', endpoint: 'handover-freeze' },
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
  ],
  seasonplan: [
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
    { label: '全模块看板', endpoint: 'progress-dashboard' },
  ],
}
