"""Configuración de la app, leída de variables de entorno o del fichero .env.

pydantic-settings valida los tipos al arrancar: si falta DATABASE_URL,
la app falla en el arranque con un error claro, no a mitad de una petición.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


@lru_cache
def get_settings() -> Settings:
    return Settings()
