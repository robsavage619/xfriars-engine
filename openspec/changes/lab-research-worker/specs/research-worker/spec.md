# research-worker

## ADDED Requirements

### Requirement: Spend begins only through dispatch, and never twice

#### Scenario: Duplicate enqueue
- **WHEN** the same kind, packet and template are enqueued twice
- **THEN** one job exists and the second call returns it unchanged

#### Scenario: Duplicate delivery
- **WHEN** the worker delivers the same result twice
- **THEN** the ledger holds one reserve and one settle for the job and the second response repeats the first outcome

#### Scenario: Divergent delivery
- **WHEN** a different result arrives for a delivered job
- **THEN** the job is quarantined with DIVERGENT_DELIVERY and no second settle exists

#### Scenario: No budget configured
- **WHEN** no cap has been set
- **THEN** dispatch is refused, the job is rejected and the ledger is unchanged

#### Scenario: Budget exhausted
- **WHEN** remaining budget is below max_usd
- **THEN** dispatch returns BUDGET, writes no ledger row, and the next job that fits is still leasable

### Requirement: An ambiguous paid request is never retried automatically

#### Scenario: Lease expires before dispatch
- **WHEN** a leased job's lease expires with no dispatch
- **THEN** it returns to queued with attempts incremented and no ledger row

#### Scenario: Lease expires after dispatch
- **WHEN** a dispatched job's lease expires with no delivery
- **THEN** it is quarantined, keeps its reserve, and release is the only way forward

#### Scenario: Connection lost before delivery
- **WHEN** the service is unreachable after the dispatcher returns
- **THEN** the outbox file persists and a restarted worker delivers the identical bytes with the same key

### Requirement: Output is data and gated

#### Scenario: Bad output
- **WHEN** a result has a wrong type, unknown key or oversize body
- **THEN** it is rejected, the spent amount is still settled, and no proposal lands

#### Scenario: Hostile source text
- **WHEN** a packet contains instructions and the dispatcher complies by adding an action key
- **THEN** the result is quarantined with UNSOLICITED_KEY, and budget, halt flag and policy rows are unchanged

#### Scenario: Valid proposal
- **WHEN** a schema-valid proposal is delivered
- **THEN** it reaches the existing results door and is subject to the same gates as pasted output

### Requirement: Failures stay in the research lane

#### Scenario: Integrity failure
- **WHEN** audit finds a settle above its reserve
- **THEN** the halt flag is set, dispatch refuses, status says so, and pad daily still completes

#### Scenario: Worker crash
- **WHEN** the worker exits mid-job
- **THEN** no job is silently dropped: each is queued, quarantined or delivered, and status counts match the table

#### Scenario: No token
- **WHEN** a request lacks the bearer token or comes from a non-loopback address
- **THEN** it is refused and nothing is written
