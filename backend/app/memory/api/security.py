"""Authentication and authorization for the Member 2 memory API.

Callers authenticate with an API key, sent as ``Authorization: Bearer <key>`` or
``X-API-Key: <key>``. Each key maps to a **principal** (id, roles, optional bound
agent). The principal id is the only actor identity written to the audit log; any
``actor``/``detected_by`` in a request body must equal it or the request is refused.

Configuration (environment, read once per application):

``MEMORY_API_AUTH_MODE``
    ``required`` (default) or ``disabled``. ``disabled`` gives every request a
    local-developer principal with all roles; it is refused when ``APP_ENV=production``.
``MEMORY_API_KEYS``
    JSON list of principals::

        [{"principal": "verifier_member3", "roles": ["verifier"], "token_sha256": "<hex>"},
         {"principal": "agent_beta", "roles": ["agent"], "agent_id": "agent_beta", "token": "<32+ chars>"}]

    Prefer ``token_sha256`` (hex SHA-256 of the key) so plaintext keys never sit in the
    environment. Keys are compared by digest in constant time.
``MEMORY_API_ACCEPT_SIMULATED_REPORTS``
    ``false`` by default: simulated (FAKE) verification reports submitted over HTTP are
    rejected (and audited). Enable only for local development with Member 1's fakes.

Roles: every authenticated principal may read shared memory (lessons, trust, conflicts,
retrieval). Extra rights:

=====================  ==============================================================
``agent``              own private episodes; publish SHARED candidates and record
                       outcomes as itself; retrieval/starter packs for itself only
``verifier``           submit verification reports (Member 3 service identity)
``curator``            manual lifecycle transitions, new lesson versions, REFERENCE tier
``conflict_reviewer``  detect, review, resolve, dismiss and reopen conflicts
``auditor``            audit history endpoints
``admin``              all of the above except private episodes, which stay owner-only
=====================  ==============================================================
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum

from fastapi import Request

from backend.app.contracts.errors import ErrorCode
from backend.app.core.errors import TrustMemoryError

AUTH_REQUIRED = "required"
AUTH_DISABLED = "disabled"
LOCAL_DEVELOPER = "local_developer"
MIN_TOKEN_LENGTH = 32
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class Role(str, Enum):
    AGENT = "agent"
    VERIFIER = "verifier"
    CURATOR = "curator"
    CONFLICT_REVIEWER = "conflict_reviewer"
    AUDITOR = "auditor"
    ADMIN = "admin"


ALL_ROLES = frozenset(Role)


class MemoryAuthError(TrustMemoryError):
    """401: missing or invalid credentials."""

    default_code = ErrorCode.INVALID_REQUEST
    default_status = 401


class MemoryForbiddenError(TrustMemoryError):
    """403: authenticated, but not allowed to perform this operation."""

    default_code = ErrorCode.ACTION_NOT_PERMITTED
    default_status = 403


class MemorySecurityConfigError(TrustMemoryError):
    """503: the memory API's security configuration is invalid (fails closed)."""

    default_code = ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE
    default_status = 503


@dataclass(frozen=True)
class Principal:
    principal_id: str
    roles: frozenset[Role]
    agent_id: str | None = None
    #: Only the local-developer principal (auth disabled) may act for any agent.
    any_agent: bool = False

    def has(self, *roles: Role) -> bool:
        return Role.ADMIN in self.roles or any(role in self.roles for role in roles)


@dataclass(frozen=True)
class MemoryApiSecurity:
    mode: str = AUTH_REQUIRED
    accept_simulated_reports: bool = False
    _principals: Mapping[str, Principal] = field(default_factory=dict, repr=False)  # sha256 hex -> principal

    @property
    def principal_count(self) -> int:
        return len(self._principals)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, *, app_env: str | None = None) -> "MemoryApiSecurity":
        """``app_env`` (from the app's ``Settings``) takes precedence over ``APP_ENV``."""
        env = os.environ if environ is None else environ
        mode = (env.get("MEMORY_API_AUTH_MODE") or AUTH_REQUIRED).strip().lower()
        if mode not in (AUTH_REQUIRED, AUTH_DISABLED):
            raise MemorySecurityConfigError("MEMORY_API_AUTH_MODE must be 'required' or 'disabled'.")
        app_env = (app_env or env.get("APP_ENV") or "development").strip().lower()
        if mode == AUTH_DISABLED and app_env == "production":
            raise MemorySecurityConfigError("MEMORY_API_AUTH_MODE=disabled is not allowed when APP_ENV=production.")
        accept = _flag(env.get("MEMORY_API_ACCEPT_SIMULATED_REPORTS"), name="MEMORY_API_ACCEPT_SIMULATED_REPORTS")
        entries = _parse_keys(env.get("MEMORY_API_KEYS"))
        return cls.build(mode=mode, accept_simulated_reports=accept, keys=entries)

    @classmethod
    def build(
        cls,
        *,
        mode: str = AUTH_REQUIRED,
        accept_simulated_reports: bool = False,
        keys: Iterable[Mapping[str, object]] = (),
    ) -> "MemoryApiSecurity":
        """Programmatic configuration (tests, embedding). Same validation as ``from_env``."""
        if mode not in (AUTH_REQUIRED, AUTH_DISABLED):
            raise MemorySecurityConfigError("auth mode must be 'required' or 'disabled'.")
        principals: dict[str, Principal] = {}
        for entry in keys:
            digest, principal = _principal_from_entry(entry)
            if digest in principals:
                raise MemorySecurityConfigError("MEMORY_API_KEYS contains the same key twice.")
            principals[digest] = principal
        return cls(mode=mode, accept_simulated_reports=accept_simulated_reports, _principals=principals)

    def authenticate(self, token: str | None) -> Principal:
        if self.mode == AUTH_DISABLED:
            return Principal(LOCAL_DEVELOPER, ALL_ROLES, agent_id=None, any_agent=True)
        if not token:
            raise MemoryAuthError("Authentication required: send 'Authorization: Bearer <api key>'.", stage="AUTHENTICATION")
        digest = _digest(token)
        match: Principal | None = None
        for known, principal in self._principals.items():  # constant-time compare against every key
            if hmac.compare_digest(known, digest):
                match = principal
        if match is None:
            raise MemoryAuthError("Invalid API key.", stage="AUTHENTICATION")
        return match


def hash_token(token: str) -> str:
    """Hex SHA-256 of an API key, for ``token_sha256`` entries."""
    return _digest(token)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _flag(value: str | None, *, name: str) -> bool:
    if value is None or not value.strip():
        return False
    lowered = value.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise MemorySecurityConfigError(f"{name} must be true or false.")


def _parse_keys(raw: str | None) -> list[Mapping[str, object]]:
    if raw is None or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        raise MemorySecurityConfigError("MEMORY_API_KEYS must be a JSON list.") from None
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise MemorySecurityConfigError("MEMORY_API_KEYS must be a JSON list of objects.")
    return data


def _principal_from_entry(entry: Mapping[str, object]) -> tuple[str, Principal]:
    allowed = {"principal", "roles", "agent_id", "token", "token_sha256"}
    if set(entry) - allowed:
        raise MemorySecurityConfigError("MEMORY_API_KEYS entries allow only principal, roles, agent_id, token, token_sha256.")
    principal_id = entry.get("principal")
    if not isinstance(principal_id, str) or not _IDENTIFIER.match(principal_id) or principal_id == LOCAL_DEVELOPER:
        raise MemorySecurityConfigError("Each MEMORY_API_KEYS entry needs a valid, non-reserved 'principal' identifier.")
    raw_roles = entry.get("roles")
    if not isinstance(raw_roles, list) or not raw_roles:
        raise MemorySecurityConfigError(f"Principal {principal_id} needs a non-empty 'roles' list.")
    try:
        roles = frozenset(Role(str(role).strip().lower()) for role in raw_roles)
    except ValueError:
        raise MemorySecurityConfigError(
            f"Principal {principal_id} has an unknown role; allowed: {', '.join(r.value for r in Role)}."
        ) from None
    agent_id = entry.get("agent_id")
    if agent_id is not None and (not isinstance(agent_id, str) or not _IDENTIFIER.match(agent_id)):
        raise MemorySecurityConfigError(f"Principal {principal_id} has an invalid agent_id.")
    if Role.AGENT in roles and agent_id is None:
        raise MemorySecurityConfigError(f"Principal {principal_id} has role 'agent' but no agent_id.")
    token, token_hash = entry.get("token"), entry.get("token_sha256")
    if (token is None) == (token_hash is None):
        raise MemorySecurityConfigError(f"Principal {principal_id} needs exactly one of 'token' or 'token_sha256'.")
    if token is not None:
        if not isinstance(token, str) or len(token) < MIN_TOKEN_LENGTH:
            raise MemorySecurityConfigError(f"Principal {principal_id}: token must be at least {MIN_TOKEN_LENGTH} characters.")
        digest = _digest(token)
    else:
        if not isinstance(token_hash, str) or not _SHA256.match(token_hash.lower()):
            raise MemorySecurityConfigError(f"Principal {principal_id}: token_sha256 must be 64 hex characters.")
        digest = token_hash.lower()
    return digest, Principal(principal_id, roles, agent_id=agent_id)


# ------------------------------------------------------------------ FastAPI dependencies
_LOCK = threading.Lock()


def get_security(request: Request) -> MemoryApiSecurity:
    """The app's security config (``app.state.memory_security``), built from env on first use."""
    security = getattr(request.app.state, "memory_security", None)
    if isinstance(security, MemoryApiSecurity):
        return security
    with _LOCK:
        security = getattr(request.app.state, "memory_security", None)
        if not isinstance(security, MemoryApiSecurity):
            settings = getattr(request.app.state, "settings", None)
            security = MemoryApiSecurity.from_env(app_env=getattr(settings, "app_env", None))
            request.app.state.memory_security = security
    return security


def _token_of(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header:
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            raise MemoryAuthError("Authorization header must use the Bearer scheme.", stage="AUTHENTICATION")
        return value.strip()
    api_key = request.headers.get("X-API-Key", "").strip()
    return api_key or None


def get_principal(request: Request) -> Principal:
    principal = get_security(request).authenticate(_token_of(request))
    request.state.memory_principal = principal
    return principal


# ------------------------------------------------------------------ authorization helpers
def require_roles(principal: Principal, *roles: Role, action: str) -> None:
    if not principal.has(*roles):
        names = " or ".join(role.value for role in roles)
        raise MemoryForbiddenError(f"{action} requires the {names} role.", stage="AUTHORIZATION")


def actor_for(principal: Principal, claimed: str | None, *, field_name: str = "actor") -> str:
    """The audit actor is always the authenticated principal; a different claimed actor is refused."""
    if claimed is not None and claimed != principal.principal_id:
        raise MemoryForbiddenError(
            f"{field_name} must be omitted or equal the authenticated principal.", stage="AUTHORIZATION"
        )
    return principal.principal_id


def require_own_agent(principal: Principal, agent_id: str, *, action: str) -> None:
    """Private, agent-bound operations: only the bound agent (or the local developer) may act."""
    if principal.any_agent:
        return
    if principal.agent_id is None or principal.agent_id != agent_id or Role.AGENT not in principal.roles:
        # The agent id is not echoed: it is caller-supplied.
        raise MemoryForbiddenError(f"{action} is restricted to the agent's own credentials.", stage="AUTHORIZATION")


def require_agent_or_roles(principal: Principal, agent_id: str, *roles: Role, action: str) -> None:
    """Allowed for the bound agent itself, or any principal holding one of ``roles``."""
    if principal.any_agent or principal.has(*roles):
        return
    require_own_agent(principal, agent_id, action=action)


__all__ = [
    "AUTH_DISABLED",
    "AUTH_REQUIRED",
    "LOCAL_DEVELOPER",
    "MemoryApiSecurity",
    "MemoryAuthError",
    "MemoryForbiddenError",
    "MemorySecurityConfigError",
    "Principal",
    "Role",
    "actor_for",
    "get_principal",
    "get_security",
    "hash_token",
    "require_agent_or_roles",
    "require_own_agent",
    "require_roles",
]
