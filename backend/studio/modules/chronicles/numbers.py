"""
Les nombres en toutes lettres, en français (orthographe traditionnelle : « vingt-sept », « quatre-vingts »,
« deux cents », « mille »), pour comparer ce que Whisper entend (« 559,8 ») à ce que la voix devait dire
(« cinq cent cinquante-neuf virgule huit »). Sans eux, un nombre sauté passe inaperçu au contrôle de la voix.
"""
import re

UNITS = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze",
         "treize", "quatorze", "quinze", "seize", "dix-sept", "dix-huit", "dix-neuf"]
TENS = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _below_100(n: int) -> str:
    if n < 20:
        return UNITS[n]
    tens, unit = divmod(n, 10)
    if tens in (7, 9):
        base = "soixante" if tens == 7 else "quatre-vingt"
        rest = 10 + unit
        return f"{base}-et-onze" if n == 71 else f"{base}-{UNITS[rest]}"
    if tens == 8:
        return "quatre-vingts" if unit == 0 else f"quatre-vingt-{UNITS[unit]}"
    word = TENS[tens]
    if unit == 0:
        return word
    return f"{word}-et-un" if unit == 1 else f"{word}-{UNITS[unit]}"


def _below_1000(n: int, last: bool) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append("cent" if hundreds == 1 else f"{UNITS[hundreds]} cent" + ("s" if rest == 0 and last else ""))
    if rest:
        parts.append(_below_100(rest))
    return " ".join(parts)


def integer(n: int) -> str:
    if n == 0:
        return "zéro"
    words = []
    for value, singular, plural in ((10 ** 9, "milliard", "milliards"), (10 ** 6, "million", "millions")):
        count, n = divmod(n, value)
        if count:
            words.append(f"{integer(count)} {singular if count == 1 else plural}")
    thousands, n = divmod(n, 1000)
    if thousands:
        words.append("mille" if thousands == 1 else f"{_below_1000(thousands, False)} mille")
    if n:
        words.append(_below_1000(n, True))
    return " ".join(words)


def spoken(token: str) -> str | None:
    """« 559,8 » → « cinq cent cinquante-neuf virgule huit » ; « 18 000 » → « dix-huit mille » ; « 56 % » →
    « cinquante-six pour cent ». None si `token` n'est pas un nombre."""
    text = token.strip().replace(" ", " ").replace("\xa0", " ")
    percent = text.endswith("%")
    text = text.rstrip("%").strip()
    if not re.fullmatch(r"\d{1,3}(?: \d{3})+(?:,\d+)?|\d+(?:[,.]\d+)?", text):
        return None
    whole, _, decimals = text.replace(" ", "").replace(".", ",").partition(",")
    words = integer(int(whole))
    if decimals:
        # « 0,05 » se dit « zéro virgule zéro cinq » : les zéros de tête sont dits
        zeros = len(decimals) - len(decimals.lstrip("0"))
        words += " virgule " + " ".join(["zéro"] * zeros + ([integer(int(decimals))] if decimals.strip("0") else []))
    return words + (" pour cent" if percent else "")


def expand(words: list[dict]) -> list[dict]:
    """Les mots entendus par Whisper, nombres écrits en lettres : « 559 » « ,8 » → cinq mots, le temps partagé.
    Les morceaux d'un même nombre (« 18 » « 000 », « 559 » « ,8 ») sont d'abord recollés."""
    merged: list[dict] = []
    for w in words:
        text = w["text"].strip()
        if merged and re.fullmatch(r"\d[\d ]*", merged[-1]["text"].strip()) and (
                re.fullmatch(r"[,.]\d+%?", text) or re.fullmatch(r"\d{3}%?", text)):
            joiner = "" if text[0] in ",." else " "
            merged[-1] = {**merged[-1], "text": " " + merged[-1]["text"].strip() + joiner + text, "end": w["end"]}
        else:
            merged.append(dict(w))
    out: list[dict] = []
    for w in merged:
        text = w["text"].strip()
        tail = re.search(r"[.,;:!?]+$", text)
        said = spoken(text[:tail.start()] if tail else text)
        if said is None:
            out.append(w)
            continue
        parts = said.split()
        step = (w["end"] - w["start"]) / len(parts)
        out += [{"text": " " + p, "start": w["start"] + i * step, "end": w["start"] + (i + 1) * step}
                for i, p in enumerate(parts)]
    return out
