"""Credentials for integrations. Nothing secret is stored in the database.

* Connector passwords and provider keys live in environment variables (or whatever secret
  manager populates them). An integration only stores the *name* of its variable, and the
  name must start with ``ITW_SECRET_`` so a misconfigured integration cannot read unrelated
  process settings such as ``DATABASE_URL``.
* Webhook signing secrets are derived: HMAC-SHA256(INTEGRATIONS_SECRET_KEY,
  "webhook:<endpoint id>:<version>"). Rotating bumps the version; changing the key rotates
  every endpoint at once.
"""

import hashlib
import hmac
import os
import re
import uuid

from app.core.config import get_settings

SECRET_ENV_PATTERN = re.compile(r"^ITW_SECRET_[A-Z0-9_]{1,52}$")
SECRET_ENV_HELP = "must be an environment variable name like ITW_SECRET_PLANT_BROKER"  # noqa: S105


class SecretUnavailableError(RuntimeError):
    """A required credential or key is not configured."""


def valid_secret_env(name: str) -> bool:
    return bool(SECRET_ENV_PATTERN.fullmatch(name))


def secret_configured(name: str | None) -> bool:
    return bool(name and valid_secret_env(name) and os.environ.get(name))


def read_secret(name: str | None) -> str | None:
    """The value of an integration's secret variable, or None when it is unset."""
    if not name:
        return None
    if not valid_secret_env(name):
        raise SecretUnavailableError(f"secret_env {SECRET_ENV_HELP}")
    return os.environ.get(name) or None


def webhooks_available() -> bool:
    key = get_settings().integrations_secret_key
    return key is not None and len(key.get_secret_value()) >= 32


def webhook_secret(endpoint_id: uuid.UUID, version: int) -> str:
    key = get_settings().integrations_secret_key
    if key is None or len(key.get_secret_value()) < 32:
        raise SecretUnavailableError(
            "INTEGRATIONS_SECRET_KEY (at least 32 characters) is required for webhooks"
        )
    message = f"webhook:{endpoint_id}:{version}".encode()
    digest = hmac.new(key.get_secret_value().encode(), message, hashlib.sha256).hexdigest()
    return f"whsec_{digest}"


def redact(text: str, *secrets: str | None) -> str:
    """Remove secret values from text that may be logged or shown (e.g. an error message)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text
