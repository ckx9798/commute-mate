"""환경변수 설정. .env 파일이나 docker compose의 env_file로 넣는다. 토큰·키는 코드·이미지에 넣지 않는다."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True)

    telegram_bot_token: str
    allowed_chat_ids: str = ""  # 쉼표로 구분. 비어 있으면 설정 모드(/start에 chat_id를 알려 줌)
    dev_chat_id: int | None = None
    seoul_general_key: str
    seoul_realtime_key: str | None = None
    kric_service_key: str | None = None  # 새 노선(수인분당·신분당 등) 시간표. 없으면 1~9호선만
    db_path: str = "/data/commute.db"
    lock_path: str = "/data/bot.lock"
    log_level: str = "INFO"

    @property
    def allowed(self) -> set[int]:
        return {int(x) for x in self.allowed_chat_ids.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}
