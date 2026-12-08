"""tz 없는 현재 시각은 금지: 호스트 시간대(UTC 컨테이너 등)에 따라 날짜·시각이 어긋난다."""

import re
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "commute_mate"
BANNED = [re.compile(r"datetime\.now\(\s*\)"), re.compile(r"date\.today\(\s*\)"), re.compile(r"datetime\.utcnow\(")]


def test_no_naive_now_in_source():
    hits = []
    for f in SRC.rglob("*.py"):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if any(p.search(line) for p in BANNED):
                hits.append(f"{f.name}:{i}: {line.strip()}")
    assert hits == []
