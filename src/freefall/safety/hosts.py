"""allowed_hosts: the web sites a task may act on.

A pattern is a host name in which `*` stands for exactly one DNS label:
`www.example.*.ac.jp` matches `www.example.foo.ac.jp`, never
`www.example.a.b.ac.jp` nor `www.example.ac.jp`. Matching ignores case and
a trailing dot, and compares the ASCII (punycode) form of every label, so
`例え.jp` and `xn--r8jz45g.jp` are the same host. A label may not be partly
`*` (`foo*` is refused): a wildcard is one whole label.

With allowed_hosts set, a line that acts (click, type, press, scroll, open
...) runs only while the frontmost browser shows an allowed host, and
`open <link>` only opens a link to one. When the browser's page cannot be
read, or the app in front cannot be told, the line is refused: fail closed.
"""

from __future__ import annotations

from urllib.parse import urlsplit

# Browsers whose page host the app reports (client.state frontmost_host).
BROWSER_BUNDLES = frozenset(
    {
        "com.apple.Safari",
        "com.apple.SafariTechnologyPreview",
        "com.google.Chrome",
        "com.google.Chrome.canary",
        "com.microsoft.edgemac",
        "com.brave.Browser",
        "org.mozilla.firefox",
        "company.thebrowser.Browser",
        "com.vivaldi.Vivaldi",
        "com.operasoftware.Opera",
        "org.chromium.Chromium",
    }
)


def _ascii(label: str) -> str:
    label = label.lower()
    if label.isascii():
        return label
    try:
        return label.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError(f"{label!r} is not a valid host name label") from None


def labels(host: str) -> list[str]:
    """A host as lower-case ASCII labels; ValueError when it is not a host."""
    name = host.strip().rstrip(".")
    if not name or any(c in name for c in "/:@ \t"):
        raise ValueError(f"{host!r} is not a host name")
    parts = name.split(".")
    if any(not p for p in parts):
        raise ValueError(f"{host!r} has an empty label")
    return [p if p == "*" else _ascii(p) for p in parts]


def check_pattern(pattern: str) -> str:
    """`pattern` if it is valid, else ValueError (for the config)."""
    if not isinstance(pattern, str):
        raise ValueError("allowed_hosts entries must be strings")
    for p in labels(pattern):
        if "*" in p and p != "*":
            raise ValueError(f"allowed_hosts: {pattern!r}: * must be a whole label")
    return pattern


def matches(host: str, pattern: str) -> bool:
    try:
        h, p = labels(host), labels(pattern)
    except ValueError:
        return False
    if "*" in h or len(h) != len(p):
        return False
    return all(pp == "*" or pp == hh for hh, pp in zip(h, p))


def allowed(host: str | None, patterns: list[str]) -> bool:
    return bool(host) and any(matches(host, p) for p in patterns)


def link_host(text: str) -> str | None:
    """The host of an `open` target that is a web link, else None."""
    t = text.strip()
    if "://" not in t:
        return None
    parts = urlsplit(t)
    if parts.scheme.lower() not in ("http", "https"):
        return None
    return parts.hostname or ""


def refusal(verb: str, text: str | None, bundle: str | None, host: str | None, patterns: list[str]) -> str | None:
    """Why a line may not run under `patterns`, or None when it may.
    `bundle`: the app in front (None: unknown); `host`: its page's host."""
    if not patterns:
        return None
    if verb == "open" and text is not None:
        link = link_host(text)
        if link is not None:
            return None if allowed(link, patterns) else f"{link or 'that link'} is not in allowed_hosts"
        if "://" in text:
            return "only http and https links may be opened while allowed_hosts is set"
        return None  # an app or a folder
    if bundle is None:
        return "the app in front is unknown, so its page cannot be checked against allowed_hosts"
    if bundle not in BROWSER_BUNDLES:
        return None
    if not host:
        return "the browser's page address could not be read, so it cannot be checked against allowed_hosts"
    return None if allowed(host, patterns) else f"{host} is not in allowed_hosts"
