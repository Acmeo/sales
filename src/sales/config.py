from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SALES_")

    database_url: str
    echo_sql: bool = False

    catalog_base_url: str
    catalog_timeout_seconds: float = 5.0
    identity_base_url: str
    identity_timeout_seconds: float = 5.0
    payment_gateway_base_url: str
    payment_gateway_timeout_seconds: float = 10.0
    shipping_carrier_base_url: str
    shipping_carrier_timeout_seconds: float = 10.0

    redis_url: str
    outbox_stream_prefix: str = "sales"

    sales_api_host: str = "0.0.0.0"  # noqa: S104  bind-all in container
    sales_api_port: int = 8000
    payment_handler_poll_interval_seconds: float = 5.0
    payment_handler_batch_size: int = 10
    outbox_relay_poll_interval_seconds: float = 1.0
    outbox_relay_batch_size: int = 100
    shipping_dispatcher_poll_interval_seconds: float = 5.0
    shipping_dispatcher_batch_size: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
