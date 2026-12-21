"""SQLite 저장소. 연결 하나, 짧은 트랜잭션, await 없음(이벤트 루프 안에서 바로 호출).

시각 열은 UTC ISO. 출근일 키(date)만 KST 운행일 문자열(daily_outbox의 date는 KST 달력 날짜).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timezone

from commute_mate.domain.session import Session, State

SCHEMA = """
CREATE TABLE IF NOT EXISTS routes (chat_id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS onboarding (chat_id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, date TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'commute', state TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS outbox (
  session_id INTEGER NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL, seq INTEGER NOT NULL,
  status TEXT NOT NULL, claimed_at TEXT, sent_at TEXT, message_id INTEGER, acked_at TEXT,
  UNIQUE(session_id, version, kind, seq));
CREATE TABLE IF NOT EXISTS timetable_cache (
  station_cd TEXT NOT NULL, week_tag INTEGER NOT NULL, inout_tag INTEGER NOT NULL,
  fetched_at TEXT, rows TEXT NOT NULL, PRIMARY KEY(station_cd, week_tag, inout_tag));
CREATE TABLE IF NOT EXISTS observations (
  date TEXT NOT NULL, train_no TEXT NOT NULL, statn_cd TEXT NOT NULL, status INTEGER NOT NULL, at INTEGER NOT NULL,
  UNIQUE(date, train_no, statn_cd, status));
CREATE TABLE IF NOT EXISTS events (ts TEXT, session_id INTEGER, type TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS api_calls (ts TEXT, date TEXT, api TEXT, ok INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS members (chat_id INTEGER PRIMARY KEY, joined_at TEXT);
CREATE TABLE IF NOT EXISTS daily_outbox (
  chat_id INTEGER NOT NULL, date TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
  message_id INTEGER, body TEXT, claimed_at TEXT, sent_at TEXT, UNIQUE(chat_id, date, kind));
CREATE INDEX IF NOT EXISTS api_calls_date ON api_calls(date);
"""


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=1000")
        self.db.executescript(SCHEMA)
        self._migrate_sessions()

    def _migrate_sessions(self) -> None:
        """12/21 일회용 안내 전 테이블(UNIQUE(chat_id, date)가 열에 박혀 있음)을 kind 열이 있는 새 테이블로 한 번 옮긴다.
        id는 그대로 둔다(발송 기록·이벤트가 id로 이어진다). 출근은 사람·날짜당 하나를 부분 인덱스로 지킨다."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(sessions)")}
        if "kind" not in cols:
            self.db.execute("BEGIN")
            try:
                self.db.execute(
                    "CREATE TABLE sessions_v2 (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, date TEXT NOT NULL, "
                    "kind TEXT NOT NULL DEFAULT 'commute', state TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT)"
                )
                self.db.execute(
                    "INSERT INTO sessions_v2 (id, chat_id, date, kind, state, data, updated_at) "
                    "SELECT id, chat_id, date, 'commute', state, data, updated_at FROM sessions"
                )
                self.db.execute("DROP TABLE sessions")
                self.db.execute("ALTER TABLE sessions_v2 RENAME TO sessions")
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS sessions_commute_day ON sessions(chat_id, date) WHERE kind='commute'")

    # ---- routes / onboarding ----
    def save_route(self, chat_id: int, route: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO routes VALUES (?,?,?)", (chat_id, json.dumps(route, ensure_ascii=False), _utc()))

    def get_route(self, chat_id: int) -> dict | None:
        r = self.db.execute("SELECT data FROM routes WHERE chat_id=?", (chat_id,)).fetchone()
        return json.loads(r[0]) if r else None

    def all_routes(self) -> dict[int, dict]:
        return {cid: json.loads(d) for cid, d in self.db.execute("SELECT chat_id, data FROM routes")}

    def save_onboarding(self, chat_id: int, draft: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO onboarding VALUES (?,?,?)", (chat_id, json.dumps(draft, ensure_ascii=False), _utc()))

    def get_onboarding(self, chat_id: int) -> dict | None:
        r = self.db.execute("SELECT data, updated_at FROM onboarding WHERE chat_id=?", (chat_id,)).fetchone()
        if not r:
            return None
        draft = json.loads(r[0])
        draft["_updated_at"] = r[1]
        return draft

    def clear_onboarding(self, chat_id: int) -> None:
        self.db.execute("DELETE FROM onboarding WHERE chat_id=?", (chat_id,))

    # ---- members (초대 링크로 가입한 사람) ----
    def add_member(self, chat_id: int) -> bool:
        """새로 가입했으면 True, 이미 가입돼 있으면 False."""
        return self.db.execute("INSERT OR IGNORE INTO members VALUES (?,?)", (chat_id, _utc())).rowcount == 1

    def is_member(self, chat_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM members WHERE chat_id=?", (chat_id,)).fetchone() is not None

    def member_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM members").fetchone()[0]

    def delete_user(self, chat_id: int) -> None:
        """탈퇴: 가입, 경로, 등록 중인 값, 출근 기록(세션과 그 발송·이벤트), 집 위치 대기를 지운다."""
        self.db.execute("BEGIN")
        try:
            sids = [r[0] for r in self.db.execute("SELECT id FROM sessions WHERE chat_id=?", (chat_id,))]
            for sid in sids:
                self.db.execute("DELETE FROM outbox WHERE session_id=?", (sid,))
                self.db.execute("DELETE FROM events WHERE session_id=?", (sid,))
            self.db.execute("DELETE FROM sessions WHERE chat_id=?", (chat_id,))
            for table in ("members", "routes", "onboarding"):
                self.db.execute(f"DELETE FROM {table} WHERE chat_id=?", (chat_id,))
            self.db.execute("DELETE FROM daily_outbox WHERE chat_id=?", (chat_id,))
            for key in ("home_loc", "registered", "brief_off", "trip_ask"):
                self.db.execute("DELETE FROM kv WHERE k=?", (f"{key}:{chat_id}",))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    # ---- sessions ----
    @staticmethod
    def _to_session(row) -> Session:
        sid, data = row
        d = json.loads(data)
        d["id"] = sid
        d["state"] = State(d["state"])
        return Session(**d)

    def get_session(self, chat_id: int, date: str) -> Session | None:
        """그날 출근 세션. 일회용 안내는 live_trip·get_session_by_id로 본다."""
        r = self.db.execute("SELECT id, data FROM sessions WHERE chat_id=? AND date=? AND kind='commute'", (chat_id, date)).fetchone()
        return self._to_session(r) if r else None

    def get_session_by_id(self, sid: int) -> Session | None:
        r = self.db.execute("SELECT id, data FROM sessions WHERE id=?", (sid,)).fetchone()
        return self._to_session(r) if r else None

    def get_or_create_session(self, chat_id: int, date: str) -> Session:
        s = self.get_session(chat_id, date)
        if s:
            return s
        draft = Session(id=0, chat_id=chat_id, date=date, state=State.PINGED)
        self.db.execute(
            "INSERT OR IGNORE INTO sessions (chat_id, date, kind, state, data, updated_at) VALUES (?,?,'commute',?,?,?)",
            (chat_id, date, draft.state.value, self._dump(draft), _utc()),
        )
        return self.get_session(chat_id, date)  # type: ignore[return-value]

    def create_trip(self, chat_id: int, date: str, route: dict, left_home_at: int) -> Session:
        """일회용 경로 안내 세션. 출발 상태(DEPARTING)로 시작하고 경로 사본을 함께 저장한다. 하루에 여러 개일 수 있다."""
        draft = Session(id=0, chat_id=chat_id, date=date, state=State.DEPARTING, left_home_at=left_home_at, kind="trip", route=route)
        cur = self.db.execute(
            "INSERT INTO sessions (chat_id, date, kind, state, data, updated_at) VALUES (?,?,'trip',?,?,?)",
            (chat_id, date, draft.state.value, self._dump(draft), _utc()),
        )
        return self.get_session_by_id(cur.lastrowid)  # type: ignore[arg-type, return-value]

    def live_trip(self, chat_id: int, date: str) -> Session | None:
        """그날 진행 중인(출발·탑승·하차·환승) 일회용 안내. 여럿이면 가장 나중 것."""
        r = self.db.execute(
            "SELECT id, data FROM sessions WHERE chat_id=? AND date=? AND kind='trip' "
            "AND state IN ('departing','riding','alighting','transferring') ORDER BY id DESC LIMIT 1",
            (chat_id, date),
        ).fetchone()
        return self._to_session(r) if r else None

    @staticmethod
    def _dump(s: Session) -> str:
        d = asdict(s)
        d.pop("id")
        d["state"] = s.state.value
        return json.dumps(d, ensure_ascii=False)

    def save_session(self, s: Session) -> None:
        self.db.execute("UPDATE sessions SET state=?, data=?, updated_at=? WHERE id=?", (s.state.value, self._dump(s), _utc(), s.id))

    def delete_session(self, sid: int) -> None:
        """시험용(/cmreset). 세션과 그 세션의 발송 기록·이벤트를 지운다. id는 다시 쓰이지 않는다(AUTOINCREMENT)."""
        for table, col in (("outbox", "session_id"), ("events", "session_id"), ("sessions", "id")):
            self.db.execute(f"DELETE FROM {table} WHERE {col}=?", (sid,))

    def recent_sessions(self, chat_id: int, since: str) -> list[Session]:
        """since(운행일 YYYY-MM-DD) 이후 출근 세션, 최근 날짜부터. 일회용 안내는 출근 기록이 아니라 뺀다."""
        rows = self.db.execute(
            "SELECT id, data FROM sessions WHERE chat_id=? AND date>=? AND kind='commute' ORDER BY date DESC", (chat_id, since),
        )
        return [self._to_session(r) for r in rows]

    def outbox_for(self, sid: int) -> list[dict]:
        cols = ("version", "kind", "seq", "status", "sent_at", "acked_at")
        rows = self.db.execute(f"SELECT {','.join(cols)} FROM outbox WHERE session_id=? ORDER BY rowid", (sid,))
        return [dict(zip(cols, r)) for r in rows]

    def events_for(self, sid: int) -> list[dict]:
        rows = self.db.execute("SELECT ts, type, payload FROM events WHERE session_id=? ORDER BY rowid", (sid,))
        return [{"ts": ts, "type": t, "payload": json.loads(p or "{}")} for ts, t, p in rows]

    def sessions_on(self, date: str) -> list[Session]:
        return [self._to_session(r) for r in self.db.execute("SELECT id, data FROM sessions WHERE date=?", (date,))]

    # ---- outbox ----
    def claim(self, sid: int, version: int, kind: str, seq: int) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO outbox (session_id, version, kind, seq, status, claimed_at) VALUES (?,?,?,?,'claimed',?)",
            (sid, version, kind, seq, _utc()),
        )
        return cur.rowcount == 1

    def mark(self, sid: int, version: int, kind: str, seq: int, status: str, message_id: int | None = None) -> None:
        self.db.execute(
            "UPDATE outbox SET status=?, sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END, message_id=COALESCE(?, message_id) "
            "WHERE session_id=? AND version=? AND kind=? AND seq=?",
            (status, status, _utc(), message_id, sid, version, kind, seq),
        )

    def mark_sent(self, sid: int, version: int, kind: str, seq: int, message_id: int | None) -> None:
        self.mark(sid, version, kind, seq, "sent", message_id)

    def expire(self, sid: int, version: int, kind: str, seq: int) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO outbox (session_id, version, kind, seq, status, claimed_at) VALUES (?,?,?,?,'expired',?)",
            (sid, version, kind, seq, _utc()),
        )

    def copy_done(self, sid: int, from_version: int, to_version: int) -> None:
        """되돌리기용. 돌아간 상태에서 이미 보냈거나 만료된 알림을 새 버전에서도 끝난 것으로 둔다(다시 보내지 않게).
        기록 조회(보낸 알림 목록)에 두 번 나오지 않도록 'expired'로 넣는다."""
        self.db.execute(
            "INSERT OR IGNORE INTO outbox (session_id, version, kind, seq, status, claimed_at) "
            "SELECT session_id, ?, kind, seq, 'expired', ? FROM outbox "
            "WHERE session_id=? AND version=? AND status IN ('claimed','sent','expired')",
            (to_version, _utc(), sid, from_version),
        )

    def status(self, sid: int, version: int, kind: str, seq: int) -> str | None:
        r = self.db.execute("SELECT status FROM outbox WHERE session_id=? AND version=? AND kind=? AND seq=?", (sid, version, kind, seq)).fetchone()
        return r[0] if r else None

    def done_set(self, sid: int, version: int) -> set[tuple[str, int]]:
        """보냈거나 선점·만료된 슬롯. unknown은 빠진다(재전송 대상 판단은 엔진이 한다)."""
        rows = self.db.execute("SELECT kind, seq FROM outbox WHERE session_id=? AND version=? AND status IN ('claimed','sent','expired')", (sid, version))
        return {(k, s) for k, s in rows}

    def unknown_set(self, sid: int, version: int) -> set[tuple[str, int]]:
        rows = self.db.execute("SELECT kind, seq FROM outbox WHERE session_id=? AND version=? AND status='unknown'", (sid, version))
        return {(k, s) for k, s in rows}

    def reclaim_unknown(self, sid: int, version: int, kind: str, seq: int) -> bool:
        cur = self.db.execute(
            "UPDATE outbox SET status='claimed', claimed_at=? WHERE session_id=? AND version=? AND kind=? AND seq=? AND status='unknown'",
            (_utc(), sid, version, kind, seq),
        )
        return cur.rowcount == 1

    def recover_orphans(self) -> int:
        n = self.db.execute("UPDATE outbox SET status='unknown' WHERE status='claimed' AND sent_at IS NULL").rowcount
        return n + self.db.execute("UPDATE daily_outbox SET status='unknown' WHERE status='claimed' AND sent_at IS NULL").rowcount

    def message_id(self, sid: int, version: int, kind: str, seq: int) -> int | None:
        r = self.db.execute("SELECT message_id FROM outbox WHERE session_id=? AND version=? AND kind=? AND seq=?", (sid, version, kind, seq)).fetchone()
        return r[0] if r else None

    def mark_acked(self, sid: int, version: int) -> None:
        self.db.execute("UPDATE outbox SET acked_at=? WHERE session_id=? AND version=? AND kind='alight2' AND acked_at IS NULL", (_utc(), sid, version))

    # ---- cache / observations ----
    def put_timetable(self, cd: str, week: int, inout: int, rows: list[dict]) -> None:
        self.db.execute("INSERT OR REPLACE INTO timetable_cache VALUES (?,?,?,?,?)", (cd, week, inout, _utc(), json.dumps(rows, ensure_ascii=False)))

    def drop_timetable(self, cd: str, week: int, inout: int) -> None:
        self.db.execute("DELETE FROM timetable_cache WHERE station_cd=? AND week_tag=? AND inout_tag=?", (cd, week, inout))

    def get_timetable(self, cd: str, week: int, inout: int) -> list[dict] | None:
        r = self.db.execute("SELECT rows FROM timetable_cache WHERE station_cd=? AND week_tag=? AND inout_tag=?", (cd, week, inout)).fetchone()
        return json.loads(r[0]) if r else None

    def add_observation(self, date: str, train_no: str, statn_cd: str, status: int, at: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?)", (date, train_no, statn_cd, status, at))

    def observations(self, date: str) -> list[tuple[str, str, int, int]]:
        return list(self.db.execute("SELECT train_no, statn_cd, status, at FROM observations WHERE date=? ORDER BY at", (date,)))

    # ---- logs ----
    def log_event(self, session_id: int | None, type_: str, payload: dict | None = None) -> None:
        self.db.execute("INSERT INTO events VALUES (?,?,?,?)", (_utc(), session_id, type_, json.dumps(payload or {}, ensure_ascii=False)))

    def record_api(self, date: str, api: str, ok: bool, error: str | None = None) -> None:
        self.db.execute("INSERT INTO api_calls VALUES (?,?,?,?,?)", (_utc(), date, api, int(ok), error))

    def api_count(self, date: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM api_calls WHERE date=?", (date,)).fetchone()[0]

    def kv_get(self, k: str) -> str | None:
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def kv_set(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, v))

    def kv_del(self, k: str) -> None:
        self.db.execute("DELETE FROM kv WHERE k=?", (k,))

    def kv_prune(self, prefix: str, keep_prefix: str) -> int:
        """prefix로 시작하고 keep_prefix로 시작하지 않는 키를 지운다(지난 날짜의 브리핑 준비 데이터)."""
        keys = [k for (k,) in self.db.execute("SELECT k FROM kv") if k.startswith(prefix) and not k.startswith(keep_prefix)]
        for k in keys:
            self.db.execute("DELETE FROM kv WHERE k=?", (k,))
        return len(keys)

    # ---- 하루 단위 발송(아침 브리핑): outbox와 같은 규칙을 사람·날짜 단위로 ----
    def daily_claim(self, chat: int, day: str, kind: str) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO daily_outbox (chat_id, date, kind, status, claimed_at) VALUES (?,?,?,'claimed',?)",
            (chat, day, kind, _utc()),
        )
        return cur.rowcount == 1

    def daily_mark(self, chat: int, day: str, kind: str, status: str, message_id: int | None = None, body: str | None = None) -> None:
        sent_at = _utc() if status == "sent" else None
        self.db.execute(
            "UPDATE daily_outbox SET status=?, message_id=?, body=?, sent_at=? WHERE chat_id=? AND date=? AND kind=?",
            (status, message_id, body, sent_at, chat, day, kind),
        )

    def daily_drop(self, chat: int, day: str, kind: str) -> None:
        self.db.execute("DELETE FROM daily_outbox WHERE chat_id=? AND date=? AND kind=?", (chat, day, kind))

    def daily_status(self, chat: int, day: str, kind: str) -> str | None:
        r = self.db.execute("SELECT status FROM daily_outbox WHERE chat_id=? AND date=? AND kind=?", (chat, day, kind)).fetchone()
        return r[0] if r else None

    def daily_body(self, chat: int, day: str, kind: str) -> str | None:
        r = self.db.execute(
            "SELECT body FROM daily_outbox WHERE chat_id=? AND date=? AND kind=? AND status='sent'", (chat, day, kind),
        ).fetchone()
        return r[0] if r else None

    def daily_count(self, day: str, kind: str, status: str) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM daily_outbox WHERE date=? AND kind=? AND status=?", (day, kind, status),
        ).fetchone()[0]

    # ---- 첫 등록일, 브리핑 끄기 (kv) ----
    def set_registered(self, chat: int, day: date) -> None:
        """등록이 경로를 처음 저장한 날(KST). 이미 있으면 그대로 둔다."""
        self.db.execute("INSERT OR IGNORE INTO kv VALUES (?,?)", (f"registered:{chat}", day.isoformat()))

    def registered_on(self, chat: int) -> date | None:
        v = self.kv_get(f"registered:{chat}")
        return date.fromisoformat(v) if v else None

    def set_brief_off(self, chat: int, off: bool) -> None:
        if off:
            self.kv_set(f"brief_off:{chat}", "1")
        else:
            self.kv_del(f"brief_off:{chat}")

    def brief_off(self, chat: int) -> bool:
        return self.kv_get(f"brief_off:{chat}") is not None
