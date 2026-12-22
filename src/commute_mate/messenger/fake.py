"""테스트용 메신저. 보낸 메시지를 기록하고, 지정한 횟수만큼 실패를 흉내 낸다."""

from __future__ import annotations

from dataclasses import dataclass, field

from commute_mate.messenger.base import Buttons, SendBlocked, SendFailed, SendUnknown


@dataclass
class Sent:
    chat_id: int
    text: str
    buttons: Buttons | None
    message_id: int
    edits: list[str] = field(default_factory=list)
    keyboard: str | None = None  # "location": 위치 버튼을 띄움, "remove": 치움
    silent: bool = False  # 알림 소리 없이 보냄


class FakeMessenger:
    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self.fail_next: list[type[Exception]] = []
        self.blocked: set[int] = set()  # 봇을 차단한 chat: 보내기와 고쳐 쓰기가 늘 SendBlocked
        self._id = 100

    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None, silent: bool = False) -> int | None:
        if chat_id in self.blocked:
            raise SendBlocked("Forbidden: bot was blocked by the user")
        if self.fail_next:
            exc = self.fail_next.pop(0)
            if exc is SendUnknown:
                self._id += 1  # 실제로는 전달됐을 수도 있음
            raise exc("fake")
        self._id += 1
        self.sent.append(Sent(chat_id, text, buttons, self._id, silent=silent))
        return self._id

    async def ask_location(self, chat_id: int, text: str, button: str, cancel: str) -> int | None:
        mid = await self.send(chat_id, text)
        self.sent[-1].keyboard = "location"
        return mid

    async def close_keyboard(self, chat_id: int, text: str) -> int | None:
        mid = await self.send(chat_id, text)
        self.sent[-1].keyboard = "remove"
        return mid

    async def edit(self, chat_id: int, message_id: int, text: str, buttons: Buttons | None = None) -> None:
        if chat_id in self.blocked:
            raise SendBlocked("Forbidden: bot was blocked by the user")
        for s in self.sent:
            if s.message_id == message_id:
                s.edits.append(text)
                if buttons is not None:
                    s.buttons = buttons  # 텔레그램처럼 고쳐 쓰면 버튼도 바뀐다
                return
        raise SendFailed("no such message")

    def texts(self, chat_id: int | None = None) -> list[str]:
        return [s.text for s in self.sent if chat_id is None or s.chat_id == chat_id]

    def button_data(self, index: int = -1) -> list[str]:
        b = self.sent[index].buttons or []
        return [d for row in b for _, d in row]
