"""Houtsnede: een lange video als een reeks houtsnedes.

Het beeld komt uit woodcut/ (Node met headless Chrome, zie woodcut/README.md).
Hier wordt de film bepaald: welke prent wanneer komt, hoe de camera beweegt,
waar een hoofdstuk begint en welke tekst er in de papieren rand staat.

Elk geschilderd beeld wordt één prent. Het allereerste beeld wordt helemaal
uitgesneden voor je ogen (licht eerst, grof naar fijn). Een nieuw beeld binnen
een hoofdstuk is een harde snede: een nieuwe afdruk die twee beeldjes
verschoven ligt, waarvan de lichtste sneden er al in staan en de rest in twee
seconden volgt. Een nieuw hoofdstuk begint doordat het vel van de vorige prent
wordt afgetrokken; daaronder ligt de volgende prent al klaar. Blijft één beeld
lang staan, dan krijgt het halverwege een ander kader (zelfde prent, andere
camera), zodat er niets twintig seconden stilstaat.

In de onderrand staan de ondertitels, in IM Fell English, met de zin mee;
bij het begin van een hoofdstuk even de titel van dat hoofdstuk, en bij de
titelzin de naam van het verhaal.

Er gaat niets naar een betaalde dienst: de beelden zijn er al (fal), het
snijden en drukken gebeurt hier, in code. Een lange video van elf minuten
kost op een machine met vier kernen zo'n twintig tot dertig minuten.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..config import ROOT, Config
from ..scripting.blueprint import Blueprint
from .assemble import LEAD_IN, Progress, Timeline, _noop, mux_audio

WOODCUT_DIR = ROOT / "woodcut"
RENDER_SCRIPT = WOODCUT_DIR / "render.mjs"

# De standaard; alles is te overschrijven onder 'woodcut' in channel.yaml.
WOODCUT: dict = {
    # Wat er achter elke beeldopdracht komt. Een houtsnede wordt mooi van een
    # beeld met duidelijk licht en donker en eenvoudige vormen; vuur en lampen
    # mogen warm oranje zijn, want dat wordt de ene kleurplaat.
    "style": ("dramatic black and white charcoal and ink wash illustration, strong "
              "directional light, deep shadows and bright highlights, bold simple "
              "shapes and clear silhouettes, uncluttered composition with open sky "
              "or plain walls, any fire, lamp or candle glows warm orange, full-bleed "
              "artwork filling the whole frame, no borders, no text, no letters, no "
              "signature, no watermark"),
    "fps": 24,
    "captions": True,
    "caption_chars": 72,            # één regel in de marge
    "colour": True,                 # de kleurplaat (vuur, lampen); false = alleen zwart
    "max_plate_seconds": 16.0,      # langer: zelfde prent, ander kader
    "first_reveal": 3.2,            # het eerste beeld: helemaal uitsnijden
    "cut_reveal": 2.2,              # een harde snede: de rest van de sneden
    "cut_head_start": 0.9,          # zoveel seconden snijden staat er bij de snede al in
    "title_seconds": 4.0,           # de naam van het verhaal in de rand (zonder titelpagina)
    "title_page": True,             # de naam van het verhaal op een eigen bladzijde
    "title_page_seconds": 4.5,      # zo lang hooguit; daarna slaat de bladzijde om
    "chapter_seconds": 2.6,
    "workers": 0,                   # 0 = één per kern
    # Daarna stopt yt-auto de renderer en wordt het de gewone video. 65 minuten
    # laat binnen de job van 120 minuten tijd voor die gewone video (~25 min).
    "timeout_minutes": 65,
    "stall_minutes": 8,             # zo lang niets gemeld (normaal elke minuut): vastgelopen
}

# Zo lang duurt het aftrekken van een vel (PEEL in woodcut/page/film.js). Een
# prent die met omslaan binnenkomt, staat er minstens zo lang plus wat.
PEEL_SECONDS = 1.6
SHORTEST_AFTER_PEEL = PEEL_SECONDS + 1.2

# Geen prent staat stil: "drift" schuift langzaam schuin en zoomt een beetje in.
# Alleen de titelpagina is "locked" (een bladzijde met tekst).
CAMERA_ROUND = ("push", "pan-l", "push", "pan-r", "drift", "push", "pan-r", "pan-l")
GAP_HOLD = 0.6                  # seconden: zo'n korte pauze overbrugt de ondertitel
ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")


def settings(cfg: Config) -> dict:
    return {**WOODCUT, **(cfg.raw.get("woodcut") or {})}


def woodcut_config(cfg: Config) -> Config:
    """De config voor een lange video als houtsnede: andere beeldstijl, 24 beeldjes per seconde."""
    import copy

    raw = copy.deepcopy(cfg.raw)
    stijl = {**WOODCUT, **(raw.get("woodcut") or {})}
    raw["illustrations"] = {**(raw.get("illustrations") or {}),
                            "style": " ".join(str(stijl["style"]).split())}
    raw["video"].update({"style": "woodcut", "fps": int(stijl["fps"])})
    return Config(raw=raw, curriculum=cfg.curriculum, secrets=cfg.secrets)


# Een staande houtsnede (Short): sneller tempo, korte ondertitels, geen
# titelpagina, en geen betaald bewegend openingsbeeld (de houtsnede beweegt zelf).
WOODCUT_SHORT: dict = {
    "caption_chars": 18,            # groot genoeg voor een telefoon, op één regel
    "max_plate_seconds": 7.0,
    "first_reveal": 1.6,
    "first_head_start": 0.8,        # het eerste beeldje is al half gesneden, niet zwart
    "cut_reveal": 1.4,
    "cut_head_start": 0.6,
    "title_page": False,
}


def woodcut_short_config(staand: Config) -> Config:
    """De Short-config als staande houtsnede (proef, vanaf 15-12-2026)."""
    import copy

    cfg = woodcut_config(staand)
    raw = copy.deepcopy(cfg.raw)
    eigen = raw.get("woodcut") or {}
    raw["woodcut"] = {**eigen, **WOODCUT_SHORT, **(eigen.get("short") or {})}
    raw["video"].update({"woodcut_short": True, "opening_clip": False, "all_clips": False})
    # make_video past shorts_config nog een keer toe; dat leest `shorts`.
    raw.setdefault("shorts", {}).update({"opening_clip": False})
    return Config(raw=raw, curriculum=cfg.curriculum, secrets=cfg.secrets)


def painted_config(cfg: Config) -> Config:
    """De config voor een gewone lange video: zegt channel.yaml woodcut, dan toch geschilderd."""
    if str(cfg.video.get("style", "")).strip().lower() not in ("woodcut", "houtsnede"):
        return cfg
    import copy

    raw = copy.deepcopy(cfg.raw)
    raw["video"]["style"] = "painted"
    return Config(raw=raw, curriculum=cfg.curriculum, secrets=cfg.secrets)


# ---------------------------------------------------------------------------
#  De film plannen
# ---------------------------------------------------------------------------


@dataclass
class Plate:
    image: str
    t0: float
    t1: float
    enter: str                      # first | cut | peel | same
    cam: str = "push"
    r0: float = 0.0                 # het snijden loopt van r0 tot r1 (seconden vanaf t0)
    r1: float = 0.0
    mode: str = "light"
    focus: tuple[float, float] = (0.5, 0.45)
    seed: int = 0                   # zelfde getal = zelfde sneden
    ink: int = 1                    # zelfde getal = zelfde afdruk
    scenes: list[int] = field(default_factory=list)
    title: dict | None = None       # de titelpagina: {"text", "sub"}, en dan geen beeld

    def as_json(self, name: str) -> dict:
        uit = {"img": name, "t0": round(self.t0, 3), "t1": round(self.t1, 3),
               "enter": self.enter, "cam": self.cam, "r0": round(self.r0, 3),
               "r1": round(self.r1, 3), "mode": self.mode,
               "focus": [round(self.focus[0], 3), round(self.focus[1], 3)],
               "seed": self.seed, "ink": self.ink}
        if self.title:
            uit["title"] = dict(self.title)
        return uit


def chapter_starts(blueprint: Blueprint, timeline: Timeline) -> dict[int, str]:
    """Bij welke scene een hoofdstuk begint, met de titel. Leeg als het niet te koppelen is."""
    from ..youtube.chapters import clean_title

    if len(blueprint.beats) != len(timeline.scenes):
        return {}
    uit: dict[int, str] = {}
    for index, beat in enumerate(blueprint.beats):
        titel = clean_title(beat.chapter)
        if titel and (not uit or titel != list(uit.values())[-1]):
            uit[index] = titel
    return uit


def focus_point(path: str | Path) -> tuple[float, float]:
    """Waar in het beeld het meeste te zien is: het zwaartepunt van de drukste plekken.

    Daar gaat de camera naartoe. Een vlak of leeg beeld geeft het midden.
    """
    from PIL import Image

    try:
        with Image.open(path) as beeld:
            klein = np.asarray(beeld.convert("L").resize((64, 36)), dtype=np.float32) / 255.0
    except (OSError, ValueError):
        return (0.5, 0.45)
    gy, gx = np.gradient(klein)
    druk = np.hypot(gx, gy)
    druk[:2, :] = druk[-2:, :] = 0                   # niet de randen in
    druk[:, :3] = druk[:, -3:] = 0
    grens = np.quantile(druk, 0.85)
    gewicht = np.where(druk >= grens, druk, 0.0)
    if gewicht.sum() <= 1e-6:
        return (0.5, 0.45)
    ys, xs = np.mgrid[0:36, 0:64]
    fx = float((xs * gewicht).sum() / gewicht.sum() / 63)
    fy = float((ys * gewicht).sum() / gewicht.sum() / 35)
    # Halverwege naar het midden: de camera schuift erheen, niet erin.
    fx = min(0.75, max(0.25, 0.5 + (fx - 0.5) * 0.7))
    fy = min(0.7, max(0.25, 0.45 + (fy - 0.45) * 0.7))
    return (round(fx, 3), round(fy, 3))


def _groups(timeline: Timeline, hoofdstukken: dict[int, str],
            langst: float) -> list[tuple[list[int], float]]:
    """Wanneer elke prent begint, met de scenes die eronder vallen.

    Eén prent per beeld en per hoofdstuk. Staat één beeld langer dan `langst`
    seconden, dan krijgt het onderweg een ander kader, liefst waar een zin
    begint en anders midden in een zin: het is dezelfde prent, alleen de
    camera verspringt.
    """
    groepen: list[list[int]] = []
    vorige = None
    for index, scene in enumerate(timeline.scenes):
        beeld = scene.visual.get("image")
        if not groepen or beeld != vorige or (index in hoofdstukken and index > 0):
            groepen.append([index])
        else:
            groepen[-1].append(index)
        vorige = beeld

    uit: list[tuple[list[int], float]] = []
    for groep in groepen:
        begin = timeline.starts[groep[0]]
        eind = timeline.starts[groep[-1]] + timeline.holds[groep[-1]]
        zinnen = [timeline.starts[i] for i in groep[1:]]
        grenzen = [begin]
        while langst > 0 and eind - grenzen[-1] > langst + 1e-6:
            vanaf = grenzen[-1]
            stuk = (eind - vanaf) / math.ceil((eind - vanaf) / langst - 1e-9)
            doel = vanaf + stuk
            # Liefst waar een zin begint, als dat niet te ver van het doel ligt
            # en het stuk niet te lang of te kort maakt; anders midden in de zin.
            kandidaten = [t for t in zinnen if vanaf + 4.0 < t <= vanaf + langst + 1e-6]
            beste = min(kandidaten, key=lambda t: abs(t - doel), default=None)
            grenzen.append(beste if beste is not None and abs(beste - doel) <= 0.4 * stuk else doel)
        for k, a in enumerate(grenzen):
            b = grenzen[k + 1] if k + 1 < len(grenzen) else eind
            onder = [i for i in groep if a - 1e-6 <= timeline.starts[i] < b - 1e-6]
            if not onder:                             # midden in een zin begonnen
                onder = [max((i for i in groep if timeline.starts[i] <= a), default=groep[0])]
            uit.append((onder, a))
    return uit


def title_page(cfg: Config, timeline: Timeline) -> tuple[int, float, float, dict] | None:
    """De titelpagina: bij welke scene, van wanneer tot wanneer, en wat erop staat.

    Zoals in een oud volksboek: een leeg vel met de naam van het verhaal en
    eronder waar het vandaan komt. Hij komt in plaats van het beeld bij de
    titelzin; staat die zin lang, dan slaat de bladzijde daarna om.
    """
    s = settings(cfg)
    if not s.get("title_page", True):
        return None
    for index, scene in enumerate(timeline.scenes):
        titel = " ".join(str((scene.visual.get("title") or {}).get("text") or "").split())
        if not titel:
            continue
        begin = timeline.starts[index]
        lang = min(timeline.holds[index], float(s["title_page_seconds"]))
        eind = begin + max(lang, SHORTEST_AFTER_PEEL)
        tekst = {"text": titel}
        onder = " ".join(str((scene.visual.get("subtitle") or {}).get("text") or "").split())
        if onder:
            tekst["sub"] = onder
        return index, begin, eind, tekst
    return None


def _with_title_page(groepen: list[tuple[list[int], float]], timeline: Timeline,
                     van: float, tot: float, einde: float) -> list[tuple[list[int], float]]:
    """Zet de titelpagina (een groep zonder scenes) van `van` tot `tot` tussen de prenten."""
    uit: list[tuple[list[int], float]] = []
    erin = False
    for nummer, (groep, a) in enumerate(groepen):
        b = groepen[nummer + 1][1] if nummer + 1 < len(groepen) else einde
        if b <= van + 1e-6 or a >= tot - 1e-6:
            uit.append((groep, a))
            continue
        if a < van - 1e-6:
            uit.append(([i for i in groep if timeline.starts[i] < van - 1e-6] or groep[:1], a))
        if not erin:
            uit.append(([], van))
            erin = True
        # Wat er van deze prent na de titelpagina over is. Te kort om de bladzijde
        # helemaal om te laten slaan: dan blijft de titelpagina zo lang staan.
        if b > tot + SHORTEST_AFTER_PEEL - 1e-6:
            na = [i for i in groep if timeline.starts[i] + timeline.holds[i] > tot + 1e-6]
            uit.append((na or groep[-1:], tot))
    return uit


def plan_plates(cfg: Config, blueprint: Blueprint, timeline: Timeline, seed: int = 0,
                focus=focus_point) -> list[Plate]:
    """De prenten met hun tijden, camera en hoe ze binnenkomen."""
    s = settings(cfg)
    hoofdstukken = chapter_starts(blueprint, timeline)
    groepen = _groups(timeline, hoofdstukken, float(s["max_plate_seconds"]))
    kans = random.Random(seed)
    ronde = list(CAMERA_ROUND)
    stap = kans.randrange(len(ronde))
    einde = timeline.total + 1.0                     # het geluid loopt een seconde door
    staand = int(cfg.video.get("height", 1080)) > int(cfg.video.get("width", 1920))
    pagina = title_page(cfg, timeline)
    if pagina is not None:
        groepen = _with_title_page(groepen, timeline, pagina[1], pagina[2], einde)

    platen: list[Plate] = []
    punten: dict[str, tuple[float, float]] = {}
    for nummer, (groep, t0) in enumerate(groepen):
        t1 = groepen[nummer + 1][1] if nummer + 1 < len(groepen) else einde
        vorige = platen[-1] if platen else None
        if not groep:
            # De titelpagina: het vorige vel wordt afgetrokken, en daaronder ligt hij.
            platen.append(Plate(image="", t0=t0, t1=t1, enter="peel" if vorige else "first",
                                cam="locked", r0=-10.0, r1=-9.0, seed=nummer + 3,
                                ink=nummer + 1, scenes=[pagina[0]], title=dict(pagina[3])))
            continue
        eerste = groep[0]
        beeld = str(timeline.scenes[eerste].visual.get("image") or "")
        if vorige is None:
            soort = "first"
        elif vorige.title is not None:
            soort = "peel"                            # na de titelpagina slaat de bladzijde om
        elif eerste in hoofdstukken and abs(timeline.starts[eerste] - t0) < 1e-6:
            soort = "peel"
        elif beeld == vorige.image:
            soort = "same"
        else:
            soort = "cut"
        if soort == "peel" and staand:
            soort = "cut"                             # het aftrekken van het vel kent alleen liggend
        if beeld not in punten:
            punten[beeld] = focus(beeld) if beeld else (0.5, 0.45)
        plaat = Plate(image=beeld, t0=t0, t1=t1, enter=soort, focus=punten[beeld],
                      scenes=list(groep))

        if soort == "same":
            plaat.seed, plaat.ink = vorige.seed, vorige.ink
            plaat.r0, plaat.r1 = -10.0, -9.0          # al helemaal gesneden
        else:
            plaat.seed, plaat.ink = nummer + 3, nummer + 1
            if soort == "first":
                voor = float(s.get("first_head_start", 0.0))
                plaat.r0, plaat.r1 = -voor, float(s["first_reveal"])
            elif soort == "peel":
                plaat.r0, plaat.r1 = -10.0, -9.0      # ligt al klaar onder het vel
            else:
                voor = float(s["cut_head_start"])
                plaat.r0, plaat.r1 = -voor, float(s["cut_reveal"])
                # Snijden kost tijd; bij een heel korte prent moet hij op tijd klaar zijn.
                plaat.r1 = min(plaat.r1, max(0.6, (t1 - t0) * 0.45))

        # De camera: elk hoofdstuk opent met een beweging naar achteren, daarna wisselend.
        if soort in ("first", "peel"):
            plaat.cam = "pull"
        else:
            keuze = ronde[stap % len(ronde)]
            stap += 1
            if vorige is not None and keuze == vorige.cam:
                keuze = ronde[stap % len(ronde)]
                stap += 1
            plaat.cam = keuze
        if soort == "cut" and nummer % 3 == 2:
            plaat.mode = "radial"                    # af en toe vanuit het midden van het beeld
        platen.append(plaat)
    return platen


@dataclass
class Text:
    t0: float
    t1: float
    text: str

    def as_json(self) -> dict:
        return {"t0": round(self.t0, 3), "t1": round(self.t1, 3), "text": self.text}


OPTION = re.compile(r"^\s*([ABC])[.:)]\s+(.+?)\s*$")
REVEAL = re.compile(r"^\s*(?:it'?s|it is|the answer is|answer:?)\s*([ABC])\b", re.IGNORECASE)


def quiz_board(cfg: Config, timeline: Timeline) -> dict | None:
    """Het kaartje van een quiz: drie scenes na elkaar die met "A.", "B." en "C."
    beginnen. Elk antwoord verschijnt als het klinkt; bij "It's B." gaat het open."""
    lead = float(cfg.video.get("lead_in", LEAD_IN))
    scenes = timeline.scenes
    for i in range(len(scenes) - 2):
        drie = [OPTION.match(scenes[i + k].narration or "") for k in range(3)]
        if not all(drie) or [m.group(1) for m in drie] != ["A", "B", "C"]:
            continue
        lines = [{"t0": round(timeline.starts[i + k] + lead, 3), "letter": m.group(1),
                  "text": m.group(2)} for k, m in enumerate(drie)]
        onthul = next(((j, REVEAL.match(scenes[j].narration or ""))
                       for j in range(i + 3, len(scenes)) if REVEAL.match(scenes[j].narration or "")),
                      None)
        laatste = onthul[0] if onthul else min(i + 3, len(scenes) - 1)
        return {"t0": lines[0]["t0"],
                "t1": round(timeline.starts[laatste] + timeline.holds[laatste], 3),
                "lines": lines,
                "reveal": round(timeline.starts[onthul[0]] + lead, 3) if onthul else None,
                "answer": onthul[1].group(1).upper() if onthul else None,
                "scenes": list(range(i, i + 3))}
    return None


def plan_texts(cfg: Config, blueprint: Blueprint, timeline: Timeline) -> tuple[list[Text], list[Text]]:
    """De titels (kleinkapitalen) en de ondertitels in de marge."""
    from .captions import time_chunks

    s = settings(cfg)
    # Waar de titelpagina staat, precies zoals de prenten gepland worden.
    pagina = next(((p.t0, p.t1) for p in plan_plates(cfg, blueprint, timeline,
                                                       focus=lambda _: (0.5, 0.45))
                   if p.title is not None), None)
    titels: list[Text] = []
    for index, title in chapter_starts(blueprint, timeline).items():
        nummer = len(titels)
        start = timeline.starts[index]
        if pagina is not None and pagina[0] - 1e-6 <= start < pagina[1]:
            start = pagina[1]                         # niet op de titelpagina, maar erna
        voor = f"{ROMAN[nummer]} · " if nummer < len(ROMAN) else ""
        titels.append(Text(start, start + float(s["chapter_seconds"]), f"{voor}{title}"))
    for scene, start, hold in zip(timeline.scenes, timeline.starts, timeline.holds):
        titel = (scene.visual.get("title") or {}).get("text")
        if titel and pagina is None:
            # De naam van het verhaal gaat voor een hoofdstuktitel op dezelfde plek.
            titels = [t for t in titels if t.t1 <= start or t.t0 >= start + hold]
            titels.append(Text(start, start + min(hold, float(s["title_seconds"])),
                               re.sub(r"\s+", " ", str(titel)).strip()))
    titels.sort(key=lambda t: t.t0)

    onder: list[Text] = []
    if s.get("captions", True):
        lead = float(cfg.video.get("lead_in", LEAD_IN))
        tekens = int(s["caption_chars"])
        bord = quiz_board(cfg, timeline)
        op_kaartje = set(bord["scenes"]) if bord else set()
        for nummer, (scene, start) in enumerate(zip(timeline.scenes, timeline.starts)):
            if (scene.visual.get("title") or {}).get("text"):
                continue                              # de titelzin staat al als titel in beeld
            if nummer in op_kaartje:
                continue                              # dit antwoord staat al op het kaartje
            for chunk in time_chunks(scene.narration, start + lead, scene.duration,
                                     max_chars=tekens, words=scene.words):
                if chunk.end - chunk.start > 0.05:
                    onder.append(Text(chunk.start, chunk.end, chunk.text))
        # Bij een korte adempauze blijft de tekst staan tot de volgende: anders
        # knippert de marge leeg tussen twee stukjes van dezelfde zin.
        for nu, volgende in zip(onder, onder[1:]):
            if 0 < volgende.t0 - nu.t1 < GAP_HOLD:
                nu.t1 = volgende.t0
    return titels, onder


def write_film(cfg: Config, blueprint: Blueprint, timeline: Timeline, werk: Path,
               seed: int = 0) -> dict:
    """Schrijft manifest.json en de beelden in de werkmap van de houtsnede."""
    s = settings(cfg)
    if werk.exists():
        shutil.rmtree(werk)
    (werk / "plates").mkdir(parents=True)
    platen = plan_plates(cfg, blueprint, timeline, seed)
    titels, onder = plan_texts(cfg, blueprint, timeline)
    bord = quiz_board(cfg, timeline)

    namen: dict[str, str] = {}
    lijst = []
    for plaat in platen:
        if plaat.title is not None:
            lijst.append(plaat.as_json(""))           # de titelpagina heeft geen beeld
            continue
        if not plaat.image or not Path(plaat.image).exists():
            raise FileNotFoundError(f"beeld voor de houtsnede ontbreekt: {plaat.image or '(geen)'}")
        if plaat.image not in namen:
            naam = f"plates/{len(namen):03d}{Path(plaat.image).suffix.lower() or '.png'}"
            shutil.copyfile(plaat.image, werk / naam)
            namen[plaat.image] = naam
        lijst.append(plaat.as_json(namen[plaat.image]))

    manifest = {
        "fps": int(s["fps"]),
        "total": round(platen[-1].t1 if platen else timeline.total + 1.0, 3),
        "seed": seed % 997 + 1,
        "sp": 7,
        "colour": bool(s.get("colour", True)),
        "size": [int(cfg.video.get("width", 1920)), int(cfg.video.get("height", 1080))],
        "plates": lijst,
        "titles": [t.as_json() for t in titels],
        "captions": [t.as_json() for t in onder],
        "boards": [{k: v for k, v in bord.items() if k != "scenes"}] if bord else [],
    }
    (werk / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False),
                                        encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
#  Renderen
# ---------------------------------------------------------------------------


def find_chrome() -> str | None:
    """Een Chrome of Chromium om de pagina in te tekenen; None: laat playwright zoeken."""
    eigen = os.getenv("WOODCUT_CHROME", "").strip()
    if eigen:
        return eigen
    for pad in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if Path(pad).exists():
            return pad
    return None


def available() -> str | None:
    """Waarom de houtsnede hier niet kan, of None als het kan."""
    if not shutil.which("node"):
        return "node is niet geïnstalleerd"
    if not (WOODCUT_DIR / "node_modules" / "playwright-core").exists():
        return "woodcut/node_modules ontbreekt (npm ci --prefix woodcut)"
    return None


def _stop(proces: subprocess.Popen, grace: float) -> None:
    """Eerst netjes: dan sluit Playwright zijn Chrome's en stopt node zelf. Wat
    er daarna nog van de groep over is (ffmpeg), gaat hard."""
    try:
        proces.terminate()
        proces.wait(timeout=grace)
    except (subprocess.TimeoutExpired, ProcessLookupError):
        pass
    try:
        os.killpg(proces.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_watched(opdracht: list[str], *, cwd: Path, env: dict, max_seconds: float,
                quiet_seconds: float, on_line: Callable[[str], None],
                tick: float = 5.0, grace: float = 30.0) -> tuple[int, list[str]]:
    """Draai de renderer en geef elke regel uitvoer door. Een waakhond stopt hem
    zodra hij langer dan max_seconds duurt of quiet_seconds lang niets meldt;
    dan volgt RuntimeError, en blijft er tijd over voor de gewone video.
    Anders: de exitcode en de laatste twaalf regels."""
    proces = subprocess.Popen(opdracht, cwd=cwd, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, bufsize=1,
                              start_new_session=True)
    begin = laatst = time.monotonic()
    klaar = threading.Event()
    reden: list[str] = []

    def waakhond() -> None:
        while not klaar.wait(tick):
            nu = time.monotonic()
            if nu - begin > max_seconds:
                reden.append(f"duurde langer dan {max_seconds / 60:.0f} min")
            elif nu - laatst > quiet_seconds:
                reden.append(f"liep vast: {quiet_seconds / 60:.0f} min niets gemeld")
            else:
                continue
            _stop(proces, grace)
            return

    threading.Thread(target=waakhond, daemon=True).start()
    laatste: list[str] = []
    try:
        for regel in proces.stdout:                           # type: ignore[union-attr]
            laatst = time.monotonic()
            regel = regel.rstrip()
            if regel:
                laatste = (laatste + [regel])[-12:]
                on_line(regel)
        proces.wait()
    finally:
        klaar.set()
        if proces.poll() is None:                             # bv. Ctrl-C
            _stop(proces, grace)
        proces.stdout.close()                                 # type: ignore[union-attr]
    if reden:
        raise RuntimeError(f"houtsnede {reden[0]}")
    return proces.returncode, laatste


def build_woodcut_video(cfg: Config, blueprint: Blueprint, timeline: Timeline,
                        audio_path: Path, out_path: Path, workdir: Path,
                        seed: int = 0, progress: Progress = _noop) -> Path:
    reden = available()
    if reden:
        raise RuntimeError(f"houtsnede kan niet: {reden}")
    s = settings(cfg)
    werk = workdir / "houtsnede"
    manifest = write_film(cfg, blueprint, timeline, werk, seed)
    beeldspoor = workdir / "houtsnede-beeld.mp4"
    beeldspoor.unlink(missing_ok=True)
    werkers = int(s.get("workers") or 0) or max(1, os.cpu_count() or 2)
    print(f"  houtsnede: {len(manifest['plates'])} prenten, {len(manifest['captions'])} "
          f"ondertitels, {manifest['total']:.0f} s, {werkers} werkers")

    from ..media import ffmpeg_bin

    env = dict(os.environ)
    env["WOODCUT_FFMPEG"] = ffmpeg_bin()
    chrome = find_chrome()
    if chrome:
        env["WOODCUT_CHROME"] = chrome
    opdracht = ["node", str(RENDER_SCRIPT), str(werk), str(beeldspoor),
                "--workers", str(werkers), "--fps", str(manifest["fps"])]
    totaal = max(1, round(manifest["total"] * manifest["fps"]))

    def gelezen(regel: str) -> None:
        print(f"  {regel}", flush=True)
        gevonden = re.search(r"(\d+)/(\d+) beeldjes", regel)
        if gevonden:
            progress("houtsnede", 0.7 + 0.25 * int(gevonden.group(1)) / totaal)

    try:
        code, laatste = run_watched(opdracht, cwd=WOODCUT_DIR, env=env,
                                    max_seconds=float(s["timeout_minutes"]) * 60,
                                    quiet_seconds=float(s["stall_minutes"]) * 60, on_line=gelezen)
    finally:
        # De stukken van de werkers; render.mjs ruimt ze alleen op als het lukt.
        for rest in beeldspoor.parent.glob(".houtsnede-*"):
            shutil.rmtree(rest, ignore_errors=True)
    if code != 0 or not beeldspoor.exists():
        raise RuntimeError("houtsnede mislukt:\n" + "\n".join(laatste))

    progress("geluid eronder", 0.97)
    mux_audio(cfg, beeldspoor, audio_path, out_path)
    beeldspoor.unlink(missing_ok=True)
    shutil.rmtree(werk / "plates", ignore_errors=True)
    progress("klaar", 1.0)
    return out_path
