"""텔레그램 어댑터. 텔레그램 예외를 발송 계약(SendUnknown/SendFailed)으로 바꾼다.

- TimedOut: 요청은 나갔을 수 있음 → SendUnknown (재전송하면 중복 가능)
- RetryAfter: 기다렸다 1회 재시도
- Forbidden(봇 차단, 탈퇴한 계정) → SendBlocked(SendFailed의 한 종류). 다시 보내도 가지 않는다
- 그 밖의 NetworkError, BadRequest → SendFailed
"""

from __future__ import annotations

import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from commute_mate.messenger.base import Buttons, SendBlocked, SendFailed, SendUnknown


def _markup(buttons: Buttons | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data) for label, data in row] for row in buttons])


class TelegramMessenger:
    def __init__(self, bot):
        self.bot = bot

    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None, silent: bool = False) -> int | None:
        return await self._send(chat_id, text, _markup(buttons), silent)

    async def ask_location(self, chat_id: int, text: str, button: str, cancel: str) -> int | None:
        """입력창 자리에 위치 버튼(누르면 텔레그램 앱이 GPS 위치를 보냄)과 취소 버튼을 띄운다."""
        kb = ReplyKeyboardMarkup(
            [[KeyboardButton(button, request_location=True)], [KeyboardButton(cancel)]], resize_keyboard=True, one_time_keyboard=True,
        )
        return await self._send(chat_id, text, kb)

    async def close_keyboard(self, chat_id: int, text: str) -> int | None:
        """입력창 자리의 버튼을 치우는 메시지."""
        return await self._send(chat_id, text, ReplyKeyboardRemove())

    async def _send(self, chat_id: int, text: str, markup, silent: bool = False) -> int | None:
        extra = {"disable_notification": True} if silent else {}
        for attempt in (1, 2):
            try:
                msg = await self.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup, **extra)
                return msg.message_id
            except TimedOut as e:
                raise SendUnknown(str(e)) from None
            except RetryAfter as e:
                if attempt == 2:
                    raise SendFailed(f"retry_after {e.retry_after}") from None
                wait = e.retry_after.total_seconds() if hasattr(e.retry_after, "total_seconds") else float(e.retry_after)
                await asyncio.sleep(min(wait, 10))
            except Forbidden as e:
                raise SendBlocked(f"Forbidden: {e}") from None
            except (BadRequest, NetworkError) as e:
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
        except Forbidden as e:
            raise SendBlocked(f"Forbidden: {e}") from None
        except (NetworkError, RetryAfter) as e:
            raise SendFailed(f"{type(e).__name__}: {e}") from None
