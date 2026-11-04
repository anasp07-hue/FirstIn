"""API keys for the search sources, read from `.env` (spec §8).

`repr=False` keeps the values out of any repr, log line or traceback that prints the object.
Adapters get plain strings from it, so they don't depend on the settings machinery.
"""

from dataclasses import dataclass, field

from pydantic import SecretStr

from app.settings import EnvSettings


def _value(secret: SecretStr | None) -> str | None:
    return (secret.get_secret_value().strip() or None) if secret is not None else None


@dataclass(frozen=True)
class SourceKeys:
    adzuna_app_id: str | None = field(default=None, repr=False)
    adzuna_app_key: str | None = field(default=None, repr=False)
    jooble_api_key: str | None = field(default=None, repr=False)
    muse_api_key: str | None = field(default=None, repr=False)
    himalayas_api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_settings(cls, settings: EnvSettings) -> "SourceKeys":
        return cls(
            adzuna_app_id=_value(settings.adzuna_app_id),
            adzuna_app_key=_value(settings.adzuna_app_key),
            jooble_api_key=_value(settings.jooble_api_key),
            muse_api_key=_value(settings.muse_api_key),
            himalayas_api_key=_value(settings.himalayas_api_key),
        )

    def secrets(self) -> list[str]:
        """Every key that's set, for PoliteHttp to scrub from error messages."""
        values = (
            self.adzuna_app_id,
            self.adzuna_app_key,
            self.jooble_api_key,
            self.muse_api_key,
            self.himalayas_api_key,
        )
        return [value for value in values if value]
