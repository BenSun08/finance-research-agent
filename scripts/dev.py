"""Local development commands. Only setup installs dependencies. Git access is read-only."""

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
BIN = VENV / "bin"
PYTHON = str(BIN / "python")
DOCUMENTS = {
    name: Path("docs") / group / f"{name}.md"
    for group, names in (
        ("project", ("constitution", "tasks", "checklist")),
        ("design", ("spec", "plan", "research", "data-model", "contracts")),
        ("guides", ("quickstart", "operations")),
    )
    for name in names
}


def read_section(document: str | None, section: str | None) -> None:
    """List canonical paths or select a heading or a single execution task."""
    if document is None:
        for name, relative in DOCUMENTS.items():
            print(name, relative.as_posix())
        return
    if document not in DOCUMENTS:
        raise ValueError("Use 'python3 -m scripts.dev read' to list document names")
    path = ROOT / DOCUMENTS[document]
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"Missing or redirected document {DOCUMENTS[document]}")
    lines = path.read_text(encoding="utf-8").splitlines()
    if document == "tasks" and section and re.fullmatch(r"T\d{3}", section):
        for line in lines:
            if re.match(rf"^- \[[ xX]\] {section} ", line):
                print(line)
                return
        raise ValueError(f"Unknown task {section}")
    depth = 0
    for line in lines:
        if header := re.match(r"^(#{1,6}) (.+)$", line):
            level = len(header[1])
            if depth and level <= depth:
                break
            anchor = re.sub(r"[^\w -]", "", header[2].lower()).replace(" ", "-")
            if not section:
                print(f"{anchor}  {line}")
            elif anchor == section:
                depth = level
        if depth:
            print(line)
    if section and not depth:
        raise ValueError(f"Unknown section. List anchors with 'read {document}'")


def setup() -> None:
    if sys.version_info < (3, 12):  # noqa: UP036 - bootstrap runs before installation
        raise ValueError("Use Python 3.12 or newer")
    if VENV.is_symlink() or (VENV.exists() and not (VENV / "pyvenv.cfg").is_file()):
        raise ValueError("Refusing to replace an unfamiliar .venv")
    if not VENV.exists():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    # A uv-created environment may lack pip, required by the offline installation test.
    subprocess.run([PYTHON, "-Im", "ensurepip"], check=True)
    pip = [PYTHON, "-Im", "pip", "install", "--disable-pip-version-check"]
    subprocess.run([*pip, "--require-hashes", "-r", "requirements.lock"], cwd=ROOT, check=True)
    subprocess.run([*pip, "--no-deps", "--no-build-isolation", "-e", "."], cwd=ROOT, check=True)


@contextmanager
def offline_environment() -> Iterator[dict[str, str]]:
    """Use the same synthetic inputs and Python network guard as CI."""
    with TemporaryDirectory(prefix="finance-check-") as directory:
        root = Path(directory)
        config = root / "config"
        config.mkdir(mode=0o700)
        for example in (ROOT / "config/examples").glob("*.yaml"):
            if example.is_symlink():
                raise ValueError("Example policies must be regular files")
            target = config / example.name
            target.write_bytes(example.read_bytes())
            target.chmod(0o600)
        dotenv = root / ".env"
        dotenv.touch(mode=0o600)
        env = {
            key: value
            for key, value in os.environ.items()
            if key in {"LANG", "TMPDIR", "USER", "LOGNAME", "TZ"} or key.startswith("LC_")
        }
        env.update(
            HOME=str(root),
            PATH=os.pathsep.join((str(BIN), os.environ["PATH"])),
            PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in ("tests/network_guard", "src", ".")),
            FINANCE_RESEARCH_AGENT_OFFLINE_TESTS="1",
            AI_MARKET_RESEARCH_DATA_DIR=str(root),
            AI_MARKET_RESEARCH_DOTENV_PATH=str(dotenv),
            ALPACA_API_KEY="",
            ALPACA_API_SECRET="",
            OPENAI_API_KEY="",
            PIP_NO_INDEX="1",
            PIP_DISABLE_PIP_VERSION_CHECK="1",
            UV_OFFLINE="1",
        )
        yield env


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=root)


def changed_python(root: Path, base: str) -> list[str]:
    tracked = git(root, "diff", "--name-only", "--diff-filter=ACMRT", "-z", base, "--", "*.py")
    new = git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", "*.py")
    return sorted({os.fsdecode(name) for name in (tracked + new).split(b"\0") if name})


def review(root: Path, base: str) -> None:
    """Show the accumulated change and check both sides of the staging boundary."""
    print(
        git(root, "status", "--short", "--branch", "--untracked-files=all").decode(errors="replace")
    )
    print(git(root, "diff", "--stat", base, "--").decode(errors="replace"))
    for refs in ((base,), ("--cached", base), ("--cached",), ()):
        subprocess.run(
            ["git", "--no-optional-locks", "diff", "--check", *refs, "--"], cwd=root, check=True
        )
    print(f"Inspect git diff {base} -- and new files separately. Review left Git unchanged.")


def run_checks(action: str, selectors: list[str], base: str | None) -> None:
    if not (VENV / "pyvenv.cfg").is_file() or not Path(PYTHON).is_file():
        raise ValueError("Run 'python3 -m scripts.dev setup' first")
    with offline_environment() as env:

        def run(*command: str) -> None:
            print("+", *command, flush=True)
            subprocess.run(command, cwd=ROOT, env=env, check=True)

        pytest = [PYTHON, "-m", "pytest", "-q", "-m", "not live"]
        if action == "test":
            if any(target.startswith(("-", "@")) for target in selectors):
                raise ValueError("Use test paths or node IDs only")
            run(*pytest, *selectors)
            return
        assert base is not None
        run(PYTHON, "-m", "scripts.check_docs_examples")
        run(PYTHON, "-m", "finance_research_agent.schema_export", "--check")
        files = changed_python(ROOT, base)
        if files:
            run("ruff", "format", "--check", "--", *files)
        run("ruff", "check", ".")
        run("mypy", "src", "scripts/dev.py")
        review(ROOT, base)
        if action == "verify":
            exported = subprocess.check_output(
                [
                    "uv",
                    "export",
                    "--no-cache",
                    "--offline",
                    "--locked",
                    "--all-extras",
                    "--no-emit-project",
                    "--no-annotate",
                    "--no-header",
                    "--format",
                    "requirements.txt",
                ],
                cwd=ROOT,
                env=env,
            )
            if exported != (ROOT / "requirements.lock").read_bytes():
                raise ValueError("requirements.lock differs from the locked uv export")
            run("bash", "scripts/doctor.sh")
            print("Secret scan covers tracked paths. Stage new files before final verification.")
            run(PYTHON, "-m", "scripts.check_secrets")
            run(*pytest, "--cov=finance_research_agent", "--cov-report=term", "--cov-fail-under=90")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    read = commands.add_parser("read", help="list documents, headings or a section or Tnnn task")
    read.add_argument("document", nargs="?")
    read.add_argument("section", nargs="?")
    commands.add_parser("setup", help="install locked dependencies and editable project in .venv")
    test = commands.add_parser("test", help="run offline pytest, optionally with test paths or IDs")
    test.add_argument("selectors", nargs="*")
    for action, description in (
        ("check", "docs, schemas, changed-file formatting, lint, types and whitespace"),
        ("verify", "check plus locks, synthetic doctor, tracked secrets and offline coverage"),
        ("review", "show local changes and whitespace issues without installing or writing"),
    ):
        sub = commands.add_parser(action, help=description)
        sub.add_argument("--base", default="origin/main", help="local Git ref, default origin/main")
    args = parser.parse_args()
    try:
        if args.action == "read":
            read_section(args.document, args.section)
        elif args.action == "setup":
            setup()
        elif args.action == "test":
            run_checks("test", args.selectors, None)
        else:
            base = git(ROOT, "merge-base", "--", args.base, "HEAD").decode().strip()
            if args.action == "review":
                review(ROOT, base)
            else:
                run_checks(args.action, [], base)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
