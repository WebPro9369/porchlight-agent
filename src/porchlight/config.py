"""Settings, read from the environment."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    provider: str = "ollama"
    model: str = "qwen3:8b"
    model_url: str = ""
    database: str = "var/porchlight.db"
    listings: str = ""
    live_maps: bool = False
    origins: tuple[str, ...] = ("http://localhost:5180", "http://127.0.0.1:5180")

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        provider = env("PORCHLIGHT_PROVIDER", cls.provider)
        origins = env("PORCHLIGHT_ORIGINS")
        return cls(
            provider=provider,
            model=env("PORCHLIGHT_MODEL", cls.model if provider == "ollama" else ""),
            model_url=env("PORCHLIGHT_MODEL_URL", ""),
            database=env("PORCHLIGHT_DATABASE", cls.database),
            listings=env("PORCHLIGHT_LISTINGS", ""),
            live_maps=env("PORCHLIGHT_LIVE_MAPS", "0") == "1",
            origins=tuple(o.strip() for o in origins.split(",")) if origins else cls.origins,
        )
