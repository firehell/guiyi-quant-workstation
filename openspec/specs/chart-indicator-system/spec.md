# Chart Indicator System

## Purpose

This specification defines chart study registration, rendering and lifecycle behavior. It governs bounded market-data reads and the Web-only meaning of Canonical and completed Live calculations.

## Requirements

### Requirement: CI01 Chart Engine is an independently versioned presentation package

`@guiyi/quant-chart` SHALL provide reusable chart hosting, panes, layer lifecycle, renderer registry, indicator catalog and chart profiles on top of the existing Lightweight Charts dependency. It MUST NOT fetch market data, access databases, calculate strategy decisions, create orders or own account facts. It consumes typed, identity-bound data/results from the application layer.

#### Scenario: A chart profile is mounted

- **GIVEN** a validated chart identity and a profile definition
- **WHEN** the Chart Engine mounts
- **THEN** it creates only the required chart/pane/layer resources
- **AND** all data is supplied by the application layer.

### Requirement: CI02 Compute Registry and Display Catalog are separate authorities

Quant Core Compute Registry SHALL own formula identity, inputs, parameters, dependencies, warm-up, permissions and output schema. Quant Chart Display Catalog SHALL own renderer, pane, style, display configuration and profile defaults. Both SHALL use a stable indicator ID. A display item with source type quant_feature MUST resolve to a compatible compute definition; business_fact MUST name its source authority; display_transform MUST be presentation-only.

#### Scenario: A display definition references a missing compute feature

- **WHEN** the Chart Catalog is validated against the Compute Registry manifest
- **THEN** build/test validation fails with the unresolved indicator ID
- **AND** the UI does not silently render an empty or guessed layer.

#### Scenario: A business marker is registered

- **GIVEN** a strategy action, AlertEvent, order/fill or Paper event
- **WHEN** it is added to a chart
- **THEN** it is registered as a business_fact layer with an explicit source owner
- **AND** the chart does not recalculate or reinterpret that fact as a technical indicator.

### Requirement: CI03 Main, volume and auxiliary panes share a stable chart timeline

The Chart Engine SHALL distinguish Main Price Pane, Volume Track and Auxiliary Pane. Price and same-Bar volume SHALL share the existing main chart/time axis. Auxiliary panes SHALL share the same logical time axis, viewport and crosshair while retaining independent value scales. The engine SHALL support up to four auxiliary panes on the same chart. Existing Newow profile SHALL continue to show one selected auxiliary pane by default.

#### Scenario: A user adds a second auxiliary indicator

- **GIVEN** a chart profile with one ready auxiliary pane
- **WHEN** the user adds a compatible indicator to a new auxiliary pane
- **THEN** both panes align to the same Bar times, viewport and cursor
- **AND** the main chart and volume track remain unchanged.

#### Scenario: Newow switches its selected auxiliary

- **GIVEN** the existing Newow profile with one selected auxiliary component
- **WHEN** the user selects another Newow auxiliary component
- **THEN** the existing pane is replaced under the same chart identity
- **AND** the previous layer is disposed without creating a second default pane.

### Requirement: CI04 Renderer Registry provides reusable and specialized rendering

The Chart Engine SHALL provide Line, Histogram, Band, Marker, PriceLevel/Zone and Primitive renderer types. A display item MAY compose multiple renderer types. Specialized Primitive MUST be used only when generic renderers cannot represent the required geometry. Each layer SHALL own and release its Series, Primitive, subscriptions, observers and listeners.

#### Scenario: A layer is removed

- **WHEN** a layer is removed or its chart identity is invalidated
- **THEN** all resources owned by that layer are detached/disposed
- **AND** other layers and the shared chart instance remain intact.

#### Scenario: A stale request completes after profile switch

- **GIVEN** a chart profile or market identity has advanced to a newer generation
- **WHEN** an old indicator request completes
- **THEN** it cannot mutate the new chart, pane, series or layer state.

### Requirement: CI05 Existing custom main-chart and auxiliary indicators are preserved

The catalog SHALL retain the existing Newow main-chart overlays, including trend band/channel, oscillation channel, Donchian/dynamic range, main-rise D1-D6 process markers, cup-handle, breakout/wick facts, high/low/nine-turn markers, main-force attack line, target/absorb price references and dual-strategy background, together with the four auxiliary components main_force_control, up_down_energy, zhaoyao_mirror and trend_reversal. Existing structure/actions/hints/breakouts/wicks/detail/stop/Donchian/trend/oscillation/comparison-background controls SHALL remain independently addressable. Existing HTDY observation overlay, Range Detector, SuBing and Free indicators, strategy action/Hint markers, and custom volume display policies SHALL retain their source identities and permissions. Newow profile defaults and existing product-specific visibility behavior MUST remain unchanged except for the separately specified Newow MACD TA-Lib delta.

#### Scenario: A Newow auxiliary component is selected

- **WHEN** the user selects one of the four existing Newow auxiliary components
- **THEN** its existing typed result and formula identity are rendered in the auxiliary pane
- **AND** no other auxiliary formula or strategy action is implicitly activated.

#### Scenario: A repainting auxiliary is displayed

- **GIVEN** the Zhaoyao mirror result
- **WHEN** it is rendered
- **THEN** the chart marks it as retrospective/repainting and does not expose it as a formal strategy signal.

### Requirement: CI06 Volume display policies remain presentation-only and independent

The Chart Catalog SHALL preserve the generic volume scoring/color policy, the SuBing 2x/3x tier display and the Newow-specific volume presentation as distinct display policies. They MUST use the same underlying volume Bar facts and MUST NOT modify OHLCV, create strategy signals, alter Alert rules or affect account/ledger facts. The SuBing tier policy SHALL retain same physical contract and same calculation segment requirements.

#### Scenario: A volume display policy is toggled

- **WHEN** the user changes volume color/tier display settings
- **THEN** only the volume renderer/display transform changes
- **AND** no market data, strategy feature, order or account state is recalculated or modified.

#### Scenario: A volume tier crosses a segment boundary

- **GIVEN** adjacent Bars have different physical contracts or calculation segments
- **WHEN** the SuBing volume tier display is calculated
- **THEN** no 2x/3x comparison is emitted across that boundary.

### Requirement: CI07 Chart Profiles preserve product-specific defaults

Free, Newow Trend/Oscillation/MainRise/Dual, HTDY, SuBing and Backtest SHALL have explicit profile definitions. A profile controls default indicator selection, pane placement, display style and allowed layer categories; it MUST NOT grant new calculation, alert, strategy or trading permissions. Existing defaults and user preferences SHALL be migrated without changing product identity.

#### Scenario: A user switches from Newow Trend to Newow Oscillation

- **WHEN** the strategy profile changes under the same supported chart identity
- **THEN** only incompatible Newow strategy layers are replaced
- **AND** shared market candles, volume and compatible user-selected indicators remain.

#### Scenario: A user switches to HTDY or SuBing

- **WHEN** the product view changes
- **THEN** the destination profile uses its own permitted overlays and volume policy
- **AND** Newow-only layers and retrospective facts are not carried into the destination view.

#### Scenario: HTDY displays a change of dominant contract

- **WHEN** adjacent displayed Bars have confirmed HTDY samples and belong to different verified physical contracts on the actual-dominant chart
- **THEN** ZK1, ZD1 and ZD2 connect those samples without extending horizontal last-price lines. Calculations and observation markers remain independent per contract and calculation segment.
- **AND** missing samples, previews and calculation resets within a contract break the lines.

### Requirement: CI08 Indicator lifecycle distinguishes hide, remove, retire and delete

The Chart UI SHALL support Add, Hide, Remove-from-chart, Configure, Restore-default and diagnostic inspection. Hide SHALL retain the user's selection; Remove SHALL remove only the current chart/profile selection and release its rendering resources; neither action deletes the compute implementation. Retire SHALL prevent new selection while preserving historical identities. Source deletion SHALL require zero active consumers, strategy dependencies, profile references and historical obligations.

#### Scenario: A user hides an indicator used by a strategy

- **GIVEN** an indicator is hidden from the current chart but remains a strategy dependency
- **WHEN** the chart updates
- **THEN** the layer is not rendered
- **AND** the strategy dependency remains available to its authorized consumer.

#### Scenario: A user changes only line color

- **WHEN** a style-only preference changes
- **THEN** the renderer updates without recalculating indicator values.

### Requirement: CI09 Chart diagnostics and visual regression are available

Each layer SHALL expose indicator ID, package/formula version, source identity, frequency, pane, renderer, status, warm-up, data cutoff, cache state and last error/time. Tests SHALL separately cover compute results and chart rendering. Existing custom Newow auxiliary, main overlays and volume displays SHALL have stable visual fixtures.

#### Scenario: A layer is blank

- **WHEN** a user inspects its diagnostics
- **THEN** the system distinguishes missing input, warming, invalid source, compute error, catalog mismatch and renderer failure
- **AND** it does not display an empty chart as a successful no-signal result.

### Requirement: Generic study anchors are independent of Web pagination

The Web adapter SHALL evaluate each whitelisted chart study in a deterministic block based on the Market trading-day month, including the next trading-day assignment of a night session. Each block SHALL process all expected input through the target, seeded with exactly 256 preceding valid Bars or all contiguous preceding Bars back to a proven owner, explicit quality or verified coverage boundary if earlier. A page edge, ambiguous gap or read-budget limit MUST NOT act as a seed. This policy deliberately re-seeds at month boundaries and does not promise equality to a single calculation over unlimited history. The block policy, exact first input and source identity SHALL identify the calculation anchor. The policy applies only to generic Web display and preserves the Core formula, lookback and parameter contract. Reads and retained calculation state SHALL be bounded. If required endpoint, owner or quality evidence is missing, the affected result SHALL be unavailable. A verified segment with too few inputs for the registered lookback SHALL report WARMING.

#### Scenario: A Free chart switches physical contracts

- **WHEN** a Free actual-dominant chart requests EMA10, EMA21 or EMA60
- **THEN** each new owner uses its own verified physical history for the month and preceding 256-Bar seed, including pre-ownership Bars as hidden inputs only
- **AND** the source revision identifies this policy and hidden Canonical inputs. Other studies retain their own anchors, reported per feature when mixed
- **AND** the Free EMA line connects adjacent displayed Bars with valid samples across a contract change. Missing or warming samples break the line. The connector creates no sample and shares no calculation state.
- **AND** only rank-1 Bars are displayed. The cutoff includes verified completed Live points shared by all selected studies and excludes retained prices and previews.

#### Scenario: Pagination extends the current chart

- **WHEN** two visible windows contain the same Bar with the same calculation anchor, physical owner, source input and feature parameters
- **THEN** the result for that Bar is identical across both windows
- **AND** the Web adapter slices the aligned result to the requested Bars.

#### Scenario: A source quality boundary interrupts the prefix

- **WHEN** the prefix reaches an explicit invalid or unusable input
- **THEN** no seed crosses that input
- **AND** the next proven segment observes the full registered lookback.

### Requirement: Generic chart demand may consume typed transient market display bars

The adapter SHALL admit the Free, HTDY, SuBing and after-close Newow chart profiles and visible registered studies EMA10, EMA21, EMA60, BOLL and TA-Lib MACD under their existing default parameter contracts. BDMA and BD SHALL additionally be available for explicit Free requests. Same-name THS MACD is an independent observation display. The after-close Newow profile SHALL consume only verified Canonical windows for these generic studies. All existing Newow overlays and subplots SHALL remain available under their own archived strategy identity and SHALL bind to the selected strategy, frequency and matching source Bars. An unavailable archive SHALL NOT acquire a replacement from Live or another strategy. D1/W1 and studies during full market closure SHALL use the latest verified Canonical data. When the Market display reader proves the same physical owner, frequency, Calendar and Session continuity, completed intraday Live Bars MAY extend a display-only computed prefix beyond Canonical coverage. The interface SHALL identify Canonical, completed Live and recovered display inputs and bind projected values to the corresponding Bar facts and source identity, including trading day and owner. Retained price-only tails are ineligible without completed continuity evidence. A completed Bar in a new trading-day month selects its own block seed. A transient result SHALL have Web display permission only. Canonical publication SHALL take precedence over overlapping observations. A same-endpoint revision SHALL invalidate the affected seed and every dependent result. Live unavailability SHALL preserve verified Canonical results and remove unsupported transient points.

#### Scenario: An intraday minute has yet to complete

- **WHEN** the completed Live prefix ends before the current minute
- **THEN** the chart and its studies hold their last verified values
- **AND** no unfinished endpoint enters the display calculation.

#### Scenario: Live input is interrupted by a disconnect, owner change or missing expected endpoint

- **WHEN** completed Live input cannot be bound to the exact current Market identity and Session
- **THEN** the display rejects the unsupported transient points
- **AND** a new owner starts a separate warm-up using only its own verified segment.

#### Scenario: A later Live Bar reveals a missing completed endpoint

- **WHEN** the authoritative Calendar and Session prove a continuous completed prefix before the first missing endpoint
- **THEN** the chart retains study values for that prefix and reports the Live gap
- **AND** study values stop before the missing endpoint until Market supplies the required inputs.

#### Scenario: A newer Canonical publication overlaps a completed Live tail

- **WHEN** the visible Market revision contains new or revised Canonical endpoints
- **THEN** Canonical owns those endpoints and the Web calculation replaces affected values from the new verified prefix
- **AND** a same-day post-close tail with the same proven Catalog owner stays display-only until the verified Canonical page covers it, even if the transient cache has been cleared
- **AND** a result racing the publication cannot attach to a different chart revision.

#### Scenario: A product-specific or business fact layer is displayed

- **WHEN** a chart shows a published Newow layer, retrospective component, HTDY observation, Alert, Paper event or simulation fill
- **THEN** the layer retains its existing authority and consumer permissions
- **AND** generic Live display demand cannot trigger any corresponding calculation or publication workflow.

### Requirement: Transient generic study delivery preserves chart resources

The Web adapter SHALL coalesce active updates, bound pending reads, discard obsolete responses on identity or selection changes and release requests with no remaining display consumer. Only affected generic study layers SHALL update on transient study delivery. Style changes SHALL use existing rendering options without issuing calculation requests. Diagnostics SHALL identify warming, unavailable or invalid input, compute failures and renderer failures.

#### Scenario: Study demand is removed or replaced during a request

- **WHEN** a user switches workspaces or removes the last visible generic study
- **THEN** the Web adapter releases old demand and an in-flight response cannot change the current chart
- **AND** the existing chart and unrelated layer resources are preserved when their identity is unchanged.

### Requirement: Free chart BDMA and BD retain the recovered TDX formulas

The Free indicator library SHALL offer two independent, default-off Web display studies. `tdx_bdma_v1` SHALL overlay the prior EMA-based adaptive high/low lines, 20-Bar mean plus/minus two sample standard deviations, and RSI(8) markers at high × 1.002 above 87 or low × 0.9998 below 15. The EMA seed is the first input and the RSI smoothers seed from the first close difference. The first eligible point needs 21 Bars. When the last 20 close changes sum to zero absolute movement, the two adaptive values SHALL be absent as a pair while the BOLL values and any defined RSI marker remain available. `tdx_bd_v1` SHALL render the signed percentage deviation of close from its 28-Bar simple moving average on its own zero-centered scale, red at positive values and green at negative values. It SHALL warm on fewer than 28 Bars. Both studies use the existing Market chart anchor and Core input validation.

#### Scenario: Free view enables either public study

- **WHEN** the user enables BDMA or BD in the Free indicator library
- **THEN** the selected study reads the verified physical series using the fixed Core parameters
- **AND** removing either study preserves the other study and existing chart resources.

### Requirement: Newow's four formal panes have independent after-close archives

The supervised formal receipt consumer SHALL archive `main_force_control`, `zhaoyao_mirror`, `up_down_energy`, and `trend_reversal` from verified completed Canonical input. An archive SHALL bind the admitted Market archive receipt, product, frequency, completed cutoff, formula identities and shared input proof. It SHALL NOT store strategy actions, trades, Reference streams, revisions or batches. The formal read SHALL only expose the archive bound to the current admitted Market receipt. Each product and frequency SHALL retain one latest archive slot, replaced atomically after verification. A changed source, a missing frequency or an incomplete archive SHALL NOT be represented as a ready archive. The formal receipt consumer SHALL NOT resume the strategy Reference writer.

#### Scenario: Strategy Reference data was retired

- **GIVEN** a valid completed Market receipt and verified Canonical input
- **WHEN** the formal receipt consumer publishes the four indicators and the chart reads the result
- **THEN** both operations succeed without strategy Reference rows
- **AND** the Web displays the archived values only on a chart with matching input proof, trading day and cutoff.

### Requirement: Newow single charts display registered backtest executions

The Newow single chart SHALL admit execution markers through an explicit product, strategy and frequency registry pinned to immutable successful Backtest Center Runs. With no matching registration or in-window completed Bars, the Web SHALL issue no backtest or retired Reference trading requests. The price and indicator readers remain independent of registration.

#### Scenario: A registered Run supplies intraday markers

- **WHEN** the user opens a registered Newow combination or changes the visible window
- **THEN** the Web reads bounded pages of that Run's indexed native executions by physical contract and validates the published result identity.
- **AND** each marker uses the exchange Session bucket of its native execution minute and matches a completed Canonical Bar's trading day, physical contract and endpoint.
- **AND** switching strategies updates the execution layer in place, preserving the price viewport and discarding responses for the previous selection.
