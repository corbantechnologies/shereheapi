import re


def normalize_phone_e164(phone) -> str:
    """
    Normalize a Kenyan phone number to 2547XXXXXXXX / 2541XXXXXXXX (no plus sign),
    the format M-Pesa and LJK expect. Accepts 07.., 01.., 7.., 1.., 254.., +254...
    Anything else is returned as bare digits so validation can reject it.
    """
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith(("7", "1")) and len(digits) == 9:
        return "254" + digits
    if digits.startswith("254") and len(digits) == 12:
        return digits
    return digits


def is_kenyan_mobile(phone) -> bool:
    n = normalize_phone_e164(phone)
    return len(n) == 12 and n.startswith(("2547", "2541"))
