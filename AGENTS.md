# Working in this repository

Start with `git status --short --branch` and `python3 -m scripts.dev read tasks handoff`.
Inspect the relevant implementation and tests before changing anything. Preserve unrelated
edits. A review or preview is read-only. Use English in the repository and synthetic public
examples. Keep private inputs, credentials, licensed data and generated reports out of Git.

## Read only what the task needs

Use `python3 -m scripts.dev read` for the document map. Add project status to
`docs/project/`, design decisions to `docs/design/` and procedures to `docs/guides/`.

| Task | Starting point |
| --- | --- |
| Find a specific task or requirement | `python3 -m scripts.dev read tasks T005` or list headings with `python3 -m scripts.dev read spec` |
| Edit documentation | [Ownership map](docs/project/constitution.md#one-authority-per-document-category). Update the owner in place and link from elsewhere. |
| Change behavior or interfaces | [Source map](src/AGENTS.md), relevant [acceptance criteria](docs/design/spec.md#requirements-and-acceptance) and consumers |
| Assess a new capability | [Design](docs/design/plan.md#architecture-decision), [evidence gaps](docs/design/research.md#remaining-gate-evidence) and [readiness](docs/project/checklist.md#implementation-readiness) |
| Install, test or diagnose | [Setup](docs/guides/quickstart.md#install-the-current-build), [test selection](tests/AGENTS.md) and [local doctor](docs/guides/operations.md#local-doctor) |
| Review, commit, push or manage a PR | [Delivery procedure](docs/guides/operations.md#development-and-delivery) |

## Own the requested outcome

- Define success, likely regressions and the smallest relevant change. Explain architectural
  alternatives before implementation. Apply [change control](docs/project/constitution.md#change-control)
  once per scope. A task list alone conveys no authority.
- For authorized implementation, handle documentation, code, tests, verification, diff review
  and Git delivery autonomously. Resolve recoverable failures and continue unaffected work.
  Use normal repository tools. Workflow plugins run only on explicit request.
- Use Python 3.12+ from the checkout root. Run `python3 -m scripts.dev setup` when needed,
  `python3 -m scripts.dev test PATH` while editing and `python3 -m scripts.dev verify`
  with intended new files staged before committing. Never bypass a failing check.
- Update [handoff](docs/project/tasks.md#handoff) when the next action, a decision or blocker changes.
  Report local results, remote checks, operator evidence and publication separately.
