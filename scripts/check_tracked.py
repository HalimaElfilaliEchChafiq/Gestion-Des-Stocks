"""Fail when a file that must stay local is tracked, or when a tracked file is too large."""

import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN = re.compile(
    r"(^|/)(CLAUDE\.md|AGENTS\.md|\.mission|\.claude|\.agents|skills-lock\.json|\.venv[^/]*|node_modules|"
    r"__pycache__|reports|media|staticfiles|var)(/|$)|(^|/)\.env(?!\.example$)|"
    r"\.(mp4|webm|wav|gif|sqlite3|parquet|npy|gguf|safetensors|joblib|bundle|pem|key|log)$"
)
PERSONAL = re.compile(rb"[A-Z]:\\+Users\\+\w+|/c/Users/\w+|[\w.]+@gmail\.com", re.IGNORECASE)
LIMIT = 1_000_000


def main() -> int:
    output = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout
    problems = []
    for name in filter(None, output.decode().split("\0")):
        path = Path(name)
        if FORBIDDEN.search(name):
            problems.append(f"{name}: must not be tracked")
        elif path.is_file():
            if path.stat().st_size > LIMIT:
                problems.append(f"{name}: larger than {LIMIT:,} bytes")
            if name != "scripts/check_tracked.py" and PERSONAL.search(path.read_bytes()):
                problems.append(f"{name}: contains a personal path or address")
    print("\n".join(problems) or "Tracked files are fine.")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
