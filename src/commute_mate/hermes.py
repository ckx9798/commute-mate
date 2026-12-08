"""Hermes Agent 플러그인 본체. Hermes 게이트웨이가 텔레그램을 받고, 출근 메이트 엔진은 그 안에서 돈다.

- 엔진이 처리하는 문장(/start, 나가요·탔어요, 진행 중인 등록 입력)과 엔진 버튼은 LLM을 거치지 않고 엔진으로 간다.
  PTB는 그룹마다 처음 맞는 핸들러 하나만 부르고, 플러그인 핸들러는 Hermes 기본 핸들러보다 앞에 붙는다.
- 그 밖의 문장은 Hermes(LLM)로 간다. 허용 목록 밖 사람의 문장은 엔진이 잡지 않으므로 Hermes 사용자 확인이 막는다.
- Hermes의 /status와 겹치지 않게 엔진의 개발자 상태 명령은 /cmstatus로 받는다.
- 15초 tick, 60초 minute_check, 시작 시 recover를 게이트웨이 이벤트 루프 위의 태스크로 돌린다.
- LLM 조회 도구 3개(commute_route, commute_today, commute_history)를 "commute" 도구 묶음으로 등록한다(읽기 전용).
- 단독 봇과 같은 잠금 파일을 잡아, 같은 DB로 엔진 두 개가 동시에 돌지 않게 한다.

설정은 이 레포의 .env(단독 봇과 같은 파일)에서 읽는다. 프로세스 환경변수가 있으면 그것이 이기고,
레포 .env에 없는 값은 $HERMES_HOME/.env에서 찾는다.
  SEOUL_GENERAL_KEY(필수), SEOUL_REALTIME_KEY
  허용 chat: COMMUTE_ALLOWED_CHAT_IDS → 레포 .env의 ALLOWED_CHAT_IDS → Hermes의 TELEGRAM_ALLOWED_USERS
  개발자 chat: COMMUTE_DEV_CHAT_ID → 레포 .env의 DEV_CHAT_ID → 허용 목록의 첫 번째
  DB·잠금: COMMUTE_DB_PATH, COMMUTE_LOCK_PATH(기본: 레포의 data/commute.db, data/bot.lock)
  봇 토큰은 Hermes 것을 쓴다(레포 .env의 TELEGRAM_BOT_TOKEN은 단독 실행용).
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger("commute_mate.hermes")

TICK_S = 15
MINUTE_S = 60
STATUS_ALIAS = "/cmstatus"
REPO_ROOT = Path(__file__).resolve().parents[2]  # src/commute_mate/hermes.py → 레포


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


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
            )
        return True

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

        app.add_handler(MessageHandler(filters.TEXT & _Claims(name="commute_mate_claims"), self.on_text))
        app.add_handler(CallbackQueryHandler(self.on_callback, pattern=self.engine.claims_callback))
        self._start_loops()
        log.info("출근 메이트 연결: 허용 %s, DB %s, 실시간 키 %s", sorted(self.cfg.allowed), self.cfg.db_path,
                 "있음" if self.cfg.realtime_key else "없음")

    async def on_text(self, update, context=None) -> None:
        self._start_loops()
        msg = update.effective_message
        try:
            await self.engine.on_text(update.effective_chat.id, engine_text(msg.text or ""), msg.date)
        except Exception as e:
            log.exception("on_text 실패")
            await self._dev_safe("on_text", f"문장 처리 예외: {type(e).__name__}: {e}")

    async def on_callback(self, update, context=None) -> None:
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

    # ------------------------------------------------------------------ 루프
    def _start_loops(self) -> None:
        if self._tasks:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # 이벤트 루프 밖에서 불렸으면 첫 업데이트(on_text/on_callback)에서 시작
            log.warning("이벤트 루프가 없어 주기 작업 시작을 첫 메시지까지 미뤄요")
            return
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
    ctx.register_platform_handler("telegram", _PLUGIN.factory)
    register_tools(ctx, cfg)


TOOLSET = "commute"


def register_tools(ctx, cfg: PluginConfig) -> list[str]:
    """LLM 조회 도구 3개(읽기 전용). LLM에는 Hermes 허용 사용자(소유자)만 닿으므로 소유자의 기록만 조회한다."""
    from commute_mate.tools import SCHEMAS, CommuteTools

    owner = cfg.owner
    if owner is None:
        return []
    tools = CommuteTools(cfg.db_path, owner)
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
