"""Build a disposable tree for checking documentation links and drift."""

from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns

from scripts.check_docs_examples import validate_documentation

ROOT = Path(__file__).resolve().parents[2]


def copy_docs_root(root: Path) -> Path:
    for directory in ("skills", "docs", "src", "config", ".github", "tests/agent", "tests/folio"):
        copytree(
            ROOT / directory,
            root / directory,
            ignore=ignore_patterns("__pycache__", "*.egg-info"),
        )
    for name in (
        "AGENTS.md",
        "pyproject.toml",
        "README.md",
        "tests/AGENTS.md",
        "scripts/dev.py",
        "tests/adapters/test_alpaca_quotes.py",
        "web/tests/monitor.spec.ts",
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / name, root / name)
    # A missing fixture must not accidentally satisfy a negative test.
    assert validate_documentation(root) == ()
    return root
