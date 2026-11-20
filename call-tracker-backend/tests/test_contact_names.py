"""core.contact_names: comparing WhatsApp notification and Cube file names."""
import pytest

from app.core.contact_names import (
    contact_name_key, normalize_contact_name, phone_like_digits, same_contact_name,
)


@pytest.mark.parametrize("a, b", [
    ("0016/2118 Lija James", "0016_2118 Lija James"),     # Cube writes _ for /
    ("861/2005/Sreepa S", "861_2005_Sreepa S"),
    ("Nandu(#50010030)", "Nandu(_50010030)"),
    ("Nandu(#50010030)", "nandu 50010030"),
    ("  Lija   JAMES ", "lija james"),
    ("Ravi 😀", "Ravi"),                                   # emoji are separators
    ("Ravi😀Kumar", "Ravi Kumar"),
    ("⁨Lija James⁩", "Lija James"),             # bidi isolates (WhatsApp wraps names)
    ("‎Lija‏ James", "Lija James"),             # LRM / RLM
    ("José", "José"),                               # NFC: decomposed == composed
    ("+91 98470 12345", "919847012345"),                  # numbers compare by digits
    ("+91 98470-12345", "098470 12345"),
    ("(984) 701-2345", "+1 984 701 2345"),
])
def test_same_contact(a, b):
    assert same_contact_name(a, b)
    assert same_contact_name(b, a)


@pytest.mark.parametrize("a, b", [
    ("0016/2118 Lija James", "0016_2118 Lija Jane"),
    ("Nandu(#50010030)", "Nandu(#50010031)"),
    ("+91 98470 12345", "+91 98470 12346"),
    ("Ravi", "Ravi Kumar"),
    ("😀", "😀"),          # no letters or digits: no name, never a match
    ("", ""),
    (None, None),
    ("Ravi", None),
])
def test_different_contact(a, b):
    assert not same_contact_name(a, b)


def test_normalized_form():
    assert normalize_contact_name("0016/2118 Lija James") == "0016 2118 lija james"
    assert normalize_contact_name("Nandu(#50010030)") == "nandu 50010030"
    assert normalize_contact_name("😀 Ravi 🙏🏽 ") == "ravi"
    assert normalize_contact_name("😀🙏🏽") == ""
    assert normalize_contact_name(None) == ""


def test_combining_marks_stay_in_the_word():
    # Malayalam/Hindi vowel signs are marks, not letters: they must not split a name.
    assert normalize_contact_name("നന്ദു") == "നന്ദു"
    assert normalize_contact_name("नंदू  कुमार") == "नंदू कुमार"


def test_phone_like_names():
    assert phone_like_digits("+91 98470 12345") == "919847012345"
    assert phone_like_digits("12345") is None              # too short for a number
    assert phone_like_digits("0016/2118 Lija") is None     # letters: a name
    assert phone_like_digits("0016/2118") is None          # "/" is not number punctuation
    assert contact_name_key("+91 98470 12345") == "tel:9847012345"
    assert contact_name_key("Lija") == "lija"
