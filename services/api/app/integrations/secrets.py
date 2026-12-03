"""Credentials for integrations. Nothing secret is stored in the database.

* Connector passwords and provider keys live in environment variables (or whatever secret
  manager populates them). An integration only stores the *name* of its variable, and the
  name must start with ``ITW_SECRET_`` so a misconfigured integration cannot read unrelated
  process settings such as ``DATABASE_URL``. The variables are shared by the whole
  deployment, so (milestone 12) each organization may only name variables with its own prefix,
  ``ITW_SECRET_<ORG SLUG>_`` — otherwise one tenant's admin could point a connector at a
  broker they control and have another tenant's password sent to it. The platform
  organization (the deployment owner) may use any ``ITW_SECRET_`` name.
* Webhook signing secrets are derived: HMAC-SHA256(INTEGRATIONS_SECRET_KEY,
  "webhook:<endpoint id>:<version>"). Rotating bumps the version; changing the key rotates
  every endpoint at once.
"""

import hashlib
import hmac
import os
import re
import uuid
from pathlib import Path

from app.core.config import get_settings

SECRET_ENV_PATTERN = re.compile(r"^ITW_SECRET_[A-Z0-9_]{1,52}$")
SECRET_ENV_HELP = "must be an environment variable name like ITW_SECRET_PLANT_BROKER"  # noqa: S105


class SecretUnavailableError(RuntimeError):
    """A required credential or key is not configured."""


def valid_secret_env(name: str) -> bool:
    return bool(SECRET_ENV_PATTERN.fullmatch(name))


def org_secret_prefix(org_slug: str) -> str:
    """``ITW_SECRET_<SLUG>_``: the prefix an organization's secret variables must use."""
    return f"ITW_SECRET_{re.sub(r'[^A-Z0-9]+', '_', org_slug.upper()).strip('_')}_"


def secret_env_problem(name: str, org_slug: str) -> str | None:
    """Why an organization may not use this variable name, or None when it may."""
    if not valid_secret_env(name):
        return f"secret_env {SECRET_ENV_HELP}"
    if org_slug == get_settings().platform_org_slug:
        return None
    prefix = org_secret_prefix(org_slug)
    if not name.startswith(prefix) or len(name) == len(prefix):
        return (
            f"secret_env must start with {prefix} (secret variables are bound to "
            "their organization)"
        )
    return None


def secret_configured(name: str | None, org_slug: str) -> bool:
    return bool(name and secret_env_problem(name, org_slug) is None and os.environ.get(name))


def read_secret(name: str | None, org_slug: str) -> str | None:
    """The value of an integration's secret variable, or None when it is unset.

    Raises SecretUnavailableError when the organization may not use that variable."""
    if not name:
        return None
    problem = secret_env_problem(name, org_slug)
    if problem is not None:
        raise SecretUnavailableError(problem)
    return os.environ.get(name) or None


def ca_file_problem(path: object) -> str | None:
    """A connector's tls_ca_file must be a file inside INTEGRATIONS_CA_DIR. Tenants must not
    be able to make the API open arbitrary server files (an existence oracle, or a hang on a
    device such as /dev/zero)."""
    if path is None or path == "":
        return None
    ca_dir = get_settings().integrations_ca_dir
    if not ca_dir:
        return "tls_ca_file is not available: INTEGRATIONS_CA_DIR is not configured"
    base = Path(ca_dir).resolve()
    candidate = (base / str(path)).resolve()
    if not candidate.is_relative_to(base) or not candidate.is_file():
        return f"tls_ca_file must name a certificate file inside {ca_dir}"
    return None


def ca_file_path(path: str | None) -> str | None:
    """Absolute path of a vetted tls_ca_file (raises SecretUnavailableError otherwise)."""
    if not path:
        return None
    problem = ca_file_problem(path)
    if problem is not None:
        raise SecretUnavailableError(problem)
    return str((Path(get_settings().integrations_ca_dir or "") / path).resolve())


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
