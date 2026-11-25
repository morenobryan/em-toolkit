"""Print each synthetic meeting note next to its expected capture JSON for a manual check.

No network or model calls. Run: uv run python scripts/eval_capture.py
"""

import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "ceremonies"


def main() -> None:
    for note in sorted(FIXTURES.glob("*.md")):
        expected = note.with_suffix(".expected.json")
        print("=" * 72)
        print(f"NOTE: {note.name}")
        print("-" * 72)
        print(note.read_text().rstrip())
        print("-" * 72)
        print(f"EXPECTED: {expected.name}")
        print(json.dumps(json.loads(expected.read_text()), indent=2, sort_keys=True))
    print("=" * 72)


if __name__ == "__main__":
    main()
