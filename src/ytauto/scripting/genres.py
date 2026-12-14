"""Soorten video's, en welke er aan de beurt is.

Het kanaal maakt drie soorten:

  folklore  volksverhalen, mythen en sagen (de basis)
  mystery   waargebeurde mysteries en griezelverhalen uit de geschiedenis
  facts     "wist je dat": één verrassend feit, alleen als Short

Welke soort aan de beurt is, hangt af van de gewichten in channel.yaml en
van hoe elke soort het op YouTube doet. Een soort die beter loopt komt
vaker, maar nooit zo vaak dat de andere verdwijnen: zonder af en toe iets
anders te proberen leer je niets nieuws.
"""

from __future__ import annotations

import json
import math
import random
from datetime import datetime, timezone
from typing import Any

from ..config import Config

GENRES = ("folklore", "mystery", "facts")

# Wat er gebeurt als channel.yaml niets zegt.
DEFAULT_WEIGHTS = {
    "video": {"folklore": 2, "mystery": 1},
    "short": {"folklore": 1, "mystery": 1, "facts": 1},
}

# Pas vanaf zoveel video's van een soort tellen de cijfers mee; daarvoor is
# het toeval.
MIN_VIDEOS = 3
# Hoe ver de cijfers het gewicht mogen verschuiven, naar onder en naar boven.
MIN_FACTOR, MAX_FACTOR = 0.5, 2.0


# ---------------------------------------------------------------------------
#  Wat elke soort aan Claude vraagt
# ---------------------------------------------------------------------------

MYSTERY = """
# Soort: waargebeurd mysterie

Deze keer geen volksverhaal. Je vertelt een WAARGEBEURD mysterie of
griezelverhaal uit de geschiedenis: een verdwijning, een spookschip, een
onverklaard verschijnsel, een plek met een beruchte geschiedenis. Wat hier
staat gaat voor alles wat hierboven over volksverhalen staat.

Regels, want dit gaat over echte mensen en echte gebeurtenissen:
  - Alleen gebeurtenissen die goed gedocumenteerd zijn en minstens vijftig
    jaar geleden plaatsvonden. Geen lopende zaken, geen recente misdaden.
  - Verzin geen feiten, namen, datums of citaten. Weet je iets niet zeker,
    laat het weg of kies een ander verhaal.
  - Maak het verschil hoorbaar tussen wat vaststaat en wat er gezegd werd:
    "the log records...", "locals claimed...", "no one has explained...".
  - Geen bloed, geen details van geweld, geen spot met slachtoffers. De
    spanning zit in wat niemand weet, niet in wat er met een lichaam gebeurde.
  - Noem gewone mensen alleen als ze in de bekende verslagen staan, en
    beschuldig niemand van iets wat niet vaststaat.
  - De `source`-beat zegt waar het gedocumenteerd is ("Recorded in the
    Board of Trade inquiry, 1873.").
  - De `moral`-beat mag een open vraag zijn in plaats van een les.
  - `tradition` is "mystery".
  - De beelden tonen sfeer, plekken en voorwerpen; geen echte personen
    nagemaakt als portret.
"""

FACTS = """
# Soort: wist je dat

Deze keer geen verhaal maar één verrassend, WAAR feit, uit de geschiedenis,
de mythologie, de natuur of de taal. Wat hier staat gaat voor alles wat
hierboven over volksverhalen staat. Van "Het verhaal gaat voor" gelden hier
vooral de vraag die trekt, concreet, ritme en een slot dat landt; een
hoofdpersoon die iets wil, of dialoog, is niet nodig.

Wat op dit kanaal veruit het best liep, was een feit over iets wat de kijker
zelf elke dag gebruikt, met een oorsprong die niemand verwacht bij een volk
dat iedereen kent: "Every Window Is Named After a Viking Wind-Eye". Daarna
een mythe die bijna iedereen gelooft, met wat er echt zat: "The Horned
Helmets Were Real, Just 1,700 Years Early". Zoek dat soort feiten:
  - over iets uit het leven van de kijker: een woord dat hij zegt, een
    voorwerp in huis, een gewoonte, iets wat hij eet. Of een mythe die hij
    zelf gelooft;
  - met een oorsprong bij een volk of tijd die iedereen kent en die tot de
    verbeelding spreekt: Vikingen, Romeinen, Angelsaksen, de middeleeuwen;
  - dat je in één zin kunt navertellen, zodat kijkers het doorvertellen.
Wissel af: niet steeds een woord en niet steeds de Vikingen. Kijk in de lijst
van wat al bestaat welk volk en welk soort feit de vorige keren aan de beurt
waren, en kies deze keer iets anders: een voorwerp, een gewoonte, eten, een
ander volk of een andere tijd.
De titel zegt het verrassende feit gewoon, in de wereld van de kijker:
"Every Window Is Named After a Viking Wind-Eye". De haak brengt het feit bij
de kijker: "Every window in English is named after a hole for the wind."
Het slot laat het gewone ding anders zien: "Two peoples looked at a hole in
the wall, and both saw an eye." Kort: rond de 110 woorden, onder de minuut.

  - `hook`: het verrassende feit zelf, zo kort en concreet mogelijk, zodat
    de kijker denkt "dat kan niet". Geen "did you know" aan het begin.
  - `tell` en `turn`: hoe het zit, met één concreet voorbeeld of beeld.
    Een getal, een plek, een jaar.
  - `close`: de clou: waarom het ertoe doet, of het tweede verrassende stuk.
  - `moral` mag weg. `source`: waar het vandaan komt, in een paar woorden.
  - Alleen feiten die breed gedocumenteerd zijn. Twijfel je, kies een ander.
    Geen medische of financiële beweringen, geen populaire mythes als feit
    (wel mag je een populaire mythe ontkrachten).
  - De hoofdpersoon kan een ding, een dier of een plek zijn; noem het bij
    naam in de eerste zin.
  - Laat er mensen in voorkomen, op een plek en een moment, zodat er iets
    gebeurt in plaats van dat er iets uitgelegd wordt: wie het gebruikte,
    wie het ontdekte, wie zich vergiste. Een groep is genoeg ("Norse
    settlers", "Old English scribes"); het feit blijft de hoofdpersoon.
    Alleen wie en wat er echt gedocumenteerd is; verzin geen personage.
  - `tradition` is "facts".
"""

PROMPTS = {"folklore": "", "mystery": MYSTERY, "facts": FACTS}


def genre_prompt(genre: str) -> str:
    return PROMPTS.get(genre, "")


ATTENTION = """
Kies het onderwerp met zorg; dat bepaalt meer dan iets anders of iemand
blijft kijken. Bedenk eerst in stilte vijf kandidaten en kies de sterkste:
  - een eerste zin die je niet kunt wegswipen: concreet, vreemd, met gevolgen;
  - een beeld dat je meteen ziet;
  - iemand die iets wil en iets riskeert, met een prijs die oploopt;
  - een wending of onthulling waar het verhaal naartoe werkt, en een slot
    dat iets kost of omdraait;
  - een verhaal dat zich laat vertellen als een reeks momenten, niet een dat
    vooral uit uitleg bestaat (stambomen, lijsten van goden, een moraal met
    weinig gebeurtenissen);
  - liever iets wat weinig mensen kennen dan het bekendste voorbeeld.
"""


# Bij een feit kies je anders dan bij een verhaal: er hoeft niemand iets te
# riskeren, het moet de kijker zelf raken.
FACTS_ATTENTION = """
Kies het feit met zorg; dat bepaalt meer dan iets anders of iemand blijft
kijken. Bedenk eerst in stilte vijf kandidaten en kies de sterkste:
  - iets wat de kijker kent uit zijn eigen dag, met een oorsprong of een
    waarheid die hij niet verwacht;
  - een eerste zin die je niet kunt wegswipen: concreet, en over de kijker;
  - een beeld dat je meteen ziet;
  - een tweede verrassing voor het slot;
  - liever iets wat weinig mensen weten dan het bekendste voorbeeld.
"""


# Een lange video wordt vooral gevonden via zoeken, dus daar telt wat mensen
# kennen. Een Short komt vanzelf voorbij in de feed; daar werkt het onbekende.
VIDEO_ATTENTION = """
Kies het onderwerp met zorg; dat bepaalt meer dan iets anders of deze video
ooit bekeken wordt. Een lange video op een klein kanaal wordt vooral
gevonden doordat iemand ernaar zoekt. Bedenk eerst in stilte vijf kandidaten
en kies de sterkste:
  - een verhaal, figuur, wezen, plek of gebeurtenis waar mensen naar zoeken:
    een naam die ze ergens van kennen (Baba Yaga, de Wilde Jacht, de
    Flannan Isles). Liever een minder bekend verhaal over een bekende naam
    dan een verhaal waar bijna niemand van hoorde;
  - als het past bij de tijd van het jaar (zie de datum hieronder), iets
    waar mensen nu naar zoeken: in december winter- en midwinterfolklore,
    rond Halloween spoken en wezens;
  - een koude opening die je niet kunt wegklikken: concreet, vreemd, met
    gevolgen;
  - iemand die iets wil en iets riskeert, met een prijs die oploopt;
  - een wending of onthulling waar het verhaal naartoe werkt, en een slot
    dat iets kost of omdraait;
  - een verhaal dat zich laat vertellen als een reeks momenten, niet een dat
    vooral uit uitleg bestaat (stambomen, lijsten van goden, een moraal met
    weinig gebeurtenissen).
"""


def attention(genre: str, lang: bool = False) -> str:
    """Hoe Claude het onderwerp kiest: anders voor een feit dan voor een
    verhaal, en bij een lange video anders dan bij een Short."""
    if genre == "facts":
        return FACTS_ATTENTION
    return VIDEO_ATTENTION if lang else ATTENTION


# ---------------------------------------------------------------------------
#  Hoe het kanaal het doet
# ---------------------------------------------------------------------------


def _days_online(published_at: str, now: datetime | None = None) -> float:
    try:
        dan = datetime.fromisoformat(published_at)
    except (TypeError, ValueError):
        return 1.0
    if dan.tzinfo is None:
        dan = dan.replace(tzinfo=timezone.utc)
    nu = now or datetime.now(timezone.utc)
    return max(1.0, (nu - dan).total_seconds() / 86400)


def score(row: Any, now: datetime | None = None) -> float | None:
    """Weergaven per dag sinds publicatie, getemperd met een wortel.

    Een video van drie weken heeft vanzelf meer weergaven dan een van
    gisteren; delen door de tijd maakt ze vergelijkbaar.
    """
    if row["views"] is None:
        return None
    return float(row["views"]) / math.sqrt(_days_online(row["published_at"], now))


def performance(rows: list[Any], now: datetime | None = None) -> dict[str, dict[str, float]]:
    """Per (soort, short of niet): gemiddelde score en aantal video's."""
    uit: dict[str, dict[str, float]] = {}
    for row in rows:
        waarde = score(row, now)
        if waarde is None:
            continue
        sleutel = f"{row['genre'] or 'folklore'}:{'short' if row['shorts'] else 'video'}"
        blok = uit.setdefault(sleutel, {"total": 0.0, "count": 0})
        blok["total"] += waarde
        blok["count"] += 1
    for blok in uit.values():
        blok["mean"] = blok["total"] / blok["count"]
    return uit


def weights(cfg: Config, kind: str, rows: list[Any] | None = None,
            now: datetime | None = None) -> dict[str, float]:
    """Gewicht per soort: wat de eigenaar wil, bijgestuurd door de cijfers."""
    ingesteld = (cfg.raw.get("genres") or {}).get(kind) or DEFAULT_WEIGHTS[kind]
    basis = {g: float(w) for g, w in ingesteld.items() if g in GENRES and float(w) > 0}
    if kind == "video":
        basis.pop("facts", None)          # een feit is geen tien minuten
    if not basis:
        basis = {"folklore": 1.0}

    cijfers = performance(rows or [], now)
    gemeten = [v for k, v in cijfers.items() if k.endswith(f":{kind}") and v["count"] >= MIN_VIDEOS]
    if not gemeten:
        return basis
    gemiddeld = sum(v["mean"] for v in gemeten) / len(gemeten) or 1.0
    uit = {}
    for genre, gewicht in basis.items():
        blok = cijfers.get(f"{genre}:{kind}")
        factor = 1.0
        if blok and blok["count"] >= MIN_VIDEOS:
            factor = min(MAX_FACTOR, max(MIN_FACTOR, blok["mean"] / gemiddeld))
        uit[genre] = gewicht * factor
    return uit


def choose_genre(cfg: Config, kind: str, rows: list[Any] | None = None,
                 rng: random.Random | None = None, last: str | None = None) -> str:
    """Kiest de soort voor de volgende video of Short.

    Twee Shorts van dezelfde soort achter elkaar worden vermeden als er
    iets anders kan; afwisseling houdt het kanaal levend.
    """
    gewichten = weights(cfg, kind, rows)
    if last and len(gewichten) > 1 and kind == "short":
        gewichten = {g: w for g, w in gewichten.items() if g != last} or gewichten
    rng = rng or random.Random()
    soorten = list(gewichten)
    return rng.choices(soorten, weights=[gewichten[g] for g in soorten], k=1)[0]


def last_genre(rows: list[Any], kind: str) -> str | None:
    """De soort van de laatst gemaakte video of Short."""
    for row in rows:                        # nieuwste eerst
        if bool(row["shorts"]) == (kind == "short"):
            return row["genre"] or "folklore"
    return None


def feedback_lines(rows: list[Any], kind: str, now: datetime | None = None,
                   top: int = 5) -> str:
    """Wat het goed en minder goed deed, als korte tekst voor Claude."""
    gemeten = [(score(r, now), r) for r in rows
               if bool(r["shorts"]) == (kind == "short") and score(r, now) is not None]
    if len(gemeten) < 4:
        return ""
    gemeten.sort(key=lambda paar: paar[0], reverse=True)
    top = min(top, len(gemeten) // 2)       # goed en minder goed overlappen nooit
    goed = [r for _, r in gemeten[:top]]
    slecht = [r for _, r in gemeten[top:][-top:]]
    vast = _held_longest([r for _, r in gemeten], skip=goed)
    if any(watch_time(r) for r in goed + slecht + vast):
        kop = "met hun eerste zin en hoe lang kijkers gemiddeld bleven"
    else:
        kop = "met hun eerste zin"
    regels = [f"\nZo deden eerdere video's het op het kanaal, {kop}. Leer ervan:",
              "kies onderwerpen, haken en titels die lijken op wat goed liep, zonder ze",
              "te herhalen.",
              "Liep goed:\n- " + "\n- ".join(_regel(r) for r in goed)]
    if slecht:
        regels.append("Liep minder:\n- " + "\n- ".join(_regel(r) for r in slecht))
    if vast:
        regels.append("Hield kijkers het langst vast:\n- " + "\n- ".join(_regel(r) for r in vast))
    return "\n".join(regels)


def watch_time(row: Any) -> tuple[float, float] | None:
    """Gemiddeld bekeken seconden en percentage, zodra YouTube Analytics ze gaf."""
    try:
        seconden, deel = row["avg_view_seconds"], row["avg_view_percent"]
    except (KeyError, IndexError, TypeError):
        return None
    if seconden is None or deel is None:
        return None
    return float(seconden), float(deel)


def _held_longest(rows: list[Any], skip: list[Any], top: int = 3) -> list[Any]:
    """De bovenste helft naar kijkduur, voor zover niet al bij 'Liep goed'.

    Pas vanaf vier video's met kijkduur: met minder zegt de volgorde weinig.
    """
    met = [r for r in rows if watch_time(r)]
    if len(met) < 4:
        return []
    met.sort(key=lambda r: watch_time(r)[1], reverse=True)
    beste = met[:min(top, len(met) // 2)]
    return [r for r in beste if not any(r is s for s in skip)]


def first_line(row: Any) -> str:
    """De eerste zin van het script: daar beslist een kijker of hij blijft."""
    try:
        data = json.loads(row["raw_json"] or "{}")
    except (KeyError, IndexError, TypeError, ValueError):
        return ""
    beats = data.get("beats") or []
    return str(beats[0].get("narration") or "").strip() if beats else ""


def _regel(row: Any) -> str:
    regel = f'"{row["title"]}" ({row["views"]} weergaven{_watch_text(row)})'
    zin = first_line(row)
    return f'{regel}, begint met: "{zin}"' if zin else regel


def _watch_text(row: Any) -> str:
    kijk = watch_time(row)
    if kijk is None:
        return ""
    seconden, deel = kijk
    tel = int(round(seconden))
    return f", gemiddeld {tel // 60}:{tel % 60:02d} bekeken, {deel:.0f}% van de video"


def proef_regels(rows: list[Any]) -> list[str]:
    """De proeven met Shorts: per helft hoeveel Shorts, de middelste
    weergaven (één uitschieter trekt een gemiddelde scheef) en hoeveel van
    de Short er gemiddeld bekeken werd. Leeg zolang er geen proef-Shorts zijn.

    kort: zo'n 35 seconden (vanaf 15-12-2026); cartoon: een raadsel als
    bewegende cartoon (de stijlproef); gewoon: zoals altijd.
    """
    import statistics

    helften: dict[str, list[Any]] = {"kort": [], "cartoon": [], "gewoon": []}
    for row in rows:
        if not row["shorts"]:
            continue
        try:
            variant = (json.loads(row["raw_json"] or "{}") or {}).get("variant") or ""
        except (TypeError, ValueError):
            continue
        if variant in helften:
            helften[variant].append(row)
    if not any(helften.values()):
        return []
    if not helften["cartoon"]:
        del helften["cartoon"]
        regels = ["  Proef korte Shorts (de helft kort, de andere helft zoals altijd):"]
    else:
        regels = ["  Proeven met Shorts (kort: zo'n 35 s; cartoon: raadsel als "
                  "bewegende cartoon; gewoon: zoals altijd):"]
    for naam, rijen in helften.items():
        weergaven = [int(r["views"]) for r in rijen if r["views"] is not None]
        kijk = [k for k in (watch_time(r) for r in rijen) if k]
        regel = f"    {naam:<7} {len(rijen):>2} Shorts"
        if weergaven:
            regel += f", middelste {statistics.median(weergaven):.0f} weergaven"
        if kijk:
            seconden = sum(k[0] for k in kijk) / len(kijk)
            deel = sum(k[1] for k in kijk) / len(kijk)
            regel += f", gemiddeld {deel:.0f}% bekeken ({seconden:.0f} s, {len(kijk)} met kijkduur)"
        regels.append(regel)
    return regels


def describe_weights(cfg: Config, rows: list[Any]) -> str:
    """Leesbaar overzicht voor 'ytauto stats'."""
    delen = []
    for soort in ("video", "short"):
        gewichten = weights(cfg, soort, rows)
        totaal = sum(gewichten.values()) or 1.0
        kans = ", ".join(f"{g} {w / totaal:.0%}" for g, w in gewichten.items())
        delen.append(f"  {soort}: {kans}")
    return "\n".join(delen)

