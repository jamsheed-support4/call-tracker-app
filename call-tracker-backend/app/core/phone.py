"""Phone numbers in one comparable form (E.164, e.g. "+919995817432").

Numbers from the phone's call log come in many shapes ("09995817432",
"+91 99958 17432", ...). calls.phone_normalized holds this form so the
integration API can match a lead's number however either side wrote it.
Numbers without a country code are read as Indian; anything that isn't a
valid number gives None.
"""
import phonenumbers

DEFAULT_REGION = "IN"

def normalize_phone(raw: str | None, region: str = DEFAULT_REGION) -> str | None:
    if not raw:
        return None
    try:
        number = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
