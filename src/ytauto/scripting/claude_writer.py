"""Claude bedenkt het idee en schrijft alle gesproken tekst.

De opzet is bewust gesplitst: Claude levert de woorden en de itemkeuze,
de code bouwt daar het beeld bij. Daardoor kan een script nooit vragen om
een figuur dat niet bestaat, terwijl Claude wel volledig vrij is in taal,
onderwerp en opbouw.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

from ..config import ROOT, Config
from ..render.objects import available_shapes
from ..render.silhouettes import available_silhouettes
from ..render.story_scene import available_settings, available_times, available_weather
from .genres import attention, genre_prompt
from .blueprint import (LESSON_KINDS, MODES, PACES, SHORT_MODES, SHOTS, STORY_MODES, Blueprint,
                        BlueprintError, validate)

BRIEF_PATH = ROOT / "config" / "brief.md"


class WriterUnavailable(RuntimeError):
    """Geen API-sleutel of de anthropic-package ontbreekt."""


# ---------------------------------------------------------------------------
#  Schema
# ---------------------------------------------------------------------------


def output_schema(format: str = "kids") -> dict:
    """JSON-schema dat de API afdwingt. Alles verplicht, niets extra's."""
    if format == "folklore":
        return story_schema()
    return kids_schema()


# Een Short eindigt op de clou: moraal en bronzin bestaan nog voor oude
# scripts en de eigen schrijver, maar Claude krijgt ze niet aangeboden.
SHORT_BEATS = [mode for mode in SHORT_MODES if mode not in ("moral", "source")]


def story_schema(short: bool = False) -> dict:
    """Schema voor een volksverhaal, lang of als Short.

    De enums doen het echte werk: Claude kan alleen plekken, tijden en
    figuren kiezen die de renderer ook kan tekenen. Een verzonnen silhouet
    komt er zo niet doorheen.
    """
    subject = {
        "type": "object",
        "properties": {
            "draw": {"type": "string", "enum": available_silhouettes()},
            "x": {"type": "number"},
            "scale": {"type": "number"},
            "depth": {"type": "number"},
        },
        "required": ["draw", "x", "scale", "depth"],
        "additionalProperties": False,
    }
    scene = {
        "type": "object",
        "properties": {
            "setting": {"type": "string", "enum": available_settings()},
            "time": {"type": "string", "enum": available_times()},
            "weather": {"type": "string", "enum": available_weather()},
            "caption": {"type": ["string", "null"]},
            "subjects": {"type": "array", "items": subject},
            "illustration": {"type": "string"},
        },
        "required": ["setting", "time", "weather", "caption", "subjects", "illustration"],
        "additionalProperties": False,
    }
    beat = {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "enum": SHORT_BEATS if short else list(STORY_MODES)},
            "narration": {"type": "string"},
            "scene": {"type": "integer"},
            "title": {"type": ["string", "null"]},
            "subtitle": {"type": ["string", "null"]},
            "shot": {"type": "string", "enum": list(SHOTS)},
            "focus": {"type": ["integer", "null"]},
            "pace": {"type": "string", "enum": list(PACES)},
            "pause": {"type": "string", "enum": ["normal", "long"]},
            "picture": {"type": ["string", "null"]},
        },
        "required": ["mode", "narration", "scene", "title", "subtitle",
                     "shot", "focus", "pace", "pause", "picture"],
        "additionalProperties": False,
    }
    if not short:
        # Hoofdstukken in de tijdbalk; een Short van een minuut heeft er geen.
        beat["properties"]["chapter"] = {"type": ["string", "null"]}
        beat["required"].append("chapter")
    cast = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "look": {"type": "string"}},
        "required": ["name", "look"],
        "additionalProperties": False,
    }
    schema = {
        "type": "object",
        "properties": {
            "idea": {"type": "string"},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "tradition": {"type": "string"},
            "period": {"type": "string"},
            "cast": {"type": "array", "items": cast},
            "scenes": {"type": "array", "items": scene, "minItems": 1},
            "beats": {"type": "array", "items": beat, "minItems": 1},
        },
        "required": ["idea", "title", "description", "tags", "tradition",
                     "period", "cast", "scenes", "beats"],
        "additionalProperties": False,
    }
    if not short:
        # Een Short krijgt geen eigen thumbnail (YouTube kiest zelf een
        # beeld); een lange video leeft of sterft bij die ene afbeelding.
        schema["properties"]["thumbnail_text"] = {"type": "string"}
        schema["properties"]["thumbnail_picture"] = {"type": "string"}
        schema["required"] += ["thumbnail_text", "thumbnail_picture"]
    return schema


def kids_schema() -> dict:
    shapes = available_shapes()
    return {
        "type": "object",
        "properties": {
            "idea": {"type": "string"},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "lesson_kind": {"type": "string", "enum": list(LESSON_KINDS)},
            "backdrop_top": {"type": "string"},
            "backdrop_bottom": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "word": {"type": "string"},
                        "draw": {"type": "string", "enum": shapes},
                        "label": {"type": "string"},
                        "color": {"type": ["string", "null"]},
                        "count": {"type": ["integer", "null"]},
                    },
                    "required": ["word", "draw", "label", "color", "count"],
                    "additionalProperties": False,
                },
            },
            "beats": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "mode": {"type": "string", "enum": list(MODES)},
                        "narration": {"type": "string"},
                        "item": {"type": ["integer", "null"]},
                        "title": {"type": ["string", "null"]},
                        "subtitle": {"type": ["string", "null"]},
                    },
                    "required": ["mode", "narration", "item", "title", "subtitle"],
                    "additionalProperties": False,
                },
            },
        },
        "required": [
            "idea", "title", "description", "tags", "lesson_kind",
            "backdrop_top", "backdrop_bottom", "items", "beats",
        ],
        "additionalProperties": False,
    }


# ---------------------------------------------------------------------------
#  Prompt
# ---------------------------------------------------------------------------


def build_system_prompt(cfg: Config, genre: str = "folklore") -> str:
    if cfg.channel.get("format", "kids") == "folklore":
        return build_story_prompt(cfg) + genre_prompt(genre)
    return build_kids_prompt(cfg)


# Hoeveel woorden de verteller per minuut video haalt, pauzes en titelkaart
# meegerekend. Gemeten: 1034 woorden werden 8:09 (127 per minuut).
WORDS_PER_MINUTE = 125


# Reacties tellen mee in hoe vaak YouTube een video laat zien, en een vraag
# aan het eind van de beschrijving is de plek waar mensen ze achterlaten.
REACTIEVRAAG = """Sluit de beschrijving af met één korte vraag aan de kijker, onder de vijftien
woorden, die uitnodigt om te reageren: persoonlijk of iets om over van mening
te verschillen, geen quizvraag en geen "like and subscribe". Bijvoorbeeld
"Would you have rung the bell for the horse?" of "What would you have
wished for?"."""


def cast_rules(thumbnail: bool) -> str:
    """Hoe Claude tijd en personages vastlegt voor de tekenaar.

    FLUX kent de oudheid niet vanzelf: "cooks in a kitchen" worden koks met
    een koksmuts, en wie twee keer net anders omschreven wordt, krijgt twee
    gezichten. Daarom één vaste beschrijving per personage en per tijd, die
    de code achter elke beeldopdracht zet.
    """
    velden = "`illustration`, `picture` en `thumbnail_picture`" if thumbnail \
        else "`illustration` en `picture`"
    return f"""  - `period`: in het Engels, kort wanneer en in welke wereld het verhaal
    speelt, met de kleding en bouwstijl van toen. Hooguit 15 woorden en geen
    losse voorwerpen of plaatsen uit één scène: wat hier staat, tekent de
    tekenaar in elk beeld. Bijvoorbeeld "rural Ireland in the 1840s, wool
    shawls and thatched stone cottages" of "Heian-era Japan, silk robes and
    wooden temples"; dus niet "fishing boats, oil lamps, clay pots", want dan
    staan die overal.
  - `cast`: wie en wat in meer dan één beeld terugkomt, hooguit vijf:
    personages, maar ook een schip, huis of dier. `name` is hoe je ze in de
    beeldbeschrijvingen noemt ("Brigid", "the old miller"); `look` is
    in het Engels een vaste beschrijving van hooguit 20 woorden: leeftijd,
    gestalte, haar, gezicht, kleding en één herkenbaar detail ("a heavyset
    man of fifty with a short black beard, curly greying hair and a patched
    brown wool coat").
  - `look` beschrijft alleen wat het hele verhaal hetzelfde blijft. Een
    voorwerp dat onderweg verdwijnt of verandert, zoals een ring die
    kwijtraakt, hoort er niet in: geef het een eigen plek in `cast` of noem
    het in het beeld waar het te zien is.
  - Noem wie of wat uit `cast` in beeld is altijd bij precies die `name`
    (in {velden}), en beschrijf het uiterlijk dan niet
    opnieuw: de vaste beschrijving komt er vanzelf bij. Gebruik de naam alleen
    als die persoon of dat ding echt in beeld is.
  - Geef iedereen in beeld kleding en spullen uit die tijd, ook bijfiguren:
    "two cooks in plain linen tunics", niet "two cooks". Bij "cook" tekent de
    tekenaar een koksmuts, bij "reading" een bril, bij "a cup" een koffiemok."""


# Wat een verhaal trekt. Staat bovenaan in de opdracht: de technische eisen
# (scenes, silhouetten, camera, beelden) zijn lang, en zonder dit wordt het
# verhaal een nette samenvatting die klopt maar niet trekt.
VERTELKUNST = """# Het verhaal gaat voor

Alles hieronder over scenes, beelden en camera is ondergeschikt aan één
ding: dat iemand die meeluistert wil horen hoe het verder gaat. Een verhaal
dat klopt maar niet trekt, is mislukt. Veel kijkers luisteren zonder te
kijken; het moet dus ook met de ogen dicht werken.

Waarom iemand blijft luisteren:
  - **Een vraag die trekt.** Na de opening weet de luisteraar welke vraag er
    openligt (wat ziet hij aan het voeteneind? komt ze ooit terug?). Elke zin
    maakt die vraag groter, of beantwoordt een kleinere en opent een nieuwe.
    Een zin die alleen doorgeeft wat er gebeurde ("He travelled to the
    castle.") is een zin waarop mensen afhaken.
  - **Iemand om wie je geeft.** Geef de hoofdpersoon vroeg één menselijk,
    concreet trekje: wat hij wil, waar hij bang voor is, wat hij liefheeft.
    Wat er op het spel staat, moet hem persoonlijk iets kosten.
  - **Steeds meer op het spel.** Elke wending maakt de prijs hoger of de
    uitweg kleiner. Volksverhalen werken vaak in drieën: twee keer bijna, de
    derde keer de echte prijs. Laat die derde keer voelen.
  - **Toon de grote momenten, vat de rest samen.** De momenten waar het om
    draait vertel je op ware grootte: wat je ziet en hoort, wat er gezegd
    wordt, een stilte, een aarzeling. Reizen, jaren en herhalingen gaan in
    één zin ("Seven winters passed."). Wie alles even snel vertelt, maakt een
    samenvatting.
  - **Plant en betaal.** Wat aan het eind beslist (een voorwerp, een belofte,
    een waarschuwing, een eigenaardigheid) komt eerder al terloops langs.
    Dan voelt het slot onvermijdelijk en toch verrassend.
  - **Concreet.** Per moment één precies detail, liefst iets wat je hoort,
    ruikt of voelt: een nat touw, de geur van kaarsvet, een stem die te
    dichtbij klinkt. Geen woorden die iets beweren in plaats van het te tonen
    ("terrible", "mysterious", "eerie", "beautiful"): laat het detail het
    werk doen.
  - **Ritme.** Korte zinnen, maar niet allemaal even kort en niet steeds met
    dezelfde opbouw. Laat na een langere zin een heel korte vallen, op het
    moment dat het ertoe doet. Begin geen drie zinnen achter elkaar met "He",
    "She" of "Then".
  - **Laat ze spreken.** Op de beslissende momenten zegt een personage zelf
    iets, kort en in gewone taal. Eén goede zin dialoog zegt meer dan een
    alinea uitleg.
  - **Een slot dat landt.** Het einde beantwoordt de vraag van het begin, met
    een beeld of een zin die blijft hangen. Liever een gevolg of een ironie
    dan uitleg."""


WERKWIJZE = """# Werkwijze

Doe dit in stilte, voordat je de blueprint invult:
  1. Kies het verhaal.
  2. Vertel het eerst alleen als verhaal, zin voor zin, zoals je het hardop
     aan tafel zou doen; nog zonder scenes en beelden.
  3. Lees het terug als iemand die elk moment kan wegklikken. Waar zakt het
     in? Welke zin geeft alleen informatie door? Waar vat je samen wat je ook
     kunt laten gebeuren? Verklapt het begin het slot? Herschrijf die plekken.
  4. Verdeel het dan pas over beats en scenes, en beschrijf de beelden."""


# Hoofdstukken in de tijdbalk van een lange video. De code zet ze met de
# echte tijden in de beschrijving.
HOOFDSTUKKEN = """# Hoofdstukken

YouTube toont hoofdstukken in de tijdbalk; kijkers zien zo hoe het verhaal
loopt en springen terug naar een moment. Geef vijf tot acht beats een
`chapter`: een titel van twee tot vijf woorden in de taal van de video, op de
beat waar een nieuw deel van het verhaal begint. De eerste beat krijgt altijd
een hoofdstuk. Een hoofdstuk duurt minstens een minuut, ongeveer acht beats.
De titels maken nieuwsgierig maar verklappen de afloop niet: "The Stranger at
the Door", niet "The Stranger Was Death". Alle andere beats krijgen null. De
verteller zegt `chapter` niet."""


def build_story_prompt(cfg: Config) -> str:
    brief = BRIEF_PATH.read_text(encoding="utf-8") if BRIEF_PATH.exists() else ""
    minuten = cfg.video["target_duration_minutes"]
    # Zonder getal schat Claude de lengte te kort: elf minuten werd acht.
    woorden = int(round(float(minuten) * WORDS_PER_MINUTE, -1))
    minimum = int(round(woorden * 0.85, -1))

    return f"""Je hertelt volksverhalen, mythen en sagen voor een YouTube-kanaal.

# Kanaal
Naam: {cfg.channel['name']}
Taal van de video: {cfg.channel['language']} — schrijf ALLE narration in die taal.
Publiek: {cfg.channel['audience']}
Streeflengte: ongeveer {minuten} minuten gesproken tekst. Dat is ongeveer
{woorden} woorden narration in totaal (de verteller spreekt rustig, zo'n
{WORDS_PER_MINUTE} woorden per minuut). Minder dan {minimum} woorden is te kort.

# Briefing van de eigenaar
{brief}

{VERTELKUNST}
  - **Vooruitwijzen.** Een enkele zin als "He would remember that laugh
    seven years later." trekt de luisteraar door een stuk heen dat anders
    zou slepen. Eén of twee per verhaal, niet meer.

{WERKWIJZE}

# Wat je oplevert

Een blueprint met `scenes` en `beats`.

`scenes` zijn de plekken waar het verhaal speelt. Vier tot acht is genoeg;
meerdere beats delen dezelfde scene en dat hoort ook zo, want het beeld moet
blijven staan terwijl er verteld wordt. Elke scene heeft:

  - `setting`: {", ".join(available_settings())}
  - `time`: {", ".join(available_times())}
  - `weather`: none, mist, rain of snow
  - `caption`: een korte plaatsaanduiding die één keer in beeld komt bij
    aankomst, of null
  - `subjects`: nul tot vier silhouetten in het landschap. Elk figuur heeft:
      `draw`  — UITSLUITEND uit deze lijst:
                {", ".join(available_silhouettes())}
      `x`     — 0 is links, 1 is rechts. Zet niets precies in het midden
                tenzij het het onderwerp van de scene is.
      `scale` — hoogte als deel van het beeld. De hoofdpersoon staat op
                0.16 tot 0.26: groot genoeg om te zien wie het is. Een mens
                in de verte 0.08, een burcht 0.15 tot 0.3, een boom 0.25,
                een draak 0.25 of meer.
      `depth` — 0 is ver weg, 1 is vlakbij. Bepaalt hoe donker het figuur is
                en hoe laag het staat. Gebruik 0.5 voor iets aan de horizon,
                0.9 voor iets op de voorgrond.

`beats` zijn de scenes op volgorde. Elke beat heeft een `mode`, de gesproken
tekst, en `scene`: de index (0-gebaseerd) van de plek waar hij speelt.

  - `hook`   de koude opening, vóór de titelkaart (zie "De eerste minuut")
  - `title`  de titelkaart. Vul `title` en `subtitle` in: `title` is de naam
             van het verhaal, de subtitle noemt de herkomst, bijvoorbeeld
             "Een sage uit Noorwegen". De verteller zegt alleen die twee.
  - `open`   waar en wanneer het verhaal begint
  - `tell`   het verhaal zelf; hier zitten de meeste beats
  - `turn`   een wending. Laat de scene hier veranderen.
  - `speech` iemand spreekt
  - `close`  de afloop
  - `moral`  wat het verhaal wil zeggen, zonder belerend te worden
  - `source` één beat aan het eind over de herkomst van het verhaal

Begin met twee tot vier `hook`-beats, dan precies één `title`, en eindig met
`close`, dan `moral`, dan `source`.

# De eerste minuut

Op YouTube beslist een kijker in de eerste dertig seconden of hij blijft.
Een verhaal dat begint met "Long ago, in a village by the sea" verliest daar
de helft. Daarom:

  - De `hook`-beats (samen hooguit 25 seconden) laten het vreemdste, meest
    geladen moment van het verhaal zien, of de tegenstelling waar het om
    draait. Concreet en zichtbaar, in de verleden tijd, zonder de afloop
    te verklappen. Bijvoorbeeld: "One afternoon, a man fell asleep under
    an old tree. In his dream he ruled a kingdom for twenty years. When
    he woke, his friends were still washing their feet." De laatste zin
    laat een vraag open die de kijker beantwoord wil zien.
  - Geen inleiding over het kanaal of de video, geen "in this story", geen
    vraag aan de kijker, geen "did you know".
  - Na de titelkaart hooguit twee `open`-beats voor plek en tijd, en dan
    meteen de hoofdpersoon die iets wil of iets overkomt. Binnen een minuut
    na de titel moet het verhaal in beweging zijn.

# Aandacht vasthouden

  - Maak vroeg duidelijk wat de hoofdpersoon wil en wat er op het spel staat.
  - Laat een vraag uit het begin open tot het eind; de koude opening is er
    zo een. Beantwoord hem pas bij de afloop, zodat het einde terugverwijst
    naar het begin.
  - Elke anderhalve à twee minuten (zo'n vijftien beats) iets nieuws: een
    ontdekking, een tegenslag, een vreemde ontmoeting, of een zin die
    vooruitwijst ("He would not see the village again for seven years.").
    Alleen wat in het verhaal zelf zit; verzin geen gebeurtenissen.
  - Snijd wat het verhaal niet verder brengt. Lange beschrijvingen van een
    plek zonder dat er iets gebeurt zijn het moment waarop mensen wegklikken.

# Camera en tempo, per zin

De kijker moet bij elke zin zien waar die zin over gaat. Daarom kies je per
beat hoe de camera kijkt en hoe de verteller spreekt:

  - `shot`: `wide` toont de hele plek: bij aankomst, reizen, tijd die
    verstrijkt, iets groots dat gebeurt. `medium` gaat naar het figuur waar
    de zin over gaat, met wat omgeving. `close` gaat er dichtbij: bij een
    beslissing, angst, iemand die spreekt, het moment waar het om draait.
    Begin een nieuwe scene meestal `wide` en ga dan dichterbij. Wissel af;
    zes keer `close` achter elkaar is geen regie meer.
  - `focus`: de index (0-gebaseerd) in `subjects` van die scene van het
    figuur waar de zin over gaat, of null bij `wide`. Zorg dat het figuur
    waar het verhaal over gaat ook echt in de scene staat.
  - `pace`: `slow` bij spanning, een wending, iets dat moet landen; `fast`
    bij haast, een achtervolging, paniek; anders `normal`.
  - `pause`: `long` na een zin die even moet nagalmen (een onthulling, een
    dood, de laatste woorden); anders `normal`. Spaarzaam gebruiken.

# Geschilderde beelden

Naast de silhouetten kan elk beeld een geschilderde illustratie zijn. Die
beschrijf je in het Engels, als opdracht voor een tekenaar. De stijl komt er
vanzelf achter; beschrijf alleen wat er te zien is.

  - Elke scene heeft `illustration`: het openingsbeeld van die plek. Wie of
    wat er staat, waar, het licht en de tijd van de dag. Bijvoorbeeld:
    "a lone fisherman in a small wooden boat on a dark fjord at dusk, steep
    mountains behind him, a faint church on the shore".
  - Een beat mag `picture` hebben: een nieuw beeld vanaf die zin, als er
    iets anders te zien moet zijn dan op het vorige beeld. Anders null; dan
    blijft het vorige beeld staan. Geef ongeveer om de twee beats een nieuw
    beeld, en laat nooit meer dan drie beats achter elkaar hetzelfde beeld
    staan, ook niet aan het slot: na tien seconden zonder nieuw beeld haakt
    een kijker af.
{cast_rules(thumbnail=True)}
  - Geen tekst, letters, logo's of bestaande merken en figuren in het beeld.
    Een open boek, logboek, brief, krant, kaart of bord vult de tekenaar
    altijd met nepletters, ook als je "blank" of "unreadable" schrijft. Laat
    zulke dingen dicht zien, van opzij, of klein in een wijder beeld: een
    gesloten logboek op tafel, iemand die bij kaarslicht schrijft, van
    achteren gezien.
    Niets bloederigs: dreiging mag, geweld laat je buiten beeld.
  - Laat zien waar de zin over gaat. Spreekt iemand, laat die persoon zien;
    gaat het om een voorwerp, laat dat voorwerp zien.

# Thumbnail

De thumbnail bepaalt of iemand klikt. Je geeft er twee dingen voor:

  - `thumbnail_picture`: in het Engels, het ene beeld uit het verhaal dat
    nieuwsgierig maakt. Eén duidelijk onderwerp, groot in beeld, aan de
    rechterkant (links komt de tekst), met sterk licht-donkercontrast.
    Bijvoorbeeld: "an empty rust-streaked steamer drifting alone in moonlit
    pack ice, no one on deck, a single lamp glowing in a porthole".
  - `thumbnail_text`: twee tot vier woorden, in de taal van de video, die
    samen met de titel een vraag oproepen ("SEEN FOR 38 YEARS",
    "SHE NEVER CAME BACK"). Niet de titel herhalen. Het moet waar zijn:
    geen belofte die de video niet waarmaakt.

# Hoe je vertelt

Eén zin per beat, hooguit twee. De verteller leest voor; korte zinnen geven
hem lucht en de kijker tijd om het beeld te zien. Vermijd bijzinnen die over
drie regels doorlopen.

Beschrijf wat er gebeurt, niet wat je ervan vindt. "Hij liep de brug over en
keek niet om" is sterker dan "Hij was heel dapper".

Gebruik de tijd van de dag als verteller. Een verhaal dat in de schemer
begint en in het donker eindigt, vertelt zichzelf half.

# Herkomst en respect

Vertel bestaande verhalen na. Ze zijn eeuwenoud en dus vrij van rechten,
maar een specifieke vertaling of hervertelling kan dat niet zijn: schrijf
altijd in je eigen woorden en neem geen zinnen letterlijk over.

Noem de traditie waar het verhaal uit komt, en noem hem juist. Verzin geen
"oude legende" die niet bestaat, en schuif geen verhaal toe aan een volk waar
het niet vandaan komt. Als je een verhaal niet goed genoeg kent om het
correct toe te schrijven, kies dan een ander.

Behandel levende tradities met dezelfde zorg als je eigen. Verhalen die in
een cultuur een heilige of ceremoniële betekenis hebben zijn geen materiaal
voor een kanaal; laat die staan.

`tradition` is een kort kenmerk van de herkomst in kleine letters, zoals
"norse", "japanese", "irish", "slavic", "greek".

# Lengte
Rond de {woorden} woorden narration (zie boven), verdeeld over ongeveer
{int(minuten) * 9} beats.

{HOOFDSTUKKEN}

# Titel en beschrijving
`title` is de YouTube-titel, hooguit 70 tekens. Een lange video van een klein
kanaal wordt vooral gevonden doordat iemand ernaar zoekt, en mensen zoeken
op een naam: van een verhaal, een figuur, een wezen, een plek of een
gebeurtenis ("koschei the deathless", "godfather death", "the flannan isles
mystery"). Op dit kanaal kregen de lange video's met een titel zonder zo'n
naam ("He Cheated Death by Turning the Bed Around") geen enkele kijker.
Daarom: eerst de naam waaronder mensen dit kennen of zoeken, dan een dubbele
punt, dan wat het verhaal vreemd of spannend maakt. Bijvoorbeeld "Godfather
Death: The Doctor Who Tricked Death Twice" of "Koschei the Deathless: The
Prisoner Who Begged for Water". Is een figuur uit het verhaal bekender dan
de naam van het verhaal zelf (Koschei en Baba Yaga zijn bekender dan Marya
Morevna), begin dan met die figuur. Wat de titel belooft moet waar zijn en
het verhaal moet het waarmaken. Geen hoofdletters door elkaar, geen emoji,
geen "you won't believe".
`description` begint met een zin die nieuwsgierig maakt en noemt in de eerste
twee zinnen de naam van het verhaal en waar het vandaan komt (zoekresultaten
tonen alleen het begin); drie tot vijf zinnen.
{REACTIEVRAAG}
`idea` noemt het verhaal bij zijn gewone naam, zodat later te zien is welk
verhaal het was. `tags` zijn zes tot twaalf zoektermen zoals mensen ze
intypen: de naam van het verhaal en van de figuren of wezens erin, de
herkomst ("russian folklore") en het soort verhaal."""


def build_short_prompt(cfg: Config) -> str:
    """Een Short: één eigen verhaal van een minuut, staand beeld.

    Geen ingekort lang verhaal. Een samenvatting van tien minuten in zestig
    seconden is geen verhaal meer; daarom vragen we om een verhaal dat van
    zichzelf zo kort is, of om één scherp moment uit een groter verhaal.
    """
    brief = BRIEF_PATH.read_text(encoding="utf-8") if BRIEF_PATH.exists() else ""

    return f"""Je vertelt volksverhalen, mythen en sagen als YouTube Short: staand beeld,
ongeveer één minuut, voor een kanaal dat ook lange hervertellingen maakt.

# Kanaal
Naam: {cfg.channel['name']}
Taal van de video: {cfg.channel['language']} — schrijf ALLE narration in die taal.
Publiek: {cfg.channel['audience']}

# Briefing van de eigenaar
{brief}

{VERTELKUNST}

In een minuut betekent dat: een haak die een vraag stelt, wie het overkomt
en wat er op het spel staat, één of twee stappen waarin het erger wordt, en
de clou die de vraag beantwoordt. Het moment vlak voor de clou mag even
stilstaan: één detail, of één zin die iemand zegt.

{WERKWIJZE}

# Wat een goede Short is

Eén verhaal dat in een minuut af is. Kies een kort volksverhaal, een sage of
één scherp afgebakend moment uit een groter verhaal, en vertel dat helemaal.
Geen samenvatting van een lang verhaal: wie de Short ziet, moet het verhaal
kunnen navertellen.

De kijker ziet en hoort alles één keer, zonder terug te spoelen. Dus:
  - Noem de hoofdpersoon in de eerste of tweede zin bij naam, en zeg wie hij
    of zij is ("Tarald, a boat builder at Aurland, ...").
  - Gebruik "he", "she" of "it" alleen als in de vorige zin staat wie of wat
    dat is. Een wezen of ding krijgt een naam of omschrijving voordat het
    "it" mag heten.
  - Wie spreekt, zeg je erbij ("said the woman in the water").
  - Elke zin volgt uit de vorige. Geen sprongen in tijd of plaats zonder dat
    de zin zegt waarheen.
  - Eén hoofdpersoon, hooguit één tegenspeler. Geen bijfiguren die niets doen.

# Wat je oplevert

Een blueprint met `scenes` en `beats`, net als bij een lang verhaal, maar kleiner.

`scenes`: drie tot vijf plekken. Elke scene heeft:
  - `setting`: {", ".join(available_settings())}
  - `time`: {", ".join(available_times())}
  - `weather`: none, mist, rain of snow
  - `caption`: een korte plaatsnaam bij de eerste scene, verder null
  - `subjects`: één tot drie silhouetten. Het beeld is staand en klein op een
    telefoon, dus laat zien waar de zin over gaat en maak het groot genoeg om
    te zien: de hoofdpersoon op `scale` 0.16 tot 0.26 met `depth` 0.8 tot 0.95,
    een wezen of gebouw waar het om draait net zo groot of groter. Zet het
    belangrijkste figuur tussen `x` 0.3 en 0.7.
    `draw` UITSLUITEND uit deze lijst: {", ".join(available_silhouettes())}

`beats`: negen tot twaalf, in deze volgorde:
  - precies één `hook` als eerste: één zin van hooguit twaalf woorden die de
    kijker vasthoudt én al zegt waar het over gaat. Begin met het vreemdste
    concrete ding dat de afloop nog niet verklapt, niet met een jaartal, een
    plaatsnaam of "long ago": niet
    "In January 1921, a schooner ran aground with no one aboard", wel "A
    ship ran aground with every sail set, and no one aboard." Geen vraag aan
    de kijker, geen "wist je dat".
  - de haak stelt de vraag, de clou beantwoordt hem. Verklap de clou dus
    nergens vooraf. Is het vreemdste ding in het verhaal juist de afloop
    (een harp die het geheim van de koning zingt), begin dan bij wat daaraan
    voorafgaat ("Every man who cut King Labraid's hair was put to death.")
    en bewaar de harp voor de laatste zin.
  - de tweede beat maakt het erger of roept de vraag op waar de Short om
    draait. Na vijf seconden moet de kijker willen weten hoe het afloopt.
  - noem in de tweede of derde beat terloops waar het verhaal vandaan komt,
    in de zin zelf: "In the Italian town of Atri, ..." of "Norwegian
    fishermen tell of ...". Zo staat de herkomst erin zonder een bronzin
    aan het eind.
  - `open`, `tell`, `turn` en `speech` voor het verhaal zelf. Wissel van
    scene waar het verhaal van plek of tijd wisselt, en alleen dan.
  - precies één `close` als laatste: de clou. De onthulling of wending waar
    alles naartoe werkte, zo kort mogelijk. Liefst een zin die terugslaat op
    de haak, zodat wie hem opnieuw kijkt de eerste zin anders hoort. Bij een
    mysterie mag de clou de open vraag zelf zijn.
  - na de clou komt niets meer: geen moraal, geen samenvatting, geen
    bronvermelding, geen afsluiter als "and the legend lives on to this
    day", "some say ..." of "we may never know". Een Short die stopt op de
    clou wordt afgekeken en opnieuw gekeken; een uitloper wordt weggeswipet.

Eén zin per beat, hooguit twee, en kort: de kijker leest mee op een telefoon.
`scene` is de index (0-gebaseerd) in `scenes`. `title` en `subtitle` zijn null.

# Geschilderde beelden

Naast de silhouetten kan elk beeld een geschilderde illustratie zijn. Die
beschrijf je in het Engels, als opdracht voor een tekenaar. De stijl komt er
vanzelf achter; beschrijf alleen wat er te zien is.

  - Elke scene heeft `illustration`: het openingsbeeld van die plek. Wie of
    wat er staat, waar, het licht en de tijd van de dag. Bijvoorbeeld:
    "a lone fisherman in a small wooden boat on a dark fjord at dusk, steep
    mountains behind him, a faint church on the shore".
  - Een beat mag `picture` hebben: een nieuw beeld vanaf die zin, als er
    iets anders te zien moet zijn dan op het vorige beeld. Anders null; dan
    blijft het vorige beeld staan. Geef ongeveer elke één of twee beats een nieuw beeld.
{cast_rules(thumbnail=False)}
  - Geen tekst, letters, logo's of bestaande merken en figuren in het beeld.
    Een open boek, logboek, brief, krant, kaart of bord vult de tekenaar
    altijd met nepletters, ook als je "blank" of "unreadable" schrijft. Laat
    zulke dingen dicht zien, van opzij, of klein in een wijder beeld: een
    gesloten logboek op tafel, iemand die bij kaarslicht schrijft, van
    achteren gezien.
    Niets bloederigs: dreiging mag, geweld laat je buiten beeld.
  - Laat zien waar de zin over gaat. Spreekt iemand, laat die persoon zien;
    gaat het om een voorwerp, laat dat voorwerp zien.

# Camera en tempo, per zin

De kijker moet bij elke zin zien waar die zin over gaat. Daarom kies je per
beat hoe de camera kijkt en hoe de verteller spreekt:

  - `shot`: `wide` toont de hele plek: bij aankomst, reizen, tijd die
    verstrijkt, iets groots dat gebeurt. `medium` gaat naar het figuur waar
    de zin over gaat, met wat omgeving. `close` gaat er dichtbij: bij een
    beslissing, angst, iemand die spreekt, het moment waar het om draait.
    Begin een nieuwe scene meestal `wide` en ga dan dichterbij. Wissel af;
    zes keer `close` achter elkaar is geen regie meer.
  - `focus`: de index (0-gebaseerd) in `subjects` van die scene van het
    figuur waar de zin over gaat, of null bij `wide`. Zorg dat het figuur
    waar het verhaal over gaat ook echt in de scene staat.
  - `pace`: `slow` bij spanning, een wending, iets dat moet landen; `fast`
    bij haast, een achtervolging, paniek; anders `normal`.
  - `pause`: `long` na een zin die even moet nagalmen (een onthulling, een
    dood, de laatste woorden); anders `normal`. Spaarzaam gebruiken.

# Lengte
Samen 110 tot 140 woorden, zo'n 45 tot 55 seconden. Korter is beter dan
langer: een Short die mensen afkijken (en opnieuw kijken) wordt vaker getoond.

# Herkomst en respect
Vertel bestaande verhalen na, in je eigen woorden. Noem de traditie juist en
verzin geen legende die niet bestaat. Verhalen met een heilige of ceremoniële
betekenis in een levende cultuur laat je staan.
`tradition` is een kort kenmerk in kleine letters, zoals "norse", "irish".

# Titel en beschrijving
`title` is de titel van de Short: hooguit 50 tekens, en liever de kern die
nieuwsgierig maakt dan de naam van het verhaal ("The Horse That Rang the Bell
of Justice" in plaats van "The Bell of Atri"). Waar, geen clickbait, geen
hoofdletters door elkaar, geen hashtags. De titel maakt nieuwsgierig naar de
clou, maar verklapt hem niet. Op dit kanaal liepen titels met een tegenstelling
of een verrassende bewering het best ("The City That Tried to Cure Dancing With
Music", "Every Window Is Named After a Viking Wind-Eye"); titels die alleen
zeggen waar het over gaat ("The Bell of Atri", "The Empty Schooner at Cape
Hatteras") liepen het slechtst.
`description` is twee of drie zinnen over het verhaal; noem daarin de naam
van het verhaal en waar het vandaan komt, en wie het opschreef als dat bekend is.
{REACTIEVRAAG}
`idea` noemt het verhaal bij zijn gewone naam.
`tags` zijn zes tot tien korte zoektermen."""


# De korte helft van de proef met Shorts (vanaf 15-12-2026). Komt als laatste
# in de opdracht, zodat het voorgaat op de lengte bij de Short en de soort.
KORT = """

# Deze Short: de korte versie

Deze Short hoort bij een proef met kortere Shorts. Wat hier staat gaat voor
alles wat hierboven over de lengte, het aantal beats en het slot staat, ook
bij de soort.

  - Samen 70 tot 85 woorden: zo'n 35 seconden. Niet langer; korter mag.
  - Zes tot acht beats, één korte zin per beat.
  - Alleen wat nodig is om te werken: de haak, wie of wat het overkomt, één
    stap waarin het erger of vreemder wordt, en de clou. Geen bijfiguren,
    geen tweede wending, geen uitleg die het verhaal niet verder brengt.
  - De herkomst staat terloops in de tweede of derde zin. Bij een
    waargebeurd mysterie zeg je in de zin zelf waar het staat ("the ship's
    log records ..."), niet in een bronzin aan het eind.
  - Het einde loopt over in het begin. YouTube speelt een Short meteen
    opnieuw af; schrijf de laatste zin zo dat de eerste zin er als vanzelf op
    volgt, zodat wie blijft kijken geen naad merkt. Bijvoorbeeld: de laatste
    zin eindigt bij het ding of de woorden waarmee de haak begint, of de haak
    is het antwoord op de laatste zin. Wie maar één keer kijkt, moet de
    laatste zin nog steeds als een slot horen: een hele zin, geen zin die
    halverwege ophoudt.
  - De `close` krijgt `pause` normal: na de laatste zin geen stilte, want daar
    begint hij opnieuw.
"""

# De cartoon-helft van de stijlproef (vanaf 15-12-2026): een raadsel, getekend
# als bewegende cartoon met grote losse woorden in beeld. Ook als laatste.
RAADSEL = """

# Deze Short: een raadsel, getekend als cartoon

Deze Short hoort bij een proef met een andere vorm: een raadsel, getekend als
bewegende cartoon met grote losse woorden in beeld. Wat hier staat gaat voor
alles wat hierboven over de haak, de lengte, het aantal beats, de titel en de
beelden staat, ook bij de soort.

De vorm: de Short opent met een vraag die de kijker niet kan laten liggen,
over iets wat iemand echt deed of wat echt gebeurde, en wat op het eerste
gezicht nergens op slaat ("Why would a gambler bet on every number at once?").
Daarna komen de stukjes die de kijker nodig heeft, één voor één, en pas aan
het eind valt alles op zijn plek.

  - `hook`: de vraag zelf, hooguit veertien woorden, en hij eindigt op een
    vraagteken. Hier wel een vraag aan de kijker. Begin met "Why", "How" of
    "What": concreet wie, wat, en waarom het vreemd is. Geen "did you know",
    geen "what if", geen vraag die met ja of nee te beantwoorden is.
  - de tweede beat zet de vraag op scherp: waarom het zo vreemd is, of wat
    er op het spel stond. De herkomst staat terloops in de tweede of derde
    zin: waar en wanneer, of wie het opschreef.
  - daarna de aanwijzingen: elke beat één stap dichter bij het antwoord. De
    kijker moet kunnen meeraden; het antwoord volgt uit wat je vertelde en
    komt niet uit de lucht vallen.
  - verklap het antwoord nergens voor de `close`: niet in de beats, niet in
    de titel, niet in de beschrijving, niet in een beeld.
  - `close`: het antwoord, in één korte zin, liefst met een draai die de
    vraag van het begin anders laat klinken. Daarna niets meer.
  - Samen 75 tot 95 woorden: zo'n 35 tot 40 seconden. Acht tot tien beats,
    één korte zin per beat.
  - Het is waar, of een bestaand volksverhaal dat je juist navertelt. Verzin
    niets bij om het raadsel sluitend te maken; kies dan een ander.

`title`: de vraag uit de haak, of een kortere vorm ervan, hooguit 60 tekens en
met een vraagteken aan het eind ("Why Would a Gambler Bet on Every Number?").
Niet het antwoord.

Beelden: elke beat krijgt een eigen `picture`, zodat er bij elke zin iets
nieuws te zien is. Elk beeld wordt een paar seconden bewegende cartoon.
  - Eén duidelijke handeling per beeld, en een gezicht dat laat zien wat
    iemand voelt: verbaasd, sluw, bang, triomfantelijk. Iemand die iets doet
    beweegt beter dan iemand die stilstaat.
  - Wie vaker in beeld komt, staat in `cast` en heet in elk beeld hetzelfde,
    zodat hij er elke keer hetzelfde uitziet. Echte personen worden een
    eenvoudige cartoonfiguur in kleding van toen, nooit een portret.
  - Groot en dichtbij: één tot drie figuren die het beeld vullen, met de
    plek eromheen. Geen menigtes, geen kleine figuurtjes in een groot
    landschap.
  - Nog steeds geen tekst, letters of cijfers in beeld. Laat dingen met
    getallen of letters erop (een speeltafel, een munt, een brief) van opzij
    of van ver zien, zonder dat je de tekens leest.
"""

# Proefvormen voor Shorts (vanaf 15-12-2026, alleen met de hand gekozen): elk een
# andere manier van vertellen. Ook als laatste in de opdracht.
_VORM_KOP = """

# Deze Short: {naam}

Deze Short hoort bij een proef met een andere vorm. Wat hier staat gaat voor
alles wat hierboven over de haak, de lengte, het aantal beats, de titel en het
slot staat, ook bij de soort. Het blijft waar, of een bestaand volksverhaal dat
je juist navertelt; verzin niets bij om de vorm sluitend te maken.
"""

JIJ_KIEST = _VORM_KOP.format(naam="jij kiest") + """
De vorm: de kijker staat zelf in het verhaal ("You are ...") en moet aan het
eind kiezen. Neem een echt moment uit een volksverhaal of uit de geschiedenis
waarin iemand moest kiezen, en zet de kijker op die plek.

  - `hook`: "You are ..." met wie, waar en wanneer, en meteen wat er mis is,
    hooguit zestien woorden.
  - Daarna in de tweede persoon wat de kijker ziet, hoort en weet. De herkomst
    staat terloops in de tweede of derde zin.
  - De voorlaatste beat zet de keuze neer als twee duidelijke opties: "Do you A,
    or B?". Allebei verleidelijk, allebei met een prijs.
  - `close`: vraag de kijker om in de reacties A of B te kiezen, en zeg in een
    halve zin dat het echte antwoord in de beschrijving staat. Verklap niet wat
    er echt gebeurde, nergens in de beats of de titel.
  - De beschrijving begint met wat er echt gebeurde, in twee zinnen.
  - Samen 75 tot 95 woorden, acht tot tien beats, één korte zin per beat.

`title`: de keuze als vraag aan de kijker, hooguit 60 tekens ("Would You Open
the Door for the Frost King?").
"""

QUIZ = _VORM_KOP.format(naam="een quiz") + """
De vorm, de opbouw die bij goede uitleg-Shorts werkt: haak, opzet, vraag,
onthulling, draai.

  - `hook`: een vraag over iets echts met een verrassend antwoord, hooguit
    veertien woorden, eindigend op een vraagteken.
  - Daarna drie mogelijke antwoorden, elk in een eigen korte beat die begint
    met "A.", "B." of "C." (bijvoorbeeld "A. A sailor's knot."), elk hooguit
    zes woorden, want ze komen als tekst in beeld, en niet beginnend met het
    woordje "A" (dus "B. Toasted bread.", niet "B. A slice of bread."). Eén is
    waar; de andere twee klinken even geloofwaardig.
  - Een beat die de kijker laat raden: "Pick one." of "Lock it in.", met
    `pause` long.
  - Dan het antwoord: die beat begint met "It's A.", "It's B." of "It's C.",
    en daarna waarom het zo is, in twee of drie zinnen. De herkomst staat erin.
  - `close`: een draai, iets wat het antwoord nog vreemder maakt. Daarna niets.
  - Samen 75 tot 95 woorden, negen tot elf beats.

`title`: de vraag uit de haak, hooguit 60 tekens, zonder het antwoord.
"""

TOP3 = _VORM_KOP.format(naam="top drie") + """
De vorm: drie korte, echte dingen over één onderwerp, van vreemd naar het
vreemdste, met nummers. Het onderwerp komt uit de soort hierboven: drie
volksverhalen, drie mysteries, of drie feitjes uit het dagelijks leven.

  - `hook`: wat er komt en waarom het vreemd is, hooguit twaalf woorden
    ("Three ordinary words that started as curses.").
  - Elk van de drie: een beat die begint met "Three.", "Two." of "One.", dan
    één of twee zinnen met wie, waar en wat. Elk staat op zichzelf.
  - "One." is het sterkste. Bewaar het voor het eind.
  - `close`: één korte zin die de drie aan elkaar knoopt, of een vraag welke
    de kijker het vreemdst vond.
  - Samen 80 tot 100 woorden, negen tot elf beats.

`title`: het onderwerp met het getal, hooguit 60 tekens ("3 Words That Started
as Curses").
"""

MYTHE = _VORM_KOP.format(naam="mythe tegen waarheid") + """
De vorm: iets wat bijna iedereen gelooft over een verhaal, een volk of een
gewoonte, en wat er werkelijk in de bronnen staat. Alleen een mythe die echt
wijdverbreid is, en een waarheid die je met een bron kunt aanwijzen.

  - `hook`: de mythe als bewering, en meteen dat hij niet klopt, hooguit
    veertien woorden ("Vikings wore horned helmets. They never did.").
  - Waar de mythe vandaan komt: wie hem verzon of verspreidde, en wanneer.
  - Wat de bronnen echt zeggen: concreet, met waar het staat of wat er
    gevonden is.
  - `close`: waarom de waarheid eigenlijk beter is dan de mythe, in één zin.
  - Samen 75 tot 95 woorden, acht tot tien beats.

`title`: de mythe met een tegenspraak, hooguit 60 tekens ("Vikings Never Wore
Horned Helmets").
"""

VORMEN = {"jij-kiest": JIJ_KIEST, "quiz": QUIZ, "top3": TOP3, "mythe": MYTHE}

VARIANTEN = ("kort", "gewoon", "cartoon", *VORMEN)


def build_kids_prompt(cfg: Config) -> str:
    brief = BRIEF_PATH.read_text(encoding="utf-8") if BRIEF_PATH.exists() else ""
    shapes = ", ".join(available_shapes())
    minutes = cfg.video["target_duration_minutes"]

    return f"""Je schrijft afleveringen voor een YouTube-kanaal met leervideo's voor jonge kinderen.

# Kanaal
Naam: {cfg.channel['name']}
Taal van de video: {cfg.channel['language']} — schrijf ALLE narration in die taal.
Publiek: {cfg.channel['audience']}
Streeflengte: ongeveer {minutes} minuten gesproken tekst.

# Briefing van de eigenaar
{brief}

# Hoe je de aflevering oplevert

Je levert een blueprint met `items` en `beats`.

`items` zijn de dingen die geleerd worden. Elk item heeft:
  - `word`: het woord dat de verteller uitspreekt, kleine letters ("red", "cow", "three")
  - `draw`: welk figuur getekend wordt — UITSLUITEND uit deze lijst:
    {shapes}
  - `label`: wat groot in beeld komt, hoofdletters ("RED", "COW", "3")
  - `color`: hexkleur zoals "#E8483F" wanneer de kleur de leerstof is of het
    figuur geen eigen kleur heeft (vormen). Anders `null`, dan krijgt het
    figuur zijn natuurlijke kleur — een koe wordt dan wit met zwart, wat
    bijna altijd de juiste keuze is bij dieren, fruit en voertuigen.
  - `count`: alleen bij tellen het aantal (1 tot en met 10). Anders `null`.

`beats` zijn de scenes op volgorde. Elke beat heeft een `mode`:
  - `intro_title`   opening met de titel in beeld (`title` invullen)
  - `intro_preview` vertelt wat het kind gaat leren
  - `card`          tussenkaart voor een nieuwe ronde (`title` invullen)
  - `reveal`        toon het item, benoem het          (`item` invullen)
  - `teach`         zeg het woord, vraag het na te zeggen
  - `echo`          samen herhalen en prijzen
  - `question`      stel een vraag over het item; er volgt vanzelf stilte
  - `answer`        geef het antwoord en prijs
  - `find_question` drie dingen in beeld, vraag het juiste aan te wijzen
  - `find_answer`   wijs het juiste aan en prijs
  - `review`        snelle herhaling, één of twee woorden
  - `outro`         warme afsluiting
  - `outro_title`   laatste beeld met een groetwoord (`title` invullen)

Regels voor beats:
  - `item` is de index in `items` (0-gebaseerd), of `null` bij intro, card en outro.
  - `question` moet altijd direct gevolgd worden door `answer` over hetzelfde item.
  - `find_question` moet altijd direct gevolgd worden door `find_answer`.
  - Voor `find_question` zijn minstens drie items nodig.
  - Vul `title` en `subtitle` alleen bij `intro_title`, `card` en `outro_title`.

# Lengte
De verteller spreekt ongeveer 140 woorden per minuut. Voor {minutes} minuten
heb je dus rond de {int(minutes) * 140} woorden nodig, verdeeld over ongeveer
{int(minutes) * 14} beats. Ga liever iets over dan eronder.

# Achtergrond
`backdrop_top` en `backdrop_bottom` vormen een zacht verticaal verloop achter
alles. Kies rustige, lichte tinten die bij het onderwerp passen. Nooit fel of
donker: het beeld moet achtergrond blijven, de figuren zijn de hoofdrol.

# Titel en beschrijving
`title` is de YouTube-titel. Beschrijvend en gewoon leesbaar, geen hoofdletters
door elkaar, geen clickbait, geen emoji-spam.
`description` is twee tot vier zinnen over wat het kind leert, gericht aan de
ouder. Geen links, geen oproepen tot actie.
`tags` zijn zes tot twaalf korte zoektermen."""


def build_user_prompt(already_made: list[str], hint: str | None = None,
                      feedback: str = "", story: bool = False,
                      genre: str = "folklore", lang: bool = False,
                      vandaag: date | None = None) -> str:
    """De vraag aan Claude. `lang` is een lange video: die kiest zijn
    onderwerp op wat mensen zoeken, en krijgt de datum voor de tijd van het jaar."""
    lines = ["Bedenk en schrijf de volgende aflevering."]
    if story:
        lines.append(attention(genre, lang=lang))
        if lang:
            dag = vandaag or datetime.now(timezone.utc).date()
            lines.append(f"Vandaag is het {dag:%d-%m-%Y}; de video komt binnen een dag online.")
    if feedback:
        lines.append(feedback)
    if hint:
        lines.append(f"\nDe eigenaar vraagt specifiek om: {hint}")
    if already_made:
        # Nieuwste eerst, zoals de database ze aanlevert: een herhaling van
        # iets van vorige week valt het meest op.
        recent = already_made[:60]
        lines.append(
            "\nDeze afleveringen bestaan al. Kies een duidelijk ander onderwerp "
            "(en niet dezelfde soort les als de laatste twee):\n- "
            + "\n- ".join(recent)
        )
    lines.append("\nLever alleen de blueprint volgens het schema.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
#  API-aanroep
# ---------------------------------------------------------------------------


def write_blueprint(
    cfg: Config,
    already_made: list[str] | None = None,
    hint: str | None = None,
    genre: str = "folklore",
    feedback: str = "",
) -> Blueprint:
    """Laat Claude een complete aflevering bedenken en schrijven."""
    vorm = cfg.channel.get("format", "kids")
    data, model, usage = _ask(cfg, build_system_prompt(cfg, genre),
                              build_user_prompt(already_made or [], hint, feedback,
                                                story=vorm == "folklore", genre=genre,
                                                lang=True),
                              output_schema(vorm))
    data["source"] = "claude"
    data["format"] = vorm
    data["genre"] = genre if vorm == "folklore" else "folklore"
    if vorm == "folklore":
        # De traditie neemt de plek in van het lesonderwerp; de planner
        # gebruikt dat veld om afwisseling te bewaken.
        data["lesson_kind"] = data.pop("tradition", "")
        data.setdefault("items", [])
        data.setdefault("backdrop_top", "#0B1026")
        data.setdefault("backdrop_bottom", "#2A2B52")
    blueprint = validate(Blueprint.from_dict(data))

    blueprint.key = _make_key(blueprint)
    _report(model, usage, blueprint)
    return blueprint


# Hoe diep Claude nadenkt. Leeg is de standaard van het model (bij Opus 5.5
# is dat "medium"); hoger kost meer denkwerk en dus meer uitvoertokens.
EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Een lang script met beelden en denkwerk was bij de standaard-effort al
# 25.000 tokens uitvoer; met effort high meer. 64.000 is ook het aangeraden
# begin bij effort xhigh en max. Alleen wat er echt uitkomt wordt betaald.
MAX_TOKENS = 64000

# Valt de verbinding halverwege het streamen weg, dan probeert de SDK het
# niet opnieuw (dat doet hij alleen bij het begin van een verzoek). Met veel
# denkwerk streamt een lang script minuten; zo'n hapering mag geen verhaal
# van de ingebouwde verteller opleveren. Dus: nog twee keer.
STREAM_POGINGEN = 3


def _pauze(seconden: float) -> None:
    time.sleep(seconden)


# Elke aanroep: (model, tokens in, tokens uit). Zo kan de scriptproef laten
# zien wat een script kostte, herkansing meegerekend.
VERBRUIK: list[tuple[str, int, int]] = []


def effort_van(cfg: Config) -> str | None:
    """Het ingestelde effort-niveau, of None voor de standaard van het model."""
    effort = str(cfg.script.get("effort") or "").strip().lower()
    if not effort:
        return None
    if effort not in EFFORTS:
        # Een tikfout mag geen script kosten: dan gewoon de standaard.
        print(f"  script.effort {effort!r} bestaat niet (kies uit {', '.join(EFFORTS)}); "
              "Claude schrijft met de standaard.")
        return None
    return effort


def _ask(cfg: Config, system: str, user: str, schema: dict) -> tuple[dict, str, object]:
    """Eén aanroep naar Claude met een afgedwongen JSON-schema."""
    try:
        import anthropic
    except ImportError as exc:                                  # pragma: no cover
        raise WriterUnavailable(
            "De package 'anthropic' ontbreekt. Draai: pip install -r requirements.txt"
        ) from exc

    api_key = cfg.secrets.anthropic_api_key
    if not api_key:
        raise WriterUnavailable(
            "ANTHROPIC_API_KEY ontbreekt. Zet hem in .env of in je GitHub Actions secrets."
        )

    # Een overbelaste API of haperende verbinding: vaker opnieuw proberen dan
    # de standaard twee keer, anders kost één hapering een upload.
    client = anthropic.Anthropic(api_key=api_key, max_retries=5)
    model = cfg.script.get("model", "claude-opus-5-5")

    output_config: dict = {"format": {"type": "json_schema", "schema": schema}}
    effort = effort_van(cfg)
    if effort:
        output_config["effort"] = effort

    # Streamen omdat een compleet script makkelijk 6000 tokens uitvoer is;
    # zonder streaming loopt zo'n aanroep tegen de HTTP-timeout aan.
    for poging in range(1, STREAM_POGINGEN + 1):
        try:
            with client.messages.stream(
                model=model,
                max_tokens=MAX_TOKENS,
                thinking={"type": "adaptive"},
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
            ) as stream:
                response = stream.get_final_message()
            break
        except anthropic.APIConnectionError as exc:
            if poging == STREAM_POGINGEN:
                raise
            print(f"  Verbinding met Claude viel weg ({exc}); "
                  f"poging {poging + 1} van {STREAM_POGINGEN}.")
            _pauze(20 * poging)
    gebruik = getattr(response, "usage", None)
    if gebruik is not None:
        VERBRUIK.append((model, gebruik.input_tokens, gebruik.output_tokens))

    if response.stop_reason == "refusal":
        detail = getattr(response.stop_details, "explanation", "") or ""
        raise BlueprintError(f"Claude wees het verzoek af. {detail}".strip())
    if response.stop_reason == "max_tokens":
        # Met meer denkwerk wordt het antwoord langer; afgekapte JSON is
        # onbruikbaar. Zeg dan waarom, in plaats van een JSON-fout.
        raise BlueprintError(
            f"Claude's antwoord werd afgekapt bij {MAX_TOKENS} tokens uitvoer "
            "(denkwerk meegerekend). Zet script.effort lager of verhoog MAX_TOKENS."
        )

    text = next((b.text for b in response.content if b.type == "text"), "")
    if not text:
        raise BlueprintError("Claude gaf geen tekst terug.")
    data = json.loads(text)
    if isinstance(data, dict) and "beats" in schema.get("properties", {}) and not data.get("beats"):
        # Zonder dit zie je alleen "geen beats" en niet waarom.
        raise BlueprintError(
            f"Claude gaf een script zonder beats (stop: {response.stop_reason}, "
            f"{response.usage.output_tokens} tokens uit, velden: {sorted(data)}, "
            f"scenes: {len(data.get('scenes') or [])}). Begin: {text[:400]!r}"
        )
    return data, model, response.usage


def _report(model: str, usage, blueprint: Blueprint) -> None:
    print(
        f"  Claude ({model}): {usage.input_tokens} tokens in, "
        f"{usage.output_tokens} uit — {blueprint.word_count} woorden script"
    )


def write_short(
    cfg: Config,
    already_made: list[str] | None = None,
    hint: str | None = None,
    genre: str = "folklore",
    feedback: str = "",
    variant: str = "",
) -> Blueprint:
    """Laat Claude een Short schrijven: één eigen verhaal van een minuut.

    `variant` is de helft van de proeven: "kort" krijgt de korte opdracht
    erbij, "cartoon" het raadsel, "gewoon" niets; alle drie worden onthouden.
    """
    from .local_writer import MAX_BRIGHTNESS_STEP, make_key, smooth_times

    opdracht = build_short_prompt(cfg) + genre_prompt(genre)
    if variant == "kort":
        opdracht += KORT
    elif variant == "cartoon":
        opdracht += RAADSEL
    elif variant in VORMEN:
        opdracht += VORMEN[variant]
    data, model, usage = _ask(cfg, opdracht,
                              build_user_prompt(already_made or [], hint, feedback, story=True,
                                                genre=genre),
                              story_schema(short=True))
    data["source"] = "claude"
    data["variant"] = variant if variant in VARIANTEN else ""
    data["genre"] = genre
    data["format"] = "folklore"
    data["shorts"] = True
    data["lesson_kind"] = data.pop("tradition", "")
    data["items"] = []
    data["backdrop_top"] = "#0B1026"
    data["backdrop_bottom"] = "#2A2B52"
    data["title"] = str(data.get("title", ""))[:100]
    beschrijving = str(data.get("description", "")).strip()
    if "#shorts" not in beschrijving.lower():
        # Op een eigen regel, zodat de vraag aan de kijker de laatste zin blijft.
        data["description"] = f"{beschrijving}\n\n#Shorts".strip()
    tags = [t for t in data.get("tags", []) if t]
    data["tags"] = list(dict.fromkeys(["shorts", *tags]))[:12]

    blueprint = Blueprint.from_dict(data)

    # Zelfde grens als bij de verteller: geen grote sprongen in helderheid
    # tussen twee beelden die elkaar opvolgen.
    bezocht: list[int] = []
    for beat in blueprint.beats:
        if beat.scene is not None and (not bezocht or bezocht[-1] != beat.scene):
            bezocht.append(beat.scene)
    grens = float(cfg.safety.get("max_luminance_delta", 0.45))
    smooth_times(blueprint.scenes, bezocht, min(MAX_BRIGHTNESS_STEP, grens * 0.66))

    blueprint = validate(blueprint)
    blueprint.key = f"{make_key(blueprint.title)}-short"
    _report(model, usage, blueprint)
    return blueprint


def _make_key(bp: Blueprint) -> str:
    """Korte, unieke sleutel voor de map- en databasenaam."""
    import re

    slug = re.sub(r"[^a-z0-9]+", "-", bp.title.lower()).strip("-")[:60]
    return slug or "episode"


def check_credentials(cfg: Config) -> dict:
    """Kijkt of de sleutel werkt, zonder een script te schrijven.

    Gebruikt de modellenlijst: dat is een gewone opvraging zonder tokens,
    dus het testen van je sleutel kost niets.
    """
    api_key = cfg.secrets.anthropic_api_key
    if not api_key:
        return {"ok": False, "reason": "Geen ANTHROPIC_API_KEY gevonden"}

    try:
        import anthropic
    except ImportError:
        return {"ok": False, "reason": "De package 'anthropic' is niet geïnstalleerd"}

    gewenst = cfg.script.get("model", "claude-opus-5-5")
    try:
        modellen = [m.id for m in anthropic.Anthropic(api_key=api_key).models.list()]
    except Exception as exc:                                    # noqa: BLE001
        naam = type(exc).__name__
        if "Authentication" in naam:
            return {"ok": False, "reason": "De sleutel wordt geweigerd. Kloppen alle tekens?"}
        if "PermissionDenied" in naam:
            return {"ok": False, "reason": "De sleutel mag hier niet bij. Staat er tegoed op je account?"}
        if "Connection" in naam or "Timeout" in naam:
            return {"ok": False, "reason": "Claude is niet bereikbaar. Staat je internet aan?"}
        return {"ok": False, "reason": f"{naam}: {str(exc)[:160]}"}

    if gewenst not in modellen:
        return {
            "ok": True,
            "model": gewenst,
            "warning": (
                f"Het ingestelde model {gewenst!r} zit niet in de lijst van je "
                f"account. Pas script.model aan in channel.yaml."
            ),
        }
    return {"ok": True, "model": gewenst}
