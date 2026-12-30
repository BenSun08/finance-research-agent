# Source navigation

Paths below are relative to `src/finance_research_agent/`. Locate callers and their tests
before changing an interface. The [implemented inventory](../docs/project/tasks.md#existing-foundation)
distinguishes available code from the [proposed structure](../docs/design/plan.md#project-structure-and-bounded-delivery).

| Follow this behavior | Inspect first | Test area |
| --- | --- | --- |
| CLI, local MCP requests | `adapters/cli.py`, `adapters/mcp_bootstrap.py`, `application/operations.py` | CLI, MCP and operations contracts |
| Collection and normalization | `adapters/`, `market_data/`, `application/ports.py` | Adapters, application bridges and security |
| Evidence, sizing and validation | `domain/`, `application/premarket_preparation.py` | Unit, contract and integration |
| Synthetic Folio fills, settlement and offline replay | `folio/` | Folio ledger, journal and statement |
| Local Folio client and transport | `folio/server.py`, `folio/workbench.py`, `folio/views.py`, checkout `web/src/` | Folio API and browser checks |
| Folio quote access, recovery and stop protection | `adapters/alpaca_quotes.py`, `folio/probe.py`, `folio/quotes.py`, `folio/monitor.py`, `folio/monitored_book.py` | IEX adapter, probe, quote recovery and monitor tests |
| Publication and historical replay | `application/publication_service.py`, `adapters/filesystem.py`, `application/replay_service.py` | Application and failure injection |
| Generic runtime and tools | `agent/` | Agent and model boundaries |
| Benchmarks and release evidence | `evals/`, `evaluation/` | Evals, evaluation and release boundaries |

- Keep provider types inside adapters. Preserve typed, bounded operations, Decimal arithmetic,
  UTC timestamps, immutable inputs and offline replay. Exercise stale and unavailable inputs.
- For stored records consult the [data model](../docs/design/data-model.md#shared-value-rules).
  Check the [current profile](../docs/design/contracts.md#current-implementation-profile) separately
  from [target contracts](../docs/design/contracts.md#target-interface-boundary).
- Change Python types first. Regenerate affected schemas with
  `.venv/bin/python -m finance_research_agent.schema_export`, inspect the diff and test
  existing readers. Keep project, package, lock and current-version docs aligned.
