import pytest
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from commute_mate.messenger.base import SendFailed, SendUnknown
from commute_mate.messenger.telegram import TelegramMessenger


class Msg:
    message_id = 42


class FakeBot:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    async def send_message(self, **kw):
        self.calls += 1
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


async def test_retry_after_waits_then_retries_once():
    bot = FakeBot([RetryAfter(0)])
    assert await TelegramMessenger(bot).send(1, "hi") == 42 and bot.calls == 2


async def test_edit_not_modified_is_ignored():
    await TelegramMessenger(FakeBot([BadRequest("Message is not modified")])).edit(1, 2, "x")
