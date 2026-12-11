"""Woordtijden: wanneer elk woord van een zin uitgesproken wordt.

Kokoro zegt bij elke klank wanneer die klinkt. De ondertiteling werkt met
woorden, dus die klanken moeten terug naar de woorden van de tekst. Tellen
alleen is niet genoeg, om twee redenen:

- espeak, dat de tekst in klanken omzet, plakt korte woorden soms aan
  elkaar: "was the" wordt één klankwoord "wʌzðə", "did not" wordt "dɪdnˌɒt".
- wat gesproken wordt is niet altijd wat er staat: "1921" wordt
  "nineteen twenty-one".

Daarom gebeurt het in twee stappen. Eerst gaan de gesproken woorden op de
klankwoorden. Eén klankwoord mag bij twee of drie korte woorden horen, en
één woord mag over meer klankwoorden lopen. De leestekens zijn de vaste
punten, want espeak laat die staan. Daarna gaan de gesproken woorden terug
naar de geschreven woorden.

Lukt dat niet, dan komt er None uit en schat de ondertiteling de tijden
weer naar de lengte van de woorden. Een ondertitel die er iets naast zit is
beter dan een video die niet af komt.
"""

from __future__ import annotations

import difflib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

# Leestekens waar de verteller ademt. espeak laat ze in de klanken staan.
CLAUSE_MARKS = set(",;:.!?—…")
# Wel een scheiding tussen woorden, maar geen adempauze.
SEPARATORS = CLAUSE_MARKS | set('"“”«»()[] ')
# Klemtoontekens horen bij een klankwoord maar zijn zelf geen klank.
STRESS = set("ˈˌ")

# Korte woorden die espeak aan een buurwoord plakt ("ɪnðə", "wʌzɐ", "təbi").
# Een klankwoord mag zonder bezwaar voor zo'n groepje staan.
FUNCTION_WORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "into", "onto", "from",
    "for", "with", "by", "as", "and", "or", "but", "so", "than", "then",
    "that", "this", "there", "was", "were", "is", "are", "be", "been", "am",
    "did", "do", "does", "not", "has", "had", "have", "it", "its", "he",
    "she", "we", "they", "i", "you", "him", "her", "his", "them", "us",
    "my", "your", "our", "their", "me", "no", "up", "out",
}

SHAPES = ((1, 1), (2, 1), (3, 1), (1, 2), (1, 3))

WordTime = tuple[str, float, float]


@dataclass
class _Word:
    core: str           # alleen letters en cijfers, kleine letters
    size: float         # verwachte lengte in klanken, voor de vergelijking
    clause: bool        # eindigt op een leesteken waar geademd wordt


@dataclass
class _Sound:
    size: int
    start: float
    end: float
    clause: bool


def core(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower()).strip("'_")


def _spoken_words(text: str) -> list[_Word]:
    woorden: list[_Word] = []
    for token in text.split():
        kern = core(token)
        adem = any(teken in CLAUSE_MARKS for teken in token)
        if not kern:
            # Een los streepje of aanhalingsteken: geen woord, wel een pauze.
            if adem and woorden:
                woorden[-1].clause = True
            continue
        cijfers = sum(c.isdigit() for c in kern)
        woorden.append(_Word(core=kern, size=len(kern) + 2 * cijfers,
                             clause=token.rstrip('"”’\')]').endswith(tuple(CLAUSE_MARKS))))
    return woorden


def _sound_words(timings: list[tuple[str, float, float]]) -> list[_Sound]:
    klanken: list[_Sound] = []
    huidig: list[tuple[str, float, float]] = []

    def sluit() -> None:
        if huidig:
            echt = [k for k in huidig if k[0] not in STRESS]
            klanken.append(_Sound(size=max(1, len(echt)), start=huidig[0][1],
                                  end=huidig[-1][2], clause=False))
            huidig.clear()

    for klank in timings:
        teken = klank[0]
        if teken in SEPARATORS or not teken.strip():
            sluit()
            if teken in CLAUSE_MARKS and klanken:
                klanken[-1].clause = True
            continue
        huidig.append(klank)
    sluit()
    return klanken


def _cost(woorden: list[_Word], klanken: list[_Sound], ratio: float) -> float:
    verwacht = ratio * sum(w.size for w in woorden)
    echt = sum(k.size for k in klanken)
    kosten = 4.0 * math.log((echt + 1) / (verwacht + 1)) ** 2
    if len(woorden) > 1:
        # Aan elkaar geplakt: gewoon bij korte functiewoorden, vreemd bij andere.
        gewoon = sum(w.core not in FUNCTION_WORDS for w in woorden) <= 1
        kosten += (0.15 if gewoon else 1.5) * (len(woorden) - 1)
    if len(klanken) > 1:
        kosten += 0.6 * (len(klanken) - 1)
    # Een leesteken staat aan beide kanten op dezelfde plek, of het klopt niet.
    if woorden[-1].clause != klanken[-1].clause:
        kosten += 3.0
    if any(w.clause for w in woorden[:-1]) or any(k.clause for k in klanken[:-1]):
        kosten += 5.0
    return kosten


def _align(woorden: list[_Word], klanken: list[_Sound]) -> list[tuple[int, int, int, int]] | None:
    """Kiest de goedkoopste manier om woorden en klankwoorden te paren."""
    n, m = len(woorden), len(klanken)
    if not n or not m:
        return None
    ratio = sum(k.size for k in klanken) / max(1.0, sum(w.size for w in woorden))
    oneindig = float("inf")
    beste = [[oneindig] * (m + 1) for _ in range(n + 1)]
    terug: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    beste[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if beste[i][j] == oneindig:
                continue
            for a, b in SHAPES:
                if i + a > n or j + b > m:
                    continue
                kosten = beste[i][j] + _cost(woorden[i:i + a], klanken[j:j + b], ratio)
                if kosten < beste[i + a][j + b]:
                    beste[i + a][j + b] = kosten
                    terug[i + a][j + b] = (i, j)
    if beste[n][m] == oneindig:
        return None
    groepen = []
    i, j = n, m
    while (i, j) != (0, 0):
        vorige = terug[i][j]
        if vorige is None:
            return None
        groepen.append((vorige[0], i, vorige[1], j))
        i, j = vorige
    return groepen[::-1]


def spoken_word_times(text: str, timings: list[tuple[str, float, float]]) -> list[WordTime] | None:
    """Begin en eind van elk gesproken woord, uit de tijden van de klanken.

    `text` is de tekst zoals hij ingesproken is; `timings` is per klank
    (klank, begin, eind) in seconden. Woorden zonder letters ("—") tellen
    niet mee. Geeft None als de twee niet te rijmen zijn.
    """
    woorden = _spoken_words(text)
    klanken = _sound_words(timings)
    groepen = _align(woorden, klanken)
    if groepen is None:
        return None
    uit: list[WordTime] = []
    for a, b, c, d in groepen:
        begin, eind = klanken[c].start, klanken[d - 1].end
        groep = woorden[a:b]
        if len(groep) == 1:
            uit.append((groep[0].core, begin, eind))
            continue
        # Aan elkaar geplakte woorden delen de tijd naar hun lengte.
        totaal = sum(w.size + 1 for w in groep)
        t = begin
        for w in groep:
            stap = (eind - begin) * (w.size + 1) / totaal
            uit.append((w.core, t, t + stap))
            t += stap
    return uit


def display_word_times(text: str, spoken: list[WordTime]) -> list[WordTime] | None:
    """Zet de tijden van de gesproken woorden op de woorden zoals ze er staan.

    Geeft één (woord, begin, eind) per woord van `text.split()`, in die
    volgorde, met het woord zoals het geschreven is ("1921," en niet
    "nineteen twenty-one,").
    """
    geschreven = text.split()
    if not geschreven or not spoken:
        return None
    kernen = [core(w) for w in geschreven]
    met_letters = [i for i, k in enumerate(kernen) if k]
    tijden: dict[int, tuple[float, float]] = {}

    matcher = difflib.SequenceMatcher(None, [kernen[i] for i in met_letters],
                                      [w for w, _, _ in spoken], autojunk=False)
    for soort, i1, i2, j1, j2 in matcher.get_opcodes():
        if soort == "equal":
            for k in range(i2 - i1):
                tijden[met_letters[i1 + k]] = (spoken[j1 + k][1], spoken[j1 + k][2])
        elif soort == "replace":
            # "1921" tegenover "nineteen twenty-one": de hele groep krijgt
            # samen de tijd van wat er gezegd werd, verdeeld naar lengte.
            begin, eind = spoken[j1][1], spoken[j2 - 1][2]
            groep = [met_letters[i] for i in range(i1, i2)]
            totaal = sum(len(kernen[i]) + 1 for i in groep)
            t = begin
            for i in groep:
                stap = (eind - begin) * (len(kernen[i]) + 1) / totaal
                tijden[i] = (t, t + stap)
                t += stap
        # 'delete': een geschreven woord dat niet gezegd werd; 'insert': een
        # gezegd woord dat er niet staat. Die vult het gat hieronder op.

    uit: list[WordTime] = []
    vorige_eind = spoken[0][1]
    for i, woord in enumerate(geschreven):
        if i in tijden:
            begin, eind = tijden[i]
        else:
            # Geen eigen tijd: een moment lang, tussen de buren in.
            volgende = next((tijden[k][0] for k in range(i + 1, len(geschreven)) if k in tijden),
                            vorige_eind)
            begin = eind = min(vorige_eind, volgende)
        uit.append((woord, begin, eind))
        vorige_eind = max(vorige_eind, eind)
    return uit if _plausible(uit) else None


def _plausible(tijden: list[WordTime]) -> bool:
    vorige = -1e-6
    for _, begin, eind in tijden:
        if not (math.isfinite(begin) and math.isfinite(eind)):
            return False
        if begin < vorige - 0.02 or eind < begin - 1e-6:
            return False
        vorige = begin
    return True


# ---------------------------------------------------------------------------
#  Bewaren naast het audiobestand
# ---------------------------------------------------------------------------


def sidecar(audio_path: Path) -> Path:
    """Waar de woordtijden van een audiobestand staan."""
    return audio_path.with_suffix(".words.json")


def save(path: Path, spoken_text: str, words: list[WordTime]) -> None:
    path.write_text(json.dumps({"spoken": spoken_text,
                                "words": [[w, round(b, 3), round(e, 3)] for w, b, e in words]}),
                    encoding="utf-8")


def load(path: Path) -> tuple[str, list[WordTime]] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data["spoken"]), [(str(w), float(b), float(e)) for w, b, e in data["words"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def word_times_for(text: str, audio_path: Path) -> list[WordTime] | None:
    """De woordtijden van een ingesproken zin, per geschreven woord.

    None als de stem geen tijden gaf (een andere stem dan Kokoro, of een
    model zonder klanktijden); dan schat de ondertiteling ze zelf.
    """
    gelezen = load(sidecar(audio_path))
    if gelezen is None:
        return None
    _, woorden = gelezen
    try:
        return display_word_times(text, woorden)
    except Exception:                                           # noqa: BLE001
        return None
