# Architecture

Status: Phase 1 (foundation). Interfaces marked *provisional* are finalised in Phase 2.

## 1. Shape of the system

A single Python process (a "modular monolith"). No microservices, no message broker,
no containers required. Modules are Python sub-packages with dependency rules that the
test suite enforces (`tests/test_architecture.py`).

```
                    +--------------------+
                    |  intelligence      |  advisory only (news, regime, optional LLM)
                    +---------+----------+
                              | MarketContext
                              v
+-----------+       +--------------------+      OrderIntent       +------------------+
|  broker   |------>|  strategies        |----------------------->|  risk            |
| (read)    | data  |  intraday / swing  |   (a proposal with     |  RiskEngine      |
+-----+-----+       |  / long-term       |    no authority)       |  KillSwitch      |
      ^             +--------------------+                        +--------+---------+
      |                                                                    | ApprovedOrder
      |                                                                    | (only the engine
      |             +--------------------+                                 |  can create one)
      +-------------|  execution         |<--------------------------------+
        orders      |  ExecutionGateway  |
        (Phase 3+)  +--------------------+

 core: config, safety constants, domain models, events, status   (used by everyone)
 portfolio, database, monitoring, dashboard: supporting services
 app: wiring and lifecycle (the only place that assembles all of the above)
```

The critical property: **the only path from a signal to the broker goes through the
Risk Engine**, and neither strategies nor intelligence can import execution or broker code.

## 2. Modules, responsibilities and interfaces

| Module | Responsibility | Phase 1 interface / content | May import |
|---|---|---|---|
| `core` | Configuration and validation, build-level safety constants, shared domain models, event bus, status | `AppSettings`, `load_settings()`, `TradingMode`, `OrderIntent`, `Instrument`, `Position`, `PortfolioSnapshot`, `EventBus`, `SystemStatus`, error hierarchy | nothing in project |
| `broker` | IB Gateway connectivity through the official TWS API; account, positions, market data | `BrokerClient` Protocol; `IbkrPaperClient` (connect/disconnect, `poll`, `wait_until`, account summary, positions, quotes, historical bars); `BrokerState`; broker events | `core`, `monitoring` |
| `strategies` | Intraday, swing and long-term signal generation | `Strategy` Protocol: `propose(portfolio, bars_by_symbol) -> Sequence[OrderIntent]`; `ma_crossover` (ADR-011) | `core`, `intelligence`, `portfolio` |
| `intelligence` | Market context, news, optional LLM; advisory only | `MarketContext`, `ContextProvider` Protocol | `core` |
| `risk` | Independent risk engine, sizing and exposure limits, kill switch | `RiskEngine.evaluate(intent, RiskContext) -> RiskDecision`, `RiskEngine.issue(decision) -> ApprovedOrder`, `KillSwitch` | `core` |
| `portfolio` | Positions, allocation per horizon, reconciliation | placeholder (needs owner decisions on capital allocation) | `core` |
| `execution` | Order management and execution controls | `ExecutionGateway` Protocol, `DisabledExecutionGateway` (always refuses) | `core`, `risk` (for `ApprovedOrder`), `broker` |
| `dashboard` | Streamlit monitoring and manual supervision | placeholder | any read-only service |
| `database` | Persistent storage (SQLite initially) | `AuditStore` (append-only audit log) | `core` |
| `monitoring` | Logging, redaction, health checks, alerts | `configure_logging()`, `RedactionFilter`, `HealthReport` | `core` |
| `app` | Lifecycle, wiring, CLI | `ibkr-trader check`, `ibkr-trader kill-switch ...` | everything |

Enforced forbidden imports (excerpt): `strategies` and `intelligence` cannot import
`execution`, `broker`, `risk`, `database` or `app`; `risk` cannot import any signal
source, `execution` or `broker`; `core` imports nothing from the project.

## 3. Data conventions

* All timestamps are timezone-aware UTC (`core.models.utc_now()`); naive datetimes are rejected.
* Money and quantities are `Decimal`, never `float`.
* Instruments are US stocks and ETFs, IBKR security type `STK`, currency `USD`,
  default routing `SMART`.

## 4. Runtime layout

```
var/                      git-ignored runtime directory (IBKR_TRADER_DATA_DIR)
  trader.sqlite3          append-only audit log
  KILL_SWITCH             present only when the kill switch is tripped
```

## 5. Broker threading (ADR-004, implemented in Phase 2)

```
 IB Gateway ──socket──> EReader thread ──msg_queue──> "ibkr-api" thread: EClient.run()
                                                          │ EWrapper callbacks
                                                          v
                                                  CallbackTranslator  (no logic)
                                                          │ immutable events
                                                          v
                                                   queue.Queue[Event]
                                                          │ poll() / wait_until()
                                                          v
 main thread:  BrokerState.apply(event)  ->  strategies / risk / CLI
 main thread:  requests (reqPositions, reqMktData, ...) ──> EClient ──> socket
```

## 6. Deliberately deferred

* Automatic reconnection (Phase 2 detects loss via code 1100 / `connectionClosed`;
  `is_connected()` turns false; recovery is manual).
* Historical-data pacing control beyond "one request at a time by the caller".
* Backtesting of the configured strategy on historical data.
* Strategy ownership of positions (today any long in a configured symbol counts as the
  strategy's own).
* Order lifecycle (states, partial fills, cancels, reconciliation).
* Portfolio allocation across horizons (requires owner input).
* Dashboard.
