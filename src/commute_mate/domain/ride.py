"""알림 시각 계산. 미리 예약하지 않고 틱마다 "지금 보낼 것"을 고른다.

규칙: 시각이 됐고 마감 전이며 아직 안 보낸 슬롯 중 가장 급한(가장 늦게 예정된) 한 건만 보낸다.
같이 밀린 나머지와 마감이 지난 슬롯은 만료한다(재시작·ETA 급변 때 알림이 몰리지 않게).
"""

from __future__ import annotations

from dataclasses import dataclass

SAFETY_S = 30
ALIGHT_DEADLINE_AFTER_ETA_S = 60


@dataclass(frozen=True)
class AlertSlot:
    kind: str
    seq: int
    at: int
    deadline: int

    @property
    def id(self) -> tuple[str, int]:
        return (self.kind, self.seq)


def alight_eta(expected_alight_arrival: int) -> int:
    return expected_alight_arrival - SAFETY_S


def alight_slots(eta: int) -> list[AlertSlot]:
    d = eta + ALIGHT_DEADLINE_AFTER_ETA_S
    return [
        AlertSlot("alight1", 1, eta - 300, d),
        AlertSlot("alight2", 1, eta - 150, d),
        AlertSlot("alight2", 2, eta - 120, d),
        AlertSlot("alight2", 3, eta - 90, d),
    ]


def countdown_slots(train_key: str, board_deadline: int) -> list[AlertSlot]:
    kind = f"cd:{train_key}"
    return [AlertSlot(kind, n, board_deadline - n * 60, board_deadline) for n in (3, 2, 1)]


def due(
    now: int,
    slots: list[AlertSlot],
    done: set[tuple[str, int]],
    skip_kinds: set[str] | None = None,
) -> tuple[AlertSlot | None, list[AlertSlot]]:
    skip = skip_kinds or set()
    pending = [s for s in slots if s.id not in done and s.kind not in skip]
    expired = [s for s in pending if now > s.deadline]
    ready = [s for s in pending if s.at <= now <= s.deadline]
    if not ready:
        return None, expired
    send = max(ready, key=lambda s: s.at)
    return send, expired + [s for s in ready if s is not send]


def remaining_stations(path: list[str], obs_cd: str | None, expected_arrivals: list[int] | None, now: int) -> int:
    """하차역까지 남은 구간 수. 관측이 있으면 관측 역 기준, 없으면 예상 도착 시각 기준."""
    if obs_cd in path:
        return len(path) - 1 - path.index(obs_cd)  # type: ignore[arg-type]
    if expected_arrivals:
        return sum(1 for t in expected_arrivals[1:] if t > now)
    return len(path) - 1
