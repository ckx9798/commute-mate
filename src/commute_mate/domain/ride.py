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


FALLBACK_STATION_S = 120  # 시간표에 역 시각이 없을 때 역 사이를 이만큼으로 본다
FIRST_ALERT_MIN_STOPS = 4  # 3정거장 이하는 1차가 타자마자 와서 탑승 메시지와 겹친다(사용자 결정 12/10)


def alight_slots(arrs: list[int], eta: int, reached: int = -1, now: int = 0) -> list[AlertSlot]:
    """하차 알림 두 개. arrs = 탄 열차의 경로 역마다 예상 도착 시각(승차역 … 하차역, 지연 반영).

    1차: 하차역 2정거장 전 역에 닿을 때("삼각지예요. 2정거장 뒤 공덕에서 …"). 3정거장 이하 구간에는 없다.
    2차: 바로 앞 역에 닿을 때("다음 역이 공덕이에요"). 반복하지 않는다.
    실시간 위치 기록은 늦게 나올 수 있어(얼마나 늦는지는 아직 못 잼) 관측만 기다리지 않고 예상 시각에 보낸다.
    다만 열차가 예상보다 먼저 그 역에 닿은 것이 보이면(reached = 닿은 것이 보인 가장 먼 역의 인덱스) 그 슬롯은 지금(now) 보낸다.
    마감은 eta + 60초.
    """
    d = eta + ALIGHT_DEADLINE_AFTER_ETA_S
    last = len(arrs) - 1
    out = []
    for kind, i in (("alight1", last - 2), ("alight2", last - 1)):
        if i < 0 or (kind == "alight1" and last < FIRST_ALERT_MIN_STOPS):
            continue
        at = arrs[i] if arrs[i] > 0 else eta - (last - i) * FALLBACK_STATION_S
        out.append(AlertSlot(kind, 1, min(at, now) if reached >= i else at, d))
    return out


def reached_index(path: list[str], statn_cd: str | None, status: int | None) -> int:
    """실시간 관측으로 열차가 닿았다고 볼 수 있는 가장 먼 역의 인덱스. 없으면 -1.
    상태 0·1·2(진입·도착·출발)는 그 역, 3(전역출발: 앞 역을 떠나 그 역으로 가는 중)은 앞 역까지."""
    if statn_cd not in path:
        return -1
    i = path.index(statn_cd)  # type: ignore[arg-type]
    return i - 1 if status == 3 else i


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
