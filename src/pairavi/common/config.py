"""Settings shared by every Pairavi service. All values come from PAIRAVI_* env vars."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PAIRAVI_", env_file=".env", extra="ignore")

    env: str = "development"  # development | staging | production
    log_level: str = "INFO"
    # e.g. postgresql+asyncpg://pairavi_app:***@localhost:5432/pairavi
    database_url: str = ""
    migration_database_url: str = ""
    test_database_url: str = ""
    test_migration_url: str = ""
    redis_url: str = ""
    # Filled in by Module 1 (tenancy, auth, entitlement)
    oidc_issuer: str = ""
    entitlement_public_key: str = ""

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
