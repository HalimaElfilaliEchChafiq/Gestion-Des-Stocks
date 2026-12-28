"""Fail when a text colour of the design tokens is hard to read on its background (WCAG AA)."""

import re
import sys
from pathlib import Path

TOKENS = Path("frontend/src/tokens.css")
TEXT, SHAPE = 4.5, 3.0
SURFACES = ("paper", "canvas")
PAIRS = [
    *[(ink, surface, TEXT) for ink in ("ink", "ink-2", "ink-3", "accent") for surface in SURFACES],
    *[(tone, surface, TEXT) for tone in ("danger", "warning", "info") for surface in SURFACES],
    *[(tone, f"{tone}-soft", TEXT) for tone in ("danger", "warning", "success", "info")],
    ("ink-2", "raised", TEXT),
    ("ochre", "paper", TEXT),
    ("accent-strong", "accent-soft", TEXT),
    ("paper", "accent", TEXT),
    ("paper", "accent-strong", TEXT),
    ("side-ink", "side", TEXT),
    ("side-ink-2", "side", TEXT),
    ("side-ink", "side-2", TEXT),
    ("side-ink-2", "side-2", TEXT),
    ("amber", "side", TEXT),
    ("side", "amber", TEXT),
    ("line-strong", "paper", SHAPE),
    ("amber", "side-2", SHAPE),
]


def luminance(colour: str) -> float:
    """Relative luminance as defined by WCAG."""
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """Contrast ratio between 1 and 21."""
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def main() -> int:
    """Check every pair."""
    colours = dict(re.findall(r"--color-([\w-]+):\s*(#[0-9a-f]{6})", TOKENS.read_text("utf8")))
    bad = 0
    for text, surface, needed in PAIRS:
        ratio = contrast(colours[text], colours[surface])
        if ratio < needed:
            bad += 1
            sys.stdout.write(f"{text} on {surface}: {ratio:.2f}, needs {needed}\n")
    sys.stdout.write(f"{len(PAIRS) - bad} of {len(PAIRS)} colour pairs pass.\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
