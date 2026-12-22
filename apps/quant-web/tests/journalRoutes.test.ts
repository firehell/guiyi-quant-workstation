import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isJournalFill, journalFillLink, journalFillTarget, mergePendingFills } from '../src/utils/journalRoutes.ts'
import type { JournalFill, PendingFills, PendingSource } from '../src/api/tradeJournal.ts'

const day = '2026-11-30'
const run = 'four-644:2026'
const link = journalFillLink('HTDY_LOCAL_PAPER', run, day, '1234567890123456789')
const fill: JournalFill = {
  trading_day: day, native_id: '12', occurred_at: '2026-11-27T21:00:30+08:00', contract: 'JM2701', direction: 'SHORT',
  action: 'CLOSE', case_id: null, price: '1000.50', fee: null, quantity: 1,
}

test('keeps original trading day, run and decimal ledger sequence without numeric conversion', () => {
  assert.deepEqual(link, { name: 'trade-journal', query: {
    day, tab: 'cases', caseMode: 'fills', fillSource: 'HTDY_LOCAL_PAPER', fillScope: run, fillId: '1234567890123456789',
  } })
  assert.deepEqual(journalFillTarget(link.query, day), { source: 'HTDY_LOCAL_PAPER', scope: run, nativeId: link.query.fillId })
  for (const source of ['SUBING_PAPER', 'SIMNOW'] as const) {
    const old = journalFillLink(source, 'original', day, 'native:id')
    assert.deepEqual(journalFillTarget(old.query, day), { source, scope: 'original', nativeId: 'native:id' })
  }
  assert.equal(journalFillTarget({ day }, day)?.source, 'SUBING_PAPER')
})

test('malformed source, day, scope or native ID never falls back to another fill or account', () => {
  for (const patch of [
    { fillSource: undefined }, { fillSource: 'constructor' }, { fillSource: ['SIMNOW'] }, { fillScope: '  ' },
    { fillScope: ['other'] }, { day: '2026-11-31' }, { day: undefined }, { day: '2026-11-27' },
    ...['', ' 3', '0', '01', '1.0', '-2', '1e3', ['2', '3'], null].map(fillId => ({ fillId })),
  ]) assert.equal(journalFillTarget({ ...link.query, ...patch }, day), null)
  assert.equal(journalFillTarget({ fillSource: 'INVALID' }, day), null)
  assert.equal(journalFillTarget({ fillSource: null }, day), null)
  assert.equal(isJournalFill(fill, 'HTDY_LOCAL_PAPER', day, 'JM'), true)
  assert.equal(isJournalFill({ ...fill, native_id: '00' }, 'HTDY_LOCAL_PAPER'), false)
  assert.equal(isJournalFill(fill, 'HTDY_LOCAL_PAPER', '2026-11-27'), false)
  assert.equal(isJournalFill(fill, 'SUBING_PAPER', day, 'J'), false)
  assert.equal(isJournalFill({ ...fill, contract: 'JM8888' }, 'SUBING_PAPER'), false)
})

test('interleaves account pages by instant preserving native order on ties and independent status', () => {
  const result = (source: PendingSource, items: JournalFill[]): PendingFills => ({
    source, items, status: 'AVAILABLE', scope: source, total: items.length, matched_total: items.length,
    next_offset: null, component_version: 'test',
  })
  const a = result('SUBING_PAPER', [{ ...fill, native_id: 'z' }, { ...fill, native_id: 'a' }])
  const b = result('HTDY_LOCAL_PAPER', [{ ...fill, occurred_at: '2026-11-27T13:01:00Z' }, { ...fill, native_id: '11' }])
  assert.deepEqual(mergePendingFills({ HTDY_LOCAL_PAPER: b, SUBING_PAPER: a }).map(row => row.fill.native_id), ['12', 'z', 'a', '11'])
  assert.deepEqual(mergePendingFills({ HTDY_LOCAL_PAPER: b, SUBING_PAPER: { ...a, status: 'UNAVAILABLE' } })
    .map(row => row.source), ['HTDY_LOCAL_PAPER', 'HTDY_LOCAL_PAPER'])
  b.items[1].occurred_at = '2026-11-27T13:00:30.000001Z'
  assert.deepEqual(mergePendingFills({ SUBING_PAPER: a, HTDY_LOCAL_PAPER: b }).map(row => row.fill.native_id), ['12', '11', 'z', 'a'])
})
