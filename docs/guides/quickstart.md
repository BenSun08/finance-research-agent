# Quickstart

This guide runs the research build, version `0.5.0.dev0`, on Python 3.12 or newer.
Only the optional [Folio workbench](#folio-workbench) needs a Node.js build.
Work integration still requires [RQ-01](../design/research.md#rq-01-work-integration).

## Install the current build

From the checkout root on macOS or Linux, use Python 3.12+ with `venv` and
`ensurepip`, Git and Bash. The read and review commands use only the standard library and Git.

```bash
python3 -m scripts.dev --help
python3 -m scripts.dev read tasks handoff
python3 -m scripts.dev setup
python3 -m scripts.dev check
```

The [development entry point](../../scripts/dev.py) creates or reuses `.venv`, ensures
pip is available for the fresh-wheel test, installs the hash-locked requirements
and installs this checkout in editable mode without a second dependency resolution.
Setup may download packages. Rerun it after a dependency change. The other commands
use local files. No credentials, provider account or personal configuration are needed.
For direct use of installed commands, run `source .venv/bin/activate`.

## Find the relevant section

List the document paths, then use a short name without its directory or extension
to list headings. The last two commands print one section or one task with dependencies.

```bash
python3 -m scripts.dev read
python3 -m scripts.dev read contracts
python3 -m scripts.dev read contracts target-numerical-and-ledger-contract
python3 -m scripts.dev read tasks T005
```

## Offline checks

| Command after `python3 -m scripts.dev` | What it covers |
| --- | --- |
| `test tests/contracts/test_development.py` | Focused offline pytest. Omit paths to run all nonlive tests. |
| `review` | Branch status, changed paths and whitespace across the branch, index and working tree. Review file contents separately. |
| `check` | Docs, examples, schema drift, changed Python formatting, Ruff, mypy and review |
| `verify` | Check plus locked export comparison, [doctor](operations.md#local-doctor), tracked secrets, full offline tests including packaging and at least 90% package coverage |

Review, check and verify use the merge base with the local `origin/main` ref.
Use `--base REF` for a different target or a local-only clone. Fetch the intended
base before delivery. Missing history fails visibly. The helper never runs
Git fetch, stages files, commits or publishes. The secret scanner checks tracked paths, so stage
intended new files before final verification.

Tests and checks use a disposable private copy of the [synthetic policies](../../config/examples/watchlist.yaml),
an empty private dotenv, empty provider settings and the Python network guard.
A failure returns a nonzero status. Fix the cause, rerun the relevant command,
then verify again. If MCP initialization times out, isolate the stdio tests in
`tests/adapters/test_mcp_bootstrap_integration.py` and check local subprocess
and pipe support. Rerun in a permitted environment with the offline guard intact.
See [test selection](../../tests/AGENTS.md) and
[delivery](operations.md#development-and-delivery) for the rest of the workflow.

## Folio synthetic ledger

From the configured checkout, run the statement alone or the full Folio tests.
Both commands use disposable private SQLite files and the offline test guard.

```bash
python3 -m scripts.dev test tests/folio/test_statement.py
python3 -m scripts.dev test tests/folio
```

The [statement test](../../tests/folio/test_statement.py) reopens the database,
recomputes every receipt from stored inputs and compares each balance with a
hand-calculated example. It prints six CSV rows after the checks pass. Each
`difference` must be `0.00`. The first settlement carries Friday's bid and its
original timestamp. The new Tuesday quote then triggers the protective exit.
See the [verified checkpoints](../project/tasks.md#synthetic-ledger-scope) and
[simulation rules](../design/contracts.md#folio-synthetic-profile). No service, Work
connection, API key, live quote or persistent user account is involved.

## Folio workbench

Run [setup](#install-the-current-build) from the checkout root. Use Node.js
22.12+ with npm (tested with Node.js 24). Build once and after client changes.

```bash
npm --prefix web ci --ignore-scripts
npm --prefix web run build
.venv/bin/python -m finance_research_agent.folio.server
```

Open `http://127.0.0.1:8765/` on the same machine. Use the numeric address
and the port printed by the service. The first launch creates a private
synthetic book in `local-data/folio/`. Restarting reopens it. Stop with Ctrl+C.
See [local operation and recovery](operations.md#folio-workbench) for alternatives.

1. A fresh book shows six shares of fictional LUMA, USD 999 settled, USD 407
   unsettled and USD 2,018 equity. Inspect a bid candle, change the interval
   or switch to a line. **Trades** toggles fills and the protective stop.
2. Select **Buy** and enter four shares. **Review order** shows the ask of
   USD 102.01, the USD 1 fee and a total debit of USD 409.04. Cancel to leave
   the book unchanged. **Confirm buy** commits the reviewed order. **Reduce**
   and **Close** only prepare sell tickets. A new position requires a stop.
3. Select **Orders** and view event 50. Replay shows the ten-share entry,
   its quote, fee, protection and balance changes. Expand **Saved receipt**
   for the recorded inputs. Drag the timeline or step through events. Select
   **Return to workbench** to resume editing.
4. To reproduce the [P1 checkpoints](../project/tasks.md#synthetic-ledger-scope),
   start with the untouched book. Use **Next quote** five times, then
   **Settle cash**. The old bid remains visible for valuation. The next quote
   gaps below the stop and exits the remaining shares. Continue to the next
   settlement to see USD 1,969 in settled cash. Advancing the synthetic clock
   records events, while replay only reads them.

To run the browser checks after building, use `npm --prefix web test`. The
suite uses isolated temporary books and a loopback server per test. Set
`FOLIO_CHROMIUM` to a local Chrome or Chromium executable if needed. The
runner defaults to `/usr/bin/chromium` when available or Playwright's installed
Chromium. `FOLIO_PYTHON` can select an absolute path to a configured interpreter.
The research commands and Python verification run independently of this build.

## Folio quote monitor

Build the [workbench](#folio-workbench) first. Stop any service on the selected
port. All three modes are local simulations. The no-flag default remains P2.
The drill needs no data provider or credentials.

```bash
.venv/bin/python -m finance_research_agent.folio.server --monitor-demo
```

Open `http://127.0.0.1:8765/`. The separate book in `local-data/folio-drill/`
starts with six shares. Leave it untouched. The quote freezes at second 8,
expires after another five seconds and the source disconnects at second 17.
The browser can be closed. The simulated bid touches USD 94 at second 20
and rebounds before reconnection. After the retry, **Orders** shows one stop
receipt for six shares, USD 563 net proceeds and USD 1,969 equity. Compare
event time and **Recorded** in replay. Restart with the same directory to
exercise downtime, or supply a fresh `--data-dir` to start a new drill.

### Check IEX access

Use the [existing credential sources](operations.md#operator-evidence-and-live-smoke)
on the machine that will run the service. Keep `ALPACA_API_KEY` and
`ALPACA_API_SECRET` out of commands, browser code and configuration JSON.
During a regular XNYS session, opt into a bounded, read-only check.

```bash
.venv/bin/python -m finance_research_agent.folio.probe --live --symbol SPY
```

Exit 0 requires a fresh IEX quote, matching ascending and descending history
between two distinct recent quotes and a matching prior-session sample. Exit 2
means one or more checks remain unresolved. The probe prints times, counts,
hashes and reason codes. It creates no journal and prints no raw prices.
The [evidence and limitations](../design/research.md#folio-quote-evidence)
explain why these observations do not grant retention rights.

### Run a monitored paper book

Only proceed with authorization to display, store and replay the required
observations. The service requires an explicit `ALLOWED` declaration.
Use a private file such as `private-config/folio-iex.json` with mode `0600`
outside the web build. The following example has illustrative account
inputs and a fixed two-session window. Supply the intended risk limits,
regular sessions and independent settlement dates before first use.

```json
{
  "licensed_content_persistence": "ALLOWED",
  "book": {
    "profile": "folio-iex-paper-v1",
    "portfolio_id": "paper-example",
    "instrument_id": "SPY",
    "funded_at": "2026-12-30T14:30:00Z",
    "capital": "2000.00",
    "fee": "1.00",
    "slippage_bps": 0,
    "max_exposure": "2000.00",
    "max_stop_risk": "150.00",
    "max_quote_age_seconds": 5,
    "sessions": [
      {"opens_at": "2026-12-30T14:30:00Z", "closes_at": "2026-12-30T21:00:00Z"},
      {"opens_at": "2026-12-31T14:30:00Z", "closes_at": "2026-12-31T21:00:00Z"}
    ],
    "settlement_dates": ["2026-12-30", "2026-12-31", "2027-01-04"]
  }
}
```

```bash
.venv/bin/python -m finance_research_agent.folio.server --iex-profile private-config/folio-iex.json
```

The separate `local-data/folio-iex/` book starts flat. The header identifies
the service connection. Check **IEX · single venue**, the source time,
displayed share sizes and **Simulation rules** before reviewing a ticket.
The last verified bid can remain visible when trading is blocked. Only
explicitly confirmed orders change exposure, apart from existing protective
stops. Plan for the [calendar and recovery limits](operations.md#folio-quote-recovery).

## Diagnostic CLI

The installed CLI supports these commands:

```bash
finance-research-agent status
finance-research-agent config
finance-research-agent replay RUN_ID
```

Replace `RUN_ID` with an existing published run. Status/config inspect local
readiness; they do not collect market data. Replay reads immutable artifacts,
checks versions/hashes and requires no provider credentials. There are no
`--offline`, `--smoke`, or `--data-dir` CLI flags. Configure the data root using
`AI_MARKET_RESEARCH_DATA_DIR` in the process environment. Use the installed
entrypoint; the CLI module is not a `python -m` executable.

## Product A stdio server

Canonical host instructions are indexed in [Project Skills](../../skills/README.md).
See [current contracts](../design/contracts.md#current-implementation-profile) and
[operations and recovery](operations.md).
The premarket [workflow contract](../../skills/premarket-research/references/workflow-contract.yaml)
owns orchestration order and handoffs. Packaging does not enable a schedule or
install a plugin into a desktop host.

Launch the installed local server from an MCP host with command
`ai-market-research-mcp` and an empty argument list. For a source checkout, run:

```bash
PYTHONPATH=src python -m finance_research_agent.adapters.mcp_bootstrap
```

The server exposes the eleven typed Product A operations over stdin/stdout and
opens no listening socket. Initialization and tool listing need no credentials,
configuration files, Keychain access, provider requests or storage writes.
Stdout is reserved for MCP protocol messages; startup failures use a closed error
code on stderr.

Set `AI_MARKET_RESEARCH_DATA_DIR` in the server process environment to locate
local configuration and artifacts; the default is `data` relative to its working
directory. This locator does not read `.env`. Place the validated five policy
files under the chosen data directory's `config` folder. The example policies
are offline fixtures, and their `example.test` allowlist does not permit Alpaca
requests. Real requests require an operator-configured source policy allowing
the existing Alpaca adapter and its market-data/instrument-reference hosts.

Credentials are resolved only when provider readiness or collection needs them,
using the existing environment, macOS Keychain and owner-only `.env` sources.
Preparation constructs the real Alpaca provider from the run's frozen source
policy and trusted deadline. Frozen packet, quality-checkpoint and published-run
resumes preserve their stored evidence without current provider construction.
The current source scope remains Alpaca market data and the local market calendar;
missing event verification blocks actionable plans. Human review gates remain.

## First host use

Use the canonical [skill index](../../skills/README.md) and its declared resources.
The current premarket skill is a research workflow with frozen evidence and
local validation. Preserve its existing behavior until the new Work interface
is designed and verified. Do not infer host installation from packaging tests.

For local diagnostics, recovery, opt-in live checks and release receipts, use
[operations](operations.md). For exact API examples use [contracts](../design/contracts.md).

## Planning validation and future slice acceptance

The target `trading.v1` names are design contracts, not commands supported by
this build. The following checks are runnable now from the configured checkout:

```bash
python -m pytest tests/contracts/test_release_documentation.py tests/contracts/test_skill_workflows.py
python -m scripts.check_docs_examples
python -m finance_research_agent.schema_export --check
git diff --check
```

Use the offline guard from the full-check instructions above when running pytest.
These checks must preserve the current skill/operation/schema inventory and all
canonical links. They do not execute the proposed simulator. Numerical oracles
S01–S13 and E01–E06 are in [contracts](../design/contracts.md#target-contract-fixtures);
T03–T05 turn them into reviewed executable fixtures before closing readiness.

Once the bounded feasibility work and first slice are separately approved, use
an empty owner-only environment file, no provider/model credentials, and a
disposable data root for synthetic validation. Record the actual host, transport,
versions, fixture hashes, outcomes and missing observations in research/tasks.

| Scenario | Procedure after the relevant implementation exists | Expected evidence |
| --- | --- | --- |
| Actual Work connection | Query capabilities/status, submit a narrowly scoped synthetic command, then an invalid submission | Actual structured return, trusted permission binding and precise rejection; Codex packaging tests alone are insufficient |
| Role and recovery boundary | Run sequential synthetic roles, interrupt after a committed receipt, resume in a fresh conversation, resend the same command | Durable state reconstructs progress; original budget/cutoff retained; no duplicate effect; one supplementary round maximum |
| One complete account lifecycle | Fund one synthetic account, freeze known-candidate evidence, submit proposal, validate, reconcile intended opening and closing data | Labeled simulated fill, protection, cash/cost ledger and closing equity match the oracles; no same-session ordinary entry |
| Failure and controls | Exercise gap/cash rejection, late replacement, pause before/after opening, missing bars and crash before/after commit | Full rejection or scoped unresolved outcome, original instruction retained on failed replacement, no lost/doubled accounting |
| Replay and baselines | Reconcile the same missed sessions in one catch-up; replay stored inputs without model/network; evaluate cash and buy-hold | Economic equivalence, scheduled-close coverage, no future leakage, original evaluations preserved on data recovery |

Keep the recorded command/test paths synchronized with the actual implementation
when these scenarios become runnable. Installed-host observations, opted-in live
source checks, remote CI and elapsed forward evaluation remain separate evidence;
no scenario here enables scheduling, purchases or real execution.
