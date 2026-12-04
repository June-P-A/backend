"""Masks personal details in text before it is sent to a hosted model (DeepSeek and the like).

Only what leaves this computer is masked; the saved conversation keeps the original text, and local models
(Ollama) get it unchanged. The patterns are deliberately conservative around what agents need to work: UUIDs,
dates, times and amounts with decimals are left alone.
"""

import re

CARD = "[card number removed]"
NIC = "[NIC removed]"
EMAIL = "[email removed]"
PHONE = "[phone removed]"
SECRET = "[secret removed]"

# Not inside a word, an id (UUIDs have dashes) or a decimal number.
_START = r"(?<![\w.-])"
_END = r"(?![\w-]|\.\d)"

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# 13-19 digits, optionally grouped with spaces or dashes ("4111 1111 1111 1111").
_CARD = re.compile(_START + r"\d(?:[ -]?\d){12,18}" + _END)
# Sri Lankan phone numbers: +94 / 0094 / 0, then 9 digits, optionally spaced.
_PHONE = re.compile(_START + r"(?:\+94|0094|0)[ -]?\d{2}[ -]?\d{3}[ -]?\d{4}" + _END)
# Sri Lankan NIC: old (9 digits + V/X) and new (12 digits) formats.
_NIC = re.compile(_START + r"(?:\d{9}[VvXx]|\d{12})" + _END)
# "password: hunter2", "PIN is 4821", "otp=123456". A separator is required, so "pin this note" is left alone.
_SECRET = re.compile(
    r"(?i)\b(password|passcode|passwd|pwd|pin|otp|cvv|cvc|security code)(\s*(?:is|was|:|=)\s*)([^\s,;]+)"
)
# Any other long run of digits may be an account number: keep only the last four.
_LONG_NUMBER = re.compile(_START + r"\d{8,20}" + _END)


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group())
    return CARD if 13 <= len(digits) <= 19 and _luhn(digits) else match.group()


def redact(text: str) -> str:
    """`text` with card numbers, NICs, emails, phone numbers, typed secrets and long numbers masked."""
    if not text or not any(char.isdigit() or char == "@" for char in text) and not _SECRET.search(text):
        return text
    text = _EMAIL.sub(EMAIL, text)
    text = _CARD.sub(_card, text)
    text = _PHONE.sub(PHONE, text)
    text = _NIC.sub(NIC, text)
    text = _SECRET.sub(lambda match: f"{match.group(1)}{match.group(2)}{SECRET}", text)
    return _LONG_NUMBER.sub(lambda match: f"••••{match.group()[-4:]}", text)


def has_secret(text: str) -> bool:
    """Whether `text` holds a card number, NIC or typed secret: things June won't keep through the AI."""
    redacted = redact(text)
    return any(marker in redacted for marker in (CARD, NIC, SECRET))
