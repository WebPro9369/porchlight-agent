"""Settings, read from the environment."""

import os
from dataclasses import dataclass


def _count(name: str) -> int:
    """A limit. A typo stops the server from starting, because running without the limit could cost money."""
    text = os.environ.get(name, "").strip() or "0"
    if not text.isdecimal():
        raise ValueError(f"{name} must be a whole number, or 0 for no limit, not {text!r}.")
    return int(text)


@dataclass(frozen=True)
class Settings:
    provider: str = "ollama"
    model: str = "qwen3:8b"
    model_url: str = ""
    database: str = "var/porchlight.db"
    listings: str = ""
    live_maps: bool = False
    origins: tuple[str, ...] = ("http://localhost:5180", "http://127.0.0.1:5180")
    # For a public copy. 0 means no limit.
    daily_answers: int = 0
    visitor_answers: int = 0
    address_answers: int = 0
    address_requests: int = 0  # a minute
    address_header: str = ""  # set by the proxy in front, such as Fly-Client-IP
    keep_days: int = 0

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
            daily_answers=_count("PORCHLIGHT_DAILY_ANSWERS"),
            visitor_answers=_count("PORCHLIGHT_VISITOR_ANSWERS"),
            address_answers=_count("PORCHLIGHT_ADDRESS_ANSWERS"),
            address_requests=_count("PORCHLIGHT_ADDRESS_REQUESTS"),
            address_header=env("PORCHLIGHT_ADDRESS_HEADER", ""),
            keep_days=_count("PORCHLIGHT_KEEP_DAYS"),
        )
