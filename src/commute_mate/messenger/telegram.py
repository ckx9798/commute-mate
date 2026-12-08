"""텔레그램 어댑터. 텔레그램 예외를 발송 계약(SendUnknown/SendFailed)으로 바꾼다.

- TimedOut: 요청은 나갔을 수 있음 → SendUnknown (재전송하면 중복 가능)
- RetryAfter: 기다렸다 1회 재시도
- 그 밖의 NetworkError, Forbidden(차단), BadRequest → SendFailed
"""

from __future__ import annotations

import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from commute_mate.messenger.base import Buttons, SendFailed, SendUnknown


def _markup(buttons: Buttons | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data) for label, data in row] for row in buttons])


class TelegramMessenger:
    def __init__(self, bot):
        self.bot = bot

    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None) -> int | None:
        for attempt in (1, 2):
            try:
                msg = await self.bot.send_message(chat_id=chat_id, text=text, reply_markup=_markup(buttons))
                return msg.message_id
            except TimedOut as e:
                raise SendUnknown(str(e)) from None
            except RetryAfter as e:
                if attempt == 2:
                    raise SendFailed(f"retry_after {e.retry_after}") from None
                wait = e.retry_after.total_seconds() if hasattr(e.retry_after, "total_seconds") else float(e.retry_after)
                await asyncio.sleep(min(wait, 10))
            except (Forbidden, BadRequest, NetworkError) as e:
                raise SendFailed(f"{type(e).__name__}: {e}") from None
        return None

    async def edit(self, chat_id: int, message_id: int, text: str, buttons: Buttons | None = None) -> None:
        try:
            await self.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=_markup(buttons))
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return
            raise SendFailed(str(e)) from None
        except TimedOut as e:
            raise SendUnknown(str(e)) from None
        except (Forbidden, NetworkError, RetryAfter) as e:
            raise SendFailed(f"{type(e).__name__}: {e}") from None
