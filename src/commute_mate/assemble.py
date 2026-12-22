"""엔진 조립. 텔레그램과 설정 파일에 묶이지 않아 단독 실행(main.py)과 Hermes 플러그인이 같이 쓴다."""

from __future__ import annotations

from commute_mate.brief.news import RssNews
from commute_mate.brief.service import MorningBrief
from commute_mate.brief.weather import OpenMeteo
from commute_mate.clock import Clock, SystemClock
from commute_mate.engine import Engine, EngineConfig
from commute_mate.kric import KricClient
from commute_mate.messenger.base import Messenger
from commute_mate.seoul.client import SeoulClient
from commute_mate.seoul.repos import CachedTimetables, StationDirectory
from commute_mate.store import Store


def build_engine(
    *,
    db_path: str,
    general_key: str,
    realtime_key: str | None,
    messenger: Messenger,
    allowed: set[int],
    dev_chat_id: int | None,
    clock: Clock | None = None,
    invite_code: str | None = None,
    max_members: int = 10,
    kric_key: str | None = None,
) -> Engine:
    store = Store(db_path)
    client = SeoulClient(general_key, realtime_key)
    # 새 노선(수인분당·신분당 등)은 KRIC 시간표. 키가 없으면 그 노선은 '아직 지원하지 않는 노선'으로 안내한다
    kric = KricClient(kric_key) if kric_key else None
    timetables = CachedTimetables(store, client, kric=kric)
    directory = StationDirectory(client, timetables, store, kric_enabled=kric is not None)
    engine = Engine(
        store,
        messenger,
        clock or SystemClock(),
        timetables,
        client if realtime_key else None,
        directory,
        EngineConfig(allowed=allowed, dev_chat_id=dev_chat_id, invite_code=invite_code, max_members=max_members),
    )
    # 아침 브리핑(매일 07:00). 뉴스 요약 GPT(complete)는 Hermes 플러그인이 붙인다. 없으면 헤드라인 그대로
    engine.brief = MorningBrief(store, messenger, engine.clock, directory.coords, OpenMeteo(), RssNews(), dev=engine._dev, blocked=engine.note_blocked)
    return engine
