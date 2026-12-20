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
  at runtime. A minimum version will be pinned in Phase 2.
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

## ADR-004 Broker threading model — Proposed (needs approval before Phase 2)

* **Context:** `ibapi` runs a reader thread that invokes `EWrapper` callbacks.
  Business logic must not run on that thread.
* **Options:**
  1. *Thread + queue (recommended):* the broker adapter owns the API thread and converts
     callbacks into immutable events on a `queue.Queue`; the main thread drains it and
     runs strategies, risk and execution synchronously. Simple, testable, deterministic.
  2. *asyncio bridge:* `loop.call_soon_threadsafe` from callbacks into an asyncio core.
     Better for many concurrent waits; more complex error handling and testing.
  3. *Adopt `ib_async`:* gets asyncio for free but contradicts ADR-002.
* **Recommendation:** option 1. Event volume for US equities at bar granularity is small;
  determinism and debuggability matter more than concurrency.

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
