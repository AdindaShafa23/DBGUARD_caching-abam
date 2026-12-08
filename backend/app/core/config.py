"""Application configuration loaded from environment variables (.env supported)."""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Later files win: backend/.env overrides the repository-root .env when running without Docker.
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    # --- Database (isolated experimental database only) ---
    database_url: str = Field(
        default="postgresql+psycopg://dbguard:dbguard_dev_pw@localhost:5432/dbguard_lab"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 5

    # --- Services ---
    api_port: int = 8000
    prometheus_url: str = "http://localhost:9090"
    grafana_public_url: str = "http://localhost:3000"
    prometheus_public_url: str = "http://localhost:9090"
    cors_origins: str = "http://localhost:5173,http://localhost:8080,http://localhost:4173"
    environment_name: str = "local-lab"
    report_timezone: str = "Asia/Jakarta"   # time zone used in incident report text

    # --- Default thresholds (overridable at runtime via /api/settings) ---
    slow_query_threshold: float = 2.0          # seconds, warning
    slow_query_critical_threshold: float = 5.0  # seconds, critical
    connection_warning_threshold: float = 70.0  # percent
    connection_critical_threshold: float = 90.0  # percent
    monitoring_interval: int = 10               # seconds (agent)
    sampler_interval: int = 5                   # seconds (dashboard history)

    # --- Safety limits ---
    max_virtual_users: int = 100
    max_simulation_duration: int = 300
    max_connection_pressure: int = 70
    statement_timeout_ms: int = 30000
    k6_binary: str = "k6"
    k6_target_url: str = "http://localhost:8000"
    k6_max_vus: int = 100
    k6_max_duration: int = 300

    # --- Agent ---
    agent_embedded: bool = False   # run the agent inside the API process (dev convenience)
    agent_autostart: bool = True

    # --- Email (optional) ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_from: str = "dbguard@localhost"
    alert_email: str = ""

    # --- Intervention (P2, dry-run unless explicitly enabled) ---
    intervention_enabled: bool = False

    @property
    def psycopg_dsn(self) -> str:
        """Plain libpq DSN for raw psycopg connections."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")

    @property
    def db_name(self) -> str:
        return self.database_url.rsplit("/", 1)[-1].split("?")[0]


@lru_cache
def get_settings() -> Settings:
    return Settings()
