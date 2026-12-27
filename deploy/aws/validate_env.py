"""Validate the deliberately small production dotenv format without executing it.

Use literal unquoted or single-quoted values, one per line. Values containing $
must be single-quoted because Compose otherwise interpolates them. No secrets are
printed, including on parser/schema failures. Actual app schemas run in-container.
"""
from __future__ import annotations

import json
import re
import stat
import sys
from pathlib import Path


def validate(path: Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Configuration must be a regular private file")
    if stat.S_IMODE(path.stat().st_mode) not in (0o400, 0o600):
        raise ValueError("Configuration permissions must be 400 or 600")
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
            raise ValueError("Invalid or duplicate configuration name")
        if value.startswith("'") and value.endswith("'") and len(value) >= 2:
            value = value[1:-1]
            if "'" in value:
                raise ValueError("Embedded single quotes are unsupported")
        elif any(c in value for c in ("$", "'", '"', "`")):
            raise ValueError("Use single-quoted literal values for JSON or special characters")
        values[key] = value
    required = {"APP_ENV": "production", "DEPENDENCY_MODE": "live",
                "ALLOW_SIMULATED_DEPENDENCIES": "false", "MEMORY_API_AUTH_MODE": "required",
                "MEMORY_API_ACCEPT_SIMULATED_REPORTS": "false", "LLM_PROVIDER": "openai_compatible",
                "LLM_BASE_URL": "https://api.groq.com/openai/v1"}
    if any(values.get(k) != v for k, v in required.items()):
        raise ValueError("Required production safety settings are missing or invalid")
    for key in ("DOMAIN", "ACME_EMAIL", "CORS_ORIGINS", "LLM_MODEL", "LLM_API_KEY", "MEMORY_API_KEYS"):
        if not values.get(key) or "replace-with-" in values[key]:
            raise ValueError("Required production values remain unconfigured")
    if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", values["DOMAIN"]):
        raise ValueError("Invalid production hostname")
    if values["CORS_ORIGINS"] != "https://" + values["DOMAIN"]:
        raise ValueError("Production CORS origin must match the HTTPS hostname")
    if values["DOMAIN"].endswith(".duckdns.org"):
        if values.get("DUCKDNS_SUBDOMAIN") != values["DOMAIN"].removesuffix(".duckdns.org") or not values.get("DUCKDNS_TOKEN"):
            raise ValueError("DuckDNS hostname requires matching subdomain and private token")
    try:
        entries = json.loads(values["MEMORY_API_KEYS"])
        if not isinstance(entries, list) or not entries:
            raise ValueError
        digests = set()
        for entry in entries:
            if not isinstance(entry, dict) or "token" in entry:
                raise ValueError
            digest = entry.get("token_sha256", "")
            if not re.fullmatch(r"[a-f0-9]{64}", digest) or digest in digests:
                raise ValueError
            digests.add(digest)
            if not entry.get("principal") or not entry.get("roles"):
                raise ValueError
    except (ValueError, TypeError):
        raise ValueError("API principals must contain unique SHA-256 token digests and roles") from None
    return values


if __name__ == "__main__":
    try:
        validate(Path(sys.argv[1]))
    except (ValueError, OSError, IndexError):
        print("ERROR: Invalid private production configuration; check required flags, literal quoting, digests and permissions.", file=sys.stderr)
        raise SystemExit(1)
    print("Production configuration validated (values withheld).")
