import type { NewowMessage } from './newowMessages.ts'

export interface UnifiedMessageQuery {
  startDay: string
  endDay: string
  symbol: string
  strategy: string
  frequency: string
  search: string
}

export function messageQueryIdentity(query: UnifiedMessageQuery): string {
  return JSON.stringify([query.startDay, query.endDay, query.symbol, query.strategy, query.frequency, query.search])
}

export interface UnifiedMessage {
  source: 'newow'
  id: string
  bar_end: string
  symbol: string
  event: NewowMessage
}

interface NewowMessageSource {
  status: 'ready' | 'unavailable'
  truncated: boolean
  limit: number
  window_days?: number
  scanned_count?: number
  scan_batches?: number
  excluded_streams?: number
  scope?: string
}

export interface UnifiedMessagePage {
  dataset_hash?: string
  items: UnifiedMessage[]
  next_cursor: string | null
  resume_cursor?: string | null
  available_count: number
  coverage: 'complete' | 'partial'
  snapshot: { cutoff: string }
  sources: { newow: NewowMessageSource }
}

export async function getMarketMessages(query: UnifiedMessageQuery, signal: AbortSignal, cursor?: string, resumeCount?: number): Promise<UnifiedMessagePage> {
  const { default: request } = await import('./request.ts')
  return request.get<never, UnifiedMessagePage>('/api/market/messages', {
    signal,
    timeout: 60_000,
    params: {
      start_day: query.startDay,
      end_day: query.endDay,
      symbol: query.symbol || undefined,
      strategy: query.strategy || undefined,
      frequency: query.frequency || undefined,
      search: query.search.trim() || undefined,
      cursor,
      resume_count: cursor ? undefined : resumeCount,
    },
  })
}
