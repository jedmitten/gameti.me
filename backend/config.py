from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # .env is shared with the Discord bot (DISCORD_TOKEN, GAMETIME_*): ignore its keys.
        extra="ignore",
    )

    # 32 random bytes as hex. Refuse to start without one: an empty or short key
    # would "encrypt" everything with a key anyone could rebuild.
    secret_key: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    platform_admin_username: str = ""
    db_path: str = "data/gametime.db"
    base_url: str = "http://localhost:8000"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "noreply@localhost"
    smtp_tls: bool = True


settings = Settings()
