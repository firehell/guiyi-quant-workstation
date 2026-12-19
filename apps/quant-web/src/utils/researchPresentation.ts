import { formatBeijingInstant, formatDecimalText } from './marketDisplay.ts'

const reasons: Record<string, string> = {
  RESEARCH_SEARCH_RUN_INELIGIBLE: '该 Run 缺少原生实月合约或执行口径，无法生成样本外方案。请选择具备完整证据的已发布物理合约 Run。',
  RESEARCH_SEARCH_DELAY_VARIANTS_INELIGIBLE: '所选基础策略未开放这些延迟参数，无法生成可执行候选。',
  RESEARCH_OOS_SIGNAL_PROOF_REQUIRED: '该基础策略缺少样本外窗口的事前信号凭据，实验尚未生成或提交。',
  RESEARCH_HOLDOUT_OVERLAPS_BASE_RUN: '测试窗口须晚于基础 Run 的结束日期。',
  RESEARCH_ALIGNMENT_HOLDOUT_OVERLAPS: '样本外测试须晚于原 Run 的结束日期。',
  RESEARCH_BACKTEST_OWNER_READ_ONLY: '当前回测库为只读，方案已保留，实验尚未提交。',
  RESEARCH_BACKTEST_OWNER_UNAVAILABLE: '回测中心的可写运行库当前不可用，实验尚未提交。',
  RESEARCH_BACKTEST_OWNER_CHANGED: '回测库身份已变化，请重新配置研究方案后再提交。',
  RESEARCH_SEARCH_ORIGINAL_RUN_CHANGED: '当前回测库或基础 Run 与保存的方案不一致。更换回测库后，请使用当前 Run 重新生成方案。',
  RESEARCH_SEARCH_PLAN_INVALID: '保存的样本外方案缺少必要配置，请重新生成方案。',
  RESEARCH_HOLDOUT_OVERLAPS_EVIDENCE: '测试窗口必须在上游研究证据结束后开始。',
  RESEARCH_HOLDOUT_EVIDENCE_WINDOW_UNPROVEN: '无法证明上游研究证据的截止日期。',
  RESEARCH_HOLDOUT_EVIDENCE_UNAVAILABLE: '无法读取可核验的上游研究证据。',
  RESEARCH_HOLDOUT_ORIGINAL_TAILS_UNAVAILABLE: '原研究缺少最高分位与最低分位同时出现的可核验样本。',
  RESEARCH_HOLDOUT_PANEL_REQUIRED: '请选择已发布且含有效截面的五分位原研究。',
  RESEARCH_HOLDOUT_PANEL_POLICY_MISMATCH: '因子、标签、分位或 HAC 口径与冻结假设不一致。',
  RESEARCH_HOLDOUT_PANEL_COHORT_MISMATCH: '测试成员须与原研究的品种、合约及周期逐一对应。',
  RESEARCH_SAMPLE_FILTER_UNAVAILABLE: '该已保存结果没有分组样本标记，只能查看原始样本。',
  RESEARCH_RESULT_UNAVAILABLE: '研究结果尚不可读。',
  RESEARCH_CONTRACT_INVALID: '研究配置不符合要求，请核对窗口、候选数和来源。',
  EXPERIMENT_WINDOW_INVALID: '请核对训练、测试和各自的预热日期。',
  EXPERIMENT_FOLDS_OVERLAP_OR_UNORDERED: '各折测试窗口须按时间排列且互不重叠，训练截止日须依次递增。',
  EXPERIMENT_QUEUE_FULL: '回测实验队列已满，请稍后重试。',
  EXPERIMENT_TRAINING_NOT_COMPARABLE: '训练成员的结果口径不一致。',
  EXPERIMENT_TRAINING_SETTLEMENT_AFTER_CUTOFF: '训练结算晚于选参截止时点，无法进入测试。',
  EXPERIMENT_TRAIN_TEST_INPUT_DRIFT: '训练与测试的输入口径不一致。',
  EXPERIMENT_TRAIN_TEST_CLOCK_OVERLAP: '训练和测试的可用时点发生重叠。',
  EXPERIMENT_TEST_RESULT_INSUFFICIENT: '测试结果的有效样本或执行证据不足。',
  EXPERIMENT_EVALUATION_FACTS_INSUFFICIENT: '评价所需的原生结算或成交事实不足。',
  EXPERIMENT_RUN_UNREADABLE: '无法读取该成员的原始 Run。',
  NO_LINKED_EXECUTION: '案例尚无已关联的执行记录。',
  EXECUTION_LINKS_INCOMPLETE: '原生成交关联不完整或存在冲突。',
  EXECUTION_COST_OR_QUANTITY_UNPROVEN: '成交费用、价格或数量缺少依据。',
  EXECUTION_PAIRING_UNPROVEN: '成交记录无法组成有效的建仓和平仓路径。',
  STRUCTURED_RULE_PROOF_REQUIRED: '缺少可核验的事前计划规则。',
  COMMON_NET_MARK_AND_FEE_POLICY_REQUIRED: '缺少统一的净值计价与费用口径。',
  HOLDING_PATH_UNPROVEN: '缺少覆盖持仓窗口的已确认行情。',
  SOURCE_PAGE_INCOMPLETE: '当前证据只包含部分来源记录。',
  VERIFIED_ACCOUNT_SETTLEMENT_REQUIRED: '缺少已核验的账户结算，账户收益不可计算。',
  SETTLEMENT_EVIDENCE_UNAVAILABLE: '结算证据不可读，收益不可计算。',
  RESEARCH_SUMMARY_DUPLICATE_TASK: '同一研究只可纳入一次。',
  RESEARCH_SUMMARY_DUPLICATE_CASE: '所选研究中有同一案例的多个版本，请保留一个。',
  RESEARCH_SUMMARY_SOURCE_INELIGIBLE: '所选研究中有缺少可核验结果或来源不适用的记录。',
  ENTRY_SIGNAL_LINK_UNVERIFIED: '无法核验入场信号与成交的关联',
  ENTRY_SIGNAL_CLOCK_UNVERIFIED: '无法核验入场信号的可用时点',
  ENTRY_FILL_LINK_UNVERIFIED: '无法核验原生入场成交',
  NATIVE_FILL_SESSION_CLOCK_UNVERIFIED: '无法核验原生成交时段',
  EXCHANGE_SESSION_UNVERIFIED: '无法核验有效交易所时段',
  ARCHIVE_IDENTITY_UNVERIFIED: '归档修订身份待核验',
  AS_OF_REVISION_UNVERIFIED: '缺少在入场信号前已可知的归档修订',
  CONTRACT_MISMATCH: '物理合约不一致',
  FEATURE_UNVERIFIED: '特征缺少可核验记录',
  STATE_UNVERIFIED: '特征状态缺少可核验记录',
  PERIOD_UNVERIFIED: '缺少已完成周期事实',
  VOLATILITY_PERIOD_UNVERIFIED: '缺少波动率计算所需的周期事实',
  VOLATILITY_SOURCE_HASH_UNVERIFIED: '波动率原始 K 线摘要待核验',
  VOLATILITY_SEGMENT_OR_REVISION_MISMATCH: '波动率窗口的合约段或归档修订不一致',
  STRUCTURE_UNCLASSIFIED: '已知结构未满足趋势或震荡规则',
  STRUCTURE_SEGMENT_MISMATCH: '日周趋势的合约段不一致',
  STRUCTURE_SOURCE_MISMATCH: '日线趋势与震荡的原始行情不一致',
  COST_UNVERIFIED: '费用事实待核验',
  INCOMPLETE_CROSS_SECTION: '截面成员不齐全',
  INCOMPARABLE_TRADING_DAY_OR_LABEL_CLOCK: '成员交易日或标签时点不一致',
  RANK_HAS_NO_VARIATION: '截面秩无变异',
}

export function researchReason(value: unknown): string {
  if (typeof value !== 'string' || !value) return '暂无可核验资料'
  const feature = /^(trend_1d|trend_1w|oscillation_1d)_(.+)$/.exec(value)
  if (feature) {
    const name = { trend_1d: '日线趋势', trend_1w: '周线趋势', oscillation_1d: '日线震荡' }[feature[1] as 'trend_1d' | 'trend_1w' | 'oscillation_1d']
    return `${name} · ${researchReason(feature[2])}`
  }
  if (!(value in reasons) && value.startsWith('VOLATILITY_')) return `波动率 · ${researchReason(value.slice('VOLATILITY_'.length))}`
  return reasons[value] ?? value
}

export function researchAmount(value: unknown, decimals = 4): string {
  if (typeof value !== 'string' && (typeof value !== 'number' || !Number.isFinite(value))) return '—'
  return formatDecimalText(String(value), { maximumFractionDigits: decimals, minimumFractionDigits: 0, grouping: true })
}

export function researchSampleDisplay(key: string, value: unknown): string | undefined {
  if (typeof value === 'string' && (key === 'at' || key.endsWith('_at')) && /(?:Z|[+-]\d{2}:\d{2})$/.test(value)) {
    return formatBeijingInstant(value, true)
  }
  if (['price', 'entry_price', 'exit_price', 'settlement_price', 'equity', 'native_equity', 'net_pnl', 'fee', 'fees',
    'fees_to_date', 'remaining_average_price', 'gross_realized_points_contracts', 'quantity', 'remaining'].includes(key)) {
    return researchAmount(value)
  }
  if ((key === 'feature' || key === 'label' || key === 'difference') && (typeof value === 'number' || typeof value === 'string')) {
    return researchAmount(value, 6)
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  return undefined
}
