"""normalize_phone: every way an Indian number is written gives one E.164 form."""
import pytest

from app.core.phone import normalize_phone


@pytest.mark.parametrize("raw", [
    "09995817432",
    "9995817432",
    "+91 99958 17432",
    "+919995817432",
    "+91-99958-17432",
    "0091 9995817432",
])
def test_indian_formats_normalise_to_e164(raw):
    assert normalize_phone(raw) == "+919995817432"


@pytest.mark.parametrize("raw", ["12345", "abc", "", None, "-1", "*121#", "+", "9" * 60])
def test_invalid_numbers_give_none(raw):
    assert normalize_phone(raw) is None


def test_explicit_country_code_wins_over_default_region():
    assert normalize_phone("+1 650 253 0000") == "+16502530000"
