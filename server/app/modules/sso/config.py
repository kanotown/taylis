"""Which sign-in methods this server offers (M214, docs/SIGN_IN.md §2, §3 and §8).

Worked out from the settings and whether Google sign-in is configured (app.state.sso_google), on
each use: the tests swap both at run time, and nothing here touches the network.

The App Store's guideline 4.8 invariant: personal Google accounts are never accepted without
Sign in with Apple. `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` with Apple off (`SSO_APPLE=off`, or no
`PUBLIC_BASE_URL` for the nonce's issuer) runs as `off`, and the startup log says why
(`log_problems`).
"""

import logging
from dataclasses import dataclass
from typing import Any, Literal

from app.core.settings import Settings

log = logging.getLogger("app.sso")

PROVIDERS = ("google", "apple")
KINDS = ("organization", "personal")


def base_url_ok(settings: Settings) -> bool:
    return settings.public_base_url.strip().startswith(("https://", "http://"))


def apple_allowed(settings: Settings) -> bool:
    """Apple could be on: not switched off, and the nonce has an issuer to bind to (§5.3)."""
    return settings.sso_apple != "off" and base_url_ok(settings)


def personal_requested(settings: Settings) -> bool:
    """`SSO_GOOGLE_PERSONAL_ACCOUNTS=invite`, and Apple could be offered next to it (4.8)."""
    return settings.sso_google_personal_accounts == "invite" and apple_allowed(settings)


@dataclass(frozen=True)
class SignInConfig:
    google: bool  # Google sign-in configured (organisation and / or personal accounts)
    domains: list[str]  # the Workspace domains whose accounts are the organisation's
    personal_google: bool  # personal Google accounts, linked ones only (§2)
    apple: bool  # Sign in with Apple (the iOS app; §5.3)
    apple_audiences: list[str]

    @property
    def external(self) -> bool:
        """Google or Apple: the ticket exchange and ticket-info answer."""
        return self.google or self.apple

    def personal(self) -> Literal["off", "invite"]:
        return "invite" if self.personal_google else "off"

    def identity_usable(self, provider: str, kind: str, hosted_domain: str | None) -> bool:
        """Whether this server signs in with such an account now (§2 「使えるログイン方法」). A
        university account lost at graduation still counts: the server cannot know."""
        if provider == "apple":
            return self.apple
        if provider != "google" or not self.google:
            return False
        if kind == "organization":
            return (hosted_domain or "").lower() in self.domains
        return self.personal_google


def sign_in_config(settings: Settings, google_configured: bool) -> SignInConfig:
    personal = google_configured and personal_requested(settings)
    apple = apple_allowed(settings) and (settings.sso_apple == "on" or personal)
    return SignInConfig(
        google=google_configured,
        domains=settings.sso_allowed_domains,
        personal_google=personal,
        apple=apple,
        apple_audiences=settings.sso_apple_audience_list,
    )


def from_state(state: Any) -> SignInConfig:
    """The configuration of a running app (request.app.state)."""
    return sign_in_config(state.settings, state.sso_google is not None)


def log_problems(settings: Settings) -> None:
    """At startup: a setting that asks for more than the server can do (quiet when unset)."""
    if settings.sso_google_personal_accounts == "invite" and not apple_allowed(settings):
        why = "SSO_APPLE=off" if settings.sso_apple == "off" else "PUBLIC_BASE_URL is not set"
        log.warning(
            "personal Google accounts stay off: SSO_GOOGLE_PERSONAL_ACCOUNTS=invite needs Sign in "
            "with Apple next to it (App Store guideline 4.8), and %s",
            why,
        )
    if settings.sso_apple == "on" and not base_url_ok(settings):
        log.warning("Sign in with Apple stays disabled: PUBLIC_BASE_URL is not set")
    if apple_allowed(settings) and (
        settings.sso_apple == "on" or settings.sso_google_personal_accounts == "invite"
    ):
        if not settings.sso_apple_audience_list:
            log.warning("Sign in with Apple takes no app: SSO_APPLE_AUDIENCES is empty")
