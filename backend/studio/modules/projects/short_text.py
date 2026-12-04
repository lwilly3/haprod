"""Small, deterministic checks shared by narration, cards and editorial summaries."""
import re
import unicodedata
from decimal import Decimal


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[^\W\d_]+|\d+(?:[.,]\d+)?", text)


_UNITS = dict(zip(
    "zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize".split(),
    range(17)))
_UNITS.update(une=1, zero=0, one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8,
              nine=9, ten=10, eleven=11, twelve=12, thirteen=13, fourteen=14, fifteen=15, sixteen=16,
              seventeen=17, eighteen=18, nineteen=19)
_TENS = dict(zip("vingt trente quarante cinquante soixante".split(), (20, 30, 40, 50, 60)))
_TENS.update(twenty=20, thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90)
_SCALES = {"mille": 1000, "thousand": 1000, "million": 1000000, "millions": 1000000,
           "milliard": 1000000000, "milliards": 1000000000, "billion": 1000000000}
_NUMBER_WORDS = set(_UNITS) | set(_TENS) | set(_SCALES) | {"cent", "cents", "hundred", "vingts"}


def _integer(tokens: list[str]) -> int:
    total = current = 0
    index = 0
    while index < len(tokens):
        word = tokens[index]
        if word == "quatre" and index + 1 < len(tokens) and tokens[index + 1] in ("vingt", "vingts"):
            current += 80
            index += 2
            continue
        if word in ("cent", "cents", "hundred"):
            current = (current or 1) * 100
        elif word in _SCALES:
            total += (current or 1) * _SCALES[word]
            current = 0
        else:
            current += _UNITS.get(word, _TENS.get(word, 20 if word == "vingts" else 0))
        index += 1
    return total + current


def numbers(text: str) -> set[Decimal]:
    """Numeric values in digit form or French/English spoken form (years included)."""
    # Keep a grouped thousands value together, without joining independent figures.
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?:\D|$))", "", text)
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    tokens = re.findall(r"\d+(?:[.,]\d+)?|[^\W\d_]+|[,;.!?]", text)
    found: set[Decimal] = set()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "pour" and index + 1 < len(tokens) and tokens[index + 1] == "cent":
            index += 2
            continue
        if token[:1].isdigit():
            found.add(Decimal(token.replace(",", ".")))
            index += 1
            continue
        if token not in _NUMBER_WORDS:
            index += 1
            continue
        run = []
        while index < len(tokens):
            token = tokens[index]
            if token in _NUMBER_WORDS:
                run.append(token)
                index += 1
            elif token in ("et", "and") and index + 1 < len(tokens) and tokens[index + 1] in _NUMBER_WORDS:
                index += 1
            else:
                break
        value = Decimal(_integer(run))
        if index + 1 < len(tokens) and tokens[index] in ("virgule", "point") and tokens[index + 1] in _NUMBER_WORDS:
            index += 1
            fraction = []
            while index < len(tokens) and tokens[index] in _NUMBER_WORDS:
                fraction.append(tokens[index])
                index += 1
            decimal = ("".join(str(_UNITS[t]) for t in fraction) if all(t in _UNITS and _UNITS[t] < 10 for t in fraction)
                       else str(_integer(fraction)))
            value += Decimal("0." + decimal)
        found.add(value)
    return found


def uses_only_spoken_numbers(display: str, narration: str) -> bool:
    return numbers(display) <= numbers(narration)


def units(text: str) -> set[str]:
    normalized = " ".join(words(text))
    patterns = {"temperature": r"\b(?:degre[s]?|celsius|fahrenheit)\b",
                "percent": r"\b(?:pour cent|percent|percentage)\b",
                "dollar": r"\b(?:dollars?|usd)\b", "euro": r"\b(?:euros?|eur)\b",
                "fcfa": r"\b(?:fcfa|cfa)\b"}
    result = {name for name, pattern in patterns.items() if re.search(pattern, normalized)}
    if "°" in text:
        result.add("temperature")
    if "%" in text:
        result.add("percent")
    return result
