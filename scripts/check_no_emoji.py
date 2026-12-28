"""Fail when a tracked file or a commit message contains an emoji."""

import re
import subprocess
import sys
from pathlib import Path

EMOJI = re.compile(
    "[\U0001f000-\U0001faff\U00002600-\U000027bf\U00002b00-\U00002bff\U0000fe0f\U0000200d"
    "\U000020e3\U0000231a-\U0000231b\U000023e9-\U000023fa\U000025fd-\U000025fe\U000e0000-\U000e007f]"
)
BINARY = {".png", ".jpg", ".ico", ".woff2", ".xlsx", ".webp"}


def tracked_files() -> list[Path]:
    names = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout
    return [Path(n) for n in names.decode().split("\0") if n and Path(n).is_file()]


def main() -> int:
    paths = [Path(a) for a in sys.argv[1:]] or tracked_files()
    found = [
        f"{path}:{number}: {line.strip()[:80]}"
        for path in paths
        if path.suffix not in BINARY
        for number, line in enumerate(path.read_text("utf8", errors="replace").splitlines(), 1)
        if EMOJI.search(line)
    ]
    print("\n".join(found) or "No emoji.")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
