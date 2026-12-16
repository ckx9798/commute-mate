"""실행 진입점: python -m commute_mate.main  (점검만: --check)"""

from __future__ import annotations

import logging
import os
import sys

from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, Defaults, MessageHandler, filters
from telegram.error import Conflict

from commute_mate.assemble import build_engine
from commute_mate.clock import KST
from commute_mate.engine import Engine
from commute_mate.messenger.telegram import TelegramMessenger
from commute_mate.settings import Settings

log = logging.getLogger("commute_mate")


def acquire_lock(path: str):
    """같은 데이터 폴더로 두 번째 프로세스가 뜨지 못하게 한다(두 봇이 같은 알림을 보내는 것 방지)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fh = open(path, "a+")
    try:
        import fcntl

        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:  # Windows에서 Docker 없이 실행할 때
        import msvcrt

        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit("다른 봇 프로세스가 이미 실행 중이에요.")
    except OSError:
        sys.exit("다른 봇 프로세스가 이미 실행 중이에요.")
    return fh


def setup_logging(level: str) -> None:
    logging.basicConfig(level=level, format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
    for noisy in ("httpx", "httpcore", "telegram", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)  # 요청 URL에 봇 토큰·서울 키가 들어간다


def build(settings: Settings) -> tuple[Application, Engine]:
    app = Application.builder().token(settings.telegram_bot_token).defaults(Defaults(tzinfo=KST)).build()
    engine = build_engine(
        db_path=settings.db_path,
        general_key=settings.seoul_general_key,
        realtime_key=settings.seoul_realtime_key,
        kric_key=settings.kric_service_key,
        messenger=TelegramMessenger(app.bot),
        allowed=settings.allowed,
        dev_chat_id=settings.dev_chat_id,
    )
    setup_mode = not settings.allowed

    async def on_text(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        chat = update.effective_chat.id
        if setup_mode:
            await msg.reply_text(f"설정 모드예요. 이 대화의 chat_id는 {chat} 입니다. .env의 ALLOWED_CHAT_IDS에 넣고 봇을 다시 시작해 주세요.")
            return
        await engine.on_text(chat, msg.text or "", msg.date)

    async def on_location(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        loc = update.effective_message.location
        if not setup_mode:
            await engine.on_location(update.effective_chat.id, loc.latitude, loc.longitude)

    async def on_callback(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        q = update.callback_query
        toast = await engine.on_callback(update.effective_chat.id, q.data or "")
        await q.answer(toast or None)

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        err = context.error
        if isinstance(err, Conflict):
            log.error("다른 인스턴스가 같은 토큰으로 polling 중이라 종료합니다")
            context.application.stop_running()
            return
        log.exception("처리 안 된 예외", exc_info=err)
        await engine._dev("unhandled", f"처리 안 된 예외: {type(err).__name__}: {err}")

    async def minute_job(_: ContextTypes.DEFAULT_TYPE) -> None:
        await engine.minute_check()

    async def tick_job(_: ContextTypes.DEFAULT_TYPE) -> None:
        await engine.tick()

    async def post_init(application: Application) -> None:
        await engine.recover()

    app.post_init = post_init
    app.add_handler(MessageHandler(filters.TEXT, on_text))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.LOCATION, on_location))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_error_handler(on_error)
    jk = {"misfire_grace_time": 120, "coalesce": True, "max_instances": 1}
    app.job_queue.run_repeating(minute_job, interval=60, first=5, job_kwargs=jk)
    app.job_queue.run_repeating(tick_job, interval=15, first=10, job_kwargs=jk)
    return app, engine


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level)
    if "--check" in sys.argv:
        app, _ = build(settings)
        print(f"OK: 허용 chat {sorted(settings.allowed) or '없음(설정 모드)'}, 실시간 키 {'있음' if settings.seoul_realtime_key else '없음'}, KRIC 키 {'있음' if settings.kric_service_key else '없음'}, DB {settings.db_path}")
        return
    lock = acquire_lock(settings.lock_path)  # noqa: F841  프로세스가 끝날 때까지 잡고 있는다
    app, _ = build(settings)
    log.info("봇 시작")
    app.run_polling(drop_pending_updates=False, allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
