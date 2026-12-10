# Product Retirement Specification

## Purpose

Defines retirement from current market, research and operational entry points while preserving existing historical evidence.

## Requirements

### Requirement: Research and operational universes exclude retired codes

`data/universe/active_products.txt` defines the 43-product research scope and
`data/universe/operational_products.txt` independently defines the 43-product
operational scope. Both SHALL contain unique lowercase codes. The exact retired
codes in `data/universe/retired_products.txt` are `b`, `br`, `bu`, `bz`, `cs`,
`hc`, `if`, `ih`, `l`, `lu`, `nr`, `pb`, `pd`, `pf`, `pg`, `pl`,
`pr`, `pt`, `px`, `rm`, `rs`, `sf`, `sn`, `sp`, `ss`, and `y`. Both scopes and product window starts
SHALL omit those codes. `pp` SHALL remain eligible as a separate product.

#### Scenario: Active universe load validates count and exclusion
- **WHEN** the CLI loads `--universe active`
- **THEN** it returns exactly 43 unique codes, including `pp` and excluding every retired code

#### Scenario: Window starts omit retired products
- **WHEN** product window starts are loaded for maintenance planning
- **THEN** no row exists for a retired code

### Requirement: Exact-match hard rejection of retired products
Current maintenance, metadata, market reads, live subscriptions, strategy
admission and new backtest requests SHALL reject retired symbols after trimming
and lowercasing. Rejection SHALL use `PRODUCT_RETIRED` before submitting work
or writing data for that symbol. Current market directories, ranges, selectors
and defaults SHALL exclude retired symbols. Existing exported results,
Canonical and Catalog history, orders, journals and observations SHALL retain
their original identities and remain accessible through their archive contracts.

#### Scenario: The browser restores an old market watchlist
- **WHEN** browser storage contains a retired product or physical contract and a retained preference
- **THEN** current watchlist views omit the retired product or contract and keep the retained preference
- **AND** a directly bookmarked current chart for a retired product reports retirement without loading cached prices

#### Scenario: A retired product's reference trade receipt is opened
- **WHEN** an explicit physical-contract trade bookmark locates a matching archived receipt for a retired product
- **THEN** the browser displays the receipt's original action and identity
- **AND** the browser does not read current market bars or subscribe to prices for that product

#### Scenario: Explicit symbol update is rejected
- **WHEN** a caller requests `guiyi data update --symbol br` (or any other retired code)
- **THEN** the command fails with `PRODUCT_RETIRED` and performs no apply writes

#### Scenario: Metadata sync refuses retired instruments
- **WHEN** MetadataSynchronizer is asked to upsert metadata for a retired symbol
- **THEN** it fails with `PRODUCT_RETIRED` before upserting instrument/contract rows

#### Scenario: Near-miss codes are not rejected by retirement
- **WHEN** a caller requests an active product whose code is not an exact retired member
- **THEN** retirement rejection does not apply

### Requirement: IC and IM may join an already registered trading day before their first sessions

The formal Tick controller SHALL confirm the Catalog mappings and session windows, a quiet predecessor Feed, and a fully acknowledged source frontier before admitting IC and IM to an existing trading day. The scope change SHALL preserve the original journals, identity indexes and consumer cursor. The controller SHALL validate the old and new segments against their respective subscription snapshots and reject a changed sealed prefix or an out-of-range acknowledgement.

#### Scenario: The day is already registered with the 57-product scope

- **WHEN** the predecessor is quiet and the first sessions for IC and IM have yet to begin
- **THEN** the controller retains the old subscription snapshot and atomically publishes the 59-product snapshot
- **AND** the observed prefix and its acknowledgement remain valid through restart and subsequent cohort readback
