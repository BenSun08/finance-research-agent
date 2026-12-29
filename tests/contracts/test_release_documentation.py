from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.check_docs_examples import validate_documentation, validate_product_a_contracts
from tests.support.documentation import copy_docs_root


def test_release_readiness_documentation_is_required(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    release_readiness = root / "docs/guides/operations.md"
    release_readiness.unlink()

    errors = validate_documentation(root)

    assert any("missing documentation" in error and "operations.md" in error for error in errors)


@pytest.mark.parametrize("location", ["docs/plan-v2.md", "docs/project/plan.md", "notes/Plan.md"])
def test_parallel_plan_copy_is_rejected(tmp_path: Path, location: str) -> None:
    root = copy_docs_root(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".gitignore").write_text("reports/\n")
    (root / "reports").mkdir()
    (root / "reports/plan.md").write_text("# Local report\n")
    assert validate_documentation(root) == ()
    path = root / location
    path.parent.mkdir(exist_ok=True)
    path.write_text("# Competing plan\n")

    assert f"noncanonical documentation: {location}" in validate_documentation(root)


def test_every_document_must_be_reachable_from_the_readme(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    index = root / "README.md"
    index.write_text(
        index.read_text().replace("(docs/design/contracts.md)", "(docs/design/spec.md)")
    )
    assert "unlisted documentation: docs/design/contracts.md" in validate_documentation(root)


def test_document_group_cannot_redirect_to_another_directory(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    guides = root / "docs/guides"
    moved = guides.rename(root / "elsewhere")
    guides.symlink_to(moved, target_is_directory=True)
    assert "missing documentation: docs/guides/operations.md" in validate_documentation(root)


def test_operation_names_are_forbidden_only_in_saved_task_prompt(tmp_path: Path) -> None:
    root = copy_docs_root(tmp_path)
    operations = root / "docs/guides/operations.md"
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
    release_readiness = root / "docs/guides/operations.md"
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
    source.write_text(source.read_text() + "\n[Broken](../docs/project/tasks.md#unknown)\n")
    (root / "tests/AGENTS.md").unlink()
    errors = validate_documentation(root)
    assert "missing internal heading: ../docs/project/tasks.md#unknown" in errors
    assert "missing documentation: tests/AGENTS.md" in errors
