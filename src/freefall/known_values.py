"""known_values: the user's own names, addresses and numbers, found in screen
text without the values themselves ever being given to freefall.

The caller (the app that knows the user) passes salted hashes of the user's
values. Freefall normalizes screen text the same way and hashes each run of
the listed lengths; a run whose hash is listed is personal information
(kind KNOWN). No raw value is stored in the config, sent over MCP or logged.

How a caller makes an entry (any language can reproduce it):

1. normalize(value):
   a. Unicode NFKC (full-width letters and digits become ASCII, half-width
      katakana become full-width, the ideographic space a space).
   b. Case fold (Python str.casefold; for these values lower case is the
      same except for a few letters such as German ß, which becomes ss).
   c. Hiragana U+3041..U+3096 become katakana (code point + 0x60).
   d. Drop every whitespace character and every character in SEPARATORS
      (hyphens, dashes, the long vowel mark ー, middle dots).
   Values that normalize to fewer than MIN_LEN or more than MAX_LEN
   characters are left out.
2. hash = lowercase hex of HMAC-SHA256(key = salt bytes, message = UTF-8
   of the normalized value). The salt is random, at least 16 bytes, given
   as hex; one salt per entry.
3. The entry: {"salt": "<hex>", "hashes": ["<hex>", ...], "lengths": [n, ...]}
   where lengths are the normalized lengths (in code points) of the values.

Split a value into the parts that may appear on their own as well as the
whole: 山田 太郎 gives 山田太郎, 山田, 太郎; an address gives the whole line and
its street part. Every part counts as personal information wherever it
appears, so leave out parts that are common words.

Matching: screen text is normalized character by character (a half-width
katakana and its voicing mark are one character) and every run of one of
the listed lengths is hashed, so the cost is the text's length times the
number of lengths (at most MAX_LENGTHS). A run whose ends are ASCII letters
or digits must not continue into another letter or digit (Ann is not found
in Annual).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

MIN_LEN = 2
MAX_LEN = 64
MAX_LENGTHS = 16
MAX_HASHES = 2048
MAX_ENTRIES = 8
MIN_SALT_BYTES = 16
SEPARATORS = "-‐‑‒–—―−ー・·"
_DROP = frozenset(SEPARATORS)
_HEX64 = re.compile(r"[0-9a-f]{64}")
_HEX = re.compile(r"(?:[0-9a-f]{2})+")


def _fold(s: str) -> str:
    """Steps a to c of the spec for one piece of text."""
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(chr(ord(c) + 0x60) if "\u3041" <= c <= "\u3096" else c for c in s)


def normalize(value: str) -> str:
    """The spec's normalize(value)."""
    return "".join(c for c in _fold(value) if not c.isspace() and c not in _DROP)


def digest(salt: bytes, normalized: str) -> str:
    return hmac.new(salt, normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def make_entry(values: Iterable[str], salt: bytes | None = None) -> dict:
    """An entry for `values` (reference helper for callers and tests). The
    result holds hashes and lengths only, never a value."""
    salt = salt or secrets.token_bytes(MIN_SALT_BYTES)
    norms = {n for v in values if MIN_LEN <= len(n := normalize(v)) <= MAX_LEN}
    return {
        "salt": salt.hex(),
        "hashes": sorted(digest(salt, n) for n in norms),
        "lengths": sorted({len(n) for n in norms}),
    }


@dataclass(frozen=True)
class _Group:
    salt: bytes
    hashes: frozenset[str]
    lengths: tuple[int, ...]


def _group(e: Any) -> _Group:
    if not isinstance(e, dict) or set(e) - {"salt", "hashes", "lengths"}:
        raise ValueError("known_values entries are {salt, hashes, lengths}")
    salt, hashes, lengths = e.get("salt"), e.get("hashes"), e.get("lengths")
    if not isinstance(salt, str) or not _HEX.fullmatch(salt) or len(salt) < 2 * MIN_SALT_BYTES:
        raise ValueError(f"known_values: salt must be at least {MIN_SALT_BYTES} bytes as lowercase hex")
    if (
        not isinstance(hashes, list)
        or len(hashes) > MAX_HASHES
        or not all(isinstance(h, str) and _HEX64.fullmatch(h) for h in hashes)
    ):
        raise ValueError(f"known_values: hashes must be at most {MAX_HASHES} lowercase hex HMAC-SHA256 digests")
    if (
        not isinstance(lengths, list)
        or len(lengths) > MAX_LENGTHS
        or not all(isinstance(n, int) and not isinstance(n, bool) and MIN_LEN <= n <= MAX_LEN for n in lengths)
    ):
        raise ValueError(f"known_values: lengths must be at most {MAX_LENGTHS} integers from {MIN_LEN} to {MAX_LEN}")
    return _Group(bytes.fromhex(salt), frozenset(hashes), tuple(sorted(set(lengths))))


class KnownValues:
    """Matcher for one or more entries. Holds salts and hashes only."""

    def __init__(self, groups: Iterable[_Group] = ()) -> None:
        self.groups = tuple(g for g in groups if g.hashes and g.lengths)
        self.lengths = tuple(sorted({n for g in self.groups for n in g.lengths}))

    def __bool__(self) -> bool:
        return bool(self.groups)

    def __len__(self) -> int:
        return sum(len(g.hashes) for g in self.groups)

    def __add__(self, other: KnownValues | None) -> KnownValues:
        return KnownValues(self.groups + (other.groups if other else ()))

    def find(self, text: str) -> list[tuple[int, int]]:
        """(start, end) in `text` of each run that is a known value, longest
        first where runs overlap."""
        if not self.groups or len(text) < MIN_LEN:
            return []
        chars: list[str] = []
        spans: list[tuple[int, int]] = []
        i, n = 0, len(text)
        while i < n:
            j = i + 1
            # A base character with the marks after it (ｶﾞ, e + U+0301) is one piece.
            while j < n and (unicodedata.combining(text[j]) or text[j] in "\uff9e\uff9f"):
                j += 1
            for c in _fold(text[i:j]):
                if not c.isspace() and c not in _DROP:
                    chars.append(c)
                    spans.append((i, j))
            i = j
        norm = "".join(chars)
        out: list[tuple[int, int]] = []
        macs = [(g, hmac.new(g.salt, digestmod=hashlib.sha256)) for g in self.groups]
        for size in sorted(self.lengths, reverse=True):
            for at in range(len(norm) - size + 1):
                start, end = spans[at][0], spans[at + size - 1][1]
                if any(s < end and start < e for s, e in out):
                    continue
                if not _bounded(text, start, end):
                    continue
                run = norm[at : at + size].encode("utf-8")
                for g, base in macs:
                    if size in g.lengths:
                        m = base.copy()
                        m.update(run)
                        if m.hexdigest() in g.hashes:
                            out.append((start, end))
                            break
        return sorted(out)


def _alnum(c: str) -> bool:
    c = unicodedata.normalize("NFKC", c)
    return c.isascii() and c.isalnum()


def _bounded(text: str, start: int, end: int) -> bool:
    """An ASCII letter or digit at an end does not run on into another."""
    if _alnum(text[start]) and start > 0 and _alnum(text[start - 1]):
        return False
    return not (_alnum(text[end - 1]) and end < len(text) and _alnum(text[end]))


def parse(value: Any) -> KnownValues:
    """Config or MCP `known_values`: one entry or a list of entries. Raises
    ValueError for anything else. None or {} is no entry."""
    if value is None or value == {} or value == []:
        return KnownValues()
    if isinstance(value, KnownValues):
        return value
    entries = value if isinstance(value, list) else [value]
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"known_values: at most {MAX_ENTRIES} entries")
    return KnownValues(_group(e) for e in entries)
