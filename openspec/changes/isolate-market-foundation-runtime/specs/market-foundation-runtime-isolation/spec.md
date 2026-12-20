## ADDED Requirements

### Requirement: Market builds reproducibly from its own dependency lock

Market Foundation SHALL install and load the five Market service entry points from a verified source revision and its own locked environment, independently of the API environment and Web build. Build inputs and resolved code and dependency origins MUST be identifiable.

#### Scenario: Clean candidate checkout without an API environment

- **WHEN** the candidate is built twice in clean, inactive roots from the same source, Market lock and verified dependency artifacts
- **THEN** both resolve identical dependency versions and artifact hashes and load Feed, Live, archive, late recovery and weekly audit including the scheduled form
- **AND** runtime and lazy imports resolve to the selected source or the Market environment even with the API environment, user packages and developer checkouts unavailable.

#### Scenario: A required dependency or safe build target cannot be established

- **WHEN** the target aliases an active release or environment, or a locked artifact, its integrity, the resource root or the registry status cannot be verified
- **THEN** the build fails before modifying an active installation; the candidate never falls back to the API interpreter or a different checkout.

### Requirement: Candidate validation preserves production writers and observable continuity

Candidate execution MUST isolate provider connections, files, PostgreSQL, Redis, scheduler and downstream effects. Source revisions, inputs, checkpoints and meaningful output differences SHALL be attributable in a baseline comparison.

#### Scenario: Replay and restart across a session boundary

- **WHEN** both environments replay the same hash-verified captured input and initial state, including a restart at a known cursor
- **THEN** the eligible physical contracts, trading days, endpoints, field values, confirmed event identities, order and final progress match the uninterrupted baseline
- **AND** missing baselines and unconfirmed intervals remain explicit; generated cases, missing real samples and observed natural evidence are identified separately.

#### Scenario: The existing Market installation continues through a candidate build

- **WHEN** the candidate runs in isolation during an eligible session and a subsequent archive is due
- **THEN** an independent readback shows the original bindings and resident writers, compares expected and observed source and completed progress for each subscribed physical contract and distinguishes pre-existing and new gaps
- **AND** archive evidence and a read through MDS agree on day, scope and revision. Unobserved or unprovable intervals are recorded as pending or unknown.

### Requirement: Market releases are adopted through verified per-service bindings

A component release MUST identify its exact code, lock and artifacts. Formal service launch, preload, scheduled execution and recovery SHALL verify the environment associated with each affected binding. The workstation release SHALL record the adopted Market version for all centers that use it.

#### Scenario: Cold start and recovery while the application is offline

- **GIVEN** an isolated target with PostgreSQL, Redis, source inputs, files and service bindings available and no API or Web process listening
- **WHEN** Feed and Live cold start under the selected bindings, process captured input, restart at a known checkpoint and reach the archive window
- **THEN** per-contract completed endpoints resume without omissions or duplication, and the archive is readable through MDS from a separate process while the application remains offline.

#### Scenario: One writer hands off to the next

- **WHEN** an eligible plan switches a Market writer during its proven session window
- **THEN** the plan verifies the previous owner, outstanding work, checkpoints and tail, releases the old writer, and confirms the actual target process, interpreter, owner and continuation
- **AND** disabled optional services retain their activation state; the first natural completed endpoints and archive readback are tracked separately from process health.

#### Scenario: The outcome of a binding or archive commit is uncertain

- **WHEN** the handoff cannot establish whether the commit occurred
- **THEN** preserve the attempt and independently read the authoritative binding or publication and watermarks before any further mutation. A proven pre-commit cancellation restores the verified previous owner; a proven binding commit uses forward recovery.

#### Scenario: Live has reserved a historical preparation attempt

- **WHEN** a restart or handoff intersects a contract-preparation unit with a reserved budget and an uncertain publication
- **THEN** preserve its durable attempt, budget, lease evidence and readback-required state; verify the authoritative historical outcome before any retry. Stream tail continuity alone cannot clear the unit.

#### Scenario: Transfer the sixteen reviewed historical unknowns

- **GIVEN** the existing preparation binding and the exact sixteen reviewed reservations, with identity, frequency, full attempt history and reservation counts verified against their approved digests
- **WHEN** the old writer is fenced and the target uses the same retention and retry protection
- **THEN** the handoff may carry those records forward in their original `READBACK_REQUIRED` state, without authorizing a provider call or historical publication
- **AND** the target refuses preparation if a reviewed reservation disappears or changes, preserves any still-available budget rows for the reviewed days, and continues blocking repeat or advanced requests in each existing source family
- **AND** a new reserved unknown or any in-flight attempt still blocks the handoff. Missing aggregate budget rows predating the review remain absent, and all retained reservation counters are carried as recorded.


#### Scenario: Post-close Market and Plus results differ

- **WHEN** the formal post-close path finishes with an archive success and a Plus failure, or with an unavailable archive
- **THEN** preserve the archive result and expose the independent Plus failure or skip. An eligible success triggers the existing bounded update with the required owner and locks
- **AND** first adoption requires an isolated successful eligible case, a skip, a failure and evidence against duplicate writes; a consumer failure cannot silently remove the existing daily action.
- **AND** before Plus writes, verify the running API's release identity and its authoritative store. Missing or conflicting launchd identity or a store override blocks the update.

### Requirement: Compatible consumer releases preserve the independent Market lifecycle

Consumers MUST use the applicable historical read contract, verified archive receipt or eligible completed observation. Market software identity, actual runtime binding, data semantics and data revision SHALL remain separately observable.

#### Scenario: Application-only release

- **WHEN** a compatible Web/API release takes effect with no Market runtime dependency or shared contract change
- **THEN** the plan and the resulting deployment retain Market bindings and resident writer processes, and subsequent eligible per-contract progress and archive remain verifiable.
- **AND** a due, configured Plus daily update is verified independently; when an API edit breaks the enforced cross-root writer match, preflight requires coordination or a separately proven transfer of the writer.

#### Scenario: Sequential changes to both Plus peers

- **WHEN** a plan switches both the API and the scheduled archive writer and the archive can run before API handoff
- **THEN** preflight checks the Plus peer files against the API running at archive activation as well as the final API binding. An incompatible pair blocks that plan even when the final bindings agree.

#### Scenario: Market-only implementation release

- **WHEN** an enabled Market service adopts a private change under an unchanged consumer contract
- **THEN** an existing consumer on its previous version can resume from its original checkpoint and retrieve the same completed identities and immutable historical revision.

#### Scenario: Incompatible shared change

- **WHEN** shared launch, Bar, Session, contract mapping, journal, storage or receipt semantics differ or compatibility is unproven
- **THEN** refuse the private service handoff; a coordinated plan identifies actual consumers and confirms exit of affected old-contract services before starting the new contract.

### Requirement: Diagnose and recover an exact market data window

Market operations SHALL locate a failure and last proven progress by physical contract, trading day and endpoint across source, receipt, completion, publication and consumer readback, retaining unknowns when evidence is unavailable.

#### Scenario: Recover known input after a restart or provider delay

- **WHEN** recovery replays known input or processes a later verified historical revision
- **THEN** use the existing checkpoint, quality, idempotency and retry rules; verify expected published data via Catalog and MDS, recompute affected derived periods and retain original intraday events and decisions.

#### Scenario: Restore a historical revision in isolation

- **WHEN** the catalog references and immutable files for a specified revision are restored in an isolated target
- **THEN** verify file hashes, pointers, coverage and MDS output against the original revision, and report any missing source or unreadable window explicitly.
