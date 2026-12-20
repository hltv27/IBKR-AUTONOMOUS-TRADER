# Architecture decision records

Format: context, options considered, decision, consequences. Status: Accepted or Proposed.

## ADR-001 Modular monolith in one process — Accepted

* **Options:** (a) single process with enforced module boundaries; (b) separate services
  (strategy, risk, execution) talking over a queue.
* **Decision:** (a). One trader, one broker session, SQLite. Services would add network
  failure modes, deployment work and latency without a benefit at this scale.
* **Consequence:** boundaries are enforced by import tests instead of process isolation.
  Revisit only if a component needs independent scaling or a separate trust boundary.

## ADR-002 Official TWS API (`ibapi`), installed from IBKR, not from PyPI — Accepted

* **Context:** the brief mandates the official API. The PyPI package named `ibapi` is
  version 9.81.1 uploaded in December 2020 (checked on PyPI during Phase 1); the current
  API is distributed by IBKR from its own download page.
* **Options:** (a) official API from IBKR's distribution; (b) PyPI `ibapi` (stale);
  (c) community wrapper `ib_async` (asyncio, much less boilerplate, but third-party and
  itself built on the same wire protocol).
* **Decision:** (a). It is not declared in `pyproject.toml`; the broker module detects it
  at runtime.
* **Phase 2 update (2026-12-20):** the official download page lists Stable **1050.02**
  (Sep 9 2026) and Latest 1054.01 (Dec 17 2026). We target Stable: `ibapi` 10.50.2,
  `MIN_IBAPI_VERSION = (10, 50, 2)`. It pins `protobuf==5.29.5`. The Linux installer is
  an install4j script; CI verifies its SHA-256 before running it.
* **Licence:** `ibapi` 10.50.2 declares **GPL-3.0-or-later** (its `setup.py` and file
  headers). It is not vendored in this repository. Whether importing it imposes GPL terms
  on this project depends on how the software is distributed; that is a question for the
  owner (and, if needed, a lawyer), not something this project decides.
* **Consequence:** more callback/threading code to write ourselves (see ADR-004);
  installation has a manual step documented in the README. Option (c) remains a fallback
  if the official client proves too costly to maintain; the `BrokerClient` interface
  isolates that choice.

## ADR-003 Configuration with pydantic-settings, fail-closed validation — Accepted

* **Options:** (a) pydantic-settings; (b) hand-rolled `os.environ` parsing; (c) YAML/TOML
  config files plus a secrets file.
* **Decision:** (a). Typed, validated, supports `.env`, `SecretStr` and nested groups.
  Safety invariants live in a model validator so that an invalid process never starts.
* **Consequence:** one extra dependency; non-secret tuning that grows large (e.g. strategy
  parameters) may later move to versioned TOML files, still validated by pydantic.

## ADR-004 Broker threading model — Accepted (owner approval, 2026-12-20)

* **Context:** `ibapi` runs a reader thread that invokes `EWrapper` callbacks.
  Business logic must not run on that thread.
* **Options:**
  1. *Thread + queue (recommended):* the broker adapter owns the API thread and converts
     callbacks into immutable events on a `queue.Queue`; the main thread drains it and
     runs strategies, risk and execution synchronously. Simple, testable, deterministic.
  2. *asyncio bridge:* `loop.call_soon_threadsafe` from callbacks into an asyncio core.
     Better for many concurrent waits; more complex error handling and testing.
  3. *Adopt `ib_async`:* gets asyncio for free but contradicts ADR-002.
* **Decision:** option 1. Event volume for US equities at bar granularity is small;
  determinism and debuggability matter more than concurrency.
* **Implementation:** `broker/ibkr/translator.py` (callbacks -> events, API thread),
  `broker/state.py` (mutated only on the main thread), `broker/ibkr/client.py`
  (`poll()` / `wait_until()` drain the queue).

## ADR-005 Python 3.12+ — Accepted

* Ubuntu 24.04 LTS ships Python 3.12; current NumPy requires 3.12+. Windows development
  should use 3.12 or 3.13 from python.org. CI tests both versions on Windows and Ubuntu.

## ADR-006 Standard-library logging with a JSON formatter — Accepted

* **Options:** `structlog` vs. stdlib `logging`.
* **Decision:** stdlib with a custom JSON formatter and a mandatory redaction filter.
  Fewer dependencies, and the `ibapi` client already logs through stdlib `logging`, so
  its records pass through the same redaction filter.

## ADR-007 SQLite via the standard library — Accepted for Phase 1

* Phase 1 stores only an append-only audit log, protected by triggers against UPDATE and
  DELETE. An ORM/migration tool (e.g. SQLAlchemy + Alembic) will be evaluated when the
  schema grows beyond a few tables.

## ADR-008 Paper-account verification at the handshake — Accepted

* **Context:** configuration checks (mode, port, account prefix) can be wrong or bypassed
  by a misconfigured Gateway, e.g. a live Gateway listening on a non-default port.
* **Decision:** after every connection, the client checks the accounts that IBKR itself
  reports (`managedAccounts`). Any account without the `DU` paper prefix closes the
  session, raises `LiveAccountDetectedError`, and the CLI trips the kill switch.
* **Consequence:** the decisive check uses broker-reported facts, not our configuration.
  Residual risk: it relies on IBKR's `DU` prefix convention for paper accounts.

## ADR-009 Read-only enforced in the client, not only in the Gateway — Accepted

* Every `EClient` method matching `placeOrder|cancelOrder|GlobalCancel|exerciseOptions|
  AutoOpenOrders` (including protobuf variants) is replaced by one that raises. A contract
  test enumerates the real `EClient` and fails if a new order-like method appears that is
  neither blocked nor explicitly classified as read-only.

## ADR-010 LIVE readiness gate — Accepted (owner request, 2026-12-20)

* **Context:** the owner wants the system structured so that LIVE can be enabled "when I
  say so". A conversational "go" is not a verifiable precondition.
* **Decision:** `ibkr-trader live-readiness` evaluates seven preconditions from verifiable
  sources (installed software, owner configuration, code capabilities and audit-log
  evidence written only by the commands that performed the action):
  1. official `ibapi` >= minimum; 2. all risk limits configured by the owner;
  3. at least one registered strategy; 4. order execution implemented;
  5. a successful `paper-snapshot` recorded; 6. a paper order round-trip recorded;
  7. a kill-switch drill (trip + reset via CLI) recorded and the switch currently armed.
* **The final switch stays separate:** passing the gate changes nothing. LIVE is enabled
  only by changing `LIVE_TRADING_AVAILABLE_IN_THIS_BUILD`, on the owner's explicit
  request, in a reviewed commit, after the gate passes. The LIVE startup path will re-run
  the gate and refuse to start if any item fails (implemented together with that change).
* **Rejected alternative:** skipping paper entirely (owner's initial preference). Item 6
  verifies the order plumbing (quantities, acknowledgements, fills, cancels), not the
  strategy, and can be satisfied in days. Bugs there cost money only in LIVE.

## ADR-011 Moving-average crossover strategy — Accepted (owner request, 2026-12-20)

* **Context:** the owner chose "swing trading in ETFs with moving-average crossover". The
  repository is public; proprietary parameters must not be published.
* **Decision:** a generic, long-only implementation in `strategies/ma_crossover.py`. All
  parameters (symbols, fast/slow periods, SMA or EMA, USD per entry) are required owner
  configuration (`IBKR_TRADER_STRATEGY__*`); without them no strategy exists and LIVE
  readiness item 3 fails. Only completed daily bars are used (a bar dated today counts
  after 16:15 New York). Entry needs a fresh upward cross while flat (no chasing a trend
  already under way on start-up); exit is a state rule (fast below slow while long), so an
  exit missed while the system was off is still taken. Market orders, reference price =
  last completed close.
* **Dry run:** `ibkr-trader strategy-signals` (paper, read-only) prints signals, proposals
  and the Risk Engine's verdict. Nothing is submitted.
* **Known limits:** no stop-loss beyond the crossover exit; no backtest yet; whipsaw losses
  in sideways markets are inherent to the rule; any long position in a configured symbol is
  treated as the strategy's own.
* **Rejected alternatives:** state-based entry (buys mid-trend on every restart); shorting
  on downward crosses (not requested; ETFs swing long-only).

## ADR-012 Strategy stop-loss below average cost — Accepted (owner request, 2026-12-20)

* **Context:** the owner asked for a stop-loss 8 % below the purchase price.
* **Decision:** `stop_loss_pct` is a required strategy setting (the owner's value lives in
  `.env`, not in this public repository). While long, the strategy proposes selling the
  whole position when the latest completed daily close is at or below
  `avg_cost * (1 - stop_loss_pct / 100)`, where `avg_cost` is the broker's reported average
  cost per share. The stop works even when there is too little history for the averages.
  With no average cost from the broker the stop is reported as unknown, never guessed;
  the trend exit still applies. Re-entry after a stop needs a new upward cross.
* **Limitation (accepted for now, blocking for LIVE):** a close-based check reacts once a
  day. An intraday fall or an opening gap can exit well below the stop level, and nothing
  protects the position while the system is down. Phase 3 must place a resting
  broker-side stop (STP) order with every entry; this strategy rule then remains the
  backstop.
* **Rejected alternative:** stop on live quotes polled by the system: still fails while
  the system or connection is down, which a broker-held order does not.

## ADR-013 Non-US listings and inverse ETFs — Accepted (owner request, 2026-12-20)

* **Context:** an EU retail account at IBKR generally cannot buy US-domiciled ETFs (no
  PRIIPs KID), so the owner trades UCITS ETFs listed in London in USD, including a
  -1x daily inverse ETF.
* **Decision:** `Instrument` gains an optional `primary_exchange` (IBKR exchange code),
  sent as `Contract.primaryExchange` with SMART routing. Strategy symbols accept
  `SYMBOL@EXCHANGE`; a bare symbol keeps the US listing. Currency stays USD only.
  The IBKR code for LSE-listed ETFs is believed to be `LSEETF`; this is NOT yet verified
  against IBKR's contract database and must be confirmed by a `strategy-signals` run
  (bars received, no "no security definition" message) before any order work.
* **Daily bars:** the completeness rule (bar dated today counts after 16:15 New York)
  remains valid for London listings, which close earlier; it is conservative there.
* **Inverse ETFs (owner's choice, advised against for v1):** they reset daily, so over
  multi-week holdings they do not deliver -1x the index; losses from volatility decay
  add to crossover whipsaws in sideways markets. A long index ETF and its inverse tend
  to alternate (sell one, buy the other), which doubles orders and costs. Swap-based
  (synthetic) ETFs add counterparty exposure. The strategy treats an inverse ETF like any
  other long position: same crossover, same stop-loss.
