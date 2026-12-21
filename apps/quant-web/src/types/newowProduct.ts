import type { NewowFrequency, NewowStrategy } from './marketDetail.ts'

export {
  NEWOW_FREQUENCIES as NEWOW_PRODUCT_FREQUENCIES,
  NEWOW_STRATEGIES as NEWOW_PRODUCT_STRATEGIES,
} from './marketDetail.ts'
export type NewowProductStrategy = NewowStrategy
export type NewowProductFrequency = NewowFrequency

export interface NewowDeferredFrequency {
  readonly frequency: NewowProductFrequency
  readonly reason_code: string
}

export interface NewowDeferredSection {
  readonly section: NewowProductSection
  readonly reason_code: string
}

export interface NewowProductCapabilities {
  readonly schema_version: 'newow_product_capabilities_v3' | 'newow_product_capabilities_v4' | 'newow_product_capabilities_v5' | 'newow_product_capabilities_v6' | 'newow_product_capabilities_v7' | 'newow_product_capabilities_v8' | 'newow_product_capabilities_v9' | 'newow_product_capabilities_v10' | 'newow_product_capabilities_v11' | 'newow_product_capabilities_v12' | 'newow_product_capabilities_v13' | 'newow_product_capabilities_v14' | 'newow_product_capabilities_v15' | 'newow_product_capabilities_v16' | 'newow_product_capabilities_v17' | 'newow_product_capabilities_v18' | 'newow_product_capabilities_v19' | 'newow_product_capabilities_v20' | 'newow_product_capabilities_v21' | 'newow_product_capabilities_v22' | 'newow_product_capabilities_v23' | 'newow_product_capabilities_v24' | 'newow_product_capabilities_v25' | 'newow_product_capabilities_v26' | 'newow_product_capabilities_v27' | 'newow_product_capabilities_v28' | 'newow_product_capabilities_v29' | 'newow_product_capabilities_v30' | 'newow_product_capabilities_v31' | 'newow_product_capabilities_v32' | 'newow_product_capabilities_v33' | 'newow_product_capabilities_v34' | 'newow_product_capabilities_v35' | 'newow_product_capabilities_v36' | 'newow_product_capabilities_v37' | 'newow_product_capabilities_v38' | 'newow_product_capabilities_v39' | 'newow_product_capabilities_v40'
  readonly release_stage: 'daily' | 'daily_weekly_candidate' | 'au_daily_weekly_hourly_candidate' | 'pd_pt_hourly_candidate' | 'ap_hourly_candidate' | 'daily_weekly' | 'rb_intraday_candidate' | 'black_steel_intraday_candidate' | 'single_product_intraday_candidate' | 'daily_weekly_intraday_history' | 'daily_weekly_hourly_current' | 'daily_weekly_intraday_current'
  readonly open_frequencies: readonly ['1d'] | readonly ['1d', '1w'] | readonly ['1d', '1w', '60m'] | readonly ['1d', '60m'] | readonly ['1m', '15m', '30m', '60m', '1d', '1w'] | readonly ['5m', '15m', '30m', '60m', '1d', '1w']
  readonly weekly_products?: readonly string[]
  readonly intraday_products?: readonly string[]
  readonly intraday_as_of?: string | null
  readonly latest_completed_frequencies?: readonly NewowProductFrequency[]
  readonly strategy_frequencies?: Readonly<Record<NewowProductStrategy | 'dual', readonly NewowProductFrequency[]>>
  readonly deferred_frequencies:
    | readonly [NewowDeferredFrequency, NewowDeferredFrequency]
    | readonly [NewowDeferredFrequency]
    | readonly []
  readonly open_sections: readonly ['chart', 'auxiliary', 'reference', 'comparator']
  readonly deferred_sections: readonly [NewowDeferredSection]
}

export interface NewowHistoricalSnapshot {
  readonly schema_version: 'newow_historical_snapshot_v1'
  readonly product: string
  readonly strategy: NewowProductStrategy
  readonly frequency: NewowProductFrequency
  readonly series_kind: 'actual_dominant'
  readonly trading_day: string
  readonly as_of: string
  readonly validated_sections: readonly ['chart', 'zhaoyao_mirror']
}

export interface NewowDailySnapshot {
  readonly schema_version: 'newow_daily_snapshot_v1'
  readonly product: string
  readonly strategy: NewowProductStrategy
  readonly frequency: '1d'
  readonly series_kind: 'actual_dominant'
  readonly requested_at: string
  readonly expected_trading_day: string
  readonly available_trading_day: string
  readonly as_of: string
  readonly freshness: 'current' | 'pending_update'
}

export interface NewowWeeklySnapshot {
  readonly schema_version: 'newow_weekly_snapshot_v1'
  readonly product: string
  readonly strategy: NewowProductStrategy
  readonly frequency: '1w'
  readonly series_kind: 'actual_dominant'
  readonly requested_at: string
  readonly expected_period_end: string
  readonly available_period_end: string
  readonly as_of: string
  readonly freshness: 'current' | 'pending_update'
  readonly current_context: { readonly status: 'known' | 'unknown'; readonly physical_contract: string | null }
}

export interface NewowIntradaySnapshot extends Omit<NewowDailySnapshot, 'schema_version' | 'frequency'> {
  readonly schema_version: 'newow_intraday_snapshot_v1'
  readonly frequency: '5m' | '15m' | '30m' | '60m'
}

export const NEWOW_PRODUCT_SECTIONS = ['chart', 'auxiliary', 'reference', 'explanation', 'comparator'] as const
export type NewowProductSection = (typeof NEWOW_PRODUCT_SECTIONS)[number]
export type NewowAuxiliaryComponent = 'macd' | 'main_force_control' | 'up_down_energy' | 'trend_reversal' | 'zhaoyao_mirror' | 'cup_handle'

export interface NewowProductIdentity {
  readonly product: string
  readonly strategy: NewowProductStrategy
  readonly frequency: NewowProductFrequency
  readonly seriesKind: 'actual_dominant'
}

export type NewowInputQualityPolicy = 'newow_input_quality_v1' | 'newow_daily_input_quality_v2' | 'newow_weekly_input_quality_v2'

export interface NewowProductWireIdentity {
  readonly product: string
  readonly strategy: NewowProductStrategy
  readonly frequency: NewowProductFrequency
  readonly series_kind: 'actual_dominant'
  readonly profile_id: string
  readonly formula_versions: readonly string[]
  readonly input_quality_policy?: NewowInputQualityPolicy
}

export type NewowRuntimeStatus = 'ready' | 'warming' | 'unavailable' | 'not_applicable' | 'evidence_required'
export type NewowEvidenceStatus = 'ACTIVE_CODE_VERIFIED' | 'RESEARCH_EVIDENCE_ONLY' | 'EVIDENCE_REQUIRED' | 'OUT_OF_SCOPE'

export interface NewowFeatureStatus {
  readonly status: NewowRuntimeStatus
  readonly evidence_status: NewowEvidenceStatus
  readonly reason_code: string | null
}

export interface NewowSharedInputProof {
  readonly schema_version: 'newow_shared_input_proof_v1'
  readonly market_input_sha256: string
  readonly auxiliary_input_sha256: string | null
}

export interface NewowProductMeta {
  readonly schema_version: 'newow_product_detail_v4'
  readonly identity: NewowProductWireIdentity
  readonly as_of: string
  readonly read_at: string
  readonly input_content_sha256: string
  readonly shared_input_proof?: NewowSharedInputProof
  readonly data_revision_identity: string | null
  readonly snapshot_token: string | null
  readonly reference_model_version: 'newow_marker_reference_zero_cost_v4' | 'newow_trueup_reference_zero_cost_v1' | 'newow_gap_fill_reference_zero_cost_v1'
  readonly futures_adaptation_version:
    | 'newow_futures_quality_segment_v3'
    | 'newow_futures_daily_quality_segment_v4'
    | 'newow_futures_weekly_quality_segment_v1'
    | 'newow_futures_weekly_quality_segment_v2'
}

export interface NewowProductBar {
  readonly bar_end: string
  readonly trading_day: string
  readonly open: string
  readonly high: string
  readonly low: string
  readonly close: string
  readonly volume: number
  readonly open_interest: number | null
  readonly physical_contract: string
  readonly segment_id: string
  readonly calculation_segment_id: string
  readonly source_identity: string
  readonly observation_eligible: boolean
  readonly completed: true
}

export interface NewowProductFrame {
  readonly bar_end: string
  readonly main_state: 'BUILD' | 'HOLD' | 'CLEAR' | 'FLAT' | 'UNAVAILABLE'
  readonly main_values: Readonly<Record<string, string | null>>
  readonly status: NewowFeatureStatus
  readonly action_ids: readonly string[]
  readonly hint_ids: readonly string[]
}

export interface NewowTrendChannelPoint {
  readonly bar_end: string
  readonly upper: string | null
  readonly lower: string | null
  readonly formula_version: 'newow_hhv_llv_channel_page_v1'
  readonly status: NewowFeatureStatus
  readonly physical_contract: string
  readonly segment_id: string
  readonly source_identity: string
  readonly calculation_segment_id: string
}

export interface NewowChartPriceReference { readonly surface: 'chart_legend'; readonly frequency: NewowProductFrequency; readonly as_of: string; readonly anchor_bar_end: string; readonly physical_contract: string; readonly segment_id: string; readonly calculation_segment_id: string; readonly input_sha256: string; readonly formula_version: 'newow_chart_legend_hhv_llv10_page_v1'; readonly adapter_version: 'newow_chart_price_projection_v1'; readonly target: { readonly raw: string | null; readonly display: string | null; readonly status: NewowFeatureStatus }; readonly absorb: { readonly raw: string | null; readonly display: string | null; readonly status: NewowFeatureStatus } }

export interface NewowTrendChannelLayer {
  readonly kind: 'trend_channel'
  readonly period: 10
  readonly formula_version: 'newow_hhv_llv_channel_page_v1'
  readonly points: readonly NewowTrendChannelPoint[]
}

export interface NewowProductAction {
  readonly signal_id: string
  readonly kind: 'BUILD' | 'CLEAR'
  readonly bar_end: string
  readonly trading_day: string
  readonly reference_price: string
  readonly anchor_price?: string | null
  readonly physical_contract: string
  readonly segment_id: string
  readonly calculation_segment_id: string
  readonly related_build_id: string | null
  readonly trade_eligibility: 'ELIGIBLE' | 'WARMUP_ONLY' | 'NO_ELIGIBLE_ENTRY' | 'INITIAL_CLEAR_NO_ENTRY'
  readonly sequence: number
}

export interface NewowProductHint {
  readonly hint_id: string
  readonly kind: string
  readonly bar_end: string
  readonly known_at: string
  readonly anchor_price: string | null
  readonly physical_contract: string
  readonly segment_id: string
  readonly calculation_segment_id: string
  readonly retrospective: false
  readonly quantity_effect: 'none'
  readonly sequence: number | null
}

export interface NewowCautionEvent {
  event_id: string; frequency: NewowProductFrequency; bar_end: string; peak_day: string;
  peak_bar_end: string; first_visible_at: string; confirmed_at: string | null; as_of: string;
  tentative: boolean; display_state: 'tentative' | 'confirmed' | 'invalidated';
  invalidated_at: string | null; invalidation_reason: 'CONDITION_WITHDRAWN' | null; age_bars: number;
  home_visible: boolean; detail_visible: boolean; max_tentative_age_bars: 10;
  visibility_basis: 'completed_bar'; display_policy_version: 'guiyi_caution_completed_state_v2';
  physical_contract: string; segment_id: string; calculation_segment_id: string;
  formula_version: 'newow_zhaoyao_mirror_repainting_page_v2'; repainting: true; page_parity: false; executable: false;
}

export interface NewowChartValue {
  readonly reduce_ends?: readonly string[]
  readonly breakout_events?: readonly import('../utils/newowBreakoutEvents').NewowBreakoutEvent[]
  readonly display_events?: readonly import('../utils/newowDisplayEvents').NewowDisplayEvent[]
  readonly caution_events?: readonly NewowCautionEvent[]
  readonly chart_from: string
  readonly chart_through: string
  readonly page_identity: string
  readonly price_unavailable_days: readonly {
    readonly trading_day: string
    readonly physical_contract: string
    readonly segment_id: string
  }[]
  readonly bars: readonly NewowProductBar[]
  readonly frames: readonly NewowProductFrame[]
  readonly trend_channel: NewowTrendChannelLayer | null
  readonly price_reference: NewowChartPriceReference | null
  readonly actions: readonly NewowProductAction[]
  readonly hints: readonly NewowProductHint[]
  readonly diagnostics: readonly string[]
  readonly next_before: string | null
  readonly next_older_window: string | null
  readonly repainting: false
  readonly formal_signal_eligible: true
  readonly allowed_uses: readonly ['product_chart', 'reference_input']
}

export interface NewowReferenceSummary {
  readonly membership_policy: string
  readonly closed_count: number
  readonly win_count: number
  readonly loss_count: number
  readonly flat_count: number
  readonly win_rate_pct: string | null
  readonly mean_return_pct: string | null
  readonly sum_return_percentage_points: string | null
  readonly open_count: number
  readonly interrupted_count: number
  readonly rollover_interrupted_count: number
  readonly data_interrupted_count: number
  readonly initial_count: number
}

export interface NewowReferenceTrade {
  readonly reference_trade_id: string
  readonly product: string
  readonly strategy_code: NewowProductStrategy
  readonly frequency: NewowProductFrequency
  readonly physical_contract: string
  readonly segment_id: string
  readonly calculation_segment_id: string
  readonly formula_versions: readonly string[]
  readonly reference_model_version: 'newow_marker_reference_zero_cost_v4' | 'newow_trueup_reference_zero_cost_v1' | 'newow_gap_fill_reference_zero_cost_v1'
  readonly futures_adaptation_version:
    | 'newow_futures_quality_segment_v3'
    | 'newow_futures_daily_quality_segment_v4'
    | 'newow_futures_weekly_quality_segment_v1'
    | 'newow_futures_weekly_quality_segment_v2'
  readonly input_quality_policy?: NewowInputQualityPolicy
  readonly entry_signal_id: string
  readonly entry_sequence: number
  readonly entry_bar_end: string
  readonly entry_trading_day: string
  readonly entry_reference_price: string
  readonly exit_signal_id: string | null
  readonly exit_bar_end: string | null
  readonly exit_trading_day: string | null
  readonly exit_reference_price: string | null
  readonly status: 'OPEN' | 'CLOSED' | 'ROLLOVER_INTERRUPTED' | 'DATA_INTERRUPTED'
  readonly holding_bars: number
  readonly reference_return_pct: string | null
  readonly mark_bar_end: string | null
  readonly mark_reference_price: string | null
  readonly mark_change_pct: string | null
  readonly interrupted_at: string | null
  readonly interruption_reason: string | null
  readonly statistics_membership: string | null
  readonly hint_ids: readonly string[]
}

export interface NewowReferenceValue {
  readonly page_performance?: import('../utils/newowPagePerformance').PagePerformance | null
  readonly holding_curve?: import('../utils/newowHoldingCurve').HoldingCurve | null
  readonly theoretical?: { readonly model_version: 'newow_hindsight_peak_reference_v1'; readonly hindsight: true; readonly executable: false; readonly returns: readonly { readonly reference_trade_id: string; readonly return_pct: string; readonly ideal_exit_price: string }[]; readonly sum_return_percentage_points: string; readonly win_rate_pct: string | null; readonly mean_return_pct: string | null } | null
  readonly fusion_comparison?: import('../api/newowFusion').FusionComparison
  readonly performance_since: string
  readonly performance_through: string
  readonly actual_available_through: string
  readonly reference_cutoff: string
  readonly reference_input_sha256: string
  readonly history_coverage: 'FULL' | 'PARTIAL'
  readonly unavailable_days: readonly string[]
  readonly coverage_intervals: readonly {
    readonly since: string
    readonly through: string
    readonly status: 'VALID' | 'WARMING' | 'PRICE_UNAVAILABLE'
    readonly physical_contract: string
    readonly segment_id: string
    readonly calculation_segment_id: string | null
  }[]
  readonly summary: NewowReferenceSummary
  readonly items: readonly NewowReferenceTrade[]
  readonly curve_trades?: readonly NewowReferenceTrade[]
  readonly next_before: string | null
  readonly storage_mode?: 'persisted'
  readonly executable: false
  readonly auto_order: false
  readonly allowed_uses: readonly ['page_parity_reference', 'research_display']
}

export type NewowReferencePart = 'overview' | 'curve' | 'history' | 'panel'
export type NewowReferenceMode = 'page_ordinary' | 'page_ideal' | 'closed' | 'holding' | 'theoretical'
  | 'fusion_page_ordinary' | 'fusion_page_ideal' | 'fusion_closed' | 'fusion_holding' | 'fusion_theoretical'

export interface NewowReferencePartRequest {
  readonly identity: NewowProductIdentity
  readonly asOf: string
  readonly snapshotToken: string
  readonly part: NewowReferencePart
  readonly mode: NewowReferenceMode
  readonly performanceSince?: string
  readonly performanceThrough?: string
  readonly historyBefore?: string
  readonly historyLimit?: number
}

export interface NewowReferenceUpdateStatus {
  readonly status: 'current' | 'updating'
  readonly result_through: string
  readonly market_through: string
}

export interface NewowReferencePartCommon {
  readonly reference_status?: NewowReferenceUpdateStatus
  readonly reference_part: NewowReferencePart
  readonly reference_mode: NewowReferenceMode
  readonly performance_since: string
  readonly performance_through: string
  readonly actual_available_through: string
  readonly reference_cutoff: string
  readonly reference_input_sha256: string
  readonly result_hash: string
  readonly record_since: string
  readonly records_window_limited: boolean
  readonly history_coverage: 'FULL' | 'PARTIAL'
  readonly storage_mode?: 'persisted'
  readonly executable: false
  readonly auto_order: false
  readonly allowed_uses: readonly ['page_parity_reference', 'research_display']
}

export interface NewowReferencePartPoint {
  readonly position: number
  readonly bar_end: string
  readonly trading_day: string
  readonly segment_id: string
  readonly physical_contract?: string
  readonly value: string | null
  readonly reference_trade_id?: string
  readonly trade?: NewowReferenceTrade
  readonly [key: string]: unknown
}

export interface NewowReferencePartCurve {
  readonly mode: NewowReferenceMode
  readonly points: readonly NewowReferencePartPoint[]
  readonly total_points: number
  readonly sampled: boolean
  readonly summary?: Readonly<Record<string, unknown>> | null
  readonly annualized_pct?: string | null
  readonly metrics?: { readonly return_percentage_points: string | null; readonly win_rate_pct: string | null; readonly closed_count: number; readonly drawdown: string | null; readonly drawdown_kind: string | null }
  readonly segment_annuals?: readonly Readonly<Record<string, unknown>>[]
  readonly drawdown_kind?: string | null
  readonly period?: string | null
  readonly model_version?: string | null
  readonly source_identity?: Readonly<Record<string, unknown>> | null
}

export interface NewowPageReferenceRecord {
  readonly buyDate: string
  readonly buyPrice: string
  readonly sellDate: string
  readonly sellPrice: string
  readonly pct: string
  readonly forceClose: boolean
  readonly segment_id: string
  readonly buyBarIsLive?: boolean
}

export type NewowReferenceRecord = NewowReferenceTrade | NewowPageReferenceRecord
export interface NewowReferenceOverviewValue extends NewowReferencePartCommon {
  readonly reference_part: 'overview'
  readonly summary: NewowReferenceSummary
  readonly coverage_intervals: NewowReferenceValue['coverage_intervals']
  readonly unavailable_days: readonly string[]
  readonly recent_items: readonly NewowReferenceRecord[]
  readonly page_summaries: { readonly ordinary: Readonly<Record<string, unknown>> | null; readonly ideal: Readonly<Record<string, unknown>> | null }
  readonly fusion_groups?: readonly Readonly<Record<string, unknown>>[]
}
export interface NewowReferenceCurveValue extends NewowReferencePartCommon {
  readonly reference_part: 'curve'
  readonly curve: NewowReferencePartCurve
}
export interface NewowReferenceHistoryValue extends NewowReferencePartCommon {
  readonly reference_part: 'history'
  readonly items: readonly NewowReferenceRecord[]
  readonly next_before: string | null
}
export interface NewowReferencePanelValue extends Omit<NewowReferenceOverviewValue, 'reference_part'> {
  readonly reference_part: 'panel'
  readonly curve: NewowReferencePartCurve
}
export type NewowReferencePartValue = NewowReferenceOverviewValue | NewowReferenceCurveValue | NewowReferenceHistoryValue | NewowReferencePanelValue
export interface NewowReferencePartResponse {
  readonly meta: NewowProductMeta
  readonly section: 'reference'
  readonly status: NewowFeatureStatus
  readonly value: NewowReferencePartValue | null
}

export interface NewowMainForceControlData {
  readonly kongpan: readonly number[]
  readonly status: readonly string[]
  readonly current_status: string
  readonly formula_version: string
}

export interface NewowZhaoyaoMirrorData {
  readonly entry: readonly number[]
  readonly wash: readonly number[]
  readonly distribution: readonly number[]
  readonly markup: readonly number[]
  readonly exit: readonly number[]
  readonly inducement: readonly number[]
  readonly peaks: readonly number[]
  readonly caution: readonly number[]
  readonly tentative?: readonly number[]
  readonly confirmation_index?: readonly number[]
  readonly last_bar_fresh_peak?: boolean
  readonly candidate_peak_index?: number | null
  readonly repainting: true
  readonly formal_signal_eligible: false
  readonly formula_version: string
}

export interface NewowUpDownEnergyData {
  readonly var4: readonly (number | null)[]
  readonly ma10: readonly number[]
  readonly band_entry: readonly number[]
  readonly rebound_entry: readonly number[]
  readonly oversold_entry: readonly number[]
  readonly var3: readonly number[]
  readonly ma120: readonly number[]
  readonly formula_version: string
}

export interface NewowCupPivotValue {
  readonly kind: string
  readonly price: string
  readonly pivot_at: string
  readonly confirmed_at: string
  readonly pivot_index: number
  readonly confirmed_index: number
  readonly atr_at_pivot: number
}

export interface NewowCupWitness {
  readonly witness_id: string
  readonly candidate_id: string
  readonly left_rim: NewowCupPivotValue
  readonly bottom: NewowCupPivotValue
  readonly right_rim: NewowCupPivotValue
  readonly handle_extreme: NewowCupPivotValue
  readonly pivot_price: string
  readonly confirmed_at: string
  readonly score: number
  readonly score_breakdown: readonly (readonly [string, number])[]
  readonly volume_facts: readonly (readonly [string, number])[]
  readonly right_leg_median_exact: string
  readonly handle_median_exact: string
  readonly handle_baseline_median_exact: string
  readonly profile_identity: string
  readonly formula_version: string
}

export interface NewowTrendReversalData {
  readonly wr1: readonly number[]
  readonly wr2: readonly number[]
  readonly bias: readonly number[]
  readonly rebound: readonly number[]
  readonly adjust: readonly number[]
  readonly ma120: readonly number[]
  readonly hhv: readonly number[]
  readonly llv: readonly number[]
  readonly enough: boolean
  readonly bar_count: number
  readonly formula_version: string
}

export type NewowAuxiliaryData = NewowMainForceControlData | NewowZhaoyaoMirrorData | NewowUpDownEnergyData | NewowTrendReversalData | readonly NewowCupWitness[]

export interface NewowAuxiliarySegment {
  readonly physical_contract: string
  readonly segment_id: string
  readonly bar_ends: readonly string[]
  readonly status: NewowFeatureStatus
  readonly data: NewowAuxiliaryData | null
}

export interface NewowLegacyAuxiliaryValue {
  readonly component: Exclude<NewowAuxiliaryComponent, 'macd'>
  readonly formula_version: string
  readonly segments: readonly NewowAuxiliarySegment[]
  readonly repainting: boolean
  readonly formal_signal_eligible: boolean
  readonly page_parity: boolean
  readonly source_category: 'guiyi_product_auxiliary_adapter'
  readonly allowed_uses: readonly string[]
}

export interface NewowMacdPoint {
  readonly bar_end: string
  readonly value: number | null
  readonly ready: boolean
  readonly valid: boolean
  readonly reason: string | null
}

export interface NewowMacdData {
  readonly dif: readonly NewowMacdPoint[]
  readonly dea: readonly NewowMacdPoint[]
  readonly histogram: readonly NewowMacdPoint[]
}

export const NEWOW_MACD_FORMULA_VERSION = 'talib_macd_12_26_9_v1'
export const NEWOW_MACD_DISPLAY_ADAPTER_VERSION = 'guiyi_newow_macd_display_v2'

export interface NewowMacdValue extends Omit<NewowLegacyAuxiliaryValue, 'component' | 'formula_version' | 'segments' | 'repainting' | 'formal_signal_eligible' | 'page_parity' | 'allowed_uses'> {
  readonly component: 'macd'
  readonly formula_version: typeof NEWOW_MACD_FORMULA_VERSION
  readonly display_adapter_version: typeof NEWOW_MACD_DISPLAY_ADAPTER_VERSION
  readonly parameters: { readonly fast: 12; readonly slow: 26; readonly signal: 9 }
  readonly allowed_uses: readonly ['research_display']
  readonly parameters_hash: string
  readonly segments: readonly (Omit<NewowAuxiliarySegment, 'data'> & { readonly data: NewowMacdData })[]
  readonly repainting: false
  readonly formal_signal_eligible: false
  readonly page_parity: false
}

export type NewowAuxiliaryValue = NewowLegacyAuxiliaryValue | NewowMacdValue

export interface NewowContextSlot {
  readonly frequency: NewowProductFrequency
  readonly as_of: string
  readonly availability: NewowFeatureStatus
  readonly confirmation_status: NewowFeatureStatus
  readonly identity: NewowProductWireIdentity | null
  readonly bar_end: string | null
  readonly source_identity: string | null
  readonly physical_contract: string | null
  readonly segment_id: string | null
  readonly formula_versions: readonly string[]
  readonly main_state: NewowProductFrame['main_state'] | null
}

export interface NewowContextSnapshot {
  readonly as_of: string
  readonly weekly: NewowContextSlot
  readonly daily: NewowContextSlot
  readonly hourly: NewowContextSlot
  readonly missing_frequencies: readonly NewowProductFrequency[]
  readonly recompute_mode: string
  readonly historical_database_knowledge_reconstructed: false
}

export interface NewowSourceBars {
  readonly usage: string
  readonly fact_names: readonly string[]
  readonly frequency: NewowProductFrequency
  readonly physical_contract: string | null
  readonly segment_id: string | null
  readonly source_identities: readonly string[]
  readonly count: number
  readonly first_bar_end: string | null
  readonly last_bar_end: string | null
  readonly first_trading_day: string | null
  readonly last_trading_day: string | null
  readonly as_of: string
  readonly in_sample: boolean
  readonly repainting: boolean
  readonly repaint_status: NewowFeatureStatus
  readonly input_status: NewowFeatureStatus
}

export interface NewowCompositeInputFact {
  readonly role: string
  readonly value: string
  readonly frequency: NewowProductFrequency
  readonly bar_end: string
  readonly physical_contract: string
  readonly segment_id: string
}

export interface NewowCompositeDecision {
  readonly source_key: string
  readonly selected_key: string
  readonly label: string
  readonly position_range: string
  readonly fallback_used: boolean
  readonly warning_branches_unreachable: boolean
  readonly position_is_target: boolean
  readonly position_is_hand_count: boolean
  readonly formula_version: string
}

export interface NewowCompositeDirection { readonly token: string; readonly certainty_points: number; readonly formula_version: string }
export interface NewowCertaintyBreakdown {
  readonly trend: number
  readonly oscillation: number
  readonly alignment: number
  readonly direction: number
  readonly uncapped_total: number
  readonly total: number
  readonly cap: number | null
  readonly is_probability: false
  readonly is_win_rate: false
  readonly formula_version: string
}
export interface NewowCompositeVolatility {
  readonly value_pct: string
  readonly level: string
  readonly true_range_count: number
  readonly method: string
  readonly is_wilder_atr: false
  readonly formula_version: string
}
export interface NewowFirstAction {
  readonly rule_token: string
  readonly level: string
  readonly page_title: string
  readonly page_detail: string
  readonly token_owner: string
  readonly token_is_page_native: false
  readonly page_formula_version: string
}
export interface NewowWeekDayMatrix { readonly key: string; readonly name: string; readonly risk: string; readonly position: string; readonly formula_version: string }
export type NewowSubfeatureValue = string | NewowCompositeDecision | NewowCompositeDirection | NewowCertaintyBreakdown | NewowCompositeVolatility | NewowFirstAction | NewowWeekDayMatrix | null
export interface NewowSubfeature { readonly name: string; readonly status: NewowFeatureStatus; readonly value: NewowSubfeatureValue }

export interface NewowCompositeValue {
  readonly decision: NewowCompositeDecision
  readonly direction: NewowCompositeDirection
  readonly certainty: NewowCertaintyBreakdown
  readonly volatility: NewowCompositeVolatility | null
  readonly first_action: NewowFirstAction
  readonly week_day_matrix: NewowWeekDayMatrix
  readonly subfeatures: readonly NewowSubfeature[]
  readonly input_facts: readonly NewowCompositeInputFact[]
  readonly warning_branches_unreachable: boolean
  readonly diagnostic_tokens: null
  readonly ai_copy: null
  readonly six_combo_ranking: null
  readonly evidence_manifest_sha256: string
  readonly page_source_sha256: string
  readonly reachability_sha256: string
  readonly ai_template_evidence_sha256: string
  readonly frozen_results_sha256: string
}

export interface NewowCompositeResult {
  readonly status: NewowRuntimeStatus
  readonly evidence_status: NewowEvidenceStatus
  readonly reason_code: string | null
  readonly as_of: string
  readonly formula_versions: readonly string[]
  readonly source_bars: readonly NewowSourceBars[]
  readonly value: NewowCompositeValue | null
}

export interface NewowPageFact { readonly value: string | boolean; readonly frequency: NewowProductFrequency; readonly bar_end: string; readonly physical_contract: string; readonly segment_id: string }
export interface NewowTargetDisplayPrice { readonly raw_value: string; readonly display_value: string; readonly branch: string; readonly source_frequency: NewowProductFrequency; readonly bar_end: string; readonly physical_contract: string; readonly segment_id: string }
export interface NewowTargetSubfeature { readonly name: string; readonly status: NewowFeatureStatus; readonly value: string | null }
export interface NewowTargetAbsorbValue {
  readonly target: NewowTargetDisplayPrice
  readonly absorb: NewowTargetDisplayPrice
  readonly previous_close: null
  readonly display_surface: string
  readonly subfeatures: readonly NewowTargetSubfeature[]
  readonly evidence_manifest_sha256: string
  readonly inherited_frozen_results_sha256: string
}
export interface NewowTargetAbsorbResult {
  readonly status: NewowRuntimeStatus
  readonly evidence_status: NewowEvidenceStatus
  readonly reason_code: string | null
  readonly as_of: string
  readonly display_surface: string | null
  readonly formula_versions: readonly string[]
  readonly source_bars: readonly NewowPageFact[]
  readonly decision_facts: readonly NewowPageFact[]
  readonly value: NewowTargetAbsorbValue | null
}

export interface NewowSourceFact {
  readonly role: string
  readonly source_category: string
  readonly adapter_version: string
  readonly formula_versions: readonly string[]
  readonly frequency: NewowProductFrequency | null
  readonly bar_end: string | null
  readonly physical_contract: string | null
  readonly segment_id: string | null
  readonly as_of: string
  readonly dependency_sha256: string | null
  readonly status: 'ready' | 'unavailable' | 'evidence_required'
  readonly reason_code: string | null
}

export interface NewowExplanationValue {
  readonly decision_v2?: import('./newowDecisionV2').NewowDecisionV2
  readonly context: NewowContextSnapshot
  readonly composite: NewowCompositeResult
  readonly target_absorb: NewowTargetAbsorbResult
  readonly sources: readonly NewowSourceFact[]
  readonly page_parity: false
  readonly allowed_uses: readonly ['research_explanation', 'product_display']
}

export interface NewowComparatorTrade { readonly entry_bar_end: string; readonly entry_price: string; readonly exit_bar_end: string; readonly exit_price: string; readonly return_pct: string; readonly won: boolean; readonly synthetic_terminal: boolean }
export interface NewowComparatorDisplay { readonly cumulative_return_pct: string; readonly max_drawdown_pct: string; readonly win_rate_pct: string }
export interface NewowWindowComparison {
  readonly window: number
  readonly cumulative_return_pct: string
  readonly max_drawdown_pct: string
  readonly trade_count: number
  readonly win_count: number
  readonly loss_count: number
  readonly win_rate_pct: string
  readonly force_closed_at_end: boolean
  readonly score: string
  readonly page_display: NewowComparatorDisplay
  readonly trades: readonly NewowComparatorTrade[]
}
export interface NewowComparatorSourceBars {
  readonly count: number
  readonly first_trading_day: string | null
  readonly last_trading_day: string | null
  readonly first_bar_end: string | null
  readonly last_bar_end: string | null
  readonly source_identities: readonly string[]
  readonly snapshot_kind: string
  readonly fact_identity_fields: readonly string[]
}
export interface NewowComparatorSegment {
  readonly physical_contract: string
  readonly segment_id: string
  readonly frequency: NewowProductFrequency
  readonly authoritative_start_trading_day: string
  readonly authoritative_end_trading_day: string
  readonly source_bars: NewowComparatorSourceBars
  readonly as_of: string
  readonly in_sample: boolean
  readonly repainting: boolean
  readonly repaint_status: NewowFeatureStatus
  readonly input_snapshot_status: NewowFeatureStatus
  readonly status: NewowFeatureStatus
  readonly results: readonly NewowWindowComparison[]
  readonly ranked_windows: readonly number[]
}
export interface NewowComparatorProductValue {
  readonly segments: readonly NewowComparatorSegment[]
  readonly default_segment_id: string | null
  readonly candidate_windows: readonly number[]
  readonly page_formula_version: string
  readonly futures_adapter_version: string
  readonly page_source_kernel_page_parity: true
  readonly futures_adapter_page_parity: false
  readonly in_sample: true
  readonly executable: false
  readonly input_mode: string
  readonly subfeatures: readonly NewowSubfeature[]
}
export interface NewowComparatorResult {
  readonly identity: NewowProductWireIdentity
  readonly status: NewowRuntimeStatus
  readonly evidence_status: NewowEvidenceStatus
  readonly reason_code: string | null
  readonly as_of: string
  readonly formula_versions: readonly string[]
  readonly source_bars: readonly NewowComparatorSourceBars[]
  readonly value: NewowComparatorProductValue | null
}
export interface NewowComparatorValue {
  readonly result: NewowComparatorResult | null
  readonly executable: false
  readonly page_parity: false
  readonly synthetic_terminal_is_reference_exit: false
  readonly allowed_uses: readonly ['in_sample_comparison']
}

export interface NewowProductSectionValueMap {
  chart: NewowChartValue
  auxiliary: NewowAuxiliaryValue
  reference: NewowReferenceValue
  explanation: NewowExplanationValue
  comparator: NewowComparatorValue
}

export type NewowProductSectionResponse<S extends NewowProductSection = NewowProductSection> = {
  readonly [K in S]: {
    readonly snapshotContext?: NewowDailySnapshot | NewowWeeklySnapshot | NewowIntradaySnapshot
    readonly meta: NewowProductMeta
    readonly section: K
    readonly status: NewowFeatureStatus
    readonly value: NewowProductSectionValueMap[K] | null
  }
}[S]

interface NewowRequestCommon {
  readonly identity: NewowProductIdentity
  readonly asOf: string
  readonly snapshotToken?: string
}

export type NewowProductRequest =
  | (NewowRequestCommon & { readonly section: 'chart'; readonly resolveCurrent?: boolean; readonly from?: string; readonly through?: string; readonly chartLimit?: number; readonly chartBefore?: string; readonly chartOlderWindow?: string })
  | (NewowRequestCommon & { readonly section: 'auxiliary'; readonly component: NewowAuxiliaryComponent; readonly from?: string; readonly through?: string })
  | (NewowRequestCommon & { readonly section: 'reference'; readonly includeFusion?: boolean; readonly fusionBefore?: string; readonly performanceSince?: string; readonly performanceThrough?: string; readonly historyLimit?: number; readonly historyBefore?: string })
  | (NewowRequestCommon & { readonly section: 'explanation'; readonly decisionV2?: boolean; readonly pathStrategy?: string })
  | (NewowRequestCommon & { readonly section: 'comparator' })

export type NewowResourceLifecycle =
  | 'not_requested'
  | 'loading'
  | 'ready'
  | 'warming'
  | 'evidence_required'
  | 'unavailable'
  | 'not_applicable'
  | 'stale'
  | 'input_conflict'
  | 'busy'
  | 'cancelled'

export type NewowProductDisplayState = NewowResourceLifecycle | 'no_action' | 'empty_closed'
