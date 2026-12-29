from __future__ import annotations

from pathlib import Path

from scripts.check_docs_examples import validate_documentation, validate_product_a_contracts
from tests.support.documentation import copy_docs_root


def test_release_readiness_documentation_is_required(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    release_readiness = root / "docs/operations.md"
    release_readiness.unlink()

    errors = validate_documentation(root)

    assert any("missing documentation" in error and "operations.md" in error for error in errors)


def test_parallel_plan_copy_is_rejected(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    (root / "docs/plan-v2.md").write_text("# Competing plan\n")

    assert "noncanonical documentation: docs/plan-v2.md" in validate_documentation(root)


def test_operation_names_are_forbidden_only_in_saved_task_prompt(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    operations = root / "docs/operations.md"
    operations.write_text(operations.read_text() + "\n## Diagnostic reference\nget_system_status\n")
    assert validate_documentation(root) == ()

    operations.write_text(
        operations.read_text().replace(
            "## Saved task prompt\n", "## Saved task prompt\n\nget_system_status\n"
        )
    )
    assert (
        "saved scheduling prompt must not duplicate MCP operation order"
        in validate_documentation(root)
    )


def test_release_readiness_documentation_protects_operational_facts(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    release_readiness = root / "docs/operations.md"
    assert validate_documentation(root) == ()

    release_readiness.write_text(
        release_readiness.read_text().replace("Schedule activation remains PAUSED.", "ACTIVE")
    )

    assert any(
        "release readiness documentation missing PAUSED schedule state" in error
        for error in validate_documentation(root)
    )


def test_product_a_example_validation_rejects_unreviewed_symbols_and_personal_rationales(
    tmp_path: Path,
) -> None:
    root = copy_docs_root(tmp_path)
    watchlist = root / "config/examples/watchlist.yaml"
    watchlist.write_text(
        watchlist.read_text(encoding="utf-8")
        .replace("symbol: AAPL", "symbol: TSLA")
        .replace(
            "research_rationale: Synthetic example for offline configuration validation.",
            "research_rationale: Personal account example for Ben Smith's retirement portfolio.",
        ),
        encoding="utf-8",
    )

    errors = validate_product_a_contracts(root)

    assert any("example symbol" in error and "de-identified" in error for error in errors)
    assert any("example rationale" in error and "de-identified" in error for error in errors)


def test_product_a_example_validation_rejects_personal_notes(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    watchlist = root / "config/examples/watchlist.yaml"
    watchlist.write_text(
        watchlist.read_text(encoding="utf-8").replace(
            "notes: Synthetic data only.",
            "notes: Ben Smith's personal retirement account.",
        ),
        encoding="utf-8",
    )

    errors = validate_product_a_contracts(root)

    assert any("example notes" in error and "de-identified" in error for error in errors)


def test_scoped_agent_guidance_cannot_drift_from_the_docs(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    source = root / "src/AGENTS.md"
    source.write_text(source.read_text() + "\n[Broken](../docs/tasks.md#unknown)\n")
    (root / "tests/AGENTS.md").unlink()
    errors = validate_documentation(root)
    assert "missing internal heading: ../docs/tasks.md#unknown" in errors
    assert "missing documentation: tests/AGENTS.md" in errors
