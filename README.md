# IBKR-AUTONOMOUS-TRADER

Modular autonomous trading platform for **Interactive Brokers**, targeting US stocks and
US-listed ETFs across intraday, swing and long-term horizons, using the official TWS API
through IB Gateway.

> **Status: Phase 2 (read-only paper connection).** This build cannot trade. It can open a
> read-only session to an IBKR **paper** account (account summary, positions, quotes,
> historical bars). LIVE mode is rejected at startup, every order-capable API call is
> blocked, and the only execution gateway refuses every order. No strategy is implemented.

---

## Contents

1. [Safety model](#1-safety-model)
2. [Requirements](#2-requirements)
3. [Installation](#3-installation)
4. [Configuration](#4-configuration)
5. [Running](#5-running)
6. [Architecture](#6-architecture)
7. [Development workflow](#7-development-workflow)
8. [Roadmap](#8-roadmap)
9. [Disclaimer](#9-disclaimer)

---

## 1. Safety model

| Guarantee | Mechanism |
|---|---|
| Starts in SAFE mode | `IBKR_TRADER_MODE` defaults to `safe` (no broker connection) |
| LIVE disabled | Build constant `LIVE_TRADING_AVAILABLE_IN_THIS_BUILD = False`; `mode=live` fails validation. Not overridable by configuration |
| No orders | Build constant `ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD = False`; the only gateway always raises; every order-capable `ibapi` method is replaced by one that raises |
| Paper only, verified by IBKR | After connecting, every account IBKR reports must be a paper account (`DU…`); otherwise the session closes and the kill switch trips |
| Independent risk engine | `risk` imports only `core`; it is the sole issuer of `ApprovedOrder` |
| Fail-closed limits | No default risk limits. Until the owner sets all of them, every order is rejected |
| Kill switch | Latching, persisted to disk, reset only with an explicit phrase |
| AI cannot trade | `intelligence`/`strategies` cannot import `execution`/`broker` (enforced by tests) |
| No secret leakage | `SecretStr`, redacting log filter, validation errors without input values |

Full detail: [`docs/security.md`](docs/security.md).

## 2. Requirements

| Component | Version | Notes |
|---|---|---|
| Python | 3.12 or 3.13 | Ubuntu 24.04 LTS ships 3.12; on Windows use python.org installers |
| Git | any recent | |
| IB Gateway | IBKR recommends 1050.02 or higher | Needed for `paper-snapshot` |
| Official IBKR TWS API (`ibapi`) | **10.50.2** (TWS API stable 1050.02) or later | Not from PyPI, see below. Pins `protobuf==5.29.5` |

Runtime Python dependencies in Phase 1: `pydantic`, `pydantic-settings`.
Optional extras: `dev` (pytest, ruff, mypy), `data` (pandas, numpy), `dashboard` (streamlit).

## 3. Installation

### Windows (PowerShell)

```powershell
git clone https://github.com/hltv27/IBKR-AUTONOMOUS-TRADER.git
cd IBKR-AUTONOMOUS-TRADER
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
Copy-Item .env.example .env
```

If script execution is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Ubuntu

```bash
sudo apt install python3.12 python3.12-venv git
git clone https://github.com/hltv27/IBKR-AUTONOMOUS-TRADER.git
cd IBKR-AUTONOMOUS-TRADER
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env && chmod 600 .env
```

### Installing the official TWS API

The package named `ibapi` on PyPI is an outdated 2020 build (9.81.1). Do **not** use it.
Download page: <https://interactivebrokers.github.io/> (links to
`download2.interactivebrokers.com/installers/tws-api/`). Use the **Stable** release.

**Ubuntu** (verified with stable 1050.02 on 2026-12-20):

```bash
curl -fsSLo /tmp/twsapi.sh \
  https://download2.interactivebrokers.com/installers/tws-api/stable/tws-api-stable-linux-x64.sh
sha256sum /tmp/twsapi.sh   # 1050.02: d92c9111a5adefd8187c0f65d5ed6f4496e6f9af3f685d9e809bf632703a34d4
sh /tmp/twsapi.sh -q -dir "$HOME/twsapi"          # unattended install4j installer
pip install "$HOME/twsapi/source/pythonclient"    # inside the project's .venv
```

**Windows:** run `tws-api-stable-windows-x64.exe` from the same page, then, inside the
activated `.venv`: `pip install "<install folder>\source\pythonclient"`.
TODO: the folder layout was verified on Linux only; confirm the Windows path.

Check: `ibkr-trader check` reports `broker_api  ibapi importable`.

**Licence note:** `ibapi` 10.50.2 is published under **GPL-3.0-or-later**. It is not
copied into this repository. See `docs/decisions.md` (ADR-002) before distributing.

## 4. Configuration

All settings are environment variables with the prefix `IBKR_TRADER_`, optionally read
from a local `.env` file. Nested groups use `__`. See [`.env.example`](.env.example).

| Variable | Default | Notes |
|---|---|---|
| `IBKR_TRADER_MODE` | `safe` | `safe` / `paper`; `live` is rejected |
| `IBKR_TRADER_LOG_LEVEL` | `INFO` | |
| `IBKR_TRADER_LOG_FORMAT` | `json` | `text` is easier to read on a console |
| `IBKR_TRADER_DATA_DIR` | `var` | SQLite audit log and kill-switch file |
| `IBKR_TRADER_BROKER__HOST` | `127.0.0.1` | |
| `IBKR_TRADER_BROKER__PORT` | none | Required in paper mode; must match your IB Gateway |
| `IBKR_TRADER_BROKER__CLIENT_ID` | none | Required in paper mode |
| `IBKR_TRADER_BROKER__ACCOUNT_ID` | none | Secret; masked everywhere; must start with `DU`; required if the session manages several accounts |
| `IBKR_TRADER_BROKER__CONNECT_TIMEOUT_SECONDS` | `10` | API handshake timeout |
| `IBKR_TRADER_BROKER__MARKET_DATA_TYPE` | none | Optional: 1 live, 2 frozen, 3 delayed, 4 delayed-frozen (IBKR docs) |
| `IBKR_TRADER_RISK__*` | none | All six limits or none; see [`docs/security.md`](docs/security.md#6-risk-limits-structure-only) |
| `IBKR_TRADER_STRATEGY__*` | none | Moving-average crossover: all six values or none (ADR-011, ADR-012); `SYMBOLS` is a JSON list |

IBKR's default API ports are TWS 7497 (paper) / 7496 (live) and IB Gateway 4002 (paper) /
4001 (live). They are configurable in TWS/Gateway, so the project assumes none. Paper mode
refuses 7496 and 4001 as a tripwire.

Unknown `IBKR_TRADER_*` variables are rejected (catches typos such as `IBKR_TRADER_MOOD`).

## 5. Running

```bash
ibkr-trader check                           # validate config, run the self-check
python -m ibkr_trader check                 # same, without the console script
ibkr-trader kill-switch status
ibkr-trader kill-switch trip --reason "manual stop"
ibkr-trader kill-switch reset               # asks for the phrase: RESET KILL SWITCH
ibkr-trader paper-snapshot --symbols SPY QQQ  # read-only paper session (mode=paper)
ibkr-trader strategy-signals                # dry run: strategy on paper daily bars, no orders
ibkr-trader live-readiness                  # preconditions for LIVE; changes nothing
```

### Strategy: moving-average crossover (ADR-011)

Swing, long-only, on completed daily bars. Buys `floor(POSITION_NOTIONAL / close)` shares
when the fast average crosses above the slow one and the account is flat in the symbol;
sells the whole long position while the fast average is below the slow one, or when a
daily close is at or below the average cost minus `STOP_LOSS_PCT` (ADR-012; daily closes
only, so gaps and intraday drops can exit lower). Never opens or touches shorts. Every parameter comes from `.env`; the repository holds none.
`strategy-signals` shows the signals, the proposals and the Risk Engine's verdict, and
submits nothing.

Non-US, USD-traded listings (e.g. UCITS ETFs on the London Stock Exchange) are written
`SYMBOL@EXCHANGE` in `STRATEGY__SYMBOLS`, using the IBKR exchange code (ADR-013). A wrong
code shows up in `strategy-signals` as a broker message (typically "no security
definition") and no bars for that symbol. Run it after the US close (16:15 New York) to use that day's bar.

Exit codes: `0` healthy, `1` unhealthy / broker error, `2` configuration error,
`3` safety stop (non-paper account detected; kill switch tripped).

### Path to LIVE

```bash
ibkr-trader live-readiness   # lists what is still missing; changes nothing
```

LIVE stays locked until every item passes **and** the owner explicitly asks for the final
switch (a reviewed code change). Items 5 and 7 are recorded automatically by
`paper-snapshot` and by `kill-switch trip` + `kill-switch reset`. See ADR-010.

### First paper connection (manual validation of Phase 2)

1. In IB Gateway, log in to your **paper** account. Under *Configure > Settings > API >
   Settings*: enable socket clients, tick **Read-Only API**, set *Trusted IPs* to
   `127.0.0.1` only, and note the socket port.
2. In `.env`: `IBKR_TRADER_MODE=paper`, `IBKR_TRADER_BROKER__PORT=<that port>`,
   `IBKR_TRADER_BROKER__CLIENT_ID=<any unused integer>`.
3. `ibkr-trader paper-snapshot --symbols SPY`
4. Expected: account summary, positions, a quote for SPY, `ids masked`, exit code 0.
   No quote usually means no market-data subscription: try
   `IBKR_TRADER_BROKER__MARKET_DATA_TYPE=3` (delayed).

Expected Phase 1 output (warnings are normal until limits and the API are installed):

```
  [OK  ] mode               safe (live available in build: False)
  [OK  ] database           audit log writable
  [OK  ] kill_switch        armed (not tripped)
  [WARN] risk_engine        limits NOT configured: every order will be rejected (fail-closed)
  [OK  ] execution          order submission disabled (available in build: False)
  [WARN] broker_api         official ibapi not installed (required from Phase 2)
  [OK  ] broker_connection  not attempted in Phase 1
RESULT: HEALTHY
```

## 6. Architecture

Single-process modular monolith; boundaries enforced by tests.

```
src/ibkr_trader/
  app/           lifecycle, wiring, CLI
  core/          config + validation, safety constants, domain models, events, status
  broker/        IB Gateway connectivity via official TWS API (read-only paper client)
  strategies/    intraday / swing / long-term (interface only, no strategies)
  intelligence/  market context, news, optional LLM (advisory only)
  risk/          Risk Engine, limits, kill switch
  portfolio/     positions and allocation (placeholder)
  execution/     order management; Phase 1 gateway always refuses
  dashboard/     Streamlit monitoring (placeholder)
  database/      SQLite, append-only audit log
  monitoring/    structured logging + redaction, health checks
tests/           pytest suite
docs/            architecture, security, decision records
```

Order flow: `strategies -> OrderIntent -> RiskEngine -> ApprovedOrder -> execution -> broker`.

* [`docs/architecture.md`](docs/architecture.md): modules, interfaces, dependency rules
* [`docs/security.md`](docs/security.md): security and risk architecture
* [`docs/decisions.md`](docs/decisions.md): decision records, including open ones

## 7. Development workflow

```bash
pytest                 # tests
ruff check .           # lint
ruff format --check .  # formatting (optional until a formatter policy is agreed)
mypy                   # strict type checking of src/
```

Rules:

* Work on a feature branch, open a pull request, merge only with green CI.
* Every change to `risk`, `execution`, `broker`, `core/safety.py` or `core/config.py`
  needs tests and explicit review.
* Never commit `.env`, databases, logs, account data or proprietary strategy code: this
  repository is **public**. Keep proprietary strategies in a separate private repository
  or package.
* Changing a build constant in `core/safety.py` is a release decision, not a config change.

CI (`.github/workflows/ci.yml`) runs lint, type checks and tests on Ubuntu and Windows
with Python 3.12 and 3.13 (without `ibapi`; the broker is tested against a scripted fake),
plus an `ibapi-contract` job that installs the checksum-pinned official TWS API and checks
the adapter against the real `EWrapper`/`EClient`.

## 8. Roadmap

| Phase | Scope | Gate |
|---|---|---|
| 1 | Foundation, safety architecture, tests | done |
| 2 | Read-only IB Gateway connection (paper): account, positions, market data; broker threading model (ADR-004) | **current**: awaiting manual validation against a real paper Gateway |
| 3 | Order lifecycle against paper account behind the Risk Engine; reconciliation | owner approval + defined risk limits |
| 4 | Strategies (generic MA crossover done, ADR-011), backtesting, dashboard | owner approval |
| 5 | LIVE enablement review | explicit written decision |

## 9. Disclaimer

Experimental software for personal research. Not investment advice. Trading involves
risk of loss. TODO(owner): add a licence; without one, the code is "all rights reserved".
