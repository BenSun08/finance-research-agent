"""Exercise local developer entry points with synthetic data and disposable Git history."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def run_dev(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/dev.py"), *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=15,
    )


def test_read_lists_each_document_once_and_keeps_short_names() -> None:
    result = run_dev("read")
    assert result.returncode == 0, result.stderr
    entries = [line.split() for line in result.stdout.splitlines()]
    assert len(entries) == 10
    for name, path in entries:
        assert Path(path).stem == name
        headings = run_dev("read", name)
        assert headings.returncode == 0 and "  # " in headings.stdout
    assert {path for _, path in entries} == {
        str(path.relative_to(ROOT)) for path in (ROOT / "docs").rglob("*.md")
    }
    assert ["tasks", "docs/project/tasks.md"] in entries
    assert ["contracts", "docs/design/contracts.md"] in entries
    assert ["operations", "docs/guides/operations.md"] in entries


def test_read_rejects_a_redirected_document_group(tmp_path: Path, monkeypatch) -> None:
    from scripts import dev

    monkeypatch.setattr(dev, "ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/project").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "tasks.md").write_text("# Unexpected\n")
    with pytest.raises(ValueError):
        dev.read_section("tasks", None)


def test_read_one_contract_or_task_without_loading_the_whole_manual() -> None:
    result = run_dev("read", "contracts", "target-numerical-and-ledger-contract")
    assert result.returncode == 0, result.stderr
    assert "### Target numerical and ledger contract" in result.stdout
    assert "### Target evaluation contract" not in result.stdout
    task = run_dev("read", "tasks", "T005")
    assert task.returncode == 0
    assert "T005 " in task.stdout and "T006 " not in task.stdout
    assert "Depends on" in task.stdout
    handoff = run_dev("read", "tasks", "handoff")
    assert handoff.returncode == 0 and "## Handoff" in handoff.stdout
    assert "## Current delivery" not in handoff.stdout
    index = run_dev("read", "spec")
    assert "FR-06" in index.stdout and "FR-07" in index.stdout
    assert run_dev("read", "spec", "missing").returncode != 0
    assert run_dev("read", "../README").returncode != 0
    assert run_dev("read", "tasks", "T999").returncode != 0


def test_synthetic_workspace_is_private_and_expires(monkeypatch, tmp_path: Path) -> None:
    from scripts.dev import offline_environment

    monkeypatch.setenv("AI_MARKET_RESEARCH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AI_MARKET_RESEARCH_DOTENV_PATH", str(tmp_path / "private.env"))
    monkeypatch.setenv("PYTEST_ADDOPTS", "-m live")
    monkeypatch.setenv("GH_TOKEN", "synthetic-placeholder")
    monkeypatch.setenv("FINANCE_BUILD_PYTHON", "external")
    for key in ("ALPACA_API_KEY", "ALPACA_API_SECRET", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "synthetic-placeholder")
    with offline_environment() as env:
        data = Path(env["AI_MARKET_RESEARCH_DATA_DIR"])
        dotenv = Path(env["AI_MARKET_RESEARCH_DOTENV_PATH"])
        assert data != tmp_path and dotenv.read_bytes() == b""
        assert not list(tmp_path.iterdir())
        assert env["FINANCE_RESEARCH_AGENT_OFFLINE_TESTS"] == "1"
        assert "PYTEST_ADDOPTS" not in env and "FINANCE_BUILD_PYTHON" not in env
        assert "synthetic-placeholder" not in env.values()
        assert stat.S_IMODE(data.stat().st_mode) == 0o700
        assert stat.S_IMODE(dotenv.stat().st_mode) == 0o600
        for file in (ROOT / "config/examples").glob("*.yaml"):
            copy = data / "config" / file.name
            assert copy.read_bytes() == file.read_bytes()
            assert stat.S_IMODE(copy.stat().st_mode) == 0o600
        probe = subprocess.run(
            [sys.executable, "-c", "import sitecustomize; print(sitecustomize.__file__)"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "tests/network_guard" in probe.stdout
    assert not data.exists() and not dotenv.exists()
    assert os.environ["PYTEST_ADDOPTS"] == "-m live"


def test_review_includes_branch_index_worktree_and_new_files(tmp_path: Path) -> None:
    from scripts.dev import changed_python, review

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.test")
    file = tmp_path / "base.py"
    file.write_text("old\n")
    git("add", "base.py")
    git("commit", "-qm", "base")
    git("switch", "-qc", "topic")
    (tmp_path / "committed.py").write_text("first\n")
    git("add", "committed.py")
    git("commit", "-qm", "one change")
    (tmp_path / "in index.py").write_text("second\n")
    git("add", "in index.py")
    file.write_text("edit\n")
    (tmp_path / "new.py").write_text("new\n")
    before = git("status", "--porcelain")
    assert set(changed_python(tmp_path, "main")) == {
        "base.py",
        "committed.py",
        "in index.py",
        "new.py",
    }
    review(tmp_path, "main")
    assert git("status", "--porcelain") == before
    with pytest.raises(subprocess.CalledProcessError):
        review(tmp_path, "missing-ref")

    # Review the result that will be delivered, allowing a follow-up commit to fix a PR.
    file.write_text("trailing whitespace \n")
    git("add", "base.py")
    git("commit", "-qm", "introduce a whitespace error")
    with pytest.raises(subprocess.CalledProcessError):
        review(tmp_path, "main")
    file.write_text("clean\n")
    git("add", "base.py")
    review(tmp_path, "main")


def test_setup_preserves_unrelated_directory(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    entrypoint = scripts / "dev.py"
    entrypoint.write_bytes((ROOT / "scripts/dev.py").read_bytes())
    existing = tmp_path / ".venv"
    existing.mkdir()
    keep = existing / "keep"
    keep.write_text("untouched")
    result = subprocess.run(
        [sys.executable, str(entrypoint), "setup"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0 and "unfamiliar .venv" in result.stderr
    assert list(existing.iterdir()) == [keep] and keep.read_text() == "untouched"
