# IBKR-AUTONOMOUS-TRADER

Modular autonomous trading platform for **Interactive Brokers**, targeting US stocks and
US-listed ETFs across intraday, swing and long-term horizons, using the official TWS API
through IB Gateway.

> **Status: Phase 1 (foundation).** This build cannot trade. It opens no broker connection,
> LIVE mode is rejected at startup, and the only execution gateway refuses every order.
> No trading strategy is implemented.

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
| No orders | Build constant `ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD = False`; the only gateway always raises |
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
| IB Gateway | stable release | Needed from Phase 2 only |
| Official IBKR TWS API (`ibapi`) | TODO: pin minimum version in Phase 2 | Not from PyPI, see below |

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

### Installing the official TWS API (needed from Phase 2)

The package named `ibapi` on PyPI is an outdated 2020 build (9.81.1). Do **not** use it.

1. Download the TWS API for your OS from the official IBKR page:
   <https://interactivebrokers.github.io/>
2. Install its Python client into the project's virtual environment.
   TODO: verify and document the exact path inside the distribution and the minimum
   version against IBKR's current release before Phase 2 (not verified in Phase 1).
3. Check: `ibkr-trader check` reports `broker_api  ibapi importable`.

The downloaded distribution folder is git-ignored (`IBJts/`, `twsapi*/`).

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
| `IBKR_TRADER_BROKER__ACCOUNT_ID` | none | Secret; masked everywhere; must start with `DU` in paper mode |
| `IBKR_TRADER_RISK__*` | none | All six limits or none; see [`docs/security.md`](docs/security.md#6-risk-limits-structure-only) |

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
```

Exit codes: `0` healthy, `1` unhealthy, `2` configuration error.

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
  broker/        IB Gateway connectivity via official TWS API (interfaces only)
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
with Python 3.12 and 3.13.

## 8. Roadmap

| Phase | Scope | Gate |
|---|---|---|
| 1 | Foundation, safety architecture, tests | **current** |
| 2 | Read-only IB Gateway connection (paper): account, positions, market data; broker threading model (ADR-004) | owner approval |
| 3 | Order lifecycle against paper account behind the Risk Engine; reconciliation | owner approval + defined risk limits |
| 4 | Strategies (private), backtesting, dashboard | owner approval |
| 5 | LIVE enablement review | explicit written decision |

## 9. Disclaimer

Experimental software for personal research. Not investment advice. Trading involves
risk of loss. TODO(owner): add a licence; without one, the code is "all rights reserved".
