"""Allowed and blocked sites (ADR-007, T-63): strict domain validation and one matcher used everywhere.

A person may restrict a run to some sites, or exclude some, from the new-run form; the operator may block sites for
every run (`BLOCKED_DOMAINS`). The rules live in one place so that the API, the search call and the post-fetch
check cannot disagree:

* a domain is a bare hostname (`example.com`). Anything else is REFUSED with a message that says what to type, never
  silently repaired, so a person sees exactly what will be enforced;
* a site matches a domain if its host is that domain or a subdomain of it (`docs.python.org` matches `python.org`;
  `notpython.org` does not);
* a block always beats an allow, and the operator's list beats both.

Validation is structural: label syntax, a letters-only top-level domain (or an `xn--` one), and no reserved or internal
names. It does NOT check a public-suffix list, so a well-formed domain under an unknown ending is accepted here and is
rejected by Tavily with an HTTP 400, which the researcher shows (it is not swallowed as "no results").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import idna

MAX_DOMAINS_PER_LIST = 20
_MAX_NAME, _MAX_LABEL = 253, 63
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_TLD = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
# Special-use and private names (RFC 2606, 6761, 6762) plus common internal ones: never a public website.
RESERVED_TLDS = frozenset({
    "invalid", "test", "example", "localhost", "local", "internal", "intranet", "lan", "home", "corp", "private",
    "onion", "arpa", "localdomain", "home.arpa",
})


class DomainError(ValueError):
    """A domain was refused; the message tells the person what to type instead."""


def normalise_domain(text: str) -> str:
    """The domain in canonical form (lower case, punycode for non-ASCII), or `DomainError`."""
    shown = text if len(text) <= 60 else text[:57] + "..."
    value = text.strip().lower()
    if not value:
        raise DomainError("a domain is empty")
    if any(ch in value for ch in "/:?#@*,;\\ \t\n") or value.endswith("."):
        raise DomainError(f"{shown!r} is not a bare domain: use just the name, like example.com "
                          "(no https://, path, port, wildcard, spaces or trailing dot)")
    if not value.isascii():
        try:
            value = idna.encode(value, uts46=True).decode("ascii")
        except idna.IDNAError as exc:
            raise DomainError(f"{shown!r} is not a valid internationalised domain ({exc})") from exc
    labels = value.split(".")
    if len(value) > _MAX_NAME or len(labels) < 2:
        raise DomainError(f"{shown!r} needs a name and an ending, like example.com")
    if not all(len(label) <= _MAX_LABEL and _LABEL.match(label) for label in labels):
        raise DomainError(f"{shown!r} has an invalid part: use letters, digits and hyphens "
                          "(a part cannot start or end with a hyphen)")
    if not _TLD.match(labels[-1]):
        raise DomainError(f"{shown!r} does not end in a real top-level domain (letters only, like .com)")
    if labels[-1] in RESERVED_TLDS or ".".join(labels[-2:]) in RESERVED_TLDS:
        raise DomainError(f"{shown!r} is a reserved or internal name, not a public website")
    return value


def normalise_list(domains: list[str], what: str = "") -> list[str]:
    """A whole list, validated: at most 20, each a valid bare domain, no duplicates. Raises `DomainError`.

    `what` names the list in messages (for the operator's setting); the API leaves it out because the error
    already says which field it is about.
    """
    label = f"{what}: " if what else ""
    if len(domains) > MAX_DOMAINS_PER_LIST:
        raise DomainError(f"{label}at most {MAX_DOMAINS_PER_LIST} sites")
    cleaned: list[str] = []
    for entry in domains:
        try:
            domain = normalise_domain(entry)
        except DomainError as exc:
            raise DomainError(f"{label}{exc}") from exc
        if domain in cleaned:
            raise DomainError(f"{label}{domain!r} is listed twice")
        cleaned.append(domain)
    return cleaned


def host_of(url: str) -> str | None:
    """The lower-case host of a URL (punycode, no port, no trailing dot), or None if it has none."""
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower().rstrip(".")
    if not host.isascii():
        try:
            host = idna.encode(host, uts46=True).decode("ascii")
        except idna.IDNAError:
            return None
    return host


def _within(host: str, domain: str) -> bool:
    """The host is the domain itself or one of its subdomains (never a mere suffix like notexample.com)."""
    return host == domain or host.endswith("." + domain)


@dataclass(frozen=True)
class DomainPolicy:
    """Which sites a run may use. The default permits everything."""

    allow: tuple[str, ...] = ()
    block: tuple[str, ...] = ()
    operator_block: tuple[str, ...] = ()

    @property
    def restricted(self) -> bool:
        """True when the person limited the run to specific sites (so an empty result needs explaining)."""
        return bool(self.allow)

    @property
    def exclude(self) -> tuple[str, ...]:
        """Everything that is never allowed, for the search provider's exclude filter."""
        return tuple(dict.fromkeys((*self.operator_block, *self.block)))

    @property
    def include(self) -> tuple[str, ...]:
        """The allow list minus anything blocked, for the search provider's include filter."""
        return tuple(d for d in self.allow if not self.blocked_reason(d))

    def blocked_reason(self, host: str) -> str | None:
        """Why the host is blocked outright (operator or person), or None."""
        if any(_within(host, d) for d in self.operator_block):
            return "blocked by the server"
        if any(_within(host, d) for d in self.block):
            return "on your blocked sites"
        return None

    def refusal(self, url: str) -> str | None:
        """Why this URL may not be used, or None if it may. A URL with no usable host is refused."""
        host = host_of(url)
        if host is None:
            return "no usable host"
        if reason := self.blocked_reason(host):
            return reason
        if self.allow and not any(_within(host, d) for d in self.allow):
            return "not on your allowed sites"
        return None
