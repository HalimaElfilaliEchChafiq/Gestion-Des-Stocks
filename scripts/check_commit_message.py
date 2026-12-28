"""Check a commit message: Conventional Commits, no emoji, no banned wording."""

import re
import subprocess
import sys
from pathlib import Path

SUBJECT = re.compile(
    r"^(feat|fix|docs|test|refactor|perf|build|ci|chore|style)(\([\w-]+\))?: [a-z0-9].{3,70}$"
)


def main() -> int:
    path = Path(sys.argv[1])
    lines = [line for line in path.read_text("utf8").splitlines() if not line.startswith("#")]
    if not lines or not SUBJECT.match(lines[0]):
        print("Use a subject such as: feat(ledger): refuse negative stock")
        return 1
    checks = ("scripts/check_no_emoji.py", "scripts/check_copy.py")
    return max(
        subprocess.run([sys.executable, c, str(path)], check=False).returncode for c in checks
    )


if __name__ == "__main__":
    sys.exit(main())
