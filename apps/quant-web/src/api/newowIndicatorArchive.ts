import { previewInstant } from '../utils/candidatePreviewInstant.ts'
import { isRecordingTradingDay } from '../utils/newowRecording.ts'

export type ArchivedNewowIndicators = {
  status: 'ready'; receipt: string; trading_day: string; cutoff: string; revision: string; pane_data: Record<string, unknown>
}
type ArchiveResult = ArchivedNewowIndicators | { status: 'pending'; receipt: null }

function waitForPublication(delay: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    function abort() { clearTimeout(timer); reject(signal.reason) }
    const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, delay)
    if (signal.aborted) abort()
    else signal.addEventListener('abort', abort, { once: true })
  })
}

export async function readNewowIndicatorArchive(product: string, frequency: string, signal: AbortSignal,
  options: { request?: () => Promise<ArchiveResult>; wait?: (delay: number, signal: AbortSignal) => Promise<void> } = {},
): Promise<ArchivedNewowIndicators | null> {
  const fetchArchive = options.request ?? (async () => {
    const { default: request } = await import('./request.ts')
    return request.get<never, ArchiveResult>('/market/newow/archived-indicators', { params: { product, frequency }, signal })
  })
  const wait = options.wait ?? waitForPublication
  const delays = [5_000, 15_000, ...Array<number>(14).fill(60_000)]
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted()
    const result = await fetchArchive()
    signal.throwIfAborted()
    if (result?.status === 'ready' && /^[a-f0-9]{64}$/.test(result.receipt)
      && /^[a-f0-9]{64}$/.test(result.revision) && isRecordingTradingDay(result.trading_day)
      && typeof result.cutoff === 'string' && previewInstant(result.cutoff) !== null
      && result.pane_data && typeof result.pane_data === 'object' && !Array.isArray(result.pane_data)) return result
    if (result?.status !== 'pending' || result.receipt !== null) throw new Error('NEWOW_INDICATOR_ARCHIVE_INVALID')
    const delay = delays[attempt]
    if (delay === undefined) return null
    await wait(delay, signal)
  }
}
