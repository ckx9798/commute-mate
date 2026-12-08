"""LLM 조회 도구. Hermes LLM이 출근 메이트 데이터를 읽을 때 쓴다. 모두 읽기만 한다.

경로 변경, 알림 끄기 같은 쓰기는 LLM에 맡기지 않는다(틀리면 안 되는 부분이라 버튼·온보딩으로만).
도구는 게이트웨이의 다른 스레드에서 불릴 수 있어 엔진의 연결을 쓰지 않고 호출마다 DB 연결을 따로 연다.
조회 함수는 dict를 돌려주고, Hermes 핸들러는 그것을 JSON 문자열로 돌려준다(Hermes 도구 계약: 문자열).
시각은 KST "HH:MM"이다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from commute_mate.clock import KST, hhmm, service_date
from commute_mate.domain.session import Session
from commute_mate.engine import Engine
from commute_mate.store import Store

WEEKDAYS = "월화수목금토일"
STATE_KO = {
    "pinged": "출근 알림을 보냈고 [나가요]를 기다리는 중",
    "departing": "집을 나서 승차역으로 가는 중 (출발 카운트다운)",
    "riding": "열차를 타고 가는 중",
    "alighting": "곧 내릴 역 (하차 알림 중)",
    "transferring": "환승역에서 갈아탈 열차를 기다리는 중",
    "done": "도착해서 끝남",
    "skipped": "오늘은 쉬는 날로 처리됨",
    "expired": "응답이 없어 만료됨",
    "cancelled": "취소됨",
}
KIND_KO = {
    "ping": "출근 알림", "reping": "출근 알림 다시 물어봄", "judge": "출발 판정", "boarded": "탑승 확인",
    "xfer": "환승 안내", "alight1": "하차 1차 알림", "alight2": "하차 2차 알림", "end": "하차 알림 종료",
    "giveup": "안내 중단", "noctx": "열차 정보 못 받음", "notrain": "탈 수 있는 열차 없음",
}

SCHEMAS = {
    "commute_route": {
        "description": "출근 메이트에 등록된 사용자의 지하철 출근 경로를 조회한다: 승차역·방향·하차역·환승·출근 시각·요일·도보 시간.",
        "parameters": {"type": "object", "properties": {}},
    },
    "commute_today": {
        "description": "오늘 출근 진행 상황을 조회한다: 지금 상태, 목표·탑승 열차, 보낸 알림과 시각. 출근일이 아니거나 아직 시작 전이면 그렇게 알려 준다.",
        "parameters": {"type": "object", "properties": {}},
    },
    "commute_history": {
        "description": "최근 며칠의 출근 기록을 조회한다: 날짜별 결과 상태, [나가요] 누른 시각, 탑승 열차와 방식, 보낸 알림. 주간 요약이나 사용 횟수를 물을 때 쓴다.",
        "parameters": {
            "type": "object",
            "properties": {"days": {"type": "integer", "description": "오늘 포함 며칠을 볼지 (기본 7, 최대 31)", "minimum": 1, "maximum": 31}},
        },
    },
}


def _kst(iso: str | None) -> str | None:
    if not iso:
        return None
    return datetime.fromisoformat(iso).astimezone(KST).strftime("%H:%M")


def _train(key: str | None) -> dict | None:
    """'6334@88120' → 열차 번호와 승차역 출발 시각."""
    if not key or "@" not in key:
        return None
    no, secs = key.split("@", 1)
    return {"train_no": no, "board_departure": hhmm(int(secs))} if secs.lstrip("-").isdigit() else {"train_no": no}


def _leg(leg: dict) -> dict:
    st = leg["stations"]
    return {
        "line": leg["line"],
        "board": st[0]["name"],
        "toward_next_station": st[1]["name"] if len(st) > 1 else None,
        "alight": st[-1]["name"],
        "stations": len(st) - 1,
    }


def route_info(store: Store, chat: int) -> dict:
    route = store.get_route(chat)
    if not route:
        return {"registered": False, "hint": "등록된 경로가 없어요. 봇에 /start를 보내 등록할 수 있어요."}
    dep = Engine._depart_s(route)
    out = {
        "registered": True,
        "legs": [_leg(route)],
        "depart_time": route["depart_time"],
        "ping_time": hhmm(dep - 15 * 60),
        "weekdays": "".join(WEEKDAYS[d] for d in sorted(route.get("weekdays", []))),
        "walk_minutes": round(route.get("walk_s", 0) / 60, 1),
        "run_minutes": round(route.get("run_s", 0) / 60, 1),
        "distance_m": route.get("distance_m"),
    }
    if route.get("leg2"):
        out["legs"].append(_leg(route["leg2"]))
        out["transfer_minutes"] = round(route["leg2"].get("transfer_s", 0) / 60, 1)
    return out


def _session_info(store: Store, s: Session) -> dict:
    sent = [
        {"what": KIND_KO.get(o["kind"].split(":")[0], o["kind"]) + (f" ({o['kind'].split(':')[1]}분 전)" if o["kind"].startswith("cd:") else ""),
         "at": _kst(o["sent_at"]), **({"acked_at": _kst(o["acked_at"])} if o["acked_at"] else {})}
        for o in store.outbox_for(s.id) if o["status"] == "sent"
    ]
    boarded = next((e for e in store.events_for(s.id) if e["type"] == "boarded"), None)
    return {
        "date": s.date,
        "state": s.state.value,
        "state_ko": STATE_KO.get(s.state.value, s.state.value),
        "left_home_at": hhmm(s.left_home_at) if s.left_home_at is not None else None,
        "departure_judgment": s.target_judgment,
        "target_train": _train(s.target_key),
        "boarded_train": _train(s.train_key),
        "boarded_by": {"auto": "자동 감지", "tap": "[탔어요] 버튼"}.get(s.board_mode or "", s.board_mode),
        "boarded_logged_at": _kst(boarded["ts"]) if boarded else None,
        "transferred": s.leg == 1 or s.xfer_at is not None,
        "messages_sent": sent,
    }


def today_info(store: Store, chat: int, now: datetime) -> dict:
    sd = service_date(now)
    out: dict = {"service_date": str(sd), "now": now.astimezone(KST).strftime("%H:%M")}
    route = store.get_route(chat)
    if not route:
        return {**out, "registered": False}
    out["commute_day"] = Engine._commute_day(route, sd)
    s = store.get_session(chat, str(sd))
    if s is None:
        out["session"] = None
        out["note"] = (f"아직 시작 전이에요. {hhmm(Engine._depart_s(route) - 900)}에 출근 알림을 보내요."
                       if out["commute_day"] else "오늘은 등록된 출근 요일이 아니거나 공휴일이에요.")
        return out
    out["session"] = _session_info(store, s)
    return out


def history_info(store: Store, chat: int, now: datetime, days: int = 7) -> dict:
    days = max(1, min(int(days or 7), 31))
    sd = service_date(now)
    since = sd - timedelta(days=days - 1)
    sessions = store.recent_sessions(chat, str(since))
    route = store.get_route(chat)
    commute_days = [str(since + timedelta(days=i)) for i in range(days)
                    if route and Engine._commute_day(route, since + timedelta(days=i))]
    went = [s for s in sessions if s.left_home_at is not None or s.train_key]
    return {
        "from": str(since),
        "to": str(sd),
        "commute_days_in_range": len(commute_days),
        "days_with_session": len(sessions),
        "days_used": len(went),
        "sessions": [_session_info(store, s) for s in sessions],
    }


class CommuteTools:
    """Hermes register_tool용 핸들러 묶음. 호출마다 DB를 새로 연다."""

    def __init__(self, db_path: str, chat_id: int, clock=None):
        self.db_path = db_path
        self.chat_id = chat_id
        self._now = clock or (lambda: datetime.now(KST))

    def _store(self) -> Store:
        return Store(self.db_path)

    def _run(self, fn, *args) -> str:
        store = self._store()
        try:
            return json.dumps(fn(store, self.chat_id, *args), ensure_ascii=False)
        finally:
            store.db.close()

    def commute_route(self, args: dict | None = None, **_) -> str:
        return self._run(route_info)

    def commute_today(self, args: dict | None = None, **_) -> str:
        return self._run(today_info, self._now())

    def commute_history(self, args: dict | None = None, **_) -> str:
        return self._run(history_info, self._now(), (args or {}).get("days", 7))

    def handlers(self) -> dict:
        return {"commute_route": self.commute_route, "commute_today": self.commute_today, "commute_history": self.commute_history}
