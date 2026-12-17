import type { BacktestDiagnostic, Metric, ReplayMarker, Run } from '@/api/backtestCenter'

export const previewOnly = import.meta.env?.MODE === 'develop'

export const statusLabels: Record<string, string> = {
  QUEUED: '排队', RUNNING: '运行中', CANCELING: '取消中', SUCCEEDED: '成功', FAILED: '失败',
  CANCELED: '已取消', TRIAL: '试验', QUALIFIED: '正式研究资格', UNVERIFIED: '未核验', UNAVAILABLE: '暂不可用',
  BLOCKED: '受阻', DOMAIN_OWNED: '独立领域', UNSUPPORTED: '暂不支持',
  OPEN: '未平仓', CLOSED: '已平仓', ROLLOVER_INTERRUPTED: '换月中断',
  train: '训练', test: '样本外测试', comparison: '比较', READY: '可读', PENDING: '待派工',
  TRAINING: '训练中', SELECTED: '已选参', INSUFFICIENT: '证据不足',
  INSUFFICIENT_EVIDENCE: '证据不足', DATA_INSUFFICIENT: '数据不足',
}

export const metricLabels: Record<string, string> = {
  net_return: '净累计收益', total_return: '累计收益', max_drawdown: '最大回撤', win_rate: '胜率',
  profit_loss_ratio: '盈亏比', profit_factor: '收益因子', trade_count: '有效交易数',
  closed_trades: '已平仓交易数', sharpe: '夏普比率', volatility: '波动率', annualized_return: '年化收益',
}

const ratios = new Set(['net_return', 'total_return', 'max_drawdown', 'win_rate', 'volatility', 'annualized_return'])
export const statusLabel = (value?: string | null) => value ? statusLabels[value] ?? value : '—'
export const displayValue = (value: unknown) => typeof value === 'number' || typeof value === 'string' ? String(value) : '—'
export const formatRatio = (value: number | string) => new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 }).format(Number(value))
const yuan = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })
export const formatCny = (value: number | string) => yuan.format(Number(value))

export function metricValue(key: string, value?: Metric | number | string | null) {
  const raw = typeof value === 'object' && value !== null ? value.value : value
  if (raw == null) return '—'
  if (ratios.has(key) && Number.isFinite(Number(raw))) return formatRatio(raw)
  return String(raw)
}

export function safeLocalLink(value: string) {
  return value.startsWith('/') && !value.startsWith('//') && !value.includes('\\')
}

export const diagnosticLabels: Record<string, string> = {
  BACKTEST_DEFAULT_STORE_MISSING: '本机尚未找到回测结果库。首次保存配置模板或提交回测时会创建。',
  STRATEGY_ARCHIVED: '原策略已归档，旧记录仅供复盘。请用 BD 路遥趋势策略新建回测。',
  LUYAO_BLIND_REPLAY_ONLY: '原路遥策略仅保留历史盲标回放。',
  BLIND_PREVIOUSLY_USED_WINDOW: '该区间与既有路遥研究窗口重叠，请换一组未观察的窗口。',
  BLIND_PRIOR_BACKTEST_OVERLAP: '回测档案中已有重叠窗口，请重新选择。',
  BLIND_REVIEW_LOCKED: '该评审的判断已锁定，请重新打开批次查看状态。',
  BLIND_REVIEWS_INCOMPLETE: '两份评审均锁定后才可揭盲。',
  BLIND_STUDY_NOT_FOUND: '未找到该盲标批次。',
  BACKTEST_STORE_UNAVAILABLE: '配置的回测结果库无法读取。',
  BD_NATIVE_COVERAGE_REQUIRED: '提交时核验所选物理合约的分钟、交易时段、历史成本与 Plus 授权。',
  BD_INCREMENTAL_UNSUPPORTED: 'BD 策略目前支持独立历史回测。',
  PLUS_INPUT_AND_EXECUTION_COVERAGE_REQUIRED: '须先验证所选组合的 Plus 授权、原生分钟覆盖和成交资格。',
  OSCILLATION_SAME_BAR_POLICY_UNVERIFIED: '震荡同 Bar 执行政策待核验。',
  MAIN_RISE_REDUCTION_POLICY_UNVERIFIED: '主升浪减仓政策待核验。',
  FUSION_INPUT_AND_EXECUTION_POLICY_UNVERIFIED: '双策略输入版本与融合执行政策待核验。',
  HTDY_LOOKBACK_REPAINTS: '原公式含回看重绘，仅供历史观察，不能用于因果回测。',
  SUBING_V5_RESEARCH_ONLY: '原版 V5 由回测中心研究入口运行，每边 1 跳。通用新建暂未开放。',
  PLUS_LICENSE_NOT_CONFIGURED: '本机 Plus 授权未配置。',
  PLUS_LICENSE_UNVERIFIED: '本机 Plus 授权未通过验证。',
  PLUS_LICENSE_SERVICE_UNREACHABLE: '本机无法连接 Plus 授权服务。',
  PLUS_LICENSE_OR_NATIVE_ADMISSION_UNVERIFIED: 'Plus 授权或原生模块未通过核验。',
  PLUS_ENGINE_NOT_INSTALLED: '指定执行环境缺少 RQAlpha Plus。',
  PLUS_EXECUTION_MINUTES_MISSING: 'Plus 数据包缺少所选物理合约的原生执行分钟文件。',
  REPLAY_CODE_REVISION_UNAVAILABLE: '当前引擎无法复现来源 Run 的代码修订。原结算仍可在来源 Run 中查看。',
  REPLAY_INPUT_REVISION_UNAVAILABLE: '当前输入与来源 Run 锁定的修订不符。请核对来源 Run 的引擎、数据文件和输入摘要。',
  PLUS_EXECUTION_MINUTE_COVERAGE_MISSING: '原生执行分钟缺失。请核对合约和评价窗口。',
  PLUS_SIGNAL_SELECTION_REQUIRED: '日线和周线请从普通新建回测核对盘后归档。',
  BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING: '预热所需的 K 线早于该物理合约挂牌，当时没有足够的历史行情。',
  PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING: '缺少该交易日对应周期的盘后归档。',
  PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING: '缺少该交易日的预热 K 线凭证，无法确认它在首次策略评估时已可用。',
  PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID: '预热凭证的交易日或可用时间与回测起点不符。',
  PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID: '盘后归档或实际读回时点无法核验。',
  PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID: '该交易日的历史周线维护回执或实际读回时间无法核验。',
  PLUS_SIGNAL_LEGACY_READBACK_INVALID: '该交易日的历史盘后原件或实际读回时间无法核验。',
  PLUS_SIGNAL_PUBLICATION_RETAINED_BAR_MISMATCH: '盘后归档中的物理合约 K 线与当前行情目录不一致。',
  PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH: '盘后 K 线与原生执行分钟的物理合约行情无法对账。',
  PLUS_SIGNAL_EXECUTION_MINUTE_EVIDENCE_MISMATCH: '归档的物理分钟与回测所用的原生分钟不一致。',
  PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH: '盘后 K 线的交易日或完整周范围与已核对的回测时段不一致。',
  PLUS_SIGNAL_PUBLICATION_ORDER_INVALID: '盘后凭证的读回顺序与 K 线顺序不一致，无法按当时可知的信息回放。',
  PLUS_SIGNAL_PUBLICATION_EXECUTION_CONFLICT: '前一个盘后信号尚待提交，已有新的可执行动作，本次回测已中止。',
  BACKTEST_WEEKLY_NO_CLOSED_PERIOD: '所选评价区间没有一根已收盘周线可用于回测，请调整起止日期。',
  PLUS_WARMUP_OR_EVALUATION_COVERAGE_MISSING: 'Plus 数据无法覆盖预热或评价窗口。',
  PLUS_INPUT_PRICE_OFF_TICK_GRID: '原生分钟价格与当日交易所最小变动价位不符。',
  PLUS_EC_SETTLEMENT_BRIDGE_UNVERIFIED: '欧线换档日的原始结算价与盘中参考前结尚未对账。',
  PLUS_COST_PROFILE_COVERAGE_MISSING: '该窗口超出已核验的逐日成本和结算覆盖。',
  PLUS_HISTORICAL_COST_CONFLICT: '历史成本包与已核验执行资料的费率或结算保证金不一致。',
  PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED: '已有逐日成本，仍缺该物理合约当天的委托规则依据。',
  PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT: '按所选信号周期计算的最大开仓量超过该合约当日开仓限额。',
  PLUS_DAILY_OPENING_LIMIT_UNVERIFIED: '缺少该合约当日开仓限额的交易所依据。',
  PLUS_ORDER_REPORT_FEE_UNVERIFIED: '无法核验该区间的委托和撤单次数是否符合零申报费档位。',
  PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE: '当前 Plus 本地数据缺少按交易日生效的手续费和保证金依据。',
  PLUS_DECIMAL_RECONCILIATION_FAILED: '原生成交或结算未通过 Decimal 对账。',
  STRATEGY_PARAMETERS_UNSUPPORTED: '当前研究 Profile 暂不接受自定义参数。',
  ROLLOVER_INTERRUPTED: '原合约仍有未平仓仓位，回测在换月边界中断。',
  ROLLOVER_OLD_CLOSE_UNFILLED: '换月日结束前，旧合约未能成交平仓。',
  ROLLOVER_SETTLEMENT_ATTRIBUTION_MISMATCH: '换月日两腿的盈亏与原生账户结算未能对账。',
  ROLLOVER_NATIVE_MAPPING_MISMATCH: '原生引擎的交易日或合约与已核对的主力分段不一致。',
  ROLLOVER_DECISION_CLOCK_UNVERIFIED: '换月生效时点与盘前归档或原生交易时段不一致。',
  ROLLOVER_EVIDENCE_NOT_CONFIGURED: '当前开发环境尚未挂载换月验收结果。',
  ROLLOVER_EVIDENCE_INVALID: '换月验收归档未通过完整性校验。',
  POINT_IN_TIME_RANK1_EVIDENCE_MISSING: '缺少当时可知的主力映射证据。',
  BACKTEST_RANK1_ARCHIVE_SESSION_MISMATCH: '盘前归档的交易时段与当前目录不一致。',
  BACKTEST_RANK1_ARCHIVE_UNVERIFIED: '盘前主力留档未通过核验。',
  BACKTEST_RANK1_REPLAY_UNVERIFIED: '盘前主力复算证据未通过核验。',
  BACKTEST_WINDOW_INVALID: '请核对开始日期和结束日期。',
  BACKTEST_WINDOW_TOO_LARGE: '所选区间与自动预热超过当前引擎支持的窗口。',
  BACKTEST_NO_TRADING_DAYS: '所选区间内没有交易日。',
  MAIN_CONTRACT_MAP_MISSING: '该交易日缺少权威主力映射。',
  MAIN_CONTRACT_MAP_CONFLICT: '主力映射与交易日历冲突。',
  TRADING_CALENDAR_MISSING: '交易日历无法覆盖所选区间。',
  BACKTEST_SESSION_UNVERIFIED: '缺少可核验的交易时段。',
  BACKTEST_TRADING_DAY_NOT_COMPLETED: '该交易日尚未结束。',
  BACKTEST_ROLLOVER_NOT_VERIFIED: '这段历史跨主力换月，连续接力尚未通过验收。',
  BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE: '跨主力区间请通过新建回测完整运行。',
  BACKTEST_ROLLOVER_HOLDOUT_UNAVAILABLE: '跨主力样本外对比暂未通过核验。',
  BACKTEST_ROLLOVER_PUBLICATION_INVALID: '已核对的主力分段与两腿成交记录无法对应。',
  STRATEGY_COMBINATION_UNVERIFIED: '所选品种、策略和信号周期组合尚未通过简化回测核验。',
  PRODUCT_RETIRED: '该品种已退役，现有回测可在历史记录中查看。',
  BACKTEST_MARKET_EVIDENCE_UNAVAILABLE: '本机无法读取行情目录证据。',
  BACKTEST_PLUS_CALENDAR_SESSION_MISMATCH: '交易日历和 Plus 原生交易时段无法对齐。',
  BACKTEST_PREFLIGHT_BUSY: '另一个资格检查正在执行，请稍后重试。',
  BACKTEST_PREFLIGHT_TIMEOUT: '本地数据资格检查超时，请重试。',
  BACKTEST_PREFLIGHT_NATIVE_UNAVAILABLE: '无法读取 Plus 原生分钟与历史费用。',
  BACKTEST_PREFLIGHT_INPUT_CHANGED: '资格检查后证据发生变化，请重新核对。',
  PLUS_PYTHON_UNAVAILABLE: '本机未找到 Plus 执行环境。',
  PLUS_NATIVE_BUNDLE_UNAVAILABLE: '本机未找到 Plus 原生数据包。',
  BACKTEST_HOLDOUT_SOURCE_UNAVAILABLE: '来源 Run 缺少可复核的历史完成记录和引擎身份。',
  BACKTEST_HOLDOUT_WINDOW_OVERLAP: '样本外开始日期须晚于来源回测的结束日期。',
  BACKTEST_HOLDOUT_SETTLEMENT_UNVERIFIED: '来源回测缺少可核对的末次原生结算。',
  BACKTEST_RESULT_DIGEST_MISMATCH: '来源 Run 的归档结果未通过完整性校验。',
  EXPERIMENT_BASELINE_COMPARISON_INVALID: '来源 Run 的原生结算、配置或修订无法用作对比基线。',
  BACKTEST_HOLDOUT_SOURCE_CHANGED: '当前引擎或策略修订与来源 Run 不一致。',
  BACKTEST_HOLDOUT_EXTENSION_UNAVAILABLE: '固定样本外区间需要重新创建验证。',
  BACKTEST_RUN_NOT_FOUND: '找不到来源 Run。',
  INPUT_VALIDATION_FAILED: '请核对配置字段及允许范围。',
  BACKTEST_CHECKPOINT_UNAVAILABLE: '这个 Run 没有可用的增量检查点。',
  BACKTEST_CHECKPOINT_INVALID: '归档的增量检查点未通过校验。',
  BACKTEST_CHECKPOINT_VERSION_CHANGED: '当前执行代码与生成检查点时的版本不同。',
  BACKTEST_CHECKPOINT_UNAUTHENTICATED: '无法核验增量检查点的来源和完整性。',
  BACKTEST_INCREMENTAL_PREFIX_CHANGED: '来源 Run 的区间数据已变化，无法沿原有边界延长。',
  BACKTEST_INCREMENTAL_NO_NEW_TRADING_DAY: '所选范围内没有可追加的交易日。',
  BACKTEST_INCREMENTAL_ENGINE_STATE_INVALID: '原生引擎状态无法从检查点恢复。',
  BACKTEST_INCREMENTAL_RERUN_UNAVAILABLE: '延长 Run 的原配置重跑不可用。',
  BACKTEST_EXTENSION_SOURCE_UNAVAILABLE: '来源 Run 缺少可用的检查点。',
  BACKTEST_EXTENSION_WINDOW_INVALID: '新的评价结束日须晚于来源结束日，并在允许的回测窗口内。',
  BACKTEST_EXTENSION_RESULT_INVALID: '追加范围与归档结果无法对账。',
  BACKTEST_EXTENSION_CHECKPOINT_INVALID: '新的检查点与归档交易日无法对账。',
  BACKTEST_INCREMENTAL_ENGINE_COVERAGE_MISMATCH: '原生引擎的实际执行范围与待追加窗口不一致。',
  NO_CLOSED_TRADES: '缺少已平仓交易',
  NO_WIN_TRADES: '缺少正净盈亏交易',
  NO_LOSS_TRADES: '缺少负净盈亏交易',
  RUN_CHART_WINDOW_UNAVAILABLE: '原修订的归档图窗不可重建。',
  RUN_CHART_EVIDENCE_MISMATCH: '归档图窗的输入或范围证据不一致。',
}
export const sampleLabels: Record<string, string> = { historical: '历史回测', experiment: '实验成员', train: '训练样本', oos: '样本外' }
export const diagnosticLabel = (code: string) => diagnosticLabels[code] ?? code

export function formatBacktestDiagnostic(diagnostic: BacktestDiagnostic) {
  return [diagnosticLabel(diagnostic.code), diagnostic.trading_day, diagnostic.contract].filter(Boolean).join(' · ')
}

export function runSampleLabel(run: Run) {
  const holdout = run.submission_identity?.selection_proof?.holdout
  if (holdout) return holdout.prior_run_overlap || holdout.previously_reviewed ? '回顾性样本外' : '固定配置样本外 · 独立性待确认'
  return sampleLabels[run.summary?.sample_type ?? run.config.sample_type ?? 'historical'] ?? '—'
}

export function replayMarkerLabel(marker: ReplayMarker) {
  const label = { ENTRY: '进场', EXIT: '出场', VALUATION: '估值' }[marker.kind]
  if (!label) return marker.label ?? marker.kind
  return [label, marker.quantity == null ? null : `${marker.quantity} 手`, marker.price].filter(value => value != null).join(' · ')
}

export function isArchivedStrategy(id?: string) {
  return id === 'bd_dual_tranche' || id === 'luyao_price_action' || id === 'luyao_mechanical'
}
