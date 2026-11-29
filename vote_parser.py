"""
Which country a chat message votes for.

Rules (game design):
  - a message whose first two characters are a country code votes for it, whatever follows (or nothing), in any
    case: "DE", "de", "jp12", "fr132", "DE lets go", "Canada" (CA). Viewers append characters on purpose, e.g. to
    send the same vote several times in a row. Whether the code is a real country is checked by the caller.
  - a message that is just a flag emoji (possibly repeated) votes for that country: "🇩🇪", "🇩🇪🇩🇪 !"
Emojis other than flags must already be replaced by spaces (see chat.message_text).
"""
import re

FLAG_RE = re.compile('[\U0001F1E6-\U0001F1FF]{2}')  # a flag emoji = a pair of regional indicator symbols
_HAS_WORDS = re.compile(r'[^\W_]', re.UNICODE)      # any letter or digit (flags are symbols, not letters)


def flag_to_code(flag: str) -> str:
    """'🇩🇪' -> 'DE'"""
    return ''.join(chr(ord(c) - 0x1F1E6 + ord('A')) for c in flag)


def parse_vote(message: str) -> str | None:
    """The upper-case alpha-2 code a chat message votes for, or None."""
    text = message.strip()
    prefix = text[:2]
    if len(prefix) == 2 and prefix.isascii() and prefix.isalpha():
        return prefix.upper()
    if _HAS_WORDS.search(text):
        return None
    codes = {flag_to_code(f) for f in FLAG_RE.findall(text)}
    return codes.pop() if len(codes) == 1 else None  # "🇩🇪🇫🇷" is ambiguous
