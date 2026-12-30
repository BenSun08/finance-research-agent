# Test selection

Run from the checkout root with `python3 -m scripts.dev test` followed by one or more
paths or pytest node IDs. Select the narrowest affected test first, then cover consumers.

| Change | Suggested starting paths |
| --- | --- |
| Navigation, examples, tooling | `tests/contracts/test_development.py` `tests/contracts/test_release_documentation.py` `tests/contracts/test_skill_workflows.py` |
| Types, APIs, prompts or packaging | `tests/contracts` `tests/security/test_product_a_architecture.py` |
| Domain, collection, persistence | `tests/unit` `tests/adapters` `tests/application` `tests/integration` |
| Synthetic Folio accounting and replay | `tests/folio` or `tests/folio/test_statement.py` for the six-row statement |
| Local Folio service and browser | `tests/folio/test_local_api.py` `tests/folio/test_workbench.py`, then the [browser checks](../docs/guides/quickstart.md#folio-workbench) |
| Folio quote access and monitoring | `tests/adapters/test_alpaca_quotes.py` `tests/folio`, then the [offline drill](../docs/guides/quickstart.md#folio-quote-monitor) |
| Model, tools, command line | `tests/agent` `tests/cli` `tests/security` |
| Scoring, recovery or release claims | `tests/evals` `tests/evaluation` `tests/integration/test_failure_injection.py` |

- For changed behavior, first reproduce the failure or show that a new acceptance test
  detects the missing behavior. Assert observable outcomes and failure handling.
- Use fake providers, fixed clocks, temporary stores and synthetic fixtures. Preserve the
  [offline guard](../docs/guides/quickstart.md#offline-checks). Live tests require explicit opt-in.
- For AI improvement claims compare matched baselines, account for exclusions and analyze
  failures. Identify remaining [operator evidence](../docs/guides/operations.md#operator-evidence-and-live-smoke).
- Run the full verification command before delivery. Never refresh a baseline merely to pass.
