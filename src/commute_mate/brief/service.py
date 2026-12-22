"""아침 브리핑 발송. 엔진이 minute_check마다 받을 사람(BriefTarget)을 넘기면 시각에 맞춰 준비·발송한다.

  06:45~   준비(백그라운드 태스크): RSS → GPT 요약(하루 한 번), 출발역마다 날씨. 결과는 kv(brief:<날짜>:...)에 둔다.
           실패한 부분은 5분마다 다시(07:10까지). minute()는 준비를 기다리지 않는다(출근 알림을 막지 않는다).
  07:00~   준비가 끝났으면 보낸다. 07:10이 지나면 있는 것으로 보낸다(없는 부분은 실패 문구, 뉴스는 헤드라인 그대로).
  09:00~   그날은 보내지 않는다.

중복은 daily_outbox로 막는다(outbox와 같은 규칙: SendFailed는 다음 분에 다시, SendUnknown은 다시 보내지 않음).
시각은 KST 달력 기준(운행일 아님).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Awaitable, Callable

from commute_mate.brief.compose import OFF_BUTTON, compose_brief
from commute_mate.brief.news import News, NewsSource, NewsUnavailable, Titles, fallback, summarize
from commute_mate.brief.weather import Forecast, WeatherSource, WeatherUnavailable
from commute_mate.messenger.base import SendBlocked, SendFailed, SendUnknown

log = logging.getLogger(__name__)

PREP_AT_S = 6 * 3600 + 45 * 60
SEND_AT_S = 7 * 3600
FALLBACK_AT_S = 7 * 3600 + 10 * 60
CUTOFF_S = 9 * 3600
RETRY_S = 300
PREP_TIMEOUT_S = 90  # 준비 한 부분(뉴스, 역 하나의 날씨)의 마감. 멈춘 GPT가 하루를 통째로 막지 않게
KIND = "brief"
NO_COORDS = "null"


@dataclass(frozen=True)
class BriefTarget:
    chat: int
    board_cd: str  # 1구간 승차역 코드(날씨 기준)
    station: str  # 승차역 이름
    depart_s: int | None  # 평소 출발 시각(0시부터 초). None이면 오늘은 출근일이 아님


class MorningBrief:
    def __init__(
        self,
        store,
        msgr,
        clock,
        coords: Callable[[str], Awaitable[tuple[float, float] | None]],
        weather: WeatherSource,
        news: NewsSource,
        complete: Callable[[list[dict]], Awaitable[str]] | None = None,
        dev: Callable[[str, str], Awaitable[None]] | None = None,
        blocked: Callable[[int], bool] | None = None,
    ):
        self.store = store
        self.msgr = msgr
        self.clock = clock
        self.coords = coords
        self.weather = weather
        self.news = news
        self.complete = complete  # Hermes 플러그인이 ctx.llm으로 붙인다. 없으면 헤드라인 그대로
        self.dev = dev
        self.blocked = blocked  # 엔진의 note_blocked: 봇을 차단한 가입자면 탈퇴 처리를 맡고 True
        self._task: asyncio.Task | None = None
        self._day: date | None = None
        self._attempt_at: int | None = None  # 오늘 마지막 준비 시작 시각(초)
        self._attempts_done = 0
        self._alerted = False

    # ------------------------------------------------------------------ 시각
    def _today(self) -> tuple[date, int]:
        now = self.clock.now()
        return now.date(), now.hour * 3600 + now.minute * 60 + now.second

    @staticmethod
    def _key(day: date, part: str) -> str:
        return f"brief:{day}:{part}"

    # ------------------------------------------------------------------ 주기
    async def minute(self, targets: list[BriefTarget]) -> None:
        day, t = self._today()
        if t < PREP_AT_S or t >= CUTOFF_S:
            return
        if self._day != day:
            if self._task is not None and not self._task.done():
                self._task.cancel()  # 어제 준비가 아직 돌면 버린다
            self._day, self._attempt_at, self._attempts_done, self._alerted = day, None, 0, False
            self.store.kv_prune("brief:", f"brief:{day}:")
        if not targets:
            return
        running = self._task is not None and not self._task.done()
        ready = self._ready(day, targets)
        if not running and not ready and (
            self._attempt_at is None or (t < FALLBACK_AT_S and t - self._attempt_at >= RETRY_S)
        ):
            self._attempt_at = t
            self._task = asyncio.create_task(self._prepare(day, targets), name="commute_mate_brief_prep")
            running = True
        if t >= SEND_AT_S and (ready or (t >= FALLBACK_AT_S and self._attempts_done >= 1 and not running)):
            await self._send_all(day, t, targets)

    async def wait_prep(self) -> None:
        if self._task is not None:
            await self._task

    # ------------------------------------------------------------------ 준비
    def _ready(self, day: date, targets: list[BriefTarget]) -> bool:
        if self.store.kv_get(self._key(day, "news")) is None:
            return False
        return all(self.store.kv_get(self._key(day, f"wx:{x.board_cd}")) is not None for x in targets)

    async def _prepare(self, day: date, targets: list[BriefTarget]) -> None:
        """뉴스와 역마다의 날씨를 동시에, 부분마다 마감(PREP_TIMEOUT_S)을 두고 준비한다. 한 부분의 실패·지연이 다른 부분을 막지 않는다."""
        try:
            parts = [self._timed("news", self._prep_news(day))]
            parts += [self._timed(f"wx:{cd}", self._prep_weather(day, cd)) for cd in sorted({x.board_cd for x in targets})]
            await asyncio.gather(*parts)
        finally:
            if self._day == day:
                self._attempts_done += 1

    @staticmethod
    async def _timed(name: str, coro) -> None:
        try:
            await asyncio.wait_for(coro, PREP_TIMEOUT_S)
        except asyncio.TimeoutError:
            log.warning("아침 브리핑 준비 시간 초과: %s", name)
        except Exception:
            log.exception("아침 브리핑 준비 실패: %s", name)

    async def _prep_news(self, day: date) -> None:
        if self.store.kv_get(self._key(day, "news")) is not None:
            return
        raw = self.store.kv_get(self._key(day, "titles"))
        if raw is None:
            try:
                titles = await self.news.titles()
            except NewsUnavailable as e:
                log.warning("아침 브리핑 뉴스 RSS 실패: %s", e)
                return
            self.store.kv_set(self._key(day, "titles"), json.dumps(titles.to_json(), ensure_ascii=False))
        else:
            titles = Titles.from_json(json.loads(raw))
        news = fallback(titles) if self.complete is None else await summarize(self.complete, titles)
        if news is None:
            log.warning("아침 브리핑 뉴스 요약 실패")
            return
        self.store.kv_set(self._key(day, "news"), json.dumps(news.to_json(), ensure_ascii=False))

    async def _prep_weather(self, day: date, cd: str) -> None:
        key = self._key(day, f"wx:{cd}")
        if self.store.kv_get(key) is not None:
            return
        at = await self.coords(cd)
        if at is None:
            self.store.kv_set(key, NO_COORDS)  # 좌표가 없으면 다시 해도 같다
            return
        try:
            fc = await self.weather.forecast(*at)
        except WeatherUnavailable as e:
            log.warning("아침 브리핑 날씨 실패(%s): %s", cd, e)
            return
        self.store.kv_set(key, json.dumps(fc.to_json()))

    # ------------------------------------------------------------------ 발송
    def _news(self, day: date) -> News | None:
        raw = self.store.kv_get(self._key(day, "news"))
        if raw is not None:
            return News.from_json(json.loads(raw))
        titles = self.store.kv_get(self._key(day, "titles"))
        return fallback(Titles.from_json(json.loads(titles))) if titles is not None else None

    def _forecast(self, day: date, cd: str) -> Forecast | None:
        raw = self.store.kv_get(self._key(day, f"wx:{cd}"))
        return None if raw in (None, NO_COORDS) else Forecast.from_json(json.loads(raw))

    async def _send_all(self, day: date, t: int, targets: list[BriefTarget]) -> None:
        d = str(day)
        pending = [x for x in targets if self.store.daily_status(x.chat, d, KIND) is None]
        if not pending:
            return
        news = self._news(day)
        forecasts = {cd: self._forecast(day, cd) for cd in {x.board_cd for x in targets}}
        if not self._alerted:
            self._alerted = True
            failed = sum(fc is None for fc in forecasts.values())
            if news is None or not news.summarized or failed:
                state = "없음" if news is None else "요약" if news.summarized else "헤드라인"
                await self._dev("brief", f"아침 브리핑: 뉴스 {state}, 날씨 실패 {failed}곳")
        for x in pending:
            depart = x.depart_s if x.depart_s is not None and x.depart_s > t else None  # 이미 나갔을 시각이면 출근길 줄을 뺀다
            body = compose_brief(day, x.station, forecasts.get(x.board_cd), news, depart)
            if not self.store.daily_claim(x.chat, d, KIND):
                continue
            try:
                mid = await self.msgr.send(x.chat, body, OFF_BUTTON, silent=True)
            except SendUnknown:
                self.store.daily_mark(x.chat, d, KIND, "unknown")
                log.warning("아침 브리핑 전송 결과 모름", extra={"chat": x.chat})
                continue
            except Exception as e:  # SendFailed와 예상 밖 예외: 기록을 지우고 다음 분에 다시. 다른 사람은 계속 보낸다
                self.store.daily_drop(x.chat, d, KIND)
                if isinstance(e, SendBlocked) and self.blocked is not None and self.blocked(x.chat):
                    continue  # 차단한 가입자: 엔진이 다음 분에 탈퇴 처리한다(그때 받을 사람에서 빠진다)
                if not isinstance(e, SendFailed):
                    log.exception("아침 브리핑 전송 예외", extra={"chat": x.chat})
                await self._dev("sendfail:brief", f"아침 브리핑 전송 실패: {type(e).__name__}: {e}")
                continue
            self.store.daily_mark(x.chat, d, KIND, "sent", message_id=mid, body=body)

    async def _dev(self, key: str, text: str) -> None:
        if self.dev is None:
            return
        try:
            await self.dev(key, text)
        except Exception:
            log.debug("개발자 알림 실패", exc_info=True)

    # ------------------------------------------------------------------ 조회
    def body_for(self, chat: int, day: date) -> str | None:
        return self.store.daily_body(chat, str(day), KIND)

    def status_line(self, day: date) -> str:
        raw = self.store.kv_get(self._key(day, "news"))
        if raw is not None:
            state = "요약" if json.loads(raw).get("summarized") else "헤드라인"
        elif self._day == day and self._attempts_done:
            state = "없음"
        else:
            state = "준비 전"
        return f"아침 브리핑 {day}: 뉴스 {state} · 보냄 {self.store.daily_count(str(day), KIND, 'sent')}명"
