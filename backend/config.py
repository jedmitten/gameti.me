from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # .env is shared with the Discord bot (DISCORD_TOKEN, GAMETIME_*): ignore its keys.
        extra="ignore",
    )

    secret_key: str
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
