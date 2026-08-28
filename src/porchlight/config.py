"""Settings, read from the environment."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    model: str = "qwen3:8b"
    ollama_url: str = "http://127.0.0.1:11434"
    database: str = "var/porchlight.db"
    live_maps: bool = False
    origins: tuple[str, ...] = ("http://localhost:5180", "http://127.0.0.1:5180")

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        origins = env("PORCHLIGHT_ORIGINS")
        return cls(
            model=env("PORCHLIGHT_MODEL", cls.model),
            ollama_url=env("PORCHLIGHT_OLLAMA_URL", cls.ollama_url),
            database=env("PORCHLIGHT_DATABASE", cls.database),
            live_maps=env("PORCHLIGHT_LIVE_MAPS", "0") == "1",
            origins=tuple(o.strip() for o in origins.split(",")) if origins else cls.origins,
        )
