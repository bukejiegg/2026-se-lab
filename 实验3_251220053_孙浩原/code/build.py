"""Build and verify a standard-library-only executable Python archive."""

import argparse
import collections
import io
import shutil
import subprocess
import sys
import tempfile
import tokenize
import zipapp
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def measured_lines(path):
    """Exclude blank lines, Python comments and multiline docstrings."""
    lines = path.read_text("utf-8").splitlines()
    if path.suffix == ".py":
        tokens = tokenize.generate_tokens(io.StringIO("\n".join(lines)).readline)
        counted = set()
        ignored = {
            tokenize.COMMENT,
            tokenize.NL,
            tokenize.NEWLINE,
            tokenize.ENCODING,
            tokenize.INDENT,
            tokenize.DEDENT,
            tokenize.ENDMARKER,
        }
        for token in tokens:
            if token.type in ignored:
                continue
            if token.type == tokenize.STRING and token.string.startswith('"""'):
                # A standalone literal at the beginning of a statement is a
                # docstring. Embedded SQL is executable input to SQLite.
                prefix = lines[token.start[0] - 1][: token.start[1]].strip()
                if not prefix and not token.string[3:].lstrip().upper().startswith(
                    ("SELECT", "INSERT", "UPDATE", "DELETE")
                ):
                    continue
            counted.update(range(token.start[0], token.end[0] + 1))
        return len(counted)
    return sum(
        bool(line.strip()) and not line.lstrip().startswith(("//", "--", "/*"))
        for line in lines
    )


def metrics():
    counts = collections.Counter()
    for path in sorted((ROOT / "app").rglob("*")):
        if path.suffix in (".py", ".sql", ".js", ".css", ".html"):
            count = measured_lines(path)
            counts[path.suffix] += count
            print(f"{path.relative_to(ROOT).as_posix():30} {count:4}")
    print("Python + JavaScript:", counts[".py"] + counts[".js"])
    print("Application source:", sum(counts.values()))
    return counts


def build(output):
    subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "app"], cwd=ROOT, check=True
    )
    subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ROOT,
        check=True,
    )
    metrics()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp) / "src"
        stage.mkdir()
        shutil.copytree(
            ROOT / "app", stage / "app", ignore=shutil.ignore_patterns("__pycache__")
        )
        candidate = Path(temp) / "ledger.pyz"
        zipapp.create_archive(
            stage, candidate, main="app.server:serve", compressed=True
        )
        with zipfile.ZipFile(candidate) as archive:
            if archive.testzip() is not None:
                raise RuntimeError("构建产物 CRC 校验失败")
        subprocess.run([sys.executable, str(candidate), "--help"], check=True)
        shutil.copyfile(candidate, output)
    print("Built", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "ledger.pyz")
    parser.add_argument("--metrics", action="store_true")
    args = parser.parse_args()
    if args.metrics:
        metrics()
    else:
        build(args.output)
