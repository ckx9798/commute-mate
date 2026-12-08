"""메신저 어댑터 인터페이스. 텔레그램 구현과 테스트용 가짜 구현이 있다."""

from __future__ import annotations

from typing import Protocol

Buttons = list[list[tuple[str, str]]]


class SendUnknown(Exception):
    """요청은 나갔지만 수락 여부를 모름(타임아웃). 재전송하면 중복될 수 있다."""


class SendFailed(Exception):
    """보내지 못한 것이 확실함(연결 실패, 차단 등)."""


class Messenger(Protocol):
    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None) -> int | None: ...

    async def edit(self, chat_id: int, message_id: int, text: str, buttons: Buttons | None = None) -> None: ...
