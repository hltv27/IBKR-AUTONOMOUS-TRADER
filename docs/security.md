# Security and risk architecture

## 1. Principles

1. **Fail closed.** Missing, ambiguous or unreadable state blocks trading; it never permits it.
2. **Defence in depth.** No single flag stands between the code and a live order.
3. **Separation of authority.** Signal sources propose, the Risk Engine decides, execution acts.
4. **No secrets in the repository.** The repository is public.

## 2. Layers that prevent an unintended order (Phase 1)

| # | Layer | Where | Can configuration override it? |
|---|---|---|---|
| 1 | Default mode is `safe` (no broker connection) | `core.config.AppSettings.mode` | Yes, to `paper` only |
| 2 | `live` mode rejected at startup | `core.safety.LIVE_TRADING_AVAILABLE_IN_THIS_BUILD = False` | **No**: code change required |
| 3 | Paper-mode tripwires: refuses IBKR default LIVE ports (7496, 4001) and account ids not starting with `DU` | `AppSettings._enforce_safety` | No |
| 4 | `broker.read_only` must be true | `AppSettings._enforce_safety` | No |
| 5 | Risk limits have no defaults; without them every order is rejected | `RiskEngine` | Only by supplying a complete, coherent limit set |
| 6 | Kill switch: latching, persisted to disk, unreadable state counts as tripped | `risk.kill_switch` | Reset requires the exact operator phrase |
| 7 | Only the Risk Engine can create `ApprovedOrder` | capability token in `risk.engine` + architecture test | No |
| 8 | Execution accepts only `ApprovedOrder`; the only gateway always refuses | `execution.gateway.DisabledExecutionGateway` | **No**: code change required |
| 9 | Strategies / intelligence cannot import execution or broker | `tests/test_architecture.py` | No (CI fails) |

Honest limitation: Python cannot make layers 7 and 9 tamper-proof against someone
editing the code. They prevent *accidental* bypasses and make a deliberate one visible
in code review and CI. Layers 2 and 8 are the hard stops for this phase.

## 2a. Additional layers for the Phase 2 paper connection

| # | Layer | Where |
|---|---|---|
| 10 | `IbkrPaperClient` refuses to exist unless `mode=paper` and `read_only=true` | `broker.ibkr.client` |
| 11 | Every order-capable `EClient` method raises `SafetyViolationError` | `make_ibapi_app` (ADR-009) |
| 12 | Broker-reported accounts must all be paper (`DU`); otherwise disconnect + kill switch | `_verify_accounts`, `app.paper_snapshot` (ADR-008) |
| 13 | Configured account id must be managed by the session; several accounts require choosing one | `_verify_accounts` |
| 14 | Account ids registered with the log redactor the moment IBKR sends them | `CallbackTranslator.managedAccounts` |
| 15 | `ibapi` loggers capped at WARNING (DEBUG dumps raw wire messages with account ids) | `IbkrPaperClient.connect` |
| 16 | Account fields excluded from event `repr` | `broker.events` |

## 3. AI / LLM containment

* LLM code lives only in `intelligence` and produces `MarketContext` (text plus a
  confidence score).
* `MarketContext` is not an input to the Risk Engine. The engine's decision depends only
  on the order intent, the portfolio snapshot, P&L, order count, owner-set limits and the
  kill switch.
* `intelligence` and `strategies` may not use `importlib`, `__import__`, `exec` or `eval`
  (checked by test), closing the obvious dynamic-import loophole.
* Future rule (Phase 2+): LLM output is never parsed into an `OrderIntent` without passing
  through a deterministic strategy whose code is reviewed and tested.

## 4. Secrets handling

* Secrets come only from environment variables or a local `.env` (git-ignored, including
  every `.env.*` variant except `.env.example`).
* The account id is a `SecretStr`: masked in `repr`, `str` and serialisation.
* Configuration errors are rendered without input values (pydantic's default message
  echoes the input; `describe_validation_error` strips it and the original exception is
  suppressed).
* Every log handler has a `RedactionFilter`: registered secret values are masked in
  messages, arguments, `extra` fields (nested) and exception text; fields whose *names*
  look sensitive (`account`, `token`, `password`, `api_key`, ...) are masked outright.
* `tests/test_repo_hygiene.py` fails if `.env` / database files are tracked or if
  sensitive keys in `.env.example` have values.
* On Ubuntu: `chmod 600 .env`; run the service as a dedicated non-root user.

## 5. IB Gateway hardening (operator checklist, required from Phase 2)

* Bind / allow API connections from `127.0.0.1` only ("Trusted IPs"); never expose the
  API port publicly. On the VPS, firewall the API port and reach the dashboard through an
  SSH tunnel.
* Enable "Read-Only API" in IB Gateway until order submission is deliberately enabled.
* Use a dedicated paper account first; IBKR paper account ids start with `DU`.
* TODO(owner): decide how IB Gateway credentials and 2FA are handled on the VPS
  (manual login vs. an automation tool). Not decided in Phase 1.

## 6. Risk limits (structure only)

The owner must supply all of the following before any order can be approved. No values
are assumed by the project.

| Setting | Meaning |
|---|---|
| `max_order_notional` | Max USD value of a single order |
| `max_position_notional` | Max USD value of the resulting position in one symbol |
| `max_gross_exposure` | Max sum of absolute position values after the order |
| `max_daily_loss` | Positive USD amount; risk-adding orders stop once today's P&L <= -this |
| `max_orders_per_day` | Max risk-adding orders per day |
| `allow_short_selling` | Required boolean; no default |

Orders that reduce an existing position toward zero (without flipping it) skip the
exposure, daily-loss and order-count checks so that risk can always be cut, but they are
still blocked by a tripped kill switch.

## 7. Known gaps (to close before any paper order is sent)

* Order-rate limiting and duplicate-order protection.
* Price sanity checks (reference price vs. live quote deviation).
* Market-hours / halted-symbol checks.
* Reconciliation of internal state with broker positions after reconnects.
* Alerting channel for kill-switch trips and disconnects.
* Dependency pinning / lock file and vulnerability scanning in CI.
* Strategy position ownership: `ma_crossover` treats any long position in a configured
  symbol as its own and may propose selling it (ADR-011).
* LSE exchange code `LSEETF` unverified against IBKR's contract database (ADR-013).
* Stop-loss is evaluated on completed daily closes only (ADR-012). Before LIVE, every
  entry must be protected by a resting broker-side stop order, so the stop holds
  intraday and while the system is offline.
