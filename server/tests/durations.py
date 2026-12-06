"""Remake tests/durations.json (seconds per test file) from the output of
`pytest --durations=0 --durations-min=0`, for the TEST_SHARD split in conftest.py.
Usage (from server/): python tests/durations.py pytest-output.txt"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

LINE = re.compile(r"^\s*([0-9.]+)s (?:setup|call|teardown)\s+(tests/[^:\s]+\.py)::")


def main(path: str) -> None:
    per_file: dict[str, float] = defaultdict(float)
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINE.match(line)
        if m:
            per_file[m.group(2)] += float(m.group(1))
    if not per_file:
        raise SystemExit("no durations found: run pytest with --durations=0 --durations-min=0")
    out = Path(__file__).with_name("durations.json")
    table = {k: round(v, 1) for k, v in sorted(per_file.items())}
    out.write_text(json.dumps(table, indent=1) + "\n")
    print(f"{out}: {len(per_file)} files, {sum(per_file.values()):.0f} s in all")


if __name__ == "__main__":
    main(sys.argv[1])
