"""세션 실행기. 예약 잡 대신 틱마다 "지금 보낼 것"을 계산하고 outbox로 중복을 막는다.

  minute_check (1분)  : 출근일 핑, 재질문, 만료
  tick (15초)         : DEPARTING/RIDING/ALIGHTING/TRANSFERRING 세션마다
                          위치 조회(30~60초) → 지연 갱신 → 상태 계산 → 보낼 것 = 계산 − outbox
  on_text/on_callback : 사용자 입력 → 상태 전이 → 즉시 한 번 tick

한 chat의 처리는 asyncio.Lock으로 순서대로 한다(D0: HTTP 조회도 잠금 안에서, 타임아웃 3초).

환승 경로(route["leg2"])는 구간마다 Ctx를 따로 둔다(호선별 시간표·위치·지연). 1구간 하차역 도착 → TRANSFERRING:
환승역 도착 + 환승 시간 뒤 첫 2구간 열차를 안내하고, 그 열차가 떠나면 2구간 탑승으로 본다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Protocol

import holidays

from commute_mate import messages as M
from commute_mate.brief.service import BriefTarget
from commute_mate.clock import Clock, hhmm, service_date, service_seconds
from commute_mate.domain.delay import DelayModel, Observation, observations_from_positions
from commute_mate.domain.departure import TOLERANCE_S, Pace, TrainETA, auto_train, pace
from commute_mate.domain.onboarding import DAYS, MAX_HOME_M, parse_minutes, parse_walk_run, parse_weekdays, walk_run_from_distance
from commute_mate.domain.lines import KRIC_LINES, line_label, path_limit_s, realtime_name, seg_seconds
from commute_mate.domain.ride import AlertSlot, alight_eta, alight_slots, countdown_slots, due, reached_index
from commute_mate.domain.session import RIDE, Ev, Session, State, apply, restore, snapshot
from commute_mate.domain.linemap import build_line_map
from commute_mate.domain.stations import Station
from commute_mate.domain.timetable import Candidate, TrainStop, candidates, stop_for, week_tag
from commute_mate.messenger.base import Messenger, SendBlocked, SendFailed, SendUnknown
from commute_mate.onboarding import LOC_STEPS, Directory, Onboarding, Reply
from commute_mate.seoul.errors import SeoulUnavailable
from commute_mate.transfer_info import fast_transfer, transfer_seconds
from commute_mate.trip import TripPlanner

log = logging.getLogger(__name__)

GO_WORDS = {"나가요", "나가", "/go"}
BOARD_WORDS = {"탔어", "탔어요", "/ride"}
HOME_WORDS = {"집 위치", "집위치", "/home"}
BRIEF_ON_WORDS = {"브리핑 켜기"}
BRIEF_OFF_WORDS = {"브리핑 끄기"}
HOME_WAIT_S = 30 * 60  # "집 위치" 뒤 이만큼 위치를 기다린다. 그 밖의 위치는 Hermes(LLM)로 간다
STRANGER_REPLY_S = 10 * 60  # 가입 안 된 사람에게 다시 답하기까지
LEAVE_ASK_S = 10 * 60  # /leave 뒤 [탈퇴] 버튼이 유효한 시간
RESENDABLE_PREFIXES = ("alight", "cd:")
UPSTREAM_N = 8
DEPART_GIVEUP_S = 40 * 60
STALE_GIVEUP_S = 10 * 60  # 예정 출발 뒤 이만큼 지나면 증거가 없어도 출발로 본다
OBS_STALE_S = 300  # 이 열차의 관측이 이만큼 없으면 실시간 근거가 끊긴 것으로 본다
ONBOARDING_IDLE_S = 30 * 60
TRANSFER_GIVEUP_S = 30 * 60
LIVE = (State.DEPARTING, State.RIDING, State.ALIGHTING, State.TRANSFERRING)
PLATFORM_BEFORE_S = 60  # 예상 도착 이만큼 전부터 승강장 열차로 본다
PLATFORM_AFTER_S = 90  # 예상 출발 이만큼 뒤까지 승강장 열차로 본다
CHOICE_DEPARTED_S = 600  # [다른 열차 탔어요] 목록에 넣는 떠난 열차의 범위
CHOICE_MAX = 4
VERSIONED_ACTIONS = ("unboard", "undo", "other", "next", "ack", "repick")
TAP_LOOKBACK_S = 180  # [탔어요]를 누르기 이만큼 전까지 떠난 열차는 탔을 법한 열차로 본다
TIME_MATCH_S = 120  # "08:41"처럼 시각으로 가리킨 열차를 찾을 때 허용 오차
USER_TARGET = "user"  # 사용자가 고른 목표(target_judgment): 출발 목록의 시각 버튼, 정정. 엔진이 다시 고르지 않는다
AUTO_TARGET = "auto"  # 안 고르면 탈 자동 열차. [나가요] 뒤 한 번 정하고 그 열차가 떠날 때까지 유지한다
LIST_SKIP_S = 60  # 출발 목록에서 이만큼 안에 들어오는 열차는 뺀다(고를 시간이 없다). 고른·자동 열차는 남긴다
SETTING_ACTIONS = ("usual_depart", "weekdays", "walk_time", "transfer_time")  # 등록 설정. 역·방향·환승역은 /start로만
CHANGE_ACTIONS = ("go", "boarded", "target", "not_boarded", "depart_time", "stop", "skip", "undo", *SETTING_ACTIONS, "brief")
TRIP_RE = re.compile(r"^(.+?)에서 (.+?)(?:까지)? 안내$")  # 일회용 경로 안내: "월곡에서 교대 안내", "월곡역에서 교대역까지 안내"
TRIP_ASK_S = 10 * 60  # 일회용 안내의 환승역 버튼이 유효한 시간
GO_BACK_MAX_S = 30 * 60  # go: 이보다 전에 나온 시각은 받지 않는다. DEPART_GIVEUP_S보다 작아야 시작하자마자 포기(만료)하지 않는다
GO_AHEAD_S = 120  # go: 이보다 뒤 시각이면 "그때 나간다"로 보고 오늘 출발 시각을 바꾼다
_KR = holidays.country_holidays("KR")


class TimetableRepo(Protocol):
    async def stops(self, station_cd: str, week: int, inout: int) -> list[TrainStop]: ...


class PositionSource(Protocol):
    async def fetch(self, line_name: str) -> list[dict]: ...


@dataclass
class EngineConfig:
    allowed: set[int]
    dev_chat_id: int | None = None
    ping_lead_s: int = 15 * 60
    margin_s: int = 60
    budget: int = 900
    trip_budget: int = 600  # 일회용 안내는 그날 위치 조회가 이만큼이면 시간표로만(출근 몫을 남긴다)
    invite_code: str | None = None  # t.me/봇?start=코드 로 들어오면 가입. 없으면 허용 목록 사람만 쓴다
    max_members: int = 10  # 가입 인원 상한(허용 목록 사람은 세지 않는다). 실시간 조회 한도를 나눠 쓴다


@dataclass
class Ctx:
    route: dict  # 경로 전체 (도보 시간 등)
    leg: dict  # 이 구간 (line, board_cd, next_cd, stations, inout_tag, updn_line)
    sdate: date
    path: list[str]
    names: dict[str, str]
    stations: list[Station]
    schedules: dict[str, list[TrainStop]]
    cands: list[Candidate]
    by_key: dict[str, Candidate]
    model: DelayModel
    last_fetch: int = -(10**9)
    last_ok: int = -(10**9)
    paces: dict[tuple[int, str], Pace] = field(default_factory=dict)  # (나간 시각, 열차 key) → 고정 라벨
    last_text: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class TrainChoice:
    key: str  # Candidate.key "열차번호@승차역출발초"
    train_no: str
    board_at: int  # 승차역 예상 도착(운행일 초)
    delay: int  # 초
    status: str  # departed | platform | coming


@dataclass(frozen=True)
class ChangeResult:
    ok: bool
    text: str  # 사용자에게 보낸 확인 문구, 또는 실패 이유
    choices: tuple[TrainChoice, ...] = ()  # 열차를 풀지 못했을 때 후보


def _parse_hhmm(t: str) -> int | None:
    h, sep, m = t.partition(":")
    if not sep or not (h.isdigit() and m.isdigit()) or len(m) != 2 or not (0 <= int(h) < 30 and int(m) < 60):
        return None
    return int(h) * 3600 + int(m) * 60


def _days_ko(days: list[int]) -> str:
    return "".join(DAYS[d] for d in sorted(days))


def _minute_gap(x: int, minute: int) -> int:
    """x가 그 분(minute ~ minute+59초) 안이면 0, 밖이면 가장 가까운 끝까지의 거리."""
    return 0 if minute <= x < minute + 60 else min(abs(x - minute), abs(x - (minute + 59)))


class Engine:
    def __init__(
        self,
        store,
        messenger: Messenger,
        clock: Clock,
        timetables: TimetableRepo,
        positions: PositionSource | None,
        directory: Directory,
        cfg: EngineConfig,
    ):
        self.store = store
        self.msgr = messenger
        self.clock = clock
        self.timetables = timetables
        self.positions = positions
        self.directory = directory
        self.cfg = cfg
        self.onb = Onboarding(directory)
        self.trips = TripPlanner(directory)
        self._ctxs: dict[tuple[int, str], Ctx] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._resent: set[tuple] = set()
        self._dev_last: dict[str, datetime] = {}
        self._stranger_at: dict[int, datetime] = {}  # 가입 안 된 사람에게 마지막으로 답한 때
        self.member_chat = None  # MemberChat: 가입자의 자유 문장에 답한다(Hermes 플러그인이 붙인다)
        self.brief = None  # MorningBrief: 매일 07:00 아침 브리핑(assemble.build_engine이 붙인다). 없으면 보내지 않는다
        self._bg: set[asyncio.Task] = set()
        self._leave_asks: dict[int, datetime] = {}  # chat -> /leave 보낸 시각 (기억만, 재시작하면 다시 묻는다)
        self._blocked: set[int] = set()  # 봇을 차단한 가입자: 다음 minute_check가 탈퇴 처리한다

    # ------------------------------------------------------------------ 공통
    def _now(self) -> tuple[date, int]:
        dt = self.clock.now()
        sd = service_date(dt)
        return sd, service_seconds(dt, sd)

    def _ok(self, chat: int) -> bool:
        """출근 기능을 쓸 수 있는 사람: 설정 파일의 허용 목록, 또는 초대 링크로 가입한 사람."""
        return chat in self.cfg.allowed or self.store.is_member(chat)

    def _lock(self, chat: int) -> asyncio.Lock:
        return self._locks.setdefault(chat, asyncio.Lock())

    def _current(self, chat: int, sd: date) -> Session | None:
        """지금 다룰 세션: 진행 중인 일회용 안내가 있으면 그것, 없으면 그날 출근 세션."""
        return self.store.live_trip(chat, str(sd)) or self.store.get_session(chat, str(sd))

    @staticmethod
    def _depart_s(route: dict) -> int:
        h, m = route["depart_time"].split(":")
        return int(h) * 3600 + int(m) * 60

    @staticmethod
    def _final_name(route: dict) -> str:
        return (route.get("leg2") or route)["stations"][-1]["name"]

    @staticmethod
    def _trip_names(route: dict) -> tuple[str, str, tuple[str, str] | None]:
        """(출발역, 최종역, (환승역, 갈아탈 호선 안내 이름) 또는 None). 일회용 안내 머리 줄·상태 메모에 쓴다."""
        lr2 = route.get("leg2")
        xfer = (route["stations"][-1]["name"], M.line_label(lr2["line"])) if lr2 else None
        return route["stations"][0]["name"], Engine._final_name(route), xfer

    @staticmethod
    def _session_leg(s: Session) -> int:
        if s.state is State.TRANSFERRING:
            return 1
        # 환승 안내가 만료된 뒤 [탔어요]는 갈아탄 열차로 본다
        return s.leg if s.state in (State.RIDING, State.ALIGHTING, State.EXPIRED) else 0

    @staticmethod
    def _commute_day(route: dict, sd: date) -> bool:
        return sd.weekday() in route.get("weekdays", []) and sd not in _KR

    async def _dev(self, key: str, text: str, every_s: int = 600) -> None:
        if self.cfg.dev_chat_id is None:
            return
        now = self.clock.now()
        last = self._dev_last.get(key)
        if last and (now - last).total_seconds() < every_s:
            return
        self._dev_last[key] = now
        try:
            await self.msgr.send(self.cfg.dev_chat_id, f"[개발] {text}")
        except (SendFailed, SendUnknown):
            log.warning("dev alert failed", extra={"key": key})

    async def _send(self, s: Session, kind: str, seq: int, text: str, buttons=None, resend_unknown: bool = False) -> int | None:
        key = (s.id, s.version, kind, seq)
        if not self.store.claim(*key):
            if not (resend_unknown and key not in self._resent and self.store.reclaim_unknown(*key)):
                return None
            self._resent.add(key)
        try:
            mid = await self.msgr.send(s.chat_id, text, buttons)
        except SendUnknown:
            self.store.mark(*key, "unknown")
            log.warning("send unknown", extra={"key": key})
            return None
        except SendFailed as e:
            self.store.db.execute("DELETE FROM outbox WHERE session_id=? AND version=? AND kind=? AND seq=?", key)
            if isinstance(e, SendBlocked) and self.note_blocked(s.chat_id):
                return None  # 다음 분에 탈퇴 처리한다. 매분 다시 보내며 '전송 실패' 알림을 쌓지 않는다(12/22)
            await self._dev(f"sendfail:{kind}", f"전송 실패({kind}): {e}")
            return None
        self.store.mark_sent(*key, message_id=mid)
        return mid

    def note_blocked(self, chat: int) -> bool:
        """보내기가 차단으로 실패했을 때. 가입자면 다음 minute_check에 탈퇴 처리하도록 적어 두고 True.
        허용 목록(설정) 사용자는 지우지 않는다(False: 부른 쪽이 예전처럼 전송 실패를 알린다).
        보내는 곳은 잠금 안일 수 있어 여기서 바로 지우지 않는다."""
        if chat in self.cfg.allowed or not self.store.is_member(chat):
            return False
        self._blocked.add(chat)
        return True

    async def _drop_blocked(self) -> None:
        """봇을 차단한 가입자를 탈퇴 처리한다(12/22 사용자 결정). 본인에게는 보낼 수 없어 개발 알림만 한 번."""
        while self._blocked:
            chat = self._blocked.pop()
            if chat in self.cfg.allowed or not self.store.is_member(chat):
                continue
            async with self._lock(chat):
                self.store.delete_user(chat)
                self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}
                if self.member_chat is not None:
                    self.member_chat.forget(chat)
            await self._dev(f"blocked:{chat}", f"탈퇴(봇 차단): chat_id={chat} ({self.store.member_count()}/{self.cfg.max_members})", every_s=0)

    async def recover(self) -> None:
        n = self.store.recover_orphans()
        await self._dev("start", f"봇이 시작됐어요. 처리 중이던 발송 {n}건을 미확인으로 돌렸어요.", every_s=0)

    # ------------------------------------------------------------------ 컨텍스트
    async def _ctx(self, chat: int, sd: date, leg: int = 0, s: Session | None = None) -> Ctx | None:
        """열차 정보. s가 일회용 세션이면 등록 경로 대신 세션의 경로 사본으로 계산하고 캐시도 세션마다 따로 둔다."""
        trip = s is not None and s.kind == "trip"
        key = (chat, f"{sd}#{s.id}" if trip else str(sd), leg)  # type: ignore[union-attr]
        if key in self._ctxs:
            return self._ctxs[key]
        route = s.route if trip else self.store.get_route(chat)  # type: ignore[union-attr]
        if not route:
            return None
        if not trip:
            route = await self._fill_transfer(chat, route)
        lr = route if leg == 0 else route.get("leg2")
        if not lr:
            return None
        try:
            stations = await self.directory.stations(lr["line"])
        except SeoulUnavailable as e:
            await self._dev("stations", f"역 목록 조회 실패({lr['line']}): {e}")
            return None
        for base, miss in getattr(self.directory, "dropped", {}).items():
            await self._dev(f"dropped:{base}", f"연결 데이터에 없는 {line_label(base)} 역 {len(miss)}개를 뺐어요: {', '.join(miss[:5])}. "
                            "scripts/build_line_graph.py로 연결 데이터를 다시 만들어 주세요.", every_s=86400)
        kric_line = lr["line"] in KRIC_LINES
        # 실시간을 끈 새 노선은 앞쪽 역을 하나만(통과 판정용). KRIC가 느릴 때 받는 역 수를 줄인다(12/16 최종 리뷰)
        up_n = 1 if kric_line and realtime_name(lr["line"]) is None else UPSTREAM_N
        path = [x["cd"] for x in lr["stations"]]
        # 갈라지는 노선은 경로를 품은 일자 경로 위에서 계산하고, 갈림역 뒤 앞쪽 역은 갈래마다 모은다(2단계)
        travel = build_line_map(lr["line"], stations).travel(lr["board_cd"], lr["next_cd"], path[-1], up_n)
        if travel is None:
            await self._dev("route", f"경로 역을 역 목록에서 못 찾음: chat={chat} leg={leg}")
            return None
        upstream, next_of = travel.upstream, travel.next_of
        week, inout = week_tag(sd), lr["inout_tag"]
        schedules: dict[str, list[TrainStop]] = {}
        for cd in path + upstream:
            try:
                schedules[cd] = await self.timetables.stops(cd, week, inout)
            except SeoulUnavailable as e:
                schedules[cd] = []
                await self._dev("timetable", f"시간표 조회 실패({cd}): {e}")
        cands = candidates(
            schedules.get(path[0], []), schedules.get(path[-1], []), len(path) - 1, seg_seconds(lr["line"]),
            limit_s=path_limit_s(lr["line"], path),
            nxt=schedules.get(path[1], []) if kric_line else None,
            prev=[x for cd in travel.prev_cds for x in schedules.get(cd, [])] if kric_line else None,
        )
        if not cands:
            return None
        model = DelayModel(schedules, next_of.get)
        own = {st.cd for st in stations}
        for t, cd, stt, at in self.store.observations(str(sd)):
            if cd in own:  # 다른 구간(호선)의 관측은 넣지 않는다
                model.add(Observation(t, cd, stt, at))
        ctx = Ctx(
            route=route,
            leg=lr,
            sdate=sd,
            path=path,
            names={x["cd"]: x["name"] for x in lr["stations"]},
            stations=stations,
            schedules=schedules,
            cands=cands,
            by_key={c.key: c for c in cands},
            model=model,
        )
        self._ctxs[key] = ctx
        return ctx

    async def _fill_transfer(self, chat: int, route: dict) -> dict:
        """이 기능 전에 저장된 환승 경로(xfer_src 없음)를 공개 데이터로 한 번 채운다. 데이터에 없으면 값은 두고 "user"로 표시.
        역 목록을 못 받으면 아무것도 바꾸지 않는다(다음에 다시 시도)."""
        lr2 = route.get("leg2")
        if not lr2 or lr2.get("xfer_src"):
            return route
        try:
            stations = await self.directory.stations(route["line"])
        except SeoulUnavailable:
            return route
        t_cd, t_name = route["stations"][-1]["cd"], route["stations"][-1]["name"]
        sec = transfer_seconds(route["line"], t_name, lr2["line"])
        lr2 = dict(lr2)
        if sec is None:
            lr2["xfer_src"] = "user"
        else:
            lr2.update(transfer_s=sec, xfer_src="data")
            ahead = build_line_map(route["line"], stations).ahead_names(route["board_cd"], route["next_cd"], t_cd)
            fast = fast_transfer(route["line"], t_name, ahead, lr2["line"], lr2["stations"][1]["name"])
            if fast:
                lr2["fast_xfer"] = fast
        route = {**route, "leg2": lr2}
        self.store.save_route(chat, route)
        log.info("환승 정보 채움", extra={"chat": chat, "transfer_s": lr2["transfer_s"], "fast": lr2.get("fast_xfer")})
        return route

    @staticmethod
    def _fast(ctx: Ctx) -> tuple[str, str, str] | None:
        """1구간에서 환승역 빠른 환승 위치: (환승역, 갈아탈 호선, "칸-문"). 데이터에 없으면 None."""
        lr2 = ctx.route.get("leg2")
        if ctx.leg is not ctx.route or not lr2 or not lr2.get("fast_xfer"):  # 1구간 컨텍스트는 leg가 경로 자체다
            return None
        return ctx.names[ctx.path[-1]], M.line_label(lr2["line"]), lr2["fast_xfer"]

    def _fresh(self, ctx: Ctx, now: int) -> bool:
        return now - ctx.last_ok <= 90

    def _delay(self, ctx: Ctx, c: Candidate, now: int) -> tuple[int, str]:
        return ctx.model.delay(c.train_no, c.board_dep, now, feed_fresh=self._fresh(ctx, now))

    def _board_exp(self, ctx: Ctx, c: Candidate, now: int) -> int:
        d, _ = self._delay(ctx, c, now)
        return (c.board_arr if c.board_arr is not None else c.board_dep) + d

    def _dep_exp(self, ctx: Ctx, c: Candidate, now: int) -> int:
        return c.board_dep + self._delay(ctx, c, now)[0]

    def _departed(self, ctx: Ctx, c: Candidate, now: int) -> bool:
        """출발 증거가 있거나, 실시간 근거가 없거나 끊겼을 때 시간표 기준으로 출발 시각이 지났거나,
        예정 출발 뒤 10분이 지났으면(데이터가 얼어붙은 경우) 출발로 본다."""
        if ctx.model.departed(c.train_no, ctx.path[0], ctx.path[1:]):
            return True
        if now > c.board_dep + STALE_GIVEUP_S:
            return True
        seen = ctx.model.last_seen(c.train_no)
        no_live = seen is None or not self._fresh(ctx, now) or now - seen.at > OBS_STALE_S
        return no_live and now > self._dep_exp(ctx, c, now) + 60

    async def _maybe_poll(self, s: Session, ctx: Ctx, now: int) -> None:
        if self.positions is None:
            return
        interval = 30
        if s.state is State.RIDING and s.train_key in ctx.by_key:
            interval = 30 if ctx.by_key[s.train_key].alight_arr - now <= 480 else 60
        if now - ctx.last_fetch < interval:
            return
        line_name = realtime_name(ctx.leg["line"])
        if line_name is None:  # 실시간이 없거나 번호가 안 이어지는 새 노선: 조회하지 않고 시간표 기준으로 안내
            return
        ctx.last_fetch = now
        day = str(ctx.sdate)
        if s.kind == "trip" and self.store.api_count(day) >= self.cfg.trip_budget:
            await self._dev("trip_budget", f"오늘 위치 조회 {self.cfg.trip_budget}건 도달. 일회용 안내는 시간표 기준으로만 계산해요.", every_s=86400)
            return
        if self.store.api_count(day) >= self.cfg.budget:
            await self._dev("budget", f"오늘 위치 조회 {self.cfg.budget}건 도달. 시간표 기준으로만 계산해요.", every_s=86400)
            return
        try:
            rows = await self.positions.fetch(line_name)
        except SeoulUnavailable as e:
            self.store.record_api(day, "position", False, str(e))
            await self._dev("position", f"위치 조회 실패: {e}")
            return
        self.store.record_api(day, "position", True)
        ctx.last_ok = now
        for o in observations_from_positions(rows, ctx.stations, ctx.leg["updn_line"], ctx.sdate, line=ctx.leg["line"]):
            ctx.model.add(o)
            self.store.add_observation(day, o.train_no, o.statn_cd, o.status, o.at)

    # ------------------------------------------------------------------ 주기 작업
    async def minute_check(self) -> None:
        await self._drop_blocked()
        sd, now = self._now()
        for chat, route in self.store.all_routes().items():
            if not self._ok(chat) or not self._commute_day(route, sd):
                continue
            if self.store.live_trip(chat, str(sd)) is not None:  # 일회용 안내 중: 알림 창 안에 끝나면 그때 보낸다
                continue
            s = self.store.get_session(chat, str(sd))
            dep = s.depart_at if s and s.depart_at is not None else self._depart_s(route)  # 오늘만 바꾼 출발 시각이 우선
            if dep - self.cfg.ping_lead_s <= now <= dep + 1800 and (s is None or s.state is State.PINGED):
                s = s or self.store.get_or_create_session(chat, str(sd))
                if self.store.status(s.id, s.version, "ping", 1) in (None, "unknown"):
                    text, buttons = M.ping(s.id, s.version, self._final_name(route))
                    await self._send(s, "ping", 1, text, buttons, resend_unknown=True)
                    await self._ctx(chat, sd)  # 시간표 미리 받기
                    if route.get("leg2"):
                        await self._ctx(chat, sd, 1)
            if s is None or s.state is not State.PINGED:
                continue
            if now >= dep + 300 and self.store.status(s.id, s.version, "ping", 1) in ("sent", "unknown") and self.store.status(s.id, s.version, "reping", 1) is None:
                await self._send(s, "reping", 1, *M.reping(s.id, s.version))
            if now >= dep + 3600:
                s2, _ = apply(s, Ev.EXPIRE, now)
                self.store.save_session(s2)
                self.store.log_event(s.id, "expired")
        if self.brief is not None:  # 출근 알림 뒤에 부른다. 준비(네트워크·GPT)는 백그라운드라 기다리지 않는다
            await self.brief.minute(self._brief_targets(self.clock.now().date()))

    def _brief_targets(self, day: date) -> list[BriefTarget]:
        """아침 브리핑 받을 사람: 출근 기능을 쓸 수 있고, 경로가 있고, 첫 등록일이 오늘보다 앞이고(없으면 기존 사람), 끄지 않은 사람."""
        out = []
        for chat, route in self.store.all_routes().items():
            if not self._ok(chat) or self.store.brief_off(chat):
                continue
            reg = self.store.registered_on(chat)
            if reg is not None and reg >= day:
                continue
            out.append(BriefTarget(
                chat=chat, board_cd=route["board_cd"], station=route["stations"][0]["name"],
                depart_s=self._depart_s(route) if self._commute_day(route, day) else None,
            ))
        return out

    async def tick(self) -> None:
        sd, now = self._now()
        for s in self.store.sessions_on(str(sd)):
            if s.state in LIVE:
                async with self._lock(s.chat_id):
                    fresh = self.store.get_session_by_id(s.id)
                    if fresh and fresh.state in LIVE:
                        await self._tick_session(fresh, sd, now)

    async def _tick_session(self, s: Session, sd: date, now: int) -> None:
        if s.state is State.TRANSFERRING and s.xfer_train is not None:
            s = await self._follow_xfer(s, sd, now)
        if s.state is State.TRANSFERRING and now - (s.xfer_at or now) > TRANSFER_GIVEUP_S:
            s2, _ = apply(s, Ev.EXPIRE, now)
            self.store.save_session(s2)
            await self._send(s2, "giveup", 1, "환승 안내를 마칠게요. 열차를 타셨으면 [탔어요]를 눌러 주세요.", M.countdown_buttons(s2.id, s2.version, trip=s2.kind == "trip"))
            return
        ctx = await self._ctx(s.chat_id, sd, self._session_leg(s), s=s)
        if ctx is None:
            if s.state in (State.DEPARTING, State.TRANSFERRING):
                await self._send(s, "noctx", 1, "😓 열차 정보를 아직 못 받았어요. 계속 다시 시도할게요. 열차를 타면 [탔어요]를 눌러 주세요.", M.countdown_buttons(s.id, s.version, trip=s.kind == "trip"))
            return
        await self._maybe_poll(s, ctx, now)
        if s.state is State.DEPARTING:
            await self._tick_departing(s, ctx, now)
        elif s.state is State.TRANSFERRING:
            await self._tick_transferring(s, ctx, now)
        else:
            await self._tick_riding(s, ctx, now)

    def _reach(self, ctx: Ctx, c: Candidate, floor: int, now: int) -> bool:
        """승강장에 닿는 시각(floor) 전에 이 열차가 떠났다고 단정할 수 없으면 참.
        지연 추정은 근거별 오차만큼 틀릴 수 있어(12/9: 지연된 이전 열차를 탔다) 그 오차를 더해 본다."""
        d, basis = self._delay(ctx, c, now)
        return c.board_dep + d + TOLERANCE_S.get(basis, 120) >= floor

    # ------------------------------------------------------------------ 출발
    def _earlier_departed(self, ctx: Ctx, target: Candidate, floor: int, now: int) -> list[Candidate]:
        """목표보다 먼저 떠난 열차 중 뛰어서 탈 수 있었던 열차."""
        return [
            c for c in ctx.cands
            if c.board_dep < target.board_dep and self._reach(ctx, c, floor, now) and self._departed(ctx, c, now)
        ]

    def _floor(self, ctx: Ctx, s: Session, now: int) -> int:
        """승차역 승강장에 가장 빨리 닿을 수 있었던 시각."""
        if self._session_leg(s) == 1:
            return (s.xfer_at if s.xfer_at is not None else now - 600) + 30
        return (s.left_home_at + ctx.route["run_s"]) if s.left_home_at else now - 600

    def _plausible(self, ctx: Ctx, s: Session, now: int, held: Candidate | None = None) -> list[Candidate]:
        """탔을 법한 열차. held(자동 탑승한 목표)가 있으면 목표 + 뛰어서 탈 수 있었던 이전 열차.
        없으면([탔어요]) 닿을 수 있었고, 승강장에 왔고, 아직 안 떠났거나 누르기 3분 전 안에 떠났을 수 있는 열차."""
        floor = self._floor(ctx, s, now)
        if held is not None:
            return self._earlier_departed(ctx, held, floor, now) + [held]
        out = []
        for c in ctx.cands:
            if not self._reach(ctx, c, floor, now) or self._board_exp(ctx, c, now) - PLATFORM_BEFORE_S > now:
                continue
            tol = TOLERANCE_S.get(self._delay(ctx, c, now)[1], 120)
            if not self._departed(ctx, c, now) or self._dep_exp(ctx, c, now) + tol >= now - TAP_LOOKBACK_S:
                out.append(c)
        return out

    def _train_status(self, ctx: Ctx, c: Candidate, now: int) -> str:
        if self._board_exp(ctx, c, now) - PLATFORM_BEFORE_S > now:
            return "coming"
        return "platform" if now <= self._dep_exp(ctx, c, now) + PLATFORM_AFTER_S else "departed"

    def _choice(self, ctx: Ctx, c: Candidate, now: int) -> TrainChoice:
        return TrainChoice(c.key, c.train_no, self._board_exp(ctx, c, now), self._delay(ctx, c, now)[0], self._train_status(ctx, c, now))

    async def _ask(self, s: Session, ctx: Ctx, cands: list[Candidate], now: int) -> None:
        """탔을 법한 열차가 둘 이상이면 묻는다. 먼저 정한 열차로 알림을 계산해 두고, 답이 없으면 그대로 간다."""
        picked = sorted({c.key: c for c in cands}.values(), key=lambda c: c.board_dep)[-CHOICE_MAX:]
        if len(picked) < 2:
            return
        text, buttons = M.choose(s.id, s.version, [self._choice(ctx, c, now) for c in picked])
        await self._send(s, "choose", 1, text, buttons)

    def _pace(self, ctx: Ctx, s: Session, c: Candidate, now: int) -> Pace:
        """열차의 출발 목록 라벨. [나가요] 시각에 집에서 나왔다고 보고 처음 볼 때 한 번 정해 고정한다(시간 따라 오락가락하지 않게)."""
        lh = s.left_home_at if s.left_home_at is not None else now
        k = (lh, c.key)
        if k not in ctx.paces:
            eta = TrainETA(c.key, c.train_no, self._board_exp(ctx, c, now), self._delay(ctx, c, now)[1])
            ctx.paces[k] = pace(lh, ctx.route["walk_s"], ctx.route["run_s"], self.cfg.margin_s, eta)
        return ctx.paces[k]

    def _upcoming(self, ctx: Ctx, now: int, keep: str | None = None) -> list[Candidate]:
        """출발 목록에 올릴 열차: 아직 안 떠났고 1분 뒤 ~ 1시간 안에 오는 열차(keep은 1분 안이어도 남김), 도착순."""
        out = [
            c for c in ctx.cands
            if not self._departed(ctx, c, now)
            and (c.key == keep or now + LIST_SKIP_S <= self._board_exp(ctx, c, now) <= now + 3600)
        ]
        return sorted(out, key=lambda c: self._board_exp(ctx, c, now))

    def _depart_view(self, s: Session, ctx: Ctx, held: Candidate, now: int) -> tuple[str, list]:
        lh = s.left_home_at if s.left_home_at is not None else now
        fast = M.fast_line(f) if (f := self._fast(ctx)) else None
        station = ctx.names[ctx.path[0]]
        trip = s.kind == "trip"
        head = M.trip_head(*self._trip_names(ctx.route)) if trip else None
        ups = self._upcoming(ctx, now, keep=held.key)
        if s.target_judgment == USER_TARGET:
            nexts = [self._board_exp(ctx, c, now) for c in ups if c.board_dep > held.board_dep][:2]
            text = M.depart_picked(lh, station, self._board_exp(ctx, held, now), nexts, fast, head=head)
            return text, M.picked_buttons(s.id, s.version, trip=trip)
        shown = ups[:3]
        if held not in shown:
            shown.append(held)  # 자동 열차가 3대 밖이면 한 줄 더
        # 걷는 시간이 지나면(역에 닿았을 시각) 라벨을 뗀다. 일회용은 처음부터 라벨이 없다(12/21)
        labels = not trip and now < lh + ctx.route["walk_s"]
        rows = [
            M.DepartRow(
                self._board_exp(ctx, c, now), self._delay(ctx, c, now)[0],
                self._pace(ctx, s, c, now).value if labels else None, c.key == held.key, c.key,
            )
            for c in shown
        ]
        return M.depart_list(lh, station, rows, fast, head=head), M.depart_buttons(s.id, s.version, rows, trip=trip)

    async def _tick_departing(self, s: Session, ctx: Ctx, now: int) -> None:
        """출발 목록(12/15). 봇은 [나가요]를 어디서 눌렀는지 몰라 걷는 시간으로 열차를 버리지 않는다.
        사용자가 고른 열차, 안 고르면 자동 열차(처음 한 번 정함)를 실제로 떠날 때까지 유지한다."""
        lh = s.left_home_at or now
        held = ctx.by_key.get(s.target_key) if s.target_key else None
        # 일회용 목록은 1시간을 덮어 정한 열차가 40분 뒤일 수 있다(배차가 드문 노선의 자동 2번째 열차). 그 열차가 지나기 전에는
        # 끝내지 않는다. 지나면 _departed가 출발로 보아 탑승 처리한다(최종 리뷰)
        waiting = s.kind == "trip" and held is not None and now <= held.board_dep + STALE_GIVEUP_S
        if now - lh > DEPART_GIVEUP_S and not waiting:
            s2, _ = apply(s, Ev.EXPIRE, now)
            self.store.save_session(s2)
            await self._send(s2, "giveup", 1, "출발 안내를 마칠게요. 열차를 타셨으면 [탔어요]를 눌러 주세요.", M.countdown_buttons(s2.id, s2.version, trip=s2.kind == "trip"))
            return
        # 1) 목표 열차가 떠났으면 탄 걸로 본다. 사용자가 고른 열차면 "어느 열차?"를 묻지 않는다
        if held and self._departed(ctx, held, now):
            s2 = await self._board(s, ctx, held, now, "auto")
            if s2 is not s and s.target_judgment != USER_TARGET:
                await self._ask(s2, ctx, self._plausible(ctx, s, now, held), now)
            return
        # 2) 목표가 없으면 자동 열차를 정한다: 뛰면 탈 수 있는 첫 열차(목록 보통 2번째 줄)
        if held is None:
            ups = self._upcoming(ctx, now)
            if s.kind == "trip":  # 일회용: 걷기·뛰기 개념이 없어 출근에서 보통 나오는 결과(2번째 줄)로 고정(12/21)
                auto = ups[1] if len(ups) >= 2 else (ups[0] if ups else None)
            else:
                labeled = [(TrainETA(c.key, c.train_no, self._board_exp(ctx, c, now), "tt"), self._pace(ctx, s, c, now)) for c in ups]
                auto = auto_train(labeled)
            if auto is None:
                await self._send(s, "notrain", 1, M.NO_TRAIN, M.countdown_buttons(s.id, s.version, trip=s.kind == "trip"))
                return
            s = replace(s, target_key=auto.key, target_judgment=AUTO_TARGET)
            self.store.save_session(s)
            held = ctx.by_key[auto.key]
        # 3) 출발 목록: 처음 한 번 보내고, 목록이 바뀔 때만 고쳐 쓴다(고쳐 쓰기는 알림이 울리지 않는다)
        text, buttons = self._depart_view(s, ctx, held, now)
        if s.countdown_msg_id is None:
            # 보냈을 때만 번호를 올린다. 확실한 실패는 발송 기록이 지워져 같은 번호로 다시 보내고,
            # 결과 불명은 실제로 갔을 수 있어 다시 보내지 않는다(목록이 두 개가 되지 않게). 열차 알림은 계속 간다
            seq = s.judge_seq + 1
            mid = await self._send(s, "judge", seq, text, buttons)
            if mid is not None:
                s = replace(s, judge_seq=seq, countdown_msg_id=mid)
                self.store.save_session(s)
                ctx.last_text = text
        elif text != ctx.last_text:
            await self._edit(s, text, buttons)
            ctx.last_text = text
        # 4) 목표 열차가 승강장에 들어오면 새 메시지로 한 번
        board_at = self._board_exp(ctx, held, now)
        if now >= board_at:
            await self._send(s, f"platform:{held.key}", 1, M.platform(board_at, self._fast(ctx)), M.countdown_buttons(s.id, s.version, trip=s.kind == "trip"))
            return
        # 5) 3·2·1분 알림은 새 메시지(진동이 와야 한다)
        slots = countdown_slots(held.key, board_at)
        send, expire = due(now, slots, self._done(s, slots))
        for e in expire:
            self.store.expire(s.id, s.version, e.kind, e.seq)
        if send:
            await self._send(s, send.kind, send.seq, M.cd_alert(send.seq, board_at, ctx.names[ctx.path[0]]), None, resend_unknown=True)

    async def _pick(self, s: Session, key: str, sd: date, now: int) -> str | None:
        """출발 목록·환승 목록의 시각 버튼. 걷는 시간으로 거절하지 않는다(역 근처일 수 있다). 이미 떠난 열차만 거절."""
        if s.state not in (State.DEPARTING, State.TRANSFERRING):
            return M.STALE
        ctx = await self._ctx(s.chat_id, sd, self._session_leg(s), s=s)
        c = ctx.by_key.get(key) if ctx else None
        if c is None:
            return M.STALE
        if self._departed(ctx, c, now):
            return M.TRAIN_GONE
        s2, _ = apply(s, Ev.RETARGET, now, train_key=key)
        s2 = replace(s2, target_judgment=USER_TARGET)
        self.store.save_session(s2)
        self.store.log_event(s2.id, "pick", {"train": key})
        await self._tick_session(s2, sd, now)
        return None

    def _done(self, s: Session, slots: list[AlertSlot]) -> set[tuple[str, int]]:
        """보냈거나 만료된 슬롯. 정정·되돌리기(quiet_before) 전 시각의 슬롯은 보내지 않고 만료로 돌린다.
        단 하차 2차("내릴 준비")는 빼지 않는다: 늦게 고쳐도 마감 안이면 한 번은 간다(_board가 늦은 탑승에 1차만 건너뛰는 것과 같다)."""
        done = self.store.done_set(s.id, s.version)
        if s.quiet_before is not None:
            for sl in slots:
                if sl.at < s.quiet_before and sl.kind != "alight2" and sl.id not in done:
                    self.store.expire(s.id, s.version, sl.kind, sl.seq)
                    done.add(sl.id)
        return done

    async def _edit(self, s: Session, text: str, buttons) -> None:
        try:
            await self.msgr.edit(s.chat_id, s.countdown_msg_id, text, buttons)  # type: ignore[arg-type]
        except (SendFailed, SendUnknown):
            log.info("edit skipped", extra={"session": s.id})

    # ------------------------------------------------------------------ 탑승·하차
    async def _board(self, s: Session, ctx: Ctx, c: Candidate, now: int, mode: str) -> Session:
        s2, changed = apply(s, Ev.AUTO_BOARD if mode == "auto" else Ev.BOARD, now, train_key=c.key)
        if not changed:
            return s
        s2 = replace(s2, earlier_key=None)
        self.store.save_session(s2)
        eta, slots, d, basis = self._alight_plan(ctx, c, now)
        note = None
        lr2 = ctx.route.get("leg2")
        if s2.leg == 0 and lr2:
            note = (M.line_label(lr2["line"]), lr2["stations"][-1]["name"], await self._leg2_eta(s2, ctx.sdate, c.alight_arr + d, now))
        # 탑승 처리 때 이미 1차 알림 시각이면(늦은 탑승) 1차는 건너뛴다. 탑승 답장이 도착 예정을 알려 준다
        if slots[0].kind == "alight1" and slots[0].at <= now:
            self.store.expire(s2.id, s2.version, "alight1", 1)
            slots = slots[1:]
        text = M.boarded(
            mode, self._board_exp(ctx, c, now), c.train_no, ctx.names[ctx.path[-1]], eta, max(slots[0].at, now), basis, d, transfer=note,
        )
        await self._send(s2, "boarded", 1, text, M.boarded_buttons(s2.id, s2.version, trip=s2.kind == "trip"))
        self.store.log_event(s2.id, "boarded", {"mode": mode, "train": c.key})
        return s2

    # ------------------------------------------------------------------ 환승
    def _leg2_pick(self, ctx: Ctx, ready: int, now: int, skip: str | None = None) -> Candidate | None:
        """환승 승강장에 닿는 시각(ready) 뒤에 떠나는 첫 열차. skip(사용자가 [아직 안 탔어요]로 푼 열차)이 이미 떠났으면 건너뛴다.
        다른 떠난 열차는 건너뛰지 않는다: 봇이 환승 무렵 꺼졌다 살아나면 그 열차가 실제로 탄 열차다."""
        return next(
            (c for c in ctx.cands if self._dep_exp(ctx, c, now) >= ready and not (c.key == skip and self._departed(ctx, c, now))),
            None,
        )

    async def _leg2_eta(self, s: Session, sd: date, arrive_at: int, now: int) -> int | None:
        ctx2 = await self._ctx(s.chat_id, sd, 1, s=s)
        if ctx2 is None:
            return None
        c2 = self._leg2_pick(ctx2, arrive_at + ctx2.leg["transfer_s"], now)
        return alight_eta(c2.alight_arr + self._delay(ctx2, c2, now)[0]) if c2 else None

    def _transfer_view(self, s: Session, ctx: Ctx, held: Candidate, now: int) -> tuple[str, list]:
        """환승 안내(12/17): 첫 열차 목록과 같은 모양. 하차 시각부터 안 떠난 열차 3대(자동 열차가 밖이면 한 줄 더).
        환승 시간 뒤에 떠나면 🚶 걸어서, 그 전이면 🏃 뛰면. 환승 시간이 지나면(승강장에 닿았을 시각) 라벨을 뗀다."""
        lr, st = ctx.leg, ctx.leg["stations"]
        alight = s.xfer_at if s.xfer_at is not None else now
        ready = alight + lr["transfer_s"]
        head = (st[0]["name"], M.line_label(lr["line"]), st[1]["name"])
        dest, dest_eta = st[-1]["name"], alight_eta(held.alight_arr + self._delay(ctx, held, now)[0])
        ups = sorted(
            (
                c for c in ctx.cands
                if not self._departed(ctx, c, now)
                # 출발 예정이 이미 지난 열차는 뺀다(실시간이 없으면 환승이 하차 ETA 뒤에 잡혀, 떠났을 열차가 🏃 첫 줄이 된다)
                and (c.key == held.key or (self._dep_exp(ctx, c, now) >= max(alight, now) and self._board_exp(ctx, c, now) <= now + 3600))
            ),
            key=lambda c: self._board_exp(ctx, c, now),
        )
        if s.target_judgment == USER_TARGET:
            nexts = [self._board_exp(ctx, c, now) for c in ups if c.board_dep > held.board_dep][:2]
            text = M.transfer_picked(*head, self._board_exp(ctx, held, now), nexts, dest, dest_eta)
            return text, M.picked_buttons(s.id, s.version, trip=s.kind == "trip")
        shown = ups[:3]
        if held not in shown:
            shown.append(held)  # 자동 열차가 3대 밖이면 한 줄 더
        labels = now < ready and s.kind != "trip"  # 일회용은 처음부터 라벨이 없다(12/21)
        rows = [
            M.DepartRow(
                self._board_exp(ctx, c, now), self._delay(ctx, c, now)[0],
                ("walk" if self._dep_exp(ctx, c, now) >= ready else "run") if labels else None, c.key == held.key, c.key,
            )
            for c in shown
        ]
        return M.transfer_list(*head, rows, dest, dest_eta), M.depart_buttons(s.id, s.version, rows, trip=s.kind == "trip")

    async def _tick_transferring(self, s: Session, ctx: Ctx, now: int) -> None:
        lr = ctx.leg
        held = ctx.by_key.get(s.target_key) if s.target_key else None
        if held and self._departed(ctx, held, now):
            await self._board(s, ctx, held, now, "auto")
            return
        pick = self._leg2_pick(ctx, (s.xfer_at if s.xfer_at is not None else now) + lr["transfer_s"], now, skip=s.unboarded_key)
        # 사용자가 고른 열차(정정: target_judgment "user"), 더 늦은 열차, 이미 승강장에 들어온 목표는 유지한다
        keep = held is not None and (
            s.target_judgment == USER_TARGET or pick is None or held.board_dep >= pick.board_dep or now >= self._board_exp(ctx, held, now)
        )
        target = held if keep else pick
        if target is None:
            await self._send(s, "notrain", 1, M.NO_TRAIN, M.countdown_buttons(s.id, s.version, trip=s.kind == "trip"))
            return
        text, buttons = self._transfer_view(s, ctx, target, now)
        # 봇이 목표를 바꾸면 새 메시지(알림이 울리게). 사용자가 고르거나 [다른 열차]로 비운 뒤에는 같은 메시지를 고쳐 쓴다
        if (s.target_key is not None and target.key != s.target_key) or (s.countdown_msg_id is None and s.judge_seq < 3):
            seq = s.judge_seq + 1
            mid = await self._send(s, "xfer", seq, text, buttons)
            s = replace(s, judge_seq=seq, countdown_msg_id=mid or s.countdown_msg_id)
            ctx.last_text = text
        elif text != ctx.last_text and s.countdown_msg_id:
            await self._edit(s, text, buttons)
            ctx.last_text = text
        self.store.save_session(replace(s, target_key=target.key))

    def _alight_plan(self, ctx: Ctx, c: Candidate, now: int) -> tuple[int, list[AlertSlot], int, str]:
        """탄 열차의 (하차 ETA, 하차 알림 슬롯, 지연, 근거). 슬롯은 경로 역마다 예상 도착(시간표 + 지연)에서,
        열차가 예상보다 먼저 닿은 것이 실시간으로 보이면 그 역 슬롯을 지금으로 당긴다."""
        d, basis = self._delay(ctx, c, now)
        eta = alight_eta(c.alight_arr + d)
        arrs = []
        for cd in ctx.path:
            st = stop_for(ctx.schedules.get(cd, []), c.train_no, c.board_dep)
            t = (st.arr if st.arr is not None else st.dep) if st else None
            arrs.append(t + d if t else 0)
        obs = ctx.model.last_seen(c.train_no)
        fresh = obs is not None and obs.statn_cd in ctx.path and now - obs.at <= 180
        reached = reached_index(ctx.path, obs.statn_cd, obs.status) if fresh else -1  # type: ignore[union-attr]
        return eta, alight_slots(arrs, eta, reached, now), d, basis

    async def _tick_riding(self, s: Session, ctx: Ctx, now: int) -> None:
        c = ctx.by_key.get(s.train_key or "")
        if c is None:
            return
        eta, slots, d, basis = self._alight_plan(ctx, c, now)
        xfer_line = M.line_label(ctx.route["leg2"]["line"]) if s.leg == 0 and ctx.route.get("leg2") else None
        if ctx.model.arrived(c.train_no, ctx.path[-1]) or now > eta + 60:
            done = self.store.done_set(s.id, s.version)
            for sl in slots:
                if sl.id not in done:
                    self.store.expire(s.id, s.version, sl.kind, sl.seq)
            if xfer_line:
                await self._start_transfer(s, ctx, c, min(now, c.alight_arr + d), now)
                return
            s2, _ = apply(s, Ev.ARRIVE, now)
            self.store.save_session(s2)
            await self._send(s2, "end", 1, M.END)
            return
        send, expire = due(now, slots, self._done(s, slots))
        for e in expire:
            self.store.expire(s.id, s.version, e.kind, e.seq)
        if not send:
            return
        alight = ctx.names[ctx.path[-1]]
        if send.kind == "alight1":
            text = M.alight1(alight, ctx.names[ctx.path[-3]], eta, basis, d, transfer=xfer_line)
        else:
            text = M.alight2(alight, transfer=xfer_line)
        await self._send(s, send.kind, send.seq, text, None, resend_unknown=True)
        if send.kind != "alight2":
            return
        if xfer_line and self.store.status(s.id, s.version, "alight2", 1) in ("sent", "unknown"):
            # 12/22: 환승 목록은 '갈아탈 준비' 알림과 함께 바로 보낸다. 환승역에 닿은 뒤에 보내면 2분쯤 늦다.
            # 환승역 도착은 지금 본 예상 시각(시간표 + 지연)으로 둔다. 보내지 못했으면 예전처럼 도착 때 넘어간다
            await self._start_transfer(s, ctx, c, c.alight_arr + d, now, follow=True)
        elif s.state is State.RIDING:
            s2, _ = apply(s, Ev.ALIGHT_PHASE, now)
            self.store.save_session(s2)

    async def _start_transfer(self, s: Session, ctx: Ctx, c: Candidate, xfer_at: int, now: int, follow: bool = False) -> None:
        """1구간 열차(c)에서 환승 단계로. xfer_at = 환승역에 내리는(내릴) 시각. 바로 환승 목록을 보낸다.
        follow: 아직 환승역에 닿지 않았다(xfer_at이 예상). 닿을 때까지 c를 따라가 xfer_at을 고친다(_follow_xfer)."""
        s2, _ = apply(s, Ev.TRANSFER, xfer_at, train_key=c.key if follow else None)
        self.store.save_session(s2)
        self.store.log_event(s2.id, "transfer", {"from": c.key})
        ctx2 = await self._ctx(s2.chat_id, ctx.sdate, 1, s=s2)
        if ctx2 is not None:
            await self._maybe_poll(s2, ctx2, now)
            await self._tick_transferring(s2, ctx2, now)

    async def _follow_xfer(self, s: Session, sd: date, now: int) -> Session:
        """12/23: 환승 목록을 '갈아탈 준비'와 함께 먼저 보낸 뒤에도 1구간 열차가 환승역에 닿을 때까지 따라가
        환승역 도착(xfer_at)을 실시간 지연으로 고친다. 🚶/🏃와 자동 열차는 _tick_transferring이 이 값으로 다시 고른다.
        닿은 것이 보이거나 예상 도착이 지나면(예전에 도착 때 환승으로 넘어가던 기준) 그 시각으로 정하고 그만 따라간다."""
        ctx = await self._ctx(s.chat_id, sd, 0, s=s)
        c = ctx.by_key.get(s.xfer_train or "") if ctx is not None else None
        if ctx is None or c is None:
            s2 = replace(s, xfer_train=None)
        else:
            await self._maybe_poll(s, ctx, now)
            at = c.alight_arr + self._delay(ctx, c, now)[0]
            if ctx.model.arrived(c.train_no, ctx.path[-1]) or now > alight_eta(at) + 60:
                s2 = replace(s, xfer_at=min(now, at), xfer_train=None)
            else:
                s2 = replace(s, xfer_at=at)
        if s2 != s:
            self.store.save_session(s2)
        return s2

    async def _tap_board(self, s: Session, sd: date, now: int) -> str | None:
        if s.state in (State.RIDING, State.ALIGHTING):
            s2, _ = apply(s, Ev.BOARD, now)
            self.store.save_session(s2)
            return "확인했어요"
        ctx = await self._ctx(s.chat_id, sd, self._session_leg(s), s=s)
        if ctx is None:
            await self.msgr.send(s.chat_id, "열차 정보를 아직 못 받았어요. 잠시 뒤 다시 눌러 주세요.")
            return None
        # 12/15: 어디서 [나가요]를 눌렀는지 모르므로 '나간 시각 + 뛰는 시간' 전 열차도 후보다(역 근처에서 누르고 바로 탈 수 있다)
        board_cd = ctx.path[0]
        reachable = list(ctx.cands)
        pick = None
        # 1) 승차역에 도착 상태로 관측된 열차
        for c in reachable:
            o = ctx.model.last_seen(c.train_no)
            if o and o.statn_cd == board_cd and o.status == 1 and now - o.at <= 120:
                pick = c
                break
        # 2) 지금 승강장에 있을 열차(도착 1분 전 ~ 출발 90초 뒤). 뛰어서 탄 이른 열차가 여기 잡힌다
        if pick is None:
            at_platform = [c for c in reachable if self._board_exp(ctx, c, now) - 60 <= now <= self._dep_exp(ctx, c, now) + 90]
            pick = max(at_platform, key=lambda c: c.board_dep) if at_platform else None
        # 3) 목표 열차(승강장에 왔고, 아직 안 떠났거나 떠난 지 3분 안). 아직 오지 않은 열차는 탈 수 없다
        held = ctx.by_key.get(s.target_key) if s.target_key else None
        if (
            pick is None and held and now >= self._board_exp(ctx, held, now) - 60
            and (not self._departed(ctx, held, now) or now - self._dep_exp(ctx, held, now) <= 180)
        ):
            pick = held
        # 4) 3분 안에 떠난 열차 중 가장 최근, 5) 다음에 올 열차
        if pick is None:
            gone = [
                c for c in reachable
                if self._dep_exp(ctx, c, now) <= now and self._departed(ctx, c, now) and now - self._dep_exp(ctx, c, now) <= TAP_LOOKBACK_S
            ]
            pick = max(gone, key=lambda c: c.board_dep) if gone else None
        if pick is None:
            pick = next((c for c in reachable if self._board_exp(ctx, c, now) >= now - 120), None)
        if pick is None:
            return "탈 수 있는 열차를 찾지 못했어요"
        s2 = await self._board(s, ctx, pick, now, "tap")
        if s2 is not s:
            await self._ask(s2, ctx, self._plausible(ctx, s, now) + [pick], now)
        return None

    # ------------------------------------------------------------------ 일회용 경로 안내 (12/21)
    def _other_live(self, chat: int, sd: date, s: Session) -> bool:
        """s 말고 진행 중인 안내(출근 또는 일회용)가 있는지."""
        c, t = self.store.get_session(chat, str(sd)), self.store.live_trip(chat, str(sd))
        return any(x is not None and x.id != s.id and x.state in LIVE for x in (c, t))

    def _busy(self, chat: int, sd: date) -> bool:
        """진행 중인 안내가 있는지: 출근이 출발·탑승·하차·환승 중이거나 일회용이 진행 중."""
        c = self.store.get_session(chat, str(sd))
        return (c is not None and c.state in LIVE) or self.store.live_trip(chat, str(sd)) is not None

    async def start_trip(self, chat: int, origin: str, dest: str, via: str | None = None) -> ChangeResult:
        """일회용 경로 안내를 지금 시작한다(봇 문장·Hermes 도구 commute_trip 공통). 등록 경로·출근 알림은 건드리지 않는다.
        출발 목록·환승역 버튼은 엔진이 보내고, 실패 문구는 보내지 않고 돌려준다(부른 쪽이 전한다)."""
        async with self._lock(chat):
            if not self._ok(chat) or self.store.get_route(chat) is None:
                return ChangeResult(False, M.NO_ROUTE)
            sd, _ = self._now()
            if self._busy(chat, sd):
                return ChangeResult(False, M.TRIP_BUSY)
            try:
                plan = await self.trips.plan(origin, dest, via)
            except SeoulUnavailable:
                return ChangeResult(False, M.TRIP_LOOKUP_FAILED)
            if plan.error:
                return ChangeResult(False, plan.error)
            if len(plan.options) > 1:
                self.store.kv_set(f"trip_ask:{chat}", json.dumps(
                    {"at": self.clock.now().isoformat(), "origin": plan.origin, "dest": plan.dest, "options": plan.options},
                    ensure_ascii=False,
                ))
                await self._say(chat, *M.trip_ask(plan.origin, plan.dest, plan.options))
                return ChangeResult(True, M.TRIP_ASKED)
            return await self._trip_go(chat, plan.options[0])

    async def _trip_go(self, chat: int, option: dict) -> ChangeResult:
        """chat 잠금을 잡은 채로 부른다. 경로를 확정하고 일회용 세션을 출발 상태로 만들어 바로 한 번 돌린다."""
        try:
            route = await self.trips.route(option)
        except SeoulUnavailable:
            return ChangeResult(False, M.TRIP_LOOKUP_FAILED)
        if isinstance(route, str):
            return ChangeResult(False, route)
        sd, now = self._now()
        if self._busy(chat, sd):
            return ChangeResult(False, M.TRIP_BUSY)
        c = self.store.get_session(chat, str(sd))
        # 출근 알림을 받은 날만 쉰 날로 둬서 다시 묻지 않게. 오늘만 출발 시각을 바꾼 PINGED(알림 전)는 그대로 두고
        # 일회용이 끝난 뒤 minute_check가 알림을 보낸다(최종 리뷰)
        if c is not None and c.state is State.PINGED and self.store.status(c.id, c.version, "ping", 1) in ("sent", "unknown"):
            c2, _ = apply(c, Ev.SKIP, now)
            self.store.save_session(c2)
            self.store.log_event(c.id, "change", {"action": "skip", "by": "trip"})
        t = self.store.create_trip(chat, str(sd), route, now)
        origin, dest, xfer = self._trip_names(route)
        self.store.log_event(t.id, "trip_start", {"from": origin, "to": dest, "via": xfer[0] if xfer else None})
        await self._tick_session(t, sd, now)
        return ChangeResult(True, M.trip_started(origin, dest))

    async def _trip_pick(self, chat: int, v: str) -> str | None:
        """환승역 버튼([약수 · 3호선] … [그만]). 10분이 지났으면 다시 보내 달라고 한다."""
        key = f"trip_ask:{chat}"
        raw = self.store.kv_get(key)
        try:
            ask = json.loads(raw) if raw else None
            asked = datetime.fromisoformat(ask["at"]) if ask else None
        except (ValueError, KeyError, TypeError):
            ask = asked = None
        if ask is None or asked is None or (self.clock.now() - asked).total_seconds() > TRIP_ASK_S:
            self.store.kv_del(key)
            return M.TRIP_ASK_EXPIRED
        if v == "x":
            self.store.kv_del(key)
            await self._say(chat, M.TRIP_ASK_CANCELLED)
            return None
        options = ask.get("options") or []
        if not (v.isdigit() and int(v) < len(options)):
            return M.STALE
        self.store.kv_del(key)
        async with self._lock(chat):
            r = await self._trip_go(chat, options[int(v)])
        if not r.ok:
            await self._say(chat, r.text)
        return None

    # ------------------------------------------------------------------ 정정 (버튼·Hermes 공통)
    def _choices(self, ctx: Ctx, now: int) -> list[TrainChoice]:
        """방금 떠난 열차(최대 2대) + 승강장 열차 + 다음에 올 열차 1대. 승차 시각 순, 최대 4대(오래된 것부터 뺀다)."""
        gone, here, coming = [], [], []
        for c in sorted(ctx.cands, key=lambda c: c.board_dep):
            st = self._train_status(ctx, c, now)
            if st == "platform":
                here.append(c)
            elif st == "coming":
                coming.append(c)
                break
            elif self._departed(ctx, c, now) and now - self._dep_exp(ctx, c, now) <= CHOICE_DEPARTED_S:
                gone.append(c)
        return [self._choice(ctx, c, now) for c in (gone[-2:] + here + coming)[-CHOICE_MAX:]]

    async def train_choices(self, chat: int) -> list[TrainChoice]:
        sd, now = self._now()
        s = self._current(chat, sd)
        ctx = await self._ctx(chat, sd, self._session_leg(s) if s else 0, s=s)
        return self._choices(ctx, now) if ctx else []

    def _resolve(self, ctx: Ctx, s: Session, train: str | None, now: int) -> Candidate | None:
        """후보 key, "prev"/"next"(지금 열차의 앞/뒤), "H:MM"(그 분에 오는 열차)를 후보 열차로 푼다."""
        t = (train or "").strip()
        if not t:
            return None
        if t in ctx.by_key:
            return ctx.by_key[t]
        cands = sorted(ctx.cands, key=lambda c: c.board_dep)
        if t in ("prev", "next"):
            cur = ctx.by_key.get((s.train_key if s.state in RIDE else s.target_key) or "")
            if cur is None:
                if t == "next":
                    return next((c for c in cands if not self._departed(ctx, c, now)), None)
                gone = [c for c in cands if self._departed(ctx, c, now)]
                return gone[-1] if gone else None
            j = cands.index(cur) + (-1 if t == "prev" else 1)
            return cands[j] if 0 <= j < len(cands) else None
        minute = _parse_hhmm(t)
        if minute is None:
            return None

        def gap(c: Candidate) -> tuple[int, int]:
            tt = c.board_arr if c.board_arr is not None else c.board_dep
            return _minute_gap(self._board_exp(ctx, c, now), minute), _minute_gap(tt, minute)

        best = min(cands, key=gap, default=None)
        return best if best is not None and min(gap(best)) <= TIME_MATCH_S else None

    async def change(
        self, chat: int, action: str, train: str | None = None, time: str | None = None, value: str | None = None,
    ) -> ChangeResult:
        """출발·탄 열차·목표 열차·아직 안 탔음·출발 시각·그만·쉼·되돌리기와 등록 설정(평소 출발 시각·출근 요일·걷는 시간·환승 시간).
        버튼과 Hermes 도구가 부른다. 정정 규칙은 여기 한 곳에 둔다."""
        async with self._lock(chat):
            return await self._change(chat, action, train, time, value)

    async def _change(
        self, chat: int, action: str, train: str | None = None, time: str | None = None, value: str | None = None,
        sess: Session | None = None,
    ) -> ChangeResult:
        """chat 잠금을 잡은 채로 부른다. sess: 버튼이 들고 온 세션(없으면 그날 세션). 옛 출근 버튼이 일회용 안내를 고치지 않게 한다."""
        if action not in CHANGE_ACTIONS:
            return ChangeResult(False, M.UNKNOWN_ACTION)
        if not self._ok(chat) or self.store.get_route(chat) is None:
            return ChangeResult(False, M.NO_ROUTE)
        sd, now = self._now()
        commute = self.store.get_session(chat, str(sd))
        s = sess if sess is not None else self._current(chat, sd)
        if action == "go":
            if self.store.live_trip(chat, str(sd)) is not None:
                return ChangeResult(False, M.TRIP_BUSY)
            return await self._change_go(chat, commute, sd, now, time)
        if action == "depart_time":
            return await self._change_depart(chat, commute, sd, now, time)
        if action == "usual_depart":
            return await self._change_usual(chat, commute, sd, now, time)
        if action == "brief":
            off = {"on": False, "off": True}.get((value or "").strip().lower())
            if off is None:
                return ChangeResult(False, M.WHICH_BRIEF)
            return ChangeResult(True, await self._set_brief(chat, off))
        if action in SETTING_ACTIONS:
            return await self._change_setting(chat, action, (value or "").strip())
        if action == "skip":  # 출근 알림의 [오늘 쉼]: 늘 출근 세션
            s = commute or self.store.get_or_create_session(chat, str(sd))
            s2, ok = apply(s, Ev.SKIP, now)
            return await self._commit(s, s2, sd, now, action, M.SKIPPED) if ok else ChangeResult(False, M.cant_change(s.state.value))
        if s is None:
            return ChangeResult(False, M.NO_SESSION)
        if s.state is State.DONE:
            return ChangeResult(False, M.ALREADY_DONE)
        if action == "undo":
            if not s.undo:
                return ChangeResult(False, M.NOTHING_TO_UNDO)
            s2 = replace(restore(s, s.undo), quiet_before=now)
            self.store.save_session(s2)
            self.store.copy_done(s2.id, json.loads(s.undo)["version"], s2.version)  # 돌아간 상태에서 이미 보낸 알림은 다시 보내지 않는다
            self.store.log_event(s2.id, "change", {"action": "undo"})
            await self._say(chat, M.UNDONE)
            if s2.state in LIVE:
                await self._tick_session(s2, sd, now)
            return ChangeResult(True, M.UNDONE)
        if action in ("stop", "not_boarded"):
            s2, ok = apply(s, Ev.CANCEL if action == "stop" else Ev.UNBOARD, now)
            if not ok:
                return ChangeResult(False, M.cant_change(s.state.value))
            stopped = M.TRIP_STOPPED if s.kind == "trip" else M.CANCELLED
            return await self._commit(s, s2, sd, now, action, stopped if action == "stop" else M.UNBOARDED)
        ctx = await self._ctx(chat, sd, self._session_leg(s), s=s)
        if ctx is None:
            return ChangeResult(False, M.TRAIN_INFO_PENDING)
        c = self._resolve(ctx, s, train, now)
        if c is None:
            return ChangeResult(False, M.WHICH_TRAIN, tuple(self._choices(ctx, now)))
        board_at = self._board_exp(ctx, c, now)
        if action == "target":
            if s.state not in (State.DEPARTING, State.TRANSFERRING):
                return ChangeResult(False, M.cant_change(s.state.value))
            if self._departed(ctx, c, now):
                return ChangeResult(False, M.TRAIN_GONE, tuple(self._choices(ctx, now)))
            s2, _ = apply(s, Ev.RETARGET, now, train_key=c.key)
            s2 = replace(s2, target_judgment=USER_TARGET)  # 걷는 시간으로 거절하지 않는다(역 근처일 수 있다, 12/15)
            return await self._commit(s, s2, sd, now, action, M.changed_target(board_at), train=c.key)
        if s.state in RIDE and c.key == s.train_key:
            text = M.same_train(board_at)
            await self._say(chat, text)
            return ChangeResult(True, text)
        s2, ok = apply(s, Ev.NEXT_BOARDED if s.state in RIDE else Ev.BOARD, now, train_key=c.key)
        if not ok:
            return ChangeResult(False, M.cant_change(s.state.value))
        s2 = replace(s2, earlier_key=None)
        eta = alight_eta(c.alight_arr + self._delay(ctx, c, now)[0])
        text = M.changed_train(board_at, ctx.names[ctx.path[-1]], eta)
        return await self._commit(s, s2, sd, now, action, text, train=c.key, other=True)

    async def _change_depart(self, chat: int, s: Session | None, sd: date, now: int, time: str | None) -> ChangeResult:
        """오늘만 출발 시각을 바꾼다([나가요] 전). 버전을 올려 출근 알림·재질문·만료를 새 시각으로 다시 계산하게 한다."""
        if not self._commute_day(self.store.get_route(chat) or {}, sd):
            return ChangeResult(False, M.NOT_COMMUTE_DAY)
        if s is not None and s.state is State.DONE:
            return ChangeResult(False, M.ALREADY_DONE)
        if s is not None and s.state in LIVE:
            return ChangeResult(False, M.ALREADY_LEFT)
        if s is not None and s.state not in (State.PINGED, State.SKIPPED, State.EXPIRED):
            return ChangeResult(False, M.cant_change(s.state.value))
        dep = _parse_hhmm((time or "").strip())
        if dep is None:
            return ChangeResult(False, M.WHICH_TIME)
        if dep + 1800 < now:
            return ChangeResult(False, M.TIME_PASSED)
        s = s or self.store.get_or_create_session(chat, str(sd))
        s2 = replace(s, state=State.PINGED, depart_at=dep, version=s.version + 1)
        return await self._commit(s, s2, sd, now, "depart_time", M.changed_depart(dep, dep - self.cfg.ping_lead_s, now))

    async def _change_go(self, chat: int, s: Session | None, sd: date, now: int, time: str | None) -> ChangeResult:
        """[나가요]와 같다. time은 집을 나선 시각(없으면 지금). 그 시각부터 걸었다고 보고 탈 열차를 고른다.
        GO_AHEAD_S보다 뒤 시각이면 "그때 나간다"는 뜻이라 오늘 출발 시각 바꾸기로 넘긴다."""
        left = now
        if time:
            left = _parse_hhmm(time.strip())
            if left is None:
                return ChangeResult(False, M.WHICH_TIME)
            if left > now + GO_AHEAD_S:
                return await self._change_depart(chat, s, sd, now, time)
            if left < now - GO_BACK_MAX_S:
                return ChangeResult(False, M.GO_TOO_OLD)
            left = min(left, now)
        if s is not None and s.state is State.DONE:
            return ChangeResult(False, M.ALREADY_DONE)
        if s is not None and s.state in LIVE:
            return ChangeResult(False, M.ALREADY_LEFT)
        s = s or self.store.get_or_create_session(chat, str(sd))
        s2, ok = apply(s, Ev.GO, left)
        if not ok:
            return ChangeResult(False, M.cant_change(s.state.value))
        return await self._commit(s, s2, sd, now, "go", M.went(left))

    async def _change_usual(self, chat: int, s: Session | None, sd: date, now: int, time: str | None) -> ChangeResult:
        """평소(매 출근일) 출발 시각을 바꾼다. 오늘 출근 알림이 이미 갔거나 오늘만 바꾼 시각이 있으면 오늘은 그대로 두고
        (재질문·만료가 새 시각으로 갑자기 당겨지지 않게 오늘 세션에 원래 시각을 고정) 다음 출근부터 적용한다."""
        dep = _parse_hhmm((time or "").strip())
        if dep is None or dep >= 24 * 3600:
            return ChangeResult(False, M.WHICH_TIME)
        route = self.store.get_route(chat) or {}
        old = self._depart_s(route)
        today = self._commute_day(route, sd) and (
            s is None or (s.state is State.PINGED and s.depart_at is None and self.store.status(s.id, s.version, "ping", 1) is None)
        )
        if s is not None and s.depart_at is None and not today:
            self.store.save_session(replace(s, depart_at=old))
        self.store.save_route(chat, {**route, "depart_time": hhmm(dep)})
        self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}  # 열차 정보 캐시가 경로를 들고 있다
        self.store.log_event(s.id if s else None, "change", {"action": "usual_depart", "from": hhmm(old), "to": hhmm(dep)})
        text = M.changed_usual(dep, dep - self.cfg.ping_lead_s, today)
        await self._say(chat, text)
        return ChangeResult(True, text)

    async def _change_setting(self, chat: int, action: str, value: str) -> ChangeResult:
        """출근 요일·걷기/뛰기 시간·환승 시간을 바꾼다. 입력 규칙은 /start 등록과 같다. 다음 판단부터 바로 쓰고(출근 중이어도),
        세션 정정이 아니라 [되돌리기]는 없다(다시 바꾸면 된다)."""
        route = self.store.get_route(chat) or {}
        if action == "weekdays":
            days = parse_weekdays(value)
            if days is None:
                return ChangeResult(False, M.WHICH_DAYS)
            new, text = {**route, "weekdays": days}, M.changed_weekdays(_days_ko(route.get("weekdays", [])), _days_ko(days))
        elif action == "walk_time":
            old = (route["walk_s"], route["run_s"])
            walk_run = parse_walk_run(value, old)
            if walk_run is None:
                return ChangeResult(False, M.WHICH_WALK)
            new, text = {**route, "walk_s": walk_run[0], "run_s": walk_run[1]}, M.changed_walk(old, walk_run)
        else:  # transfer_time
            leg2 = route.get("leg2")
            if not leg2:
                return ChangeResult(False, M.NO_TRANSFER)
            sec = parse_minutes(value)
            if sec is None:
                return ChangeResult(False, M.WHICH_TRANSFER)
            new = {**route, "leg2": {**leg2, "transfer_s": sec, "xfer_src": "user"}}  # "user": 공개 데이터로 다시 덮지 않는다
            text = M.changed_transfer(leg2["transfer_s"], sec)
        self.store.save_route(chat, new)
        self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}  # 열차 정보 캐시가 경로를 들고 있다
        sd, _ = self._now()
        s = self.store.get_session(chat, str(sd))
        if action == "walk_time" and s is not None and s.state is State.DEPARTING and s.target_judgment == AUTO_TARGET:
            self.store.save_session(replace(s, target_key=None, target_judgment=None))  # 자동 열차는 새 걷는 시간으로 다시 정한다. 고른 열차는 둔다
        self.store.log_event(None, "change", {"chat": chat, "action": action, "value": value})
        await self._say(chat, text)
        return ChangeResult(True, text)

    async def _commit(
        self, prev: Session, s2: Session, sd: date, now: int, action: str, text: str, train: str | None = None, other: bool = False,
    ) -> ChangeResult:
        """정정을 저장하고(직전 세션은 undo에) 확인 문구 하나를 [되돌리기]와 함께 보낸 뒤 한 번 틱을 돌린다."""
        s2 = replace(s2, undo=snapshot(prev), quiet_before=now)
        self.store.save_session(s2)
        self.store.log_event(s2.id, "change", {"action": action, "train": train})
        buttons = M.undo_buttons(s2.id, s2.version)
        if other:
            buttons = buttons + [[("다른 열차 탔어요", M.cb(s2.id, s2.version, "other"))]]
        await self._say(s2.chat_id, text, buttons)
        if s2.state in LIVE:
            await self._tick_session(s2, sd, now)
        return ChangeResult(True, text)

    async def _say(self, chat: int, text: str, buttons=None) -> None:
        """사용자가 요청한 일의 답. outbox를 쓰지 않는다."""
        try:
            await self.msgr.send(chat, text, buttons)
        except (SendFailed, SendUnknown):
            log.warning("reply failed", extra={"chat": chat})

    # ------------------------------------------------------------------ 사용자 입력
    async def on_text(self, chat: int, text: str, sent_at: datetime | None = None) -> None:
        t = (text or "").strip()
        if not self._ok(chat) and not (t.startswith("/start") and await self._join(chat, t)):
            return
        sd, now = self._now()
        if t == "/leave":
            await self._leave_ask(chat, sd)
            return
        if t.startswith("/start"):
            s = self._current(chat, sd)
            if s and s.state in (State.RIDING, State.ALIGHTING, State.TRANSFERRING):
                await self.msgr.send(chat, "타고 계신 동안은 경로를 다시 등록할 수 없어요.")
                return
            draft = self.onb.start()
            self.store.save_onboarding(chat, draft)
            await self._reply(chat, self.onb.prompt(draft))
            return
        if t in BRIEF_ON_WORDS or t in BRIEF_OFF_WORDS:  # 등록 중에도 받는다
            await self._set_brief(chat, t in BRIEF_OFF_WORDS)
            return
        has_route = self.store.get_route(chat) is not None
        draft = self.store.get_onboarding(chat)
        if draft and self._onboarding_idle(draft):
            self.store.clear_onboarding(chat)  # 방치된 등록은 버리고 평소처럼 처리
            draft = None
        in_onboarding = draft is not None and draft.get("step") not in (None, "done")
        if in_onboarding and not (has_route and t in GO_WORDS | BOARD_WORDS):
            await self._onboarding_input(chat, t)
            return
        if t in GO_WORDS:
            await self._go(chat, sent_at)
        elif t in HOME_WORDS:
            await self._home_ask(chat)
        elif t == M.LOC_CANCEL and self._home_waiting(chat):
            self.store.kv_del(self._home_key(chat))
            await self.msgr.close_keyboard(chat, M.HOME_CANCELLED)
        elif t in BOARD_WORDS:
            if sent_at is not None:
                now = service_seconds(sent_at, sd)
            async with self._lock(chat):
                s = self.store.live_trip(chat, str(sd)) or (
                    self.store.get_or_create_session(chat, str(sd)) if self.store.get_route(chat) else None
                )
                if s is None:
                    await self.msgr.send(chat, M.NO_ROUTE)
                    return
                toast = await self._tap_board(s, sd, now)
            if toast:
                await self.msgr.send(chat, toast)
        elif m := TRIP_RE.match(t):
            r = await self.start_trip(chat, m[1].strip(), m[2].strip())
            if not r.ok:
                await self._say(chat, r.text)
        elif t == "/status" and chat == self.cfg.dev_chat_id:
            await self.msgr.send(chat, self._status(sd))
        elif t == "/cmreset" and chat == self.cfg.dev_chat_id:
            await self.reset_today(chat)
            await self.msgr.send(chat, M.RESET)
        elif t == "/new" and self.member_chat is not None and chat not in self.cfg.allowed:
            self.member_chat.forget(chat)
            await self.msgr.send(chat, M.CHAT_NEW)
        elif self.member_chat is not None and chat not in self.cfg.allowed:
            self._spawn(self._member_answer(chat, t))  # 모델 응답을 기다리는 동안 다른 업데이트를 막지 않는다
        else:
            await self.msgr.send(chat, M.HELP if self.store.get_route(chat) else M.NO_ROUTE)

    async def _set_brief(self, chat: int, off: bool) -> str:
        self.store.set_brief_off(chat, off)
        text = M.BRIEF_OFF if off else M.BRIEF_ON
        await self._say(chat, text)
        return text

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def drain(self) -> None:
        """백그라운드 작업(가입자 대화)이 끝날 때까지 기다린다. 테스트용."""
        while self._bg:
            await asyncio.gather(*list(self._bg), return_exceptions=True)

    async def _member_answer(self, chat: int, text: str) -> None:
        try:
            reply = await self.member_chat.answer(chat, text)
        except Exception as e:
            log.warning("member chat failed", exc_info=True)
            await self._dev("member_chat", f"가입자 대화 실패: {type(e).__name__}: {e}", every_s=3600)
            reply = None
        try:
            await self.msgr.send(chat, reply or M.HELP)
        except (SendFailed, SendUnknown):
            log.warning("member chat reply failed", extra={"chat": chat})

    def claims_text(self, chat: int, text: str) -> bool:
        """이 문장을 엔진이 처리하는지 store만 읽고 판단한다(동기). Hermes 플러그인이 LLM으로 넘길지 정할 때 쓴다.

        on_text가 실제로 무언가를 하는 분기와 같은 결과를 낸다. 허용 목록 사람의 경우 도움말로 답하는 마지막 분기는
        처리하지 않는 것으로 본다(Hermes LLM으로). 가입자는 LLM을 쓰지 않으므로 모든 문장을 엔진이 받는다.
        """
        t = (text or "").strip()
        if not self._ok(chat):
            return t.startswith("/start") and bool(self.cfg.invite_code)  # 가입 시도만. 나머지는 Hermes가 무시한다
        if chat not in self.cfg.allowed:
            return True  # 가입자에게는 AI 대화를 열지 않는다: 엔진이 전부 받고 모르는 말에는 도움말로 답한다
        if t.startswith("/start") or t == "/leave" or t in GO_WORDS or t in BOARD_WORDS or t in HOME_WORDS:
            return True
        if t in BRIEF_ON_WORDS or t in BRIEF_OFF_WORDS:
            return True
        if TRIP_RE.match(t):
            return True
        if t in ("/status", "/cmreset") and chat == self.cfg.dev_chat_id:
            return True
        if t == M.LOC_CANCEL and self._home_waiting(chat):
            return True
        return self._onboarding_step(chat) not in (None, "done")

    # ------------------------------------------------------------------ 초대 링크 가입·탈퇴
    async def _join(self, chat: int, text: str) -> bool:
        """가입 안 된 사람의 /start. 초대 코드가 맞고 자리가 있으면 가입시키고 True."""
        code = self.cfg.invite_code
        given = text.removeprefix("/start").strip()
        if not code or chat <= 0 or not secrets.compare_digest(given.encode(), code.encode()):  # 그룹(음수 chat)은 가입하지 않는다
            await self._dev(f"stranger:{chat}", f"허용 목록 밖에서 /start: chat_id={chat}", every_s=8 * 3600)
            if code:
                await self._stranger_reply(chat, M.INVITE_ONLY)
            return False
        n, cap = self.store.member_count(), self.cfg.max_members
        if n >= cap:
            await self._dev(f"full:{chat}", f"가입 자리가 없어 거절({n}/{cap}): chat_id={chat}", every_s=8 * 3600)
            await self._stranger_reply(chat, M.FULL)
            return False
        self.store.add_member(chat)
        self.store.log_event(None, "member_join", {"chat": chat})
        await self._dev(f"join:{chat}", f"새 가입: chat_id={chat} ({n + 1}/{cap})", every_s=0)
        await self.msgr.send(chat, M.WELCOME)
        return True

    async def _stranger_reply(self, chat: int, text: str) -> None:
        """가입 안 된 사람에게는 10분에 한 번만 답한다(링크가 퍼져도 봇이 시끄럽지 않게)."""
        now = self.clock.now()
        last = self._stranger_at.get(chat)
        if last and (now - last).total_seconds() < STRANGER_REPLY_S:
            return
        self._stranger_at[chat] = now
        await self.msgr.send(chat, text)

    async def _leave_check(self, chat: int, sd: date) -> bool:
        """탈퇴할 수 있는지. 안 되면 이유를 보내고 False."""
        if chat in self.cfg.allowed:
            await self.msgr.send(chat, M.LEAVE_CONFIG)
            return False
        s = self._current(chat, sd)
        if s and s.state in (State.RIDING, State.ALIGHTING, State.TRANSFERRING):
            await self.msgr.send(chat, M.LEAVE_RIDING)
            return False
        return True

    async def _leave_ask(self, chat: int, sd: date) -> None:
        """/leave: 데이터를 지우기 전에 [탈퇴] [취소]로 한 번 묻는다."""
        if not await self._leave_check(chat, sd):
            return
        self._leave_asks[chat] = self.clock.now()
        await self.msgr.send(chat, M.LEAVE_ASK, M.LEAVE_BUTTONS)

    async def _leave_answer(self, chat: int, data: str) -> str | None:
        asked = self._leave_asks.pop(chat, None)
        if asked is None or (self.clock.now() - asked).total_seconds() > LEAVE_ASK_S:
            return M.LEAVE_EXPIRED
        if data == "lv:no":
            await self.msgr.send(chat, M.LEAVE_CANCELLED)
            return None
        sd, _ = self._now()
        await self._leave(chat, sd)
        return None

    async def _leave(self, chat: int, sd: date) -> None:
        if chat in self.cfg.allowed:
            await self.msgr.send(chat, M.LEAVE_CONFIG)
            return
        async with self._lock(chat):
            s = self._current(chat, sd)
            if s and s.state in (State.RIDING, State.ALIGHTING, State.TRANSFERRING):
                await self.msgr.send(chat, M.LEAVE_RIDING)
                return
            self.store.delete_user(chat)
            self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}
            if self.member_chat is not None:
                self.member_chat.forget(chat)
        await self.msgr.send(chat, M.LEFT)
        await self._dev(f"leave:{chat}", f"탈퇴: chat_id={chat} ({self.store.member_count()}/{self.cfg.max_members})", every_s=0)

    def claims_location(self, chat: int) -> bool:
        """이 위치 메시지를 엔진이 기다리는지(등록의 거리 단계, "집 위치" 뒤 30분). 아니면 Hermes(LLM)로 간다."""
        if not self._ok(chat):
            return False
        return self._onboarding_step(chat) in LOC_STEPS or self._home_waiting(chat)

    def _onboarding_step(self, chat: int) -> str | None:
        """진행 중인 등록의 단계. 없거나 방치된 등록이면 None."""
        draft = self.store.get_onboarding(chat)
        if draft is None or self._onboarding_idle(draft):
            return None
        return draft.get("step")

    async def on_location(self, chat: int, lat: float, lon: float) -> None:
        """사용자가 보낸 위치(GPS). 기다리던 위치가 아니면 아무것도 하지 않는다. 좌표는 저장하지 않는다."""
        if not self._ok(chat):
            return
        if self._onboarding_step(chat) in LOC_STEPS:
            await self._onboarding_input(chat, lambda draft: self.onb.location(draft, lat, lon))
        elif self._home_waiting(chat):
            await self._home_location(chat, lat, lon)

    # ------------------------------------------------------------------ 집 위치
    @staticmethod
    def _home_key(chat: int) -> str:
        return f"home_loc:{chat}"

    def _home_waiting(self, chat: int) -> bool:
        raw = self.store.kv_get(self._home_key(chat))
        try:
            asked = datetime.fromisoformat(raw) if raw else None
        except ValueError:
            return False
        return asked is not None and self.clock.now() - asked <= timedelta(seconds=HOME_WAIT_S)

    async def _home_ask(self, chat: int) -> None:
        route = self.store.get_route(chat)
        if route is None:
            await self.msgr.send(chat, M.NO_ROUTE)
            return
        self.store.kv_set(self._home_key(chat), self.clock.now().isoformat())
        await self.msgr.ask_location(chat, M.home_ask(route["stations"][0]["name"]), M.LOC_BUTTON, M.LOC_CANCEL)

    async def _home_location(self, chat: int, lat: float, lon: float) -> None:
        """등록된 경로의 집 → 승차역 거리만 바꾼다. 먼 곳이거나 역 좌표를 못 받으면 위치 버튼을 다시 띄운다."""
        route = self.store.get_route(chat)
        if route is None:
            self.store.kv_del(self._home_key(chat))
            await self.msgr.close_keyboard(chat, M.NO_ROUTE)
            return
        station = route["stations"][0]["name"]
        try:
            measured = await self.onb.measure(route["board_cd"], (lat, lon))
        except SeoulUnavailable:
            await self.msgr.ask_location(chat, M.LOC_UNAVAILABLE, M.LOC_BUTTON, M.LOC_CANCEL)
            return
        if measured is None:
            self.store.kv_del(self._home_key(chat))
            await self.msgr.close_keyboard(chat, M.loc_no_station(station))
            return
        straight, walk_m = measured
        if walk_m > MAX_HOME_M:
            await self.msgr.ask_location(chat, M.loc_far(station, straight), M.LOC_BUTTON, M.LOC_CANCEL)
            return
        new = walk_run_from_distance(walk_m)
        async with self._lock(chat):  # 틱이 같은 경로로 판정하는 중에 바꾸지 않는다
            route = self.store.get_route(chat) or route
            old = (route["walk_s"], route["run_s"])
            self.store.save_route(chat, {**route, "distance_m": walk_m, "walk_s": new[0], "run_s": new[1]})
            self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}  # 열차 정보 캐시가 경로를 들고 있다
        self.store.kv_del(self._home_key(chat))
        self.store.log_event(None, "home_location", {"chat": chat, "distance_m": walk_m})
        await self.msgr.close_keyboard(chat, M.home_saved(station, walk_m, straight, old, new))

    @staticmethod
    def claims_callback(data: str) -> bool:
        """엔진이 만든 버튼 값인지. Hermes 기본 버튼과 섞이지 않게 플러그인이 이 형식만 받는다."""
        d = data or ""
        return d.startswith(("ob|", "tp:")) or d in ("t:yes", "t:no", "lv:yes", "lv:no", "bf:off") or M.parse_cb(d) is not None

    @staticmethod
    def _onboarding_idle(draft: dict) -> bool:
        updated = draft.get("_updated_at")
        if not updated:
            return False
        return datetime.now(timezone.utc) - datetime.fromisoformat(updated) > timedelta(seconds=ONBOARDING_IDLE_S)

    async def _go(self, chat: int, sent_at: datetime | None = None) -> None:
        if not self.store.get_route(chat):
            await self.msgr.send(chat, M.NO_ROUTE)
            return
        sd, now = self._now()
        if sent_at is not None and service_date(sent_at) == sd:
            now = min(now, service_seconds(sent_at, sd))  # 봇이 꺼져 있던 동안 보낸 "나가요"는 보낸 시각 기준
        async with self._lock(chat):
            if self.store.live_trip(chat, str(sd)) is not None:  # 일회용 안내 중에는 출근을 같이 시작하지 않는다
                await self._say(chat, M.TRIP_BUSY)
                return
            s = self.store.get_or_create_session(chat, str(sd))
            s2, changed = apply(s, Ev.GO, now)
            if changed:
                self.store.save_session(s2)
                await self._tick_session(s2, sd, now)

    async def on_callback(self, chat: int, data: str) -> str | None:
        if not self._ok(chat):
            return None
        if data.startswith("ob|"):
            draft = self.store.get_onboarding(chat)
            if draft is None or self._onboarding_idle(draft):
                return "등록은 이미 끝났거나 시간이 지났어요. 다시 하려면 /start"
            await self._onboarding_input(chat, data[3:])
            return None
        if data in ("t:yes", "t:no"):
            await self.msgr.send(chat, M.TEST_YES if data == "t:yes" else M.TEST_NO)
            return None
        if data in ("lv:yes", "lv:no"):
            return await self._leave_answer(chat, data)
        if data == "bf:off":  # 아침 브리핑의 [내일부터 그만 받기]
            self.store.set_brief_off(chat, True)
            return M.BRIEF_OFF_TOAST
        if data.startswith("tp:"):  # 일회용 안내의 환승역 버튼
            return await self._trip_pick(chat, data[3:])
        parsed = M.parse_cb(data)
        if parsed is None:
            return "다시 눌러 주세요"
        sid, ver, action = parsed
        sd, now = self._now()
        async with self._lock(chat):
            s = self.store.get_session_by_id(sid)
            if s is None or s.chat_id != chat or s.date != str(sd):
                return M.STALE
            if (action.startswith(("pk-", "tg-")) or action in VERSIONED_ACTIONS) and ver != s.version:  # 환승·정정 전 버튼은 지난 버튼
                return M.STALE
            if (action in ("go", "board", "undo") or action.startswith("pk-")) and self._other_live(chat, sd, s):
                return M.TRIP_BUSY  # 옛 버튼이 다른 안내와 함께 세션을 되살리지 않게(출근·일회용 중 하나만 진행)
            return await self._action(s, action, sd, now)

    async def _action(self, s: Session, action: str, sd: date, now: int) -> str | None:
        if action == "go":
            s2, changed = apply(s, Ev.GO, now)
            if changed:
                self.store.save_session(s2)
                await self._tick_session(s2, sd, now)
            return None
        if action.startswith("tg-"):
            return await self._pick(s, action[3:], sd, now)
        if action == "repick":
            if s.state not in (State.DEPARTING, State.TRANSFERRING):
                return M.STALE
            self.store.save_session(replace(s, target_key=None, target_judgment=None, undo=None))  # 고르기 전 되돌리기는 무효
            await self._tick_session(self.store.get_session_by_id(s.id), sd, now)  # type: ignore[arg-type]
            return None
        fix = {"skip": ("skip", None), "cancel": ("stop", None), "undo": ("undo", None), "unboard": ("not_boarded", None)}.get(action)
        if action.startswith("pk-"):
            fix = ("boarded", action[3:])
        if fix:
            r = await self._change(s.chat_id, fix[0], fix[1], sess=s)
            return None if r.ok else r.text
        if action == "board":
            return await self._tap_board(s, sd, now)
        if action == "ack":
            s2, changed = apply(s, Ev.ACK, now)
            if changed:
                self.store.save_session(s2)
                self.store.mark_acked(s.id, s.version)
            return "확인했어요"
        ctx = await self._ctx(s.chat_id, sd, self._session_leg(s), s=s)
        if ctx is None:
            return M.TRAIN_INFO_PENDING
        if action == "other":
            choices = self._choices(ctx, now)
            if not choices:
                return "바꿀 열차가 없어요"
            await self._say(s.chat_id, *M.choose(s.id, s.version, choices))
            return None
        if action == "next" and s.state in (State.DEPARTING, State.TRANSFERRING):
            cur = ctx.by_key.get(s.target_key or "")
            if cur is not None:
                later = [c for c in ctx.cands if c.board_dep > cur.board_dep]
            else:  # 목표가 없으면 지금 이후에 떠나는 열차부터(그날 첫 열차로 가지 않게)
                later = [c for c in ctx.cands if self._dep_exp(ctx, c, now) >= now]
            if not later:
                return "다음 열차가 없어요"
            s2, _ = apply(s, Ev.RETARGET, now, train_key=later[0].key)
            s2 = replace(s2, target_judgment=USER_TARGET)
            self.store.save_session(s2)
            await self._tick_session(s2, sd, now)
            return None
        return M.STALE

    async def status_context(self, chat: int) -> str | None:
        """Hermes가 허용 사용자의 메시지마다 붙이는 출근 메이트 메모: 오늘 상태와 GPT의 역할·규칙.
        출근 전에도 붙인다. 봇 알림은 GPT 대화 기록에 없어서 이 메모가 없으면 GPT가 오늘 상황을 지어낸다(12/15).
        오늘 아침 브리핑을 보냈으면 그 내용도 붙인다("우산 챙겨야 해?"에 지어내지 않게)."""
        text = await self._status_context(chat)
        body = self.brief.body_for(chat, self.clock.now().date()) if self.brief is not None else None
        return f"{text}\n{M.context_brief(body)}" if text and body else text

    async def _status_context(self, chat: int) -> str | None:
        sd, now = self._now()
        route = self.store.get_route(chat)
        if route is None:
            return M.context_no_route(now)
        s = self._current(chat, sd)
        if s is None or s.state not in LIVE:
            return M.context_note(now, self._idle_line(route, s, sd))
        ctx = await self._ctx(chat, sd, self._session_leg(s), s=s)
        state_ko = M.STATE_KO.get(s.state.value, s.state.value)
        if s.kind == "trip":
            origin, dest, _ = self._trip_names(s.route or {})
            state_ko = M.trip_state(origin, dest, state_ko)
        if ctx is None:
            return M.status_context(now, state_ko, None, None, "", None, [])
        target = ctx.by_key.get(s.target_key or "") if s.state not in RIDE else None
        train = ctx.by_key.get(s.train_key or "") if s.state in RIDE else None
        eta = alight_eta(train.alight_arr + self._delay(ctx, train, now)[0]) if train else None
        return M.status_context(
            now, state_ko,
            (self._board_exp(ctx, target, now), target.train_no) if target else None,
            (self._board_exp(ctx, train, now), train.train_no) if train else None,
            ctx.names[ctx.path[-1]], eta, self._choices(ctx, now),
            picked=(s.target_judgment == USER_TARGET) if target else None,
        )

    def _idle_line(self, route: dict, s: Session | None, sd: date) -> str:
        """출근 중이 아닐 때 오늘 상태 한 줄."""
        usual = route["depart_time"]
        if s is not None and s.state is not State.PINGED:
            return M.STATE_KO.get(s.state.value, s.state.value)
        if not self._commute_day(route, sd):
            return f"오늘은 출근 요일이 아님 · 평소 출발 {usual}"
        dep = s.depart_at if s is not None and s.depart_at is not None else self._depart_s(route)
        sent = s is not None and self.store.status(s.id, s.version, "ping", 1) in ("sent", "unknown")
        when = f"오늘만 출발 {hhmm(dep)} (평소 {usual})" if s is not None and s.depart_at is not None else f"평소 출발 {usual}"
        return f"시작 전 · 출근 알림 {hhmm(dep - self.cfg.ping_lead_s)} {'보냄' if sent else '예정'} · {when}"

    async def reset_today(self, chat: int) -> None:
        """시험용. 오늘 세션을 지우고 그 chat의 열차 정보 캐시를 버린다. 같은 날 [나가요]부터 다시 할 수 있다."""
        sd, _ = self._now()
        async with self._lock(chat):
            s = self.store.get_session(chat, str(sd))
            if s is not None:
                self.store.delete_session(s.id)
            self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}

    async def _onboarding_input(self, chat: int, inp) -> None:
        """inp: 문장·버튼 값, 또는 draft를 받아 (draft, reply, route)를 돌려주는 함수(위치)."""
        draft = self.store.get_onboarding(chat) or self.onb.start()
        draft.pop("_updated_at", None)
        step = inp if callable(inp) else (lambda d: self.onb.handle(d, inp))
        try:
            draft, reply, route = await step(draft)
        except SeoulUnavailable:
            await self.msgr.send(chat, "역 정보를 불러오지 못했어요. 잠시 뒤 다시 보내 주세요.")
            return
        if route is None:
            self.store.save_onboarding(chat, draft)
            await self._reply(chat, reply)
            return
        if self.store.get_route(chat) is None:  # 처음 등록: 아침 브리핑은 다음 날부터
            self.store.set_registered(chat, self.clock.now().date())
        self.store.save_route(chat, route)
        self.store.clear_onboarding(chat)
        self._ctxs = {k: v for k, v in self._ctxs.items() if k[0] != chat}
        await self._reply(chat, reply)
        await self.msgr.send(chat, *M.TEST_ALERT)

    async def _reply(self, chat: int, reply: Reply) -> None:
        if reply.close_kb:
            await self.msgr.close_keyboard(chat, reply.close_kb)
        if reply.ask_location:
            await self.msgr.ask_location(chat, reply.text, M.LOC_BUTTON, M.LOC_CANCEL)
            return
        buttons = [[(label, f"ob|{data}") for label, data in row] for row in reply.buttons] or None
        await self.msgr.send(chat, reply.text, buttons)

    def _status(self, sd: date) -> str:
        lines = [f"운행일 {sd} · 위치 조회 {self.store.api_count(str(sd))}건"]
        if self.cfg.invite_code:
            lines.append(f"가입 {self.store.member_count()}/{self.cfg.max_members}")
        if self.brief is not None:
            lines.append(self.brief.status_line(self.clock.now().date()))
        for s in self.store.sessions_on(str(sd)):
            kind = " 일회용" if s.kind == "trip" else ""
            lines.append(f"chat {s.chat_id}{kind}: {s.state.value} v{s.version} 목표 {s.target_key} 열차 {s.train_key}")
        for chat, route in self.store.all_routes().items():
            lines.append(f"chat {chat}: 출근 {route['depart_time']} (핑 {route['depart_time']} - 15분), 요일 {route['weekdays']}")
        return "\n".join(lines)
