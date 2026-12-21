"""LLM 도구. Hermes LLM이 출근 메이트 데이터를 읽고(조회 3개), 오늘 출근을 고치고(commute_change),
출근 경로가 아닌 구간을 한 번 안내할 때(commute_trip, 12/21) 쓴다.

도구는 부른 사람 자신의 출근만 다룬다(chat_of가 None이면 거절). 경로 자체(역·환승)는 바꾸지 않는다(/start로만).
commute_change는 엔진의 정정 함수(Engine.change)를 부른다. 규칙은 엔진에 있고, 버튼도 같은 함수를 쓴다.
도구는 게이트웨이의 다른 스레드에서 불릴 수 있어 조회는 엔진의 연결을 쓰지 않고 호출마다 DB 연결을 따로 연다.
조회 함수는 dict를 돌려주고, Hermes 핸들러는 그것을 JSON 문자열로 돌려준다(Hermes 도구 계약: 문자열).
시각은 KST "HH:MM"이다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Callable

from commute_mate.clock import KST, hhmm, service_date
from commute_mate.domain.session import Session
from commute_mate.engine import CHANGE_ACTIONS, Engine
from commute_mate.messages import STATE_KO
from commute_mate.store import Store

WEEKDAYS = "월화수목금토일"
KIND_KO = {
    "ping": "출근 알림", "reping": "출근 알림 다시 물어봄", "judge": "출발 판정", "boarded": "탑승 확인",
    "xfer": "환승 안내", "alight1": "하차 1차 알림(2정거장 전)", "alight2": "하차 2차 알림(앞 역)", "end": "하차 알림 종료",
    "giveup": "안내 중단", "noctx": "열차 정보 못 받음", "notrain": "탈 수 있는 열차 없음", "choose": "어느 열차 탔는지 물어봄",
    "platform": "열차가 승강장에 들어옴",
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


SCHEMAS["commute_change"] = {
    "description": (
        "오늘 출근을 시작하거나 고치고, 등록 설정(평소 출발 시각·출근 요일·걷는 시간·환승 시간)을 바꾼다. "
        "정해진 문장이 아니라 사용자 말의 뜻으로 어느 action인지 판단해 부른다. 지금 값이 필요하면 commute_route로 본다. "
        "바로 적용되고, 결과는 봇이 따로 보내니(오늘 출근 정정은 [되돌리기] 버튼과 함께) 너의 답은 한 줄로 짧게 한다. "
        "ok가 false이고 choices가 있으면 그 열차들(시각·상태)을 보여 주고 사용자에게 고르게 한 뒤 고른 열차의 key로 다시 부른다. "
        "승차역·하차역·방향·환승역은 바꿀 수 없다. 사용자에게 /start로 다시 등록하라고 안내한다."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string", "enum": list(CHANGE_ACTIONS),
                "description": "오늘 출근 — go: 집을 나섰음·출근 시작([나가요]와 같다. 출근 알림 전에도 된다) / boarded: 탄 열차 / "
                               "target: 탈 열차([나가요] 뒤, 타기 전) / not_boarded: 아직 안 탔음 / depart_time: 오늘만 출발 시각([나가요] 전) / "
                               "stop: 오늘 그만 / skip: 오늘 쉼 / undo: 직전 정정 되돌리기. "
                               "등록 설정 — usual_depart: 평소 출발 시각(출근 알림은 그 15분 전) / weekdays: 출근 요일 / "
                               "walk_time: 집에서 승강장까지 걷는(뛰는) 시간 / transfer_time: 환승 시간 / "
                               "brief: 매일 07:00 아침 브리핑 켜기(value on)·끄기(value off)",
            },
            "train": {"type": "string", "description": "boarded·target의 열차: 승차역 시각 'HH:MM'(예: '08:41'), 'prev'(지금 열차의 앞 열차), 'next'(다음 열차), 또는 choices의 key"},
            "time": {"type": "string", "description": "'HH:MM'. go: 집을 나선 시각(지금이면 생략, 앞으로의 시각이면 오늘 출발 시각이 된다) / depart_time·usual_depart: 출발 시각"},
            "value": {"type": "string", "description": "weekdays: 바꾼 뒤의 요일 전체를 요일 글자로('월화목금') / walk_time: 걷는 분 또는 '걷는 분 뛰는 분'('12' 또는 '12 7') / transfer_time: 분('3')"},
        },
        "required": ["action"],
    },
}
SCHEMAS["commute_trip"] = {
    "description": (
        "출근 경로가 아닌 구간을 지금 한 번 안내한다(일회용). 등록된 출근 경로·출근 알림·아침 브리핑은 그대로다. "
        "출발역·도착역만 주면 봇이 지금부터 가까운 열차 3대 목록을 보내고 카운트다운·환승·하차까지 안내한다. "
        "환승역 후보가 여럿이면 봇이 버튼으로 묻는다. 결과는 봇이 따로 보내니 너의 답은 한 줄로 짧게 한다. "
        "일회용 안내는 이 도구로만 하고, 봇 코드·서버 파일을 만들거나 고치지 않는다."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "from": {"type": "string", "description": "출발역 이름(예: '월곡')"},
            "to": {"type": "string", "description": "도착역 이름(예: '교대')"},
            "via": {"type": "string", "description": "환승역 이름. 사용자가 어디서 갈아탈지 말했을 때만 넣는다"},
        },
        "required": ["from", "to"],
    },
}
NOT_YOURS = {"error": "이 대화에서는 출근 정보를 다룰 수 없어요"}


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
        if route["leg2"].get("fast_xfer"):
            out["fast_transfer_car_door"] = route["leg2"]["fast_xfer"]  # 빠른 환승: "칸-문" (공개 데이터)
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
    trip = store.live_trip(chat, str(sd))
    if trip is not None:  # 진행 중인 일회용 경로 안내(출근 기록과 따로)
        origin, dest, _ = Engine._trip_names(trip.route or {})
        out["trip"] = {**_session_info(store, trip), "from": origin, "to": dest}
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
    """Hermes register_tool용 핸들러 묶음. 조회는 호출마다 DB를 새로 연다.

    chat_of: 이 호출을 부른 사람의 chat(허용 목록 밖이면 None). change: (chat, args) → 결과 dict, 엔진 루프에서 정정을 실행한다.
    trip: (chat, args) → 결과 dict, 엔진 루프에서 일회용 경로 안내를 시작한다."""

    def __init__(
        self, db_path: str, chat_of: Callable[[], int | None], clock=None, change: Callable[[int, dict], dict] | None = None,
        trip: Callable[[int, dict], dict] | None = None,
    ):
        self.db_path = db_path
        self.chat_of = chat_of
        self.change = change
        self.trip = trip
        self._now = clock or (lambda: datetime.now(KST))

    def _store(self) -> Store:
        return Store(self.db_path)

    def _run(self, fn, *args) -> str:
        chat = self.chat_of()
        if chat is None:
            return json.dumps(NOT_YOURS, ensure_ascii=False)
        store = self._store()
        try:
            return json.dumps(fn(store, chat, *args), ensure_ascii=False)
        finally:
            store.db.close()

    def commute_route(self, args: dict | None = None, **_) -> str:
        return self._run(route_info)

    def commute_today(self, args: dict | None = None, **_) -> str:
        return self._run(today_info, self._now())

    def commute_history(self, args: dict | None = None, **_) -> str:
        return self._run(history_info, self._now(), (args or {}).get("days", 7))

    def commute_change(self, args: dict | None = None, **_) -> str:
        args = {k: v for k, v in (args or {}).items() if k in ("action", "train", "time", "value") and v not in (None, "")}
        chat = self.chat_of()
        if chat is None or self.change is None:
            out = NOT_YOURS if chat is None else {"ok": False, "error": "지금은 출근을 고칠 수 없어요"}
        elif args.get("action") not in CHANGE_ACTIONS:
            out = {"ok": False, "error": f"action은 {', '.join(CHANGE_ACTIONS)} 중 하나예요"}
        else:
            try:
                out = self.change(chat, args)
            except Exception as e:  # 엔진이 이 프로세스에 없음, 시간 초과 등
                out = {"ok": False, "error": f"출근 메이트에 닿지 못했어요: {str(e) or type(e).__name__}"}
        return json.dumps(out, ensure_ascii=False)

    def commute_trip(self, args: dict | None = None, **_) -> str:
        args = {k: v.strip() for k, v in (args or {}).items() if k in ("from", "to", "via") and isinstance(v, str) and v.strip()}
        chat = self.chat_of()
        if chat is None or self.trip is None:
            out = NOT_YOURS if chat is None else {"ok": False, "error": "지금은 안내를 시작할 수 없어요"}
        elif not (args.get("from") and args.get("to")):
            out = {"ok": False, "error": "from(출발역)과 to(도착역)가 필요해요"}
        else:
            try:
                out = self.trip(chat, args)
            except Exception as e:  # 엔진이 이 프로세스에 없음, 시간 초과 등
                out = {"ok": False, "error": f"출근 메이트에 닿지 못했어요: {str(e) or type(e).__name__}"}
        return json.dumps(out, ensure_ascii=False)

    def handlers(self) -> dict:
        h = {"commute_route": self.commute_route, "commute_today": self.commute_today, "commute_history": self.commute_history}
        if self.change is not None:
            h["commute_change"] = self.commute_change
        if self.trip is not None:
            h["commute_trip"] = self.commute_trip
        return h
