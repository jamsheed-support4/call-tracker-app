"""Comparing contact names from different sources: the WhatsApp notification
title (notification calls) and Cube ACR's file name (Cube-only calls).

Cube can't put / \\ : * ? " < > | in a file name and writes `_` instead, so
"0016/2118 Lija James" in WhatsApp is "0016_2118 Lija James" in Cube's file.
Names are only compared through these helpers; the stored name is never changed.

Same rules as the Android app's ContactNames.key() (whatsapp/ContactNames.kt),
plus NFC and dropping invisible direction marks first (the app gets those for
free: they are not letters, so they are separators there too).
"""
import re
import unicodedata
from typing import Optional

# Bidi controls that WhatsApp/Android wrap names and numbers in (LRM, RLM, ALM,
# the embeddings/overrides and the isolates). Removed outright, never a separator,
# so "⁨Lija⁩ James" is "lija james".
_DIRECTION_MARKS = dict.fromkeys(map(ord, "‎‏؜‪‫‬‭‮"
                                         "⁦⁧⁨⁩"))

# A name that is really a phone number: only digits and the usual number
# punctuation, with at least this many digits.
_PHONE_CHARS = re.compile(r"^[\d\s+\-().]+$")
_MIN_PHONE_DIGITS = 7
# Numbers compare on their last 10 digits, so +91 98470 12345 matches 9847012345
# (same as missed_callbacks.phone_key).
_PHONE_KEY_DIGITS = 10


def _is_word_char(ch: str) -> bool:
    # Letters, digits and combining marks (Malayalam/Hindi vowel signs belong
    # to the letter before them), like the app's isWordChar.
    return ch.isalnum() or unicodedata.category(ch).startswith("M")


def normalize_contact_name(name: Optional[str]) -> str:
    """A contact name as compared: NFC, invisible direction marks removed,
    lower-case, every other character that isn't a letter, digit or combining
    mark (punctuation, `_`, `/`, `#`, emoji, spaces, ...) is a separator, runs
    of separators become one space, trimmed. "" for None or a name with no
    letters or digits (e.g. only emoji).

    "0016/2118 Lija James" and "0016_2118 Lija James" -> "0016 2118 lija james".
    """
    if not name:
        return ""
    text = unicodedata.normalize("NFC", name).translate(_DIRECTION_MARKS).lower()
    words, word = [], []
    for ch in text:
        if _is_word_char(ch):
            word.append(ch)
        elif word:
            words.append("".join(word))
            word = []
    if word:
        words.append("".join(word))
    return " ".join(words)


def phone_like_digits(name: Optional[str]) -> Optional[str]:
    """The digits of a "name" that is really a phone number (only digits and
    + - ( ) . spaces, at least 7 digits), else None."""
    if not name:
        return None
    text = unicodedata.normalize("NFC", name).translate(_DIRECTION_MARKS).strip()
    if not _PHONE_CHARS.match(text):
        return None
    digits = re.sub(r"\D", "", text)
    return digits if len(digits) >= _MIN_PHONE_DIGITS else None


def contact_name_key(name: Optional[str]) -> str:
    """One string to compare names by: "tel:" + the last 10 digits for a name
    that looks like a phone number, otherwise normalize_contact_name(). ""
    means "no usable name" and never matches anything."""
    digits = phone_like_digits(name)
    if digits:
        return "tel:" + digits[-_PHONE_KEY_DIGITS:]
    return normalize_contact_name(name)


def same_contact_name(a: Optional[str], b: Optional[str]) -> bool:
    """Whether two names are the same contact: both look like phone numbers
    and their digits agree (last 10), or their normalised names are equal and
    not empty."""
    ka = contact_name_key(a)
    return bool(ka) and ka == contact_name_key(b)
