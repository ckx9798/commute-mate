import pytest
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from commute_mate.messenger.base import SendBlocked, SendFailed, SendUnknown
from commute_mate.messenger.telegram import TelegramMessenger


class Msg:
    message_id = 42


class FakeBot:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0
        self.kw = []

    async def send_message(self, **kw):
        self.calls += 1
        self.kw.append(kw)
        if self.errors:
            raise self.errors.pop(0)
        return Msg()

    async def edit_message_text(self, **kw):
        if self.errors:
            raise self.errors.pop(0)


async def test_ok_returns_message_id():
    assert await TelegramMessenger(FakeBot([])).send(1, "hi", [[("a", "b")]]) == 42


async def test_timeout_is_unknown():
    with pytest.raises(SendUnknown):
        await TelegramMessenger(FakeBot([TimedOut()])).send(1, "hi")


async def test_network_and_forbidden_are_failed():
    for err in (NetworkError("down"), Forbidden("blocked"), BadRequest("bad")):
        with pytest.raises(SendFailed):
            await TelegramMessenger(FakeBot([err])).send(1, "hi")


async def test_forbidden_is_blocked_and_others_are_not():
    """텔레그램 Forbidden(봇 차단·탈퇴한 계정)은 SendBlocked로 따로 알린다(12/22: 차단한 가입자에게 매분 다시 보내며 개발 알림이 4번 옴)."""
    with pytest.raises(SendBlocked, match="Forbidden"):
        await TelegramMessenger(FakeBot([Forbidden("bot was blocked by the user")])).send(1, "hi")
    with pytest.raises(SendBlocked):
        await TelegramMessenger(FakeBot([Forbidden("bot was blocked by the user")])).edit(1, 2, "x")
    for err in (NetworkError("down"), BadRequest("bad")):
        with pytest.raises(SendFailed) as ei:
            await TelegramMessenger(FakeBot([err])).send(1, "hi")
        assert not isinstance(ei.value, SendBlocked)


async def test_retry_after_waits_then_retries_once():
    bot = FakeBot([RetryAfter(0)])
    assert await TelegramMessenger(bot).send(1, "hi") == 42 and bot.calls == 2


async def test_edit_not_modified_is_ignored():
    await TelegramMessenger(FakeBot([BadRequest("Message is not modified")])).edit(1, 2, "x")


async def test_ask_location_shows_location_and_cancel_keyboard():
    bot = FakeBot([])
    assert await TelegramMessenger(bot).ask_location(1, "눌러 주세요", "📍 지금 위치 보내기", "취소") == 42
    kb = bot.kw[0]["reply_markup"]
    assert isinstance(kb, ReplyKeyboardMarkup) and kb.one_time_keyboard and kb.resize_keyboard
    (loc,), (cancel,) = kb.keyboard
    assert loc.text == "📍 지금 위치 보내기" and loc.request_location
    assert cancel.text == "취소" and not cancel.request_location


async def test_close_keyboard_removes_reply_keyboard():
    bot = FakeBot([])
    await TelegramMessenger(bot).close_keyboard(1, "받았어요")
    assert isinstance(bot.kw[0]["reply_markup"], ReplyKeyboardRemove) and bot.kw[0]["text"] == "받았어요"


async def test_keyboard_messages_map_errors_like_send():
    with pytest.raises(SendUnknown):
        await TelegramMessenger(FakeBot([TimedOut()])).ask_location(1, "x", "a", "b")
    with pytest.raises(SendFailed):
        await TelegramMessenger(FakeBot([Forbidden("blocked")])).close_keyboard(1, "x")


async def test_send_silent_sets_disable_notification():
    bot = FakeBot([])
    m = TelegramMessenger(bot)
    await m.send(1, "x", silent=True)
    await m.send(1, "y")
    assert bot.kw[0]["disable_notification"] is True
    assert bot.kw[1].get("disable_notification", False) is False


async def test_fake_messenger_records_silent():
    from commute_mate.messenger.fake import FakeMessenger

    f = FakeMessenger()
    await f.send(1, "x", silent=True)
    await f.send(1, "y")
    assert f.sent[0].silent is True and f.sent[1].silent is False
