from commute_mate.settings import Settings


def test_empty_optional_values_from_env_example_do_not_crash(monkeypatch):
    # .env.example을 그대로 복사하면 DEV_CHAT_ID=, ALLOWED_CHAT_IDS=, SEOUL_REALTIME_KEY= 가 빈 문자열로 들어온다
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:x")
    monkeypatch.setenv("SEOUL_GENERAL_KEY", "k")
    monkeypatch.setenv("DEV_CHAT_ID", "")
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "")
    monkeypatch.setenv("SEOUL_REALTIME_KEY", "")
    s = Settings(_env_file=None)
    assert s.dev_chat_id is None and s.allowed == set() and not s.seoul_realtime_key


def test_allowed_ids_parsed(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:x")
    monkeypatch.setenv("SEOUL_GENERAL_KEY", "k")
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "123, 456")
    assert Settings(_env_file=None).allowed == {123, 456}
