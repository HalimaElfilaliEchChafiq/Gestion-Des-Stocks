"""Fail on placeholder text, marketing phrases, leftovers and French words in tracked text files."""

import re
import subprocess
import sys
from pathlib import Path

PHRASES = (
    "lorem", "ipsum", "welcome to", "unleash", "revolutioni[sz]e", "cutting-edge", "seamless",
    "powered by ai", r"v2(?!\.)", "version 2", "revamp(?:ed)?", "rewrite", "rewritten", "rebuilt",
    "redesign(?:ed)?", "new version", "old version", "legacy", "previous version", "migrated from",
    "todo", "fixme", "xxx",
    "produit", "produits", "catégorie", "fournisseur", "entrepôt", "quantité", "rupture",
    "connexion", "ajouter", "modifier le", "supprimer", "tableau de bord",
)  # fmt: skip
PATTERN = re.compile(r"(?<![\w./-])(?:" + "|".join(PHRASES) + r")(?![\w])", re.IGNORECASE)
TEXT = {
    ".py",
    ".html",
    ".md",
    ".ts",
    ".mjs",
    ".css",
    ".js",
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".ps1",
    ".sh",
    ".txt",
    "",
}
# This file lists the words; lockfiles hold names chosen by other people.
SKIP = {"scripts/check_copy.py", "uv.lock", "frontend/pnpm-lock.yaml"}


def main() -> int:
    names = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout
    paths = [Path(a) for a in sys.argv[1:]] or [Path(n) for n in names.decode().split("\0") if n]
    found = []
    for path in paths:
        if path.as_posix() in SKIP or path.suffix not in TEXT or not path.is_file():
            continue
        for number, line in enumerate(path.read_text("utf8").splitlines(), 1):
            if match := PATTERN.search(line):
                found.append(f"{path}:{number}: {match.group()!r} in {line.strip()[:90]}")
    print("\n".join(found) or "Copy is clean.")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
