"""Fail when a colour is written outside the design tokens."""

import re
import subprocess
import sys
from pathlib import Path

HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b(?!\w)")
FOLDERS = ("src/inventory/templates", "frontend/src")
ALLOWED = {"frontend/src/tokens.css", "frontend/src/logo.svg"}


def main() -> int:
    """Look at every tracked template, style, script and drawing."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", *FOLDERS],
        capture_output=True,
        text=True,
        encoding="utf8",
        check=True,
    ).stdout.splitlines()
    bad = 0
    for name in listed:
        if name in ALLOWED or not name.endswith((".html", ".css", ".ts", ".svg")):
            continue
        for number, line in enumerate(Path(name).read_text("utf8").splitlines(), 1):
            for match in HEX.finditer(line):
                bad += 1
                sys.stdout.write(f"{name}:{number}: {match.group()}\n")
    sys.stdout.write("Colours come from the tokens.\n" if not bad else f"{bad} colours to move.\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
