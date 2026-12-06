"""Score a vision-model reply against a truth dimensions file.

Usage:
    uv run python tools/spikes/score_read.py <reply.txt> <truth_dims.toml>

The reply is parsed line by line for ``<id> = <value>`` pairs. Lines that do
not match are ignored as prose. Optional units and whitespace after the
number are tolerated. Each id in the truth file is compared within
``TOLERANCE`` and reported as ``PASS``, ``WRONG`` or ``MISSING``.

Exit codes: 0 when every id is correct, 1 when any id is wrong or missing,
2 on bad CLI args or unreadable files.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

TOLERANCE = 0.05  # starting default

LINE_RE = re.compile(
    r"^\s*([A-Za-z0-9_.\-]+)\s*=\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
)


def parse_reply(text: str) -> dict[str, float]:
    """Extract ``<id> = <value>`` pairs from a reply, ignoring prose lines."""
    values: dict[str, float] = {}
    for line in text.splitlines():
        match = LINE_RE.match(line)
        if match:
            values[match.group(1)] = float(match.group(2))
    return values


def load_truth(path: Path) -> dict[str, float]:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    truth: dict[str, float] = {}
    for key, value in data.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"truth value for {key!r} is not a number")
        truth[key] = float(value)
    return truth


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: score_read.py <reply.txt> <truth_dims.toml>", file=sys.stderr)
        return 2
    reply_path = Path(args[0])
    truth_path = Path(args[1])
    if not reply_path.is_file():
        print(f"error: reply file not found: {reply_path}", file=sys.stderr)
        return 2
    if not truth_path.is_file():
        print(f"error: truth file not found: {truth_path}", file=sys.stderr)
        return 2
    try:
        reply_text = reply_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read {reply_path}: {exc}", file=sys.stderr)
        return 2
    try:
        truth = load_truth(truth_path)
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        print(f"error: cannot read {truth_path}: {exc}", file=sys.stderr)
        return 2

    parsed = parse_reply(reply_text)
    correct = 0
    for key, expected in truth.items():
        actual = parsed.get(key)
        if actual is None:
            print(f"MISSING {key}")
        elif abs(actual - expected) <= TOLERANCE:
            print(f"PASS {key}")
            correct += 1
        else:
            print(f"WRONG {key} (expected {expected}, got {actual})")
    total = len(truth)
    print(f"correct {correct} of {total}")
    return 0 if correct == total else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
