from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/code2escape"
    front_origin: str = "http://localhost:5173"
    session_secret: str = "change-me"
    demo_login: bool = True
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    # ElevenLabs (narración de la teoría). La clave solo vive aquí, nunca en el navegador.
    eleven_labs_key: str = ""
    eleven_labs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    eleven_labs_model: str = "eleven_multilingual_v2"
    auth0_domain: str = ""
    auth0_client_id: str = ""
    auth0_client_secret: str = ""

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        # Tiger Data hands out postgres:// URLs; SQLAlchemy needs the driver in the scheme.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url.removeprefix(prefix)
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
