"""메신저 어댑터 인터페이스. 텔레그램 구현과 테스트용 가짜 구현이 있다."""

from __future__ import annotations

from typing import Protocol

Buttons = list[list[tuple[str, str]]]


class SendUnknown(Exception):
    """요청은 나갔지만 수락 여부를 모름(타임아웃). 재전송하면 중복될 수 있다."""


class SendFailed(Exception):
    """보내지 못한 것이 확실함(연결 실패, 차단 등)."""


class SendBlocked(SendFailed):
    """받는 사람이 봇을 막았음(차단, 탈퇴한 계정). 다시 보내도 가지 않는다."""


class Messenger(Protocol):
    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None, silent: bool = False) -> int | None:
        """silent: 알림 소리 없이 보낸다(아침 브리핑)."""
        ...

    async def edit(self, chat_id: int, message_id: int, text: str, buttons: Buttons | None = None) -> None: ...

    async def ask_location(self, chat_id: int, text: str, button: str, cancel: str) -> int | None:
        """입력창 자리에 위치 버튼과 취소 버튼을 띄운다(인라인 버튼과 한 메시지에 못 붙인다)."""
        ...

    async def close_keyboard(self, chat_id: int, text: str) -> int | None:
        """입력창 자리의 버튼을 치우는 메시지를 보낸다."""
        ...
