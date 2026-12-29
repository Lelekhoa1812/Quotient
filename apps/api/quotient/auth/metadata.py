"""Motivation vs Logic

Motivation: MCP HTTP authorization discovers the authorization server from
OAuth 2.0 Protected Resource Metadata (RFC 9728). Cognito is that server.
Logic: Build the metadata document and the WWW-Authenticate challenge from
configured issuer and resource URLs. This module does not exchange codes,
store client secrets, or read model credentials.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from quotient import SCOPE


@dataclass(frozen=True)
class AuthSettings:
    resource_url: str
    authorization_server: str
    metadata_url: str
    allowed_origins: frozenset[str]
    auth_bypass: bool
    # Bugs vs Fixes
    # Bug: The process always challenged quotient:meetings. Cognito issues the
    # resource-server scope quotient/mcp, so every staging access token was
    # insufficient_scope.
    # Fix: COGNITO_SCOPE, when set, is the scope in the metadata document, the
    # challenge, and the allow check. Unset keeps quotient:meetings.
    oauth_scope: str = SCOPE
    cognito_domain: str = ""

    def document(self) -> dict:
        return {
            "resource": self.resource_url,
            "authorization_servers": [self.authorization_server],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [self.oauth_scope],
            "resource_name": "Quotient",
        }

    def authorization_server_document(self) -> dict:
        base = self.cognito_domain.rstrip("/") if self.cognito_domain else ""
        auth_endpoint = f"{base}/oauth2/authorize" if base else f"{self.authorization_server}/oauth2/authorize"
        token_endpoint = f"{base}/oauth2/token" if base else f"{self.authorization_server}/oauth2/token"
        return {
            "issuer": self.authorization_server,
            "authorization_endpoint": auth_endpoint,
            "token_endpoint": token_endpoint,
            "userinfo_endpoint": f"{base}/oauth2/userInfo" if base else "",
            "jwks_uri": f"{self.authorization_server}/.well-known/jwks.json",
            "response_types_supported": ["code", "token"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "scopes_supported": ["openid", "email", self.oauth_scope],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "code_challenge_methods_supported": ["S256"],
        }

    def challenge(self, *, error: str | None = None) -> str:
        parts = [
            "Bearer",
            f'resource_metadata="{self.metadata_url}"',
            f'scope="{self.oauth_scope}"',
        ]
        header = parts[0] + " " + ", ".join(parts[1:])
        if error:
            header += f', error="{error}"'
        return header


def _csv_origins(raw: str) -> frozenset[str]:
    return frozenset(piece.strip() for piece in raw.split(",") if piece.strip())


def _resource_origin(resource_url: str) -> str:
    parts = urlsplit(resource_url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def _metadata_url(resource_url: str) -> str:
    parts = urlsplit(resource_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    return origin + "/.well-known/oauth-protected-resource"


def bypass_requested(env: Mapping[str, str], explicit: bool | None) -> bool:
    if explicit is not None:
        return explicit
    return env.get("QUOTIENT_AUTH_BYPASS", "").strip().lower() in {"1", "true", "yes"}


def environment_locks_bypass(env: Mapping[str, str]) -> bool:
    return env.get("QUOTIENT_ENVIRONMENT", "").strip().lower() in {"staging", "production"}


def load_auth_settings(env: Mapping[str, str], *, auth_bypass: bool | None) -> AuthSettings:
    resource = (
        env.get("QUOTIENT_RESOURCE_URL", "").strip()
        or env.get("MCP_RESOURCE_URL", "").strip()
        or "http://127.0.0.1:8080/mcp"
    )
    issuer = env.get("QUOTIENT_AUTHORIZATION_SERVER", "").strip() or env.get("COGNITO_ISSUER", "").strip()
    if not issuer:
        issuer = "https://cognito-idp.ap-southeast-2.amazonaws.com/unconfigured"
    origins = _csv_origins(env.get("QUOTIENT_ALLOWED_ORIGINS", ""))
    if not origins:
        origins = frozenset(
            {
                "http://127.0.0.1:3000",
                "http://localhost:3000",
                "http://127.0.0.1:8080",
                "http://localhost:8080",
            }
        )
    # Bugs vs Fixes
    # Bug: The browser on CloudFront sends Origin https://<cloudfront>. That
    # origin is absent from the allow list unless the resource URL or ALB_ORIGIN
    # is read, so a portal session dies with origin_not_allowed after authorization.
    # Fix: The resource URL's own origin is always allowed. ALB_ORIGIN still
    # carries the CloudFront URL. Loopback defaults stay in the set for the local portal.
    resource_origin = _resource_origin(resource)
    if resource_origin:
        origins = origins | frozenset({resource_origin})
    for extra_key in ("ALB_ORIGIN", "PUBLIC_ORIGIN", "CLOUDFRONT_ORIGIN"):
        val = _resource_origin(env.get(extra_key, "").strip())
        if val:
            origins = origins | frozenset({val})
    # Motivation vs Logic
    # Motivation: The bypass makes every caller the shared subject "local-dev". It was locked
    # only for staging and production, so an unset or misspelled QUOTIENT_ENVIRONMENT ("prod")
    # failed open.
    # Logic: The QUOTIENT_AUTH_BYPASS environment flag is honoured only when
    # QUOTIENT_ENVIRONMENT is exactly "local". An explicit auth_bypass=True argument (tests,
    # embedding code) still works except in staging and production.
    environment = env.get("QUOTIENT_ENVIRONMENT", "").strip().lower()
    if auth_bypass is None:
        enabled = bypass_requested(env, None) and environment == "local"
    else:
        enabled = bypass_requested(env, auth_bypass) and not environment_locks_bypass(env)
    enabled = enabled and not environment_locks_bypass(env)
    return AuthSettings(
        resource_url=resource,
        authorization_server=issuer,
        metadata_url=_metadata_url(resource),
        allowed_origins=origins,
        auth_bypass=enabled,
        oauth_scope=env.get("COGNITO_SCOPE", "").strip() or SCOPE,
        cognito_domain=env.get("COGNITO_DOMAIN", "").strip(),
    )
