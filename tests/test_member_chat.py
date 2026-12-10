"""가입자 대화: 엔진이 못 알아듣는 가입자의 문장은 도구 없는 저렴한 모델로 답한다.

모델에는 그 사람 자신의 출근 정보만 넘긴다. 하루 질문 수에 상한이 있고, 실패하면 도움말로 답한다.
"""

import json

import pytest

from commute_mate import messages as M
from commute_mate.clock import FakeClock
from commute_mate.engine import Engine, EngineConfig
from commute_mate.member_chat import MemberChat
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.store import Store
from tests.test_engine import DEV, ROUTE, USER, FakeDirectory, FakePositions, FakeTimetables, kst

FRIEND = 701


class FakeLLM:
    def __init__(self, reply="08:16에 나가면 돼요.", fail=False):
        self.reply, self.fail, self.calls = reply, fail, []

    async def __call__(self, messages):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("model down")
        return self.reply


@pytest.fixture
def cenv():
    clock = FakeClock(kst(2026, 12, 9, 7, 50))
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    store.add_member(FRIEND)
    store.save_route(FRIEND, ROUTE)
    msgr = FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(),
                 EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV, invite_code="c"))
    llm = FakeLLM()
    eng.member_chat = MemberChat(llm, store, clock, daily_limit=2)
    return eng, store, msgr, clock, llm


async def test_member_question_is_answered_with_own_commute_only(cenv):
    eng, store, msgr, clock, llm = cenv
    other_route = {**ROUTE, "depart_time": "07:00"}
    store.save_route(USER, other_route)
    await eng.on_text(FRIEND, "오늘 몇 시에 나가?")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "08:16에 나가면 돼요."
    msgs = llm.calls[0]
    assert msgs[0]["role"] == "system" and msgs[-1] == {"role": "user", "content": "오늘 몇 시에 나가?"}
    info = json.loads(msgs[1]["content"].split("\n", 1)[1])
    assert info["route"]["depart_time"] == ROUTE["depart_time"] and "07:00" not in msgs[1]["content"]
    assert set(info) == {"route", "today", "history"}


async def test_zero_daily_limit_means_unlimited(cenv):
    eng, store, msgr, clock, llm = cenv
    eng.member_chat.daily_limit = 0
    for _ in range(30):
        await eng.on_text(FRIEND, "질문")
        await eng.drain()
    assert len(llm.calls) == 30


async def test_general_questions_go_to_model_with_commute_info_as_background(cenv):
    eng, store, msgr, clock, llm = cenv
    await eng.on_text(FRIEND, "파이썬으로 리스트 뒤집는 법 알려줘")
    await eng.drain()
    assert len(llm.calls) == 1 and "출근 외" in llm.calls[0][0]["content"]


async def test_new_command_clears_conversation(cenv):
    eng, store, msgr, clock, llm = cenv
    await eng.on_text(FRIEND, "첫 질문")
    await eng.drain()
    await eng.on_text(FRIEND, "/new")
    assert msgr.texts(FRIEND)[-1] == M.CHAT_NEW and eng.member_chat.history(FRIEND) == []
    assert len(llm.calls) == 1


async def test_daily_limit_then_notice(cenv):
    eng, store, msgr, clock, llm = cenv
    for _ in range(3):
        await eng.on_text(FRIEND, "질문")
        await eng.drain()
    assert len(llm.calls) == 2 and msgr.texts(FRIEND)[-1] == M.chat_limit(2)
    clock.set(kst(2026, 12, 10, 7, 50))  # 다음 날 다시 된다
    await eng.on_text(FRIEND, "질문")
    await eng.drain()
    assert len(llm.calls) == 3


async def test_markdown_is_stripped_for_telegram(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "**월곡역**에서 __6호선__을 타요. `1-1`"
    await eng.on_text(FRIEND, "경로")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "월곡역에서 6호선을 타요. 1-1"


async def test_code_fences_are_removed_with_language_tag(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "이렇게요.\n```python\nx = a[::-1]\n```\n끝"
    await eng.on_text(FRIEND, "코드")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "이렇게요.\nx = a[::-1]\n끝"


@pytest.mark.parametrize("reply", [
    "출근 시각을 09:00으로 바꿨어요. 알림은 08:45에 보내도록 맞췄어요.",
    "탑승역을 잠실에서 강남역으로 변경했어요.",
    "토요일도 알림을 받도록 설정했습니다.",
])
async def test_answer_claiming_a_settings_change_is_replaced(cenv, reply):
    """도구가 없는 모델이 설정을 바꿨다고 하면 거짓말이다. 고정 안내로 바꾼다(12/11 실제 모델에서 나옴)."""
    eng, store, msgr, clock, llm = cenv
    llm.reply = reply
    await eng.on_text(FRIEND, "출근 시각을 9시로 바꿔 줘")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == M.CHAT_CANT_CHANGE
    assert "/start" in M.CHAT_CANT_CHANGE
    assert store.get_route(FRIEND) == ROUTE


async def test_change_request_without_start_hint_gets_hint_appended(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "여기서는 출근 시각 설정을 직접 바꿀 수 없어요."
    await eng.on_text(FRIEND, "출근 시각을 9시로 바꿔 줘")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "여기서는 출근 시각 설정을 직접 바꿀 수 없어요.\n" + M.CHAT_CHANGE_HINT


async def test_change_request_already_mentioning_start_is_kept(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "여기서는 못 바꿔요. /start로 다시 등록하면 돼요."
    await eng.on_text(FRIEND, "토요일도 알림 받게 바꿔줘")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "여기서는 못 바꿔요. /start로 다시 등록하면 돼요."


async def test_unrelated_answers_are_untouched(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "문장을 이렇게 바꿨어요: 안녕하세요."  # 설정 요청이 아니면 '바꿨어요'도 그대로 둔다
    await eng.on_text(FRIEND, "이 문장 존댓말로 고쳐 줘: 안녕")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == "문장을 이렇게 바꿨어요: 안녕하세요."


async def test_model_failure_falls_back_to_help(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.fail = True
    await eng.on_text(FRIEND, "질문")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == M.HELP


async def test_long_question_and_answer_are_trimmed(cenv):
    eng, store, msgr, clock, llm = cenv
    llm.reply = "가" * 5000
    await eng.on_text(FRIEND, "나" * 3000)
    await eng.drain()
    assert len(llm.calls[0][-1]["content"]) == 2000
    assert len(msgr.texts(FRIEND)[-1]) <= 3500


async def test_config_users_and_engine_words_do_not_use_member_chat(cenv):
    eng, store, msgr, clock, llm = cenv
    await eng.on_text(USER, "오늘 몇 시에 나가?")  # 허용 목록 사람은 Hermes가 답한다(엔진은 도움말)
    await eng.on_text(FRIEND, "집 위치")
    await eng.drain()
    assert llm.calls == []


async def test_without_member_chat_member_gets_help(cenv):
    eng, store, msgr, clock, llm = cenv
    eng.member_chat = None
    await eng.on_text(FRIEND, "질문")
    await eng.drain()
    assert msgr.texts(FRIEND)[-1] == M.HELP


async def test_follow_up_sees_own_recent_turns_only(cenv):
    eng, store, msgr, clock, llm = cenv
    store.add_member(702)
    await eng.on_text(FRIEND, "첫 질문")
    await eng.drain()
    await eng.on_text(702, "남의 질문")
    await eng.drain()
    await eng.on_text(FRIEND, "그럼 그 다음은?")
    await eng.drain()
    turns = [m for m in llm.calls[-1] if m["role"] != "system"]
    assert turns == [
        {"role": "user", "content": "첫 질문"},
        {"role": "assistant", "content": "08:16에 나가면 돼요."},
        {"role": "user", "content": "그럼 그 다음은?"},
    ]


async def test_history_is_capped_and_forgotten_on_leave(cenv):
    eng, store, msgr, clock, llm = cenv
    eng.member_chat.daily_limit = 50
    for i in range(12):
        await eng.on_text(FRIEND, f"q{i}")
        await eng.drain()
    turns = [m for m in llm.calls[-1] if m["role"] != "system"]
    assert len(turns) == 21 and turns[-1]["content"] == "q11"  # 앞의 10턴(20개) + 지금 질문
    clock.set(kst(2026, 12, 10, 7, 50))  # 날이 바뀌어도 대화는 이어진다
    assert len(eng.member_chat.history(FRIEND)) == 20
    await eng.on_text(FRIEND, "/leave")
    assert len(eng.member_chat.history(FRIEND)) == 20  # 묻기만 했으니 아직 기억한다
    await eng.on_callback(FRIEND, "lv:yes")
    assert eng.member_chat.history(FRIEND) == []
