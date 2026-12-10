"""Tekst klaarmaken om uit te spreken.

Een stemmodel leest wat er staat, niet wat er bedoeld wordt. "St. Kilda"
wordt dan twee zinnen, "1847" wordt "one thousand eight hundred and forty
seven" en "Aoife" klinkt als "ie-fa". Deze module zet de tekst om naar hoe
een verteller hem zou uitspreken, vlak voordat hij naar de stem gaat. De
ondertitels houden de oorspronkelijke tekst.

De uitspraaklijst kun je zelf aanvullen in config/pronunciation.yaml:

    Siobhan: Shivawn
    Llewelyn: Hlewellin

Links staat het woord zoals het in het verhaal staat, rechts hoe het moet
klinken, in gewone Engelse spelling. Hoofdletters tellen mee.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from ..config import ROOT

LEXICON_FILE = ROOT / "config" / "pronunciation.yaml"

# Namen uit de verhalenbank die het Engelse stemmodel verkeerd uitspreekt.
# Elke respelling is gecontroleerd met de fonemen die Piper ervan maakt.
BUILTIN_LEXICON: dict[str, str] = {
    # Iers en Schots-Gaelisch
    "Aoife": "Eefa",
    "Eithne": "Enn-ya",
    "Maire": "Moyra",
    "Padraig": "Pawdrig",
    "Sorcha": "Sorka",
    "Nuala": "Noola",
    "Dooagh": "Dooa",
    "Tir na nOg": "Teer na Nogue",
    # Welsh
    "Dafydd": "Davith",
    "Emrys": "Emmris",
    "Eluned": "Ellinned",
    "Ieuan": "Yayan",
    "Cwmystwyth": "Koom-ustwith",
    "Pontarfynach": "Pontar-vunnach",
    "Nantyffin": "Nant-uh-fin",
    # Scandinavisch en Fins
    "Ingeborg": "Inga-borg",
    "Kalle": "Kahleh",
    "Halvor": "Hahlvor",
    "Rjukan": "Ree-oo-kahn",
    "Aarne": "Arneh",
    "Kerttu": "Kehrtoo",
    "Liisa": "Leesa",
    "Väinö": "Vaynuh",
    "Rautavaara": "Rau-tah-vahra",
    # Duits en Midden-Europees
    "Hans": "Hahns",
    "Gerhard": "Gair-hard",
    "Margarethe": "Margareta",
    "Ludmila": "Lood-meela",
    "Katarzyna": "Kahtah-zhinna",
    "Tomasz": "Tommash",
    "Zvolen": "Zuh-vollen",
    # Japans
    "Hideo": "Heedeh-oh",
    "Sachi": "Sahchee",
    "Masaru": "Mahsahroo",
    "Ryou": "Ree-oh",
}

# Afkortingen met een punt. Die punt laat het model een nieuwe zin beginnen,
# dus "Mr. Price" krijgt een pauze midden in een naam.
ABBREVIATIONS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bMrs\.(?=\s)"), "Missus"),
    (re.compile(r"\bMr\.(?=\s)"), "Mister"),
    (re.compile(r"\bMs\.(?=\s)"), "Miz"),
    (re.compile(r"\bDr\.(?=\s+[A-Z])"), "Doctor"),
    (re.compile(r"\bSt\.?(?=\s+[A-Z])"), "Saint"),
    (re.compile(r"\bMt\.?(?=\s+[A-Z])"), "Mount"),
    (re.compile(r"\bNo\.(?=\s*\d)"), "number"),
    (re.compile(r"\be\.g\.,?", re.I), "for example,"),
    (re.compile(r"\bi\.e\.,?", re.I), "that is,"),
    (re.compile(r"\betc\.(?=\s+[a-z])"), "et cetera"),
    (re.compile(r"\betc\."), "et cetera."),
]

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

YEAR = re.compile(r"(?<![\d.,£$€])\b(1[1-9]\d\d|20\d\d)\b(?![.,]\d)(?!\s*%)")


def two_digits(n: int) -> str:
    if n < 20:
        return ONES[n]
    tiental, rest = divmod(n, 10)
    return TENS[tiental] + (f"-{ONES[rest]}" if rest else "")


def year_words(year: int) -> str:
    """1847 -> eighteen forty-seven, 1905 -> nineteen oh five."""
    eeuw, rest = divmod(year, 100)
    if 2000 <= year < 2010:
        return "two thousand" + (f" and {ONES[rest]}" if rest else "")
    if rest == 0:
        return f"{two_digits(eeuw)} hundred"
    if rest < 10:
        return f"{two_digits(eeuw)} oh {ONES[rest]}"
    return f"{two_digits(eeuw)} {two_digits(rest)}"


def load_lexicon(path: Path | None = None) -> dict[str, str]:
    """De ingebouwde lijst plus wat er in config/pronunciation.yaml staat."""
    lexicon = dict(BUILTIN_LEXICON)
    lexicon.update(_user_lexicon(str(path or LEXICON_FILE)))
    return lexicon


@lru_cache(maxsize=4)
def _user_lexicon(path: str) -> dict[str, str]:
    bestand = Path(path)
    if not bestand.exists():
        return {}
    data = yaml.safe_load(bestand.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return {}
    return {str(k).strip(): str(v).strip() for k, v in data.items() if k and v}


def _lexicon_pattern(lexicon: dict[str, str]) -> re.Pattern | None:
    if not lexicon:
        return None
    # Langste eerst, zodat "Tir na nOg" voor een los "Tir" gaat.
    woorden = sorted(lexicon, key=len, reverse=True)
    return re.compile(r"(?<![\w-])(" + "|".join(re.escape(w) for w in woorden) + r")(?![\w-])")


def apply_lexicon(text: str, lexicon: dict[str, str]) -> str:
    patroon = _lexicon_pattern(lexicon)
    if patroon is None:
        return text
    return patroon.sub(lambda m: lexicon[m.group(1)], text)


def _punctuation(text: str) -> str:
    text = (text.replace("‘", "'").replace("’", "'")
                .replace("“", '"').replace("”", '"'))
    text = text.replace("--", " — ")
    # Het model slaat een beletselteken over. Midden in een zin wordt het een
    # komma (korte adem), aan het eind een punt.
    text = re.sub(r"(\.{3}|…)(?=\s*[a-z])", ",", text)
    text = re.sub(r"(\.{3}|…)", ".", text)
    text = re.sub(r"\s*&\s*", " and ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text.strip()


def prepare_for_speech(text: str, lexicon: dict[str, str] | None = None) -> str:
    """Zet een zin om naar hoe hij uitgesproken moet worden."""
    text = _punctuation(text)
    for patroon, vervanging in ABBREVIATIONS:
        text = patroon.sub(vervanging, text)
    text = YEAR.sub(lambda m: year_words(int(m.group(1))), text)
    text = apply_lexicon(text, load_lexicon() if lexicon is None else lexicon)
    return re.sub(r",\s*,", ",", text).replace(",.", ".")
