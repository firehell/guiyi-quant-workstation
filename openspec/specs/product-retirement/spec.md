# Product Retirement Specification

## Purpose

Defines the exclusion of retired products from the active research universe after the one-time production purge has completed.

## Requirements

### Requirement: Active universe is 59 products excluding retired codes
The system SHALL treat `data/universe/active_products.txt` as the sole active product universe, containing exactly 59 unique lowercase product codes and MUST NOT include `br`, `cs`, `if`, `ih`, `lu`, `nr`, `pd`, `pt`, `rs`, or `sp`. The system SHALL keep `data/universe/retired_products.txt` as the retired exact-match list containing exactly those ten codes, mutually exclusive with the active list. Product window starts MUST omit retired codes.

#### Scenario: Active universe load validates count and exclusion
- **WHEN** the CLI loads `--universe active`
- **THEN** it returns exactly 59 unique codes and none of `br`/`cs`/`if`/`ih`/`lu`/`nr`/`pd`/`pt`/`rs`/`sp`

#### Scenario: Window starts omit retired products
- **WHEN** product window starts are loaded for maintenance planning
- **THEN** no row exists for `br`, `cs`, `if`, `ih`, `lu`, `nr`, `pd`, `pt`, `rs`, or `sp`

### Requirement: Exact-match hard rejection of retired products
The system SHALL reject any maintenance, metadata sync, or market series request whose product symbol normalizes (lowercase strip) to a retired code using exact membership only. Rejection MUST use the public error code `PRODUCT_RETIRED` and MUST fail closed without writing catalog or Canonical data for that symbol. Dominant/list surfaces MUST NOT present retired symbols once filtered or after purge.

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
