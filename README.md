# Finance Research Agent

A local-first project evolving from deterministic market research into a trading
agent with a local simulated portfolio. The approved target combines six research
and decision roles in ChatGPT Work with local evidence validation, risk controls,
simulated execution, accounting, replay and evaluation.

**Folio** is the planned local web client. The [selected stack](docs/plan.md#folio-client-stack)
pairs React and TypeScript with a FastAPI service and SQLite. A desktop wrapper
is optional later. See the [client delivery status](docs/tasks.md#folio-client-delivery).

The current build is **0.5.0.dev0**. It implements the research foundation:
market-data normalization, regime/setup analysis, frozen evidence packets,
validated reports, immutable storage/replay, evaluation and a typed local MCP
interface. An isolated [Folio test](docs/quickstart.md#folio-synthetic-ledger)
now runs a synthetic USD ledger and prints a reconciled statement after offline
replay. The interactive account, dashboard, Work integration and six-role loop
remain planned. There is no real-money trading or brokerage integration.

## Start here

- **Run the research tools** using the [quickstart](docs/quickstart.md#install-the-current-build)
  and [diagnostic CLI](docs/quickstart.md#diagnostic-cli).
- **Contribute a change** using [AGENTS.md](AGENTS.md), the [current handoff](docs/tasks.md#handoff)
  and [development commands](docs/quickstart.md#offline-checks).
- **Resume design work** from the [implementation inventory](docs/tasks.md#existing-foundation)
  and [open evidence gates](docs/research.md#remaining-gate-evidence).

## Documentation

Each category has one current authoritative file. Update it in place; retired
specifications and plans are available through Git history.

| Read for | Reference |
| --- | --- |
| Governance and document ownership | [Constitution](docs/constitution.md) |
| Product scope, requirements and acceptance | [Specification](docs/spec.md) |
| Architecture and migration sequence | [Plan](docs/plan.md) |
| Work status and completion evidence | [Tasks](docs/tasks.md) |
| Reference findings and unresolved technical decisions | [Research](docs/research.md) |
| Entities and lifecycle meaning | [Data model](docs/data-model.md) |
| Interfaces, formulas and existing compatibility | [Contracts](docs/contracts.md) |
| Setup and first local checks | [Quickstart](docs/quickstart.md) |
| Requirement quality and implementation readiness | [Checklist](docs/checklist.md) |
| Recovery, diagnostics and release evidence | [Operations](docs/operations.md) |

Engineering instructions are in [AGENTS.md](AGENTS.md). Existing host skills are
indexed in [Project Skills](skills/README.md). Schemas, prompts, configuration
examples and workflow resources remain executable contracts; their responsibilities
are described in the canonical documentation.
