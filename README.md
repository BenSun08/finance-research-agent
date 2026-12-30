# Finance Research Agent

A local-first project evolving from deterministic market research into a trading
agent with a local simulated portfolio. The approved target combines six research
and decision roles in ChatGPT Work with local evidence validation, risk controls,
simulated execution, accounting, replay and evaluation.

**[Start Folio](docs/guides/quickstart.md#folio-workbench)** to explore a fictional
stock, review and confirm simulated orders, manage a position and replay the
account at any saved event. The [local web client](docs/design/plan.md#folio-client-stack)
pairs React and TypeScript with FastAPI and SQLite. Prices advance on demand
by default. The [offline disconnect drill](docs/guides/quickstart.md#folio-quote-monitor)
demonstrates expiry, recovery and a simulated stop while the browser is closed.

The current build is **0.5.0.dev0**. It implements the research foundation:
market-data normalization, regime/setup analysis, frozen evidence packets,
validated reports, immutable storage/replay, evaluation and a typed local MCP
interface. An isolated [Folio test](docs/guides/quickstart.md#folio-synthetic-ledger)
now runs a synthetic USD ledger and prints a reconciled statement after offline
replay. The [synthetic workbench](docs/project/tasks.md#synthetic-workbench-scope)
uses the same accounting rules. An optional service can monitor single-venue
Alpaca IEX quotes for a private paper book. Check [feed access and storage
rights](docs/design/research.md#folio-quote-evidence) before enabling it.
Work integration and the six-role loop remain planned. There is no real-money
trading or brokerage integration.

## Start here

- **Run the research tools** using the [quickstart](docs/guides/quickstart.md#install-the-current-build)
  and [diagnostic CLI](docs/guides/quickstart.md#diagnostic-cli).
- **Contribute a change** using [AGENTS.md](AGENTS.md), the [current handoff](docs/project/tasks.md#handoff)
  and [development commands](docs/guides/quickstart.md#offline-checks).
- **Resume design work** from the [implementation inventory](docs/project/tasks.md#existing-foundation)
  and [open evidence gates](docs/design/research.md#remaining-gate-evidence).

## Documentation

Run `python3 -m scripts.dev read` to list the current paths. Use a short name
such as `python3 -m scripts.dev read tasks handoff` to read a single section.

| Directory | Purpose | Documents |
| --- | --- | --- |
| `docs/project/` | Governance, progress and readiness | [Constitution](docs/project/constitution.md) · [Tasks](docs/project/tasks.md) · [Checklist](docs/project/checklist.md) |
| `docs/design/` | Requirements, design decisions, data and interfaces | [Specification](docs/design/spec.md) · [Plan](docs/design/plan.md) · [Research](docs/design/research.md) · [Data model](docs/design/data-model.md) · [Contracts](docs/design/contracts.md) |
| `docs/guides/` | Setup, verification, recovery and release | [Quickstart](docs/guides/quickstart.md) · [Operations](docs/guides/operations.md) |

Engineering instructions are in [AGENTS.md](AGENTS.md). Existing host skills are
indexed in [Project Skills](skills/README.md). Schemas, prompts, configuration
examples and workflow resources remain executable contracts; their responsibilities
are described in the canonical documentation.
