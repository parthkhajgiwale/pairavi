"""Settings shared by every Pairavi service. All values come from PAIRAVI_* env vars."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PAIRAVI_", env_file=".env", extra="ignore")

    env: str = "development"  # development | staging | production
    log_level: str = "INFO"

    # Database
    # e.g. postgresql+asyncpg://pairavi_app:***@localhost:5432/pairavi
    database_url: str = ""
    migration_database_url: str = ""
    test_database_url: str = ""
    test_migration_url: str = ""
    redis_url: str = ""

    # Sign-in tokens. Production: issued by Keycloak (public key / JWKS). Development: issued
    # by scripts/dev_token.py with the private key below. Services only ever need the PUBLIC key.
    auth_issuer: str = "pairavi-dev"
    auth_audience: str = "pairavi"
    auth_algorithm: str = "EdDSA"
    auth_public_key_file: str = ""
    auth_private_key_file: str = ""  # development token script only

    # Entitlement claims. Signed by the entitlement service (private key), verified by the
    # gateway and every model server (public key).
    entitlement_public_key_file: str = ""
    entitlement_private_key_file: str = ""  # entitlement service only
    entitlement_claim_ttl_seconds: int = 900  # 15 minutes
    grace_period_days: int = 7

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
