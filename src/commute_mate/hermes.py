"""Hermes Agent 플러그인 본체. Hermes 게이트웨이가 텔레그램을 받고, 출근 메이트 엔진은 그 안에서 돈다.

- 엔진이 처리하는 문장(/start, 나가요·탔어요, 집 위치, 진행 중인 등록 입력)과 엔진 버튼은 LLM을 거치지 않고 엔진으로 간다.
- 위치 메시지는 엔진이 기다릴 때(등록의 거리 단계, "집 위치" 뒤)만 엔진으로 가고, 나머지는 Hermes LLM으로 간다.
  실시간 위치 공유의 갱신(edited_message)은 받지 않는다.
  PTB는 그룹마다 처음 맞는 핸들러 하나만 부르고, 플러그인 핸들러는 Hermes 기본 핸들러보다 앞에 붙는다.
- 그 밖의 문장은 Hermes(LLM)로 간다. 허용 목록 밖 사람의 문장은 엔진이 잡지 않으므로 Hermes 사용자 확인이 막는다.
- Hermes의 /status와 겹치지 않게 엔진의 개발자 상태 명령은 /cmstatus로 받는다.
- 15초 tick, 60초 minute_check, 시작 시 recover를 게이트웨이 이벤트 루프 위의 태스크로 돌린다.
- 아침 브리핑(매일 07:00, brief/)의 뉴스 요약은 ctx.llm(Hermes 현재 모델)으로 하루 한 번 한다(_brief_complete).
- LLM 도구 5개를 "commute" 도구 묶음으로 등록한다. 조회 3개(commute_route, commute_today, commute_history),
  정정 1개(commute_change), 일회용 경로 안내 1개(commute_trip, 12/21). 도구는 부른 사람 자신의 출근만 다룬다(caller_chat).
- 도구와 pre_llm_call 훅은 게이트웨이의 다른 스레드에서 불린다. 엔진은 게이트웨이 루프 위에 있으므로
  잡아 둔 루프로 코루틴을 넘겨(run_coroutine_threadsafe) 부른다(CommutePlugin.call).
- pre_llm_call: 허용 사용자의 메시지마다 출근 메이트 메모(Engine.status_context: 오늘 상태와 GPT의 역할·규칙)를 붙인다.
- 단독 봇과 같은 잠금 파일을 잡아, 같은 DB로 엔진 두 개가 동시에 돌지 않게 한다.

설정은 이 레포의 .env(단독 봇과 같은 파일)에서 읽는다. 프로세스 환경변수가 있으면 그것이 이기고,
레포 .env에 없는 값은 $HERMES_HOME/.env에서 찾는다.
  SEOUL_GENERAL_KEY(필수), SEOUL_REALTIME_KEY, KRIC_SERVICE_KEY(새 노선 시간표, 선택)
  허용 chat: COMMUTE_ALLOWED_CHAT_IDS → 레포 .env의 ALLOWED_CHAT_IDS → Hermes의 TELEGRAM_ALLOWED_USERS
  개발자 chat: COMMUTE_DEV_CHAT_ID → 레포 .env의 DEV_CHAT_ID → 허용 목록의 첫 번째
  DB·잠금: COMMUTE_DB_PATH, COMMUTE_LOCK_PATH(기본: 레포의 data/commute.db, data/bot.lock)
  초대 링크 가입: COMMUTE_INVITE_CODE → 레포 .env의 INVITE_CODE(없으면 가입 없음), 인원 상한 MAX_MEMBERS(기본 10)
    가입자의 문장은 엔진이 전부 받는다. Hermes 에이전트(도구, 서버 명령)는 허용 목록 사람만 쓴다.
    엔진이 못 알아듣는 가입자 문장은 도구 없는 모델(ctx.llm)로 답한다(member_chat.py).
    모델 MEMBER_CHAT_MODEL(없으면 Hermes 현재 모델, 바꾸려면 config.yaml plugins.entries.commute-mate.llm 신뢰 설정),
    하루 질문 수 MEMBER_CHAT_DAILY(기본 20).
  봇 토큰은 Hermes 것을 쓴다(레포 .env의 TELEGRAM_BOT_TOKEN은 단독 실행용).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, TypeVar

T = TypeVar("T")

log = logging.getLogger("commute_mate.hermes")

TICK_S = 15
MINUTE_S = 60
STATUS_ALIAS = "/cmstatus"
REPO_ROOT = Path(__file__).resolve().parents[2]  # src/commute_mate/hermes.py → 레포


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def llm_scope():
    """ctx.llm 호출을 이 프로필(HERMES_HOME)의 범위 안에서 하게 한다.

    멀티플렉스 게이트웨이(config multiplex_profiles: true)는 프로필 범위가 없는 곳에서 자격 증명을 읽으면
    UnscopedSecretError로 막는다. 엔진의 백그라운드 작업(가입자 대화, 아침 브리핑 준비)에는 범위가 없어서
    12/15 09:23 가입자 대화가 이렇게 실패했다. Hermes가 권하는 bind_profile_scope로 호출마다 범위를 건다
    (같은 프로필 안에서 다시 걸면 기존 범위를 그대로 쓴다). Hermes 밖(테스트, 단독 실행)에서는 아무것도 하지 않는다."""
    try:
        from agent.runtime_scope import bind_profile_scope
    except Exception:
        return contextlib.nullcontext()
    return bind_profile_scope(hermes_home())


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def _ids(raw: str | None) -> list[int]:
    out: list[int] = []
    for x in (raw or "").replace(" ", "").split(","):
        if x.lstrip("-").isdigit() and int(x) not in out:
            out.append(int(x))
    return out


@dataclass
class PluginConfig:
    general_key: str | None
    realtime_key: str | None
    allowed: set[int]
    dev_chat_id: int | None
    db_path: str
    lock_path: str
    invite_code: str | None = None
    max_members: int = 10
    member_chat_model: str | None = None  # 가입자 대화 모델. 없으면 Hermes의 현재 모델
    member_chat_daily: int = 20
    kric_key: str | None = None  # 새 노선 시간표(KRIC). 없으면 1~9호선만

    @classmethod
    def load(cls, environ: dict[str, str], home: Path, repo: Path) -> "PluginConfig":
        repo_env = {k: v for k, v in read_env_file(repo / ".env").items() if v}
        env = {**read_env_file(home / ".env"), **repo_env, **{k: v for k, v in environ.items() if v}}
        allowed = (_ids(env.get("COMMUTE_ALLOWED_CHAT_IDS")) or _ids(repo_env.get("ALLOWED_CHAT_IDS"))
                   or _ids(env.get("TELEGRAM_ALLOWED_USERS")))
        dev = _ids(env.get("COMMUTE_DEV_CHAT_ID")) or _ids(repo_env.get("DEV_CHAT_ID"))
        data = repo / "data"
        return cls(
            general_key=env.get("SEOUL_GENERAL_KEY") or None,
            realtime_key=env.get("SEOUL_REALTIME_KEY") or None,
            allowed=set(allowed),
            dev_chat_id=dev[0] if dev else (allowed[0] if allowed else None),
            db_path=env.get("COMMUTE_DB_PATH") or str(data / "commute.db"),
            lock_path=env.get("COMMUTE_LOCK_PATH") or str(data / "bot.lock"),
            invite_code=env.get("COMMUTE_INVITE_CODE") or env.get("INVITE_CODE") or None,
            max_members=int(m) if (m := env.get("COMMUTE_MAX_MEMBERS") or env.get("MAX_MEMBERS") or "").isdigit() else 10,
            member_chat_model=env.get("COMMUTE_MEMBER_CHAT_MODEL") or env.get("MEMBER_CHAT_MODEL") or None,
            member_chat_daily=int(d) if (d := env.get("COMMUTE_MEMBER_CHAT_DAILY") or env.get("MEMBER_CHAT_DAILY") or "").isdigit() else 20,
            kric_key=env.get("KRIC_SERVICE_KEY") or None,
        )

    @property
    def owner(self) -> int | None:
        """출근 기록의 주인. 개발자 chat이 허용 목록에 있으면 그것, 아니면 허용 목록의 가장 작은 값."""
        if self.dev_chat_id in self.allowed:
            return self.dev_chat_id
        return min(self.allowed) if self.allowed else None

    def problems(self) -> list[str]:
        out = []
        if not self.general_key:
            out.append("SEOUL_GENERAL_KEY가 없어요(레포 .env에 넣어 주세요)")
        if not self.allowed:
            out.append("COMMUTE_ALLOWED_CHAT_IDS(또는 TELEGRAM_ALLOWED_USERS)가 없어요")
        return out


def try_lock(path: str):
    """잠금을 잡으면 파일 핸들, 다른 프로세스가 잡고 있으면 None."""
    import fcntl

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fh = open(path, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


LOCAL_SURFACES = ("", "cli", "local", "desktop", "tui")  # 채팅이 없는 곳: 소유자로 본다


def _session_env() -> Callable[[str], str | None]:
    try:
        from gateway.session_context import get_session_env
    except Exception:  # Hermes 밖(테스트, 단독 실행)
        return os.environ.get
    return lambda name: get_session_env(name, "")


def caller_chat(cfg: PluginConfig, env: Callable[[str], str | None] | None = None) -> int | None:
    """이 도구 호출을 부른 사람의 chat. 텔레그램이면 그 chat(허용 목록 밖이면 None), 채팅이 없는 곳이면 소유자."""
    env = env or _session_env()
    platform = (env("HERMES_SESSION_PLATFORM") or "").strip().lower()
    if platform == "telegram":
        raw = (env("HERMES_SESSION_CHAT_ID") or "").strip()
        return int(raw) if raw.lstrip("-").isdigit() and int(raw) in cfg.allowed else None
    return cfg.owner if platform in LOCAL_SURFACES else None


def engine_text(text: str) -> str:
    return "/status" if (text or "").strip() == STATUS_ALIAS else (text or "")


class CommutePlugin:
    def __init__(self, cfg: PluginConfig, engine_factory: Callable | None = None, lock: Callable = try_lock):
        self.cfg = cfg
        self._engine_factory = engine_factory
        self._lock_fn = lock
        self.engine = None
        self.messenger = None
        self._lock = None
        self._tasks: list[asyncio.Task] = []
        self.disabled: str | None = None
        self.change_timeout = 20.0
        self.llm = None  # Hermes ctx.llm(도구 없는 호스트 모델 호출). 아침 브리핑 요약, 초대 코드가 있으면 가입자 대화
        self.llm_scope = llm_scope  # ctx.llm을 부를 때 거는 프로필 범위(멀티플렉스 게이트웨이)
        self.loop: asyncio.AbstractEventLoop | None = None  # 게이트웨이 이벤트 루프(엔진이 도는 곳)
        self._loop_thread: int | None = None

    # ------------------------------------------------------------------ 조립
    def _ensure_engine(self) -> bool:
        if self.engine is not None:
            return True
        if self.disabled:
            return False
        self._lock = self._lock_fn(self.cfg.lock_path)
        if self._lock is None:
            self.disabled = f"다른 출근 메이트(단독 봇)가 같은 잠금 파일을 잡고 있어요: {self.cfg.lock_path}"
            log.error(self.disabled)
            return False
        from commute_mate.messenger.telegram import TelegramMessenger

        self.messenger = TelegramMessenger(None)
        if self._engine_factory is not None:
            self.engine = self._engine_factory(self.messenger)
        else:
            from commute_mate.assemble import build_engine

            self.engine = build_engine(
                db_path=self.cfg.db_path,
                general_key=self.cfg.general_key or "",
                realtime_key=self.cfg.realtime_key,
                messenger=self.messenger,
                allowed=self.cfg.allowed,
                dev_chat_id=self.cfg.dev_chat_id,
                invite_code=self.cfg.invite_code,
                max_members=self.cfg.max_members,
                kric_key=self.cfg.kric_key,
            )
        if self.llm is not None and getattr(self.engine, "brief", None) is not None:
            self.engine.brief.complete = self._brief_complete
        if self.llm is not None and self.cfg.invite_code:  # 가입자 대화는 가입(초대 코드)을 열었을 때만
            from commute_mate.member_chat import MemberChat

            self.engine.member_chat = MemberChat(self._member_complete, self.engine.store, self.engine.clock,
                                                 daily_limit=self.cfg.member_chat_daily)
            log.info("가입자 대화 켜짐: 모델 %s, 하루 %d회", self.cfg.member_chat_model or "(Hermes 현재 모델)",
                     self.cfg.member_chat_daily)
        return True

    async def _brief_complete(self, messages: list[dict]) -> str:
        """아침 브리핑 뉴스 요약(하루 한 번). Hermes 현재 모델을 쓴다(가입자 대화 모델 설정과 무관)."""
        with self.llm_scope():
            r = await self.llm.acomplete(messages, max_tokens=1500, timeout=60, purpose="commute-mate morning brief")
        return (r.text or "").strip()

    async def _member_complete(self, messages: list[dict]) -> str:
        kw = {"model": self.cfg.member_chat_model} if self.cfg.member_chat_model else {}
        with self.llm_scope():
            r = await self.llm.acomplete(messages, max_tokens=1500, timeout=60, purpose="commute-mate member chat", **kw)
        return (r.text or "").strip()

    # ------------------------------------------------------------------ Hermes 연결
    def factory(self, app, adapter=None) -> None:
        """Hermes 텔레그램 어댑터가 connect()에서 부른다. Application이 다시 만들어지면 또 불린다."""
        from telegram.ext import CallbackQueryHandler, MessageHandler, filters

        if not self._ensure_engine():
            return
        self.messenger.bot = app.bot
        plugin = self

        class _Claims(filters.MessageFilter):
            def filter(self, message) -> bool:
                text = message.text or ""
                if text.strip() == "/status":  # Hermes 명령
                    return False
                try:
                    return plugin.engine.claims_text(message.chat.id, engine_text(text))
                except Exception:
                    log.exception("claims_text 실패")
                    return False

        class _ClaimsLocation(filters.MessageFilter):
            def filter(self, message) -> bool:
                try:
                    return plugin.engine.claims_location(message.chat.id)
                except Exception:
                    log.exception("claims_location 실패")
                    return False

        app.add_handler(MessageHandler(filters.TEXT & _Claims(name="commute_mate_claims"), self.on_text))
        app.add_handler(MessageHandler(
            filters.UpdateType.MESSAGE & filters.LOCATION & _ClaimsLocation(name="commute_mate_location"), self.on_location,
        ))
        app.add_handler(CallbackQueryHandler(self.on_callback, pattern=self.engine.claims_callback))
        self._start_loops()
        log.info("출근 메이트 연결: 허용 %s, DB %s, 실시간 키 %s, KRIC 키 %s", sorted(self.cfg.allowed), self.cfg.db_path,
                 "있음" if self.cfg.realtime_key else "없음", "있음" if self.cfg.kric_key else "없음")

    async def on_text(self, update, context=None) -> None:
        self._capture_loop()
        self._start_loops()
        msg = update.effective_message
        try:
            await self.engine.on_text(update.effective_chat.id, engine_text(msg.text or ""), msg.date)
        except Exception as e:
            log.exception("on_text 실패")
            await self._dev_safe("on_text", f"문장 처리 예외: {type(e).__name__}: {e}")

    async def on_location(self, update, context=None) -> None:
        self._capture_loop()
        self._start_loops()
        loc = update.effective_message.location
        try:
            await self.engine.on_location(update.effective_chat.id, loc.latitude, loc.longitude)
        except Exception as e:
            log.exception("on_location 실패")
            await self._dev_safe("on_location", f"위치 처리 예외: {type(e).__name__}: {e}")

    async def on_callback(self, update, context=None) -> None:
        self._capture_loop()
        self._start_loops()
        q = update.callback_query
        toast = None
        try:
            toast = await self.engine.on_callback(update.effective_chat.id, q.data or "")
        except Exception as e:
            log.exception("on_callback 실패")
            await self._dev_safe("on_callback", f"버튼 처리 예외: {type(e).__name__}: {e}")
        try:
            await q.answer(toast or None)
        except Exception:
            log.debug("콜백 응답 실패", exc_info=True)

    # ------------------------------------------------------------------ 다른 스레드에서 엔진 부르기
    def _capture_loop(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.loop, self._loop_thread = loop, threading.get_ident()

    def call(self, make: Callable[[], Awaitable[T]], timeout: float = 20.0) -> T:
        """도구·훅 스레드에서 엔진 코루틴을 게이트웨이 루프에 넘겨 실행하고 결과를 기다린다.
        루프 스레드 안에서 부르면 자기 자신을 기다리다 멈추므로 바로 거절한다."""
        loop = self.loop
        if loop is None or self.engine is None or loop.is_closed():
            raise RuntimeError("출근 메이트 엔진이 이 프로세스에서 돌고 있지 않아요(게이트웨이에서만 돌아요)")
        if threading.get_ident() == self._loop_thread:
            raise RuntimeError("게이트웨이 루프 스레드에서는 기다릴 수 없어요")
        # 시간 초과여도 취소하지 않는다: 정정은 저장·발송 중간에 끊기면 반쯤 적용되고, 상대값("prev")을 다시 부르면 두 칸 움직인다
        return asyncio.run_coroutine_threadsafe(make(), loop).result(timeout)

    def change_for_tool(self, chat: int, args: dict) -> dict:
        """commute_change 도구의 엔진 호출. 결과를 LLM이 읽을 dict로 바꾼다."""
        from commute_mate.clock import hhmm

        try:
            r = self.call(
                lambda: self.engine.change(chat, args.get("action"), args.get("train"), args.get("time"), args.get("value")),
                timeout=self.change_timeout,
            )
        except TimeoutError:
            return {"ok": False, "pending": True, "error": "아직 처리 중이에요. 다시 부르지 말고, 봇이 보내는 결과 메시지를 확인하라고 안내하세요."}
        return {
            "ok": r.ok,
            "result": r.text,
            "choices": [
                {"key": c.key, "time": hhmm(c.board_at), "train_no": c.train_no, "status": c.status, "delay_min": round(c.delay / 60)}
                for c in r.choices
            ],
        }

    def trip_for_tool(self, chat: int, args: dict) -> dict:
        """commute_trip 도구의 엔진 호출(일회용 경로 안내 시작). 목록·버튼은 엔진이 보내고 여기서는 결과 문구만 돌려준다."""
        try:
            r = self.call(
                lambda: self.engine.start_trip(chat, args.get("from", ""), args.get("to", ""), args.get("via")),
                timeout=self.change_timeout,
            )
        except TimeoutError:
            return {"ok": False, "pending": True, "error": "아직 처리 중이에요. 다시 부르지 말고, 봇이 보내는 메시지를 확인하라고 안내하세요."}
        return {"ok": r.ok, "result": r.text}

    def pre_llm_call(self, platform: str = "", sender_id: str = "", **_) -> dict | None:
        """Hermes 훅. 허용 사용자의 메시지에 출근 메이트 메모(오늘 상태·역할·규칙)를 붙인다. 출근 전에도 붙인다. 실패하면 아무것도 붙이지 않는다."""
        if (platform or "").strip().lower() != "telegram":
            return None
        raw = str(sender_id or "").strip()
        if not raw.lstrip("-").isdigit() or int(raw) not in self.cfg.allowed:
            return None
        chat = int(raw)
        try:
            text = self.call(lambda: self.engine.status_context(chat), timeout=5)
        except Exception:
            log.debug("지금 상황 첨부 실패", exc_info=True)
            return None
        return {"context": text} if text else None

    # ------------------------------------------------------------------ 루프
    def _start_loops(self) -> None:
        if self._tasks:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # 이벤트 루프 밖에서 불렸으면 첫 업데이트(on_text/on_callback)에서 시작
            log.warning("이벤트 루프가 없어 주기 작업 시작을 첫 메시지까지 미뤄요")
            return
        self._capture_loop()
        self._tasks.append(loop.create_task(self._run(), name="commute_mate"))

    async def _run(self) -> None:
        try:
            await self.engine.recover()
        except Exception as e:
            log.exception("recover 실패")
            await self._dev_safe("recover", f"재시작 복구 예외: {type(e).__name__}: {e}")
        await asyncio.gather(self._every(TICK_S, self.engine.tick, first=10), self._every(MINUTE_S, self.engine.minute_check, first=5))

    async def _every(self, interval: float, fn, first: float) -> None:
        await asyncio.sleep(first)
        loop = asyncio.get_running_loop()
        while True:
            started = loop.time()
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("%s 실패", getattr(fn, "__name__", fn))
                await self._dev_safe(f"loop:{getattr(fn, '__name__', fn)}", f"주기 작업 예외: {type(e).__name__}: {e}")
            await asyncio.sleep(max(1.0, interval - (loop.time() - started)))

    async def _dev_safe(self, key: str, text: str) -> None:
        try:
            await self.engine._dev(key, text)
        except Exception:
            log.debug("개발자 알림 실패", exc_info=True)


_PLUGIN: CommutePlugin | None = None


def register(ctx) -> None:
    """Hermes가 시작할 때 한 번 부른다. 무거운 일(잠금·DB)은 텔레그램 연결 때(factory) 한다.

    CLI 같은 게이트웨이 밖 프로세스에서도 플러그인이 로드되므로, 여기서 잠금을 잡으면 안 된다."""
    global _PLUGIN
    for noisy in ("httpx", "httpcore"):
        if logging.getLogger(noisy).getEffectiveLevel() < logging.WARNING:
            logging.getLogger(noisy).setLevel(logging.WARNING)  # 서울 API 요청 URL에 키가 들어간다
    cfg = PluginConfig.load(dict(os.environ), hermes_home(), REPO_ROOT)
    problems = cfg.problems()
    if problems:
        log.error("출근 메이트를 켜지 않아요: %s", ", ".join(problems))
        return
    _PLUGIN = CommutePlugin(cfg)
    try:
        _PLUGIN.llm = ctx.llm  # 아침 브리핑 뉴스 요약 + 가입자 대화(가입자는 초대 코드가 있어야 생긴다)
    except Exception:
        log.warning("ctx.llm을 쓸 수 없어 브리핑은 헤드라인 그대로, 가입자 대화는 도움말로 답합니다", exc_info=True)
    ctx.register_platform_handler("telegram", _PLUGIN.factory)
    register_tools(ctx, cfg, _PLUGIN)
    ctx.register_hook("pre_llm_call", _PLUGIN.pre_llm_call)


TOOLSET = "commute"


def register_tools(ctx, cfg: PluginConfig, plugin: CommutePlugin | None = None) -> list[str]:
    """LLM 도구. 조회 3개 + plugin이 있으면 정정(commute_change)과 일회용 안내(commute_trip). 부른 사람(caller_chat)의 출근만 다룬다."""
    from commute_mate.tools import SCHEMAS, CommuteTools

    if cfg.owner is None:
        return []
    tools = CommuteTools(
        cfg.db_path, lambda: caller_chat(cfg),
        change=plugin.change_for_tool if plugin else None, trip=plugin.trip_for_tool if plugin else None,
    )
    names = []
    for name, handler in tools.handlers().items():
        spec = SCHEMAS[name]
        ctx.register_tool(
            name=name, toolset=TOOLSET, handler=handler, description=spec["description"],
            schema={"name": name, "description": spec["description"], "parameters": spec["parameters"]},
            emoji="\U0001f687",  # 🚇
        )
        names.append(name)
    return names
