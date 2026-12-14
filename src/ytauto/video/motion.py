"""Motion graphics: de video beweegt, in plaats van een diavoorstelling.

De stilstaande montage (`assemble.build_video`) plakt PNG's aan elkaar met
een overvloeier ertussen. Dat werkt, maar het oog haakt af: na twee seconden
heeft de kijker het plaatje gezien, en daarna gebeurt er niets meer.

Hier wordt elk beeldje apart getekend, met:

  * parallax   het landschap bestaat uit drie lagen (lucht, achtergrond,
               voorgrond) die elk met hun eigen snelheid bewegen. Zo krijgt
               een vlak silhouet diepte, zoals bij een camera die langzaam
               langs een decor rijdt;
  * camera     per beeld een eigen beweging: inzoomen, uitzoomen, zijwaarts
               of omhoog. Opeenvolgende beelden krijgen nooit dezelfde;
  * sfeer      vuurvliegjes 's nachts, stof in het avondlicht, gloeiende
               vonken in de onderwereld, en weer dat echt valt of drijft;
  * tekst      de ondertiteling komt per regel op en licht woord voor woord
               op, op het ritme van de verteller. De titel bouwt zich letter
               voor letter op en een plaatsnaam schuift zacht in beeld.

De tijdlijn is precies die van de stilstaande montage (`plan_segments`),
zodat beeld en stem op dezelfde manier gelijk lopen. Het werk wordt in
stukken verdeeld die naast elkaar in aparte processen draaien; elk stuk gaat
als ruwe beeldjes naar zijn eigen ffmpeg, en de stukken worden daarna zonder
opnieuw te coderen aan elkaar geplakt.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFilter, ImageStat

from ..config import Config
from ..media import ffmpeg_bin
from ..render.frame import render_frame
from ..render.landscape import scene_colors
from ..render.story_scene import load_font, story_layers, subject_anchor
from ..scripting.blueprint import visual_stamp

Progress = Callable[[str, float], None]

# Hoeveel groter de lagen getekend worden dan het beeld. Die rand is de
# ruimte waarin de camera kan schuiven en zoomen zonder dat er een kale
# kant in beeld komt.
MARGIN = 1.14
# Hoeveel van die rand de camera bij stilstand al gebruikt: bij zoom 1 zie
# je dus niet de hele laag, zodat er ook zijwaarts nog speling is.
BASE_ZOOM = 1.08

# Per laag: hoe sterk hij meebeweegt met de camera (schuiven, zoomen).
# Ver weg beweegt weinig, dichtbij veel; dat verschil ís de diepte.
PARALLAX = {"back": (0.30, 0.35), "mid": (0.68, 0.72), "front": (1.0, 1.0)}

# Kleur van het woord dat nu uitgesproken wordt.
HIGHLIGHT = (255, 211, 110)

NIGHTS = ("night", "moonlit")
GOLDEN = ("dusk", "dawn")


def _noop(message: str, fraction: float) -> None:
    pass


# ---------------------------------------------------------------------------
#  Rekenhulp
# ---------------------------------------------------------------------------


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def ease_in_out(x: float) -> float:
    """Zacht aan en zacht uit: een camera die niet schokt bij start of stop."""
    x = clamp(x)
    return 0.5 - 0.5 * math.cos(math.pi * x)


def ease_out(x: float) -> float:
    x = clamp(x)
    return 1 - (1 - x) ** 3


def ease_out_back(x: float, overshoot: float = 1.5) -> float:
    """Schiet een fractie voorbij en veert terug: de 'pop' van een regel."""
    x = clamp(x)
    return 1 + (overshoot + 1) * (x - 1) ** 3 + overshoot * (x - 1) ** 2


# ---------------------------------------------------------------------------
#  De tijdlijn
# ---------------------------------------------------------------------------


@dataclass
class Window:
    """Een stuk tijdlijn: een beeld staat stil, of vloeit over in het volgende."""

    kind: str           # hold | xfade
    scene: int
    start: float
    end: float


@dataclass
class Group:
    """Opeenvolgende beats met hetzelfde beeld: één camerabeweging.

    Zou de camera bij elke zin opnieuw beginnen, dan springt het beeld
    terug op een moment waarop er verder niets verandert. Daarom loopt één
    beweging door zolang het verhaal op dezelfde plek blijft.
    """

    index: int
    first: int
    last: int
    start: float
    end: float
    visual: dict
    move: str
    # Per zin in deze groep: wanneer hij begint en welk shot hij vraagt.
    # Leeg of zonder shots: de camera doet de gewone beweging (`move`).
    shots: list[tuple[float, dict | None]] = field(default_factory=list)


MOVES = ("push", "drift_left", "pull", "rise", "drift_right", "push_left")


def windows_for(holds: list[float], fade: float) -> list[Window]:
    from .assemble import plan_segments

    uit: list[Window] = []
    t = 0.0
    for kind, scene, seconds in plan_segments(holds, fade):
        uit.append(Window(kind=kind, scene=scene, start=t, end=t + seconds))
        t += seconds
    return uit


def group_scenes(visuals: list[dict], windows: list[Window], seed: int = 0) -> list[Group]:
    """Bundelt scenes met hetzelfde beeld en kiest per bundel een beweging."""
    # Wanneer een scene in beeld komt en wanneer hij weer helemaal weg is.
    verschijnt = [0.0] * len(visuals)
    verdwijnt = [windows[-1].end if windows else 0.0] * len(visuals)
    for venster in windows:
        if venster.kind == "xfade":
            verdwijnt[venster.scene] = venster.end
            if venster.scene + 1 < len(visuals):
                verschijnt[venster.scene + 1] = venster.start

    # Wanneer de zin zelf begint: het begin van zijn stilstaande stuk.
    begint = list(verschijnt)
    gezien: set[int] = set()
    for venster in windows:
        if venster.kind == "hold" and venster.scene not in gezien:
            begint[venster.scene] = venster.start
            gezien.add(venster.scene)

    rng = random.Random(seed * 7919 + 17)
    groepen: list[Group] = []
    vorige_stempel = None
    vorige_beweging = None
    for index, visual in enumerate(visuals):
        stempel = visual_stamp(visual)
        shot = visual.get("shot")
        if groepen and stempel == vorige_stempel:
            groepen[-1].last = index
            groepen[-1].end = verdwijnt[index]
            groepen[-1].shots.append((begint[index], shot))
            continue
        keuzes = [m for m in MOVES if m != vorige_beweging]
        beweging = "push" if visual.get("title") else rng.choice(keuzes)
        groepen.append(Group(index=len(groepen), first=index, last=index,
                             start=verschijnt[index], end=verdwijnt[index],
                             visual=visual, move=beweging,
                             shots=[(verschijnt[index], shot)]))
        vorige_stempel, vorige_beweging = stempel, beweging
    return groepen


# ---------------------------------------------------------------------------
#  Shots: de camera kijkt naar waar de zin over gaat
# ---------------------------------------------------------------------------

# Hoeveel van de beeldhoogte het figuur ongeveer vult, en de grenzen van de
# zoom. Een figuur ver weg wordt zo niet eindeloos opgeblazen.
SHOT_FILL = {"medium": (0.42, 1.15, 2.0), "close": (0.78, 1.5, 2.6)}
# Hoe lang de camera erover doet om naar het nieuwe shot te gaan.
SHOT_MOVE = 1.6
# Hoeveel schermhoogte het figuur boven het midden staat bij een shot.
SHOT_HEADROOM = 0.14
# Langzame duw tijdens een zin, zodat ook een stilstaand shot leeft.
SHOT_PUSH = 0.035
# Per laag bij shots: hoe sterk hij meebeweegt (schuiven, zoomen). De lucht
# blijft achter; landschap en figuren bewegen samen, anders mist de camera
# het figuur waar hij naar kijkt.
SHOT_PARALLAX = {"back": (0.30, 0.35), "mid": (1.0, 1.0), "front": (1.0, 1.0)}


def shot_target(shot: dict | None, subjects: list[dict], setting: str) -> tuple[float, float, float]:
    """Zoom en middelpunt (als deel van de laag) voor één shot."""
    if not shot or shot.get("size") not in SHOT_FILL:
        return 1.0, 0.5, 0.5
    focus = shot.get("focus")
    if focus is None or not (0 <= focus < len(subjects)):
        return 1.0, 0.5, 0.5
    x, boven, onder = subject_anchor(subjects[focus], setting)
    hoogte = max(0.02, onder - boven)
    vulling, laag, hoog = SHOT_FILL[shot["size"]]
    zoom = min(hoog, max(laag, vulling / (hoogte * BASE_ZOOM)))
    # Medium: het hele figuur, iets boven het midden zodat er grond onder
    # staat. Close: het bovenste deel, waar bij een mens het gezicht zit.
    y = boven + hoogte * (0.45 if shot["size"] == "medium" else 0.30)
    # Het figuur iets boven het midden van het scherm: net onder het midden
    # staat de ondertitel, en die mag geen gezicht bedekken.
    y += SHOT_HEADROOM / (BASE_ZOOM * zoom)
    return zoom, x, y


def shot_path(group: Group, subjects: list[dict], setting: str):
    """Maakt de camerafunctie voor een groep met shots.

    Opeenvolgende zinnen met hetzelfde shot zijn één stuk: anders zou de
    camera bij elke zin even terugveren terwijl er niets verandert.
    """
    stukken: list[list] = []
    for begin, shot in group.shots:
        doel = shot_target(shot, subjects, setting)
        if stukken and stukken[-1][1] == doel:
            continue
        stukken.append([begin, doel])
    if stukken:
        stukken[0][0] = group.start
    eindes = [b for b, _ in stukken[1:]] + [group.end]

    def duw(i: int, t: float) -> tuple[float, float, float]:
        begin, (z, cx, cy) = stukken[i]
        u = clamp((t - begin) / max(1e-6, eindes[i] - begin))
        return z * (1 + SHOT_PUSH * ease_in_out(u)), cx, cy

    def op(t: float) -> tuple[float, float, float]:
        i = 0
        while i + 1 < len(stukken) and stukken[i + 1][0] <= t:
            i += 1
        nu = duw(i, t)
        if i == 0:
            return nu
        f = ease_in_out(clamp((t - stukken[i][0]) / SHOT_MOVE))
        if f >= 1.0:
            return nu
        was = duw(i - 1, t)
        # Zoom in log-ruimte: van 1 naar 2 voelt dan even snel als van 2 naar 1.
        z = math.exp(math.log(was[0]) * (1 - f) + math.log(nu[0]) * f)
        return z, was[1] + (nu[1] - was[1]) * f, was[2] + (nu[2] - was[2]) * f

    return op


def has_shots(group: Group) -> bool:
    return any(shot and shot.get("size") in SHOT_FILL for _, shot in group.shots)


def camera(move: str, u: float) -> tuple[float, float, float]:
    """Zoom en verschuiving (x, y in -1..1 van de speling) op moment u (0..1)."""
    e = ease_in_out(u)
    if move == "push":
        return 1.0 + 0.10 * e, 0.0, 0.15 - 0.30 * e
    if move == "pull":
        return 1.10 - 0.10 * e, 0.0, -0.10 + 0.20 * e
    if move == "drift_left":
        return 1.04, 0.85 - 1.7 * e, 0.0
    if move == "drift_right":
        return 1.04, -0.85 + 1.7 * e, 0.0
    if move == "rise":
        return 1.05, 0.0, 0.85 - 1.5 * e
    if move == "push_left":
        return 1.0 + 0.08 * e, 0.45 - 0.9 * e, 0.0
    return 1.0, 0.0, 0.0


# ---------------------------------------------------------------------------
#  Sprites
# ---------------------------------------------------------------------------


def glow_sprite(radius: float, color: tuple[int, int, int], core: float = 0.35) -> Image.Image:
    """Een zacht gloeiend bolletje: kern met een waas eromheen."""
    r = max(2, int(math.ceil(radius * 3)))
    size = r * 2 + 1
    sprite = Image.new("RGBA", (size, size), (*color, 0))
    d = ImageDraw.Draw(sprite)
    d.ellipse([r - radius * 2.2, r - radius * 2.2, r + radius * 2.2, r + radius * 2.2],
              fill=(*color, 70))
    sprite = sprite.filter(ImageFilter.GaussianBlur(max(1.0, radius * 0.9)))
    if core > 0:
        d = ImageDraw.Draw(sprite)
        kern = max(0.8, radius * core * 2)
        d.ellipse([r - kern, r - kern, r + kern, r + kern], fill=(*color, 255))
    else:
        # Geen kern: alleen de waas, maar dan voller, als onscherp licht.
        sprite.putalpha(sprite.getchannel("A").point(lambda v: min(255, v * 3)))
    return sprite


def alpha_levels(sprite: Image.Image, levels: int = 8) -> list[Image.Image]:
    """Dezelfde sprite in een paar doorzichtigheden, één keer klaargezet.

    Per beeldje de alfa van elke sprite herberekenen kost meer dan het
    plakken zelf; kiezen uit acht voorgebakken varianten ziet niemand.
    """
    alpha = sprite.getchannel("A")
    uit = []
    for i in range(1, levels + 1):
        kopie = sprite.copy()
        f = i / levels
        kopie.putalpha(alpha.point(lambda v, f=f: int(v * f)))
        uit.append(kopie)
    return uit


def paste_glow(frame: Image.Image, levels: list[Image.Image], x: float, y: float,
               alpha: float) -> None:
    if alpha <= 0.02:
        return
    sprite = levels[min(len(levels) - 1, int(alpha * len(levels)))]
    px, py = int(x - sprite.width / 2), int(y - sprite.height / 2)
    if px >= frame.width or py >= frame.height or px + sprite.width <= 0 or py + sprite.height <= 0:
        return
    if px < 0 or py < 0 or px + sprite.width > frame.width or py + sprite.height > frame.height:
        # alpha_composite met dest weigert alles wat buiten de rand valt
        links, boven = max(0, -px), max(0, -py)
        rechts = min(sprite.width, frame.width - px)
        onder = min(sprite.height, frame.height - py)
        sprite = sprite.crop((links, boven, rechts, onder))
        px, py = px + links, py + boven
    frame.alpha_composite(sprite, (px, py))


# ---------------------------------------------------------------------------
#  Sfeer: deeltjes en weer
# ---------------------------------------------------------------------------


class Ambience:
    """Wat er zweeft, valt of drijft. Puur een functie van de tijd.

    Elk deeltje heeft een vaste startplek en een eigen ritme; waar het op
    moment t is volgt daaruit. Zo maakt het niet uit welk proces welk stuk
    van de video tekent: hetzelfde moment levert overal hetzelfde beeld op.
    """

    def __init__(self, size: tuple[int, int], time_of_day: str, weather: str | None,
                 horizon: float, seed: int) -> None:
        self.w, self.h = size
        self.time = time_of_day
        self.weather = weather
        self.horizon = horizon
        rng = random.Random(seed * 31 + 5)
        schaal = min(self.w, self.h) / 1080

        self.motes: list[tuple] = []
        self.mote_sprites: list[Image.Image] = []
        self.mote_kind = None
        if time_of_day in NIGHTS:
            self.mote_kind = "firefly"
            kleur, aantal, straal = (255, 226, 130), 14, 5.0
        elif time_of_day in GOLDEN:
            # Stof in laag licht: grote, zachte vlekjes zoals een lens die
            # niet scherpstelt, geen stipjes die voor sterren door kunnen gaan.
            self.mote_kind = "dust"
            kleur, aantal, straal = (255, 214, 168), 22, 7.0
        elif time_of_day == "underworld":
            self.mote_kind = "ember"
            kleur, aantal, straal = (255, 126, 64), 30, 2.2
        elif time_of_day in ("day", "overcast", "winter"):
            self.mote_kind = "dust"
            kleur, aantal, straal = (246, 244, 236), 14, 6.0
        else:
            aantal = 0
        if aantal:
            kern = 0.0 if self.mote_kind == "dust" else 0.35
            self.mote_sprites = alpha_levels(glow_sprite(straal * schaal, kleur, kern))
            for _ in range(aantal):
                self.motes.append((
                    rng.uniform(0, 1), rng.uniform(0, 1),     # startplek
                    rng.uniform(0.6, 1.4),                     # snelheid
                    rng.uniform(0, math.tau),                  # fase
                    rng.uniform(0.5, 1.0),                     # helderheid
                ))

        # Sterren die twinkelen. Ze hangen aan de lucht-laag, dus ze schuiven
        # mee met de lucht en niet los eroverheen.
        self.stars: list[tuple] = []
        if time_of_day in NIGHTS:
            self.star_sprites = alpha_levels(glow_sprite(1.6 * schaal, (255, 250, 232), 0.45))
            for _ in range(22):
                self.stars.append((rng.uniform(0.03, 0.97), (rng.random() ** 1.6) * horizon * 0.8,
                                   rng.uniform(1.2, 3.2), rng.uniform(0, math.tau)))

        self.flakes: list[tuple] = []
        if weather == "snow" or (time_of_day == "winter" and weather is None):
            self.flake_near = alpha_levels(glow_sprite(3.0 * schaal, (246, 250, 255), 0.5))
            self.flake_far = alpha_levels(glow_sprite(1.4 * schaal, (238, 244, 255), 0.6))
            dicht = 110 if weather == "snow" else 40
            for _ in range(dicht):
                ver = rng.random() < 0.75
                self.flakes.append((rng.uniform(0, 1), rng.uniform(0, 1), ver,
                                    rng.uniform(0.6, 1.2), rng.uniform(0, math.tau)))

        self.drops: list[tuple] = []
        if weather == "rain" or time_of_day == "storm":
            dicht = 200 if weather == "rain" else 90
            for _ in range(dicht):
                self.drops.append((rng.uniform(0, 1.2), rng.uniform(0, 1),
                                   rng.uniform(0.8, 1.25), rng.randint(40, 110)))

        self.mist: Image.Image | None = None
        if weather == "mist":
            self.mist = self._mist_strip(seed)

    def _mist_strip(self, seed: int) -> Image.Image:
        """Een nevelband twee keer zo breed als het beeld, naadloos te herhalen."""
        _, nevel = scene_colors(self.time)
        breed = self.w * 2
        strook = Image.new("RGBA", (breed, self.h), (*nevel, 0))
        d = ImageDraw.Draw(strook)
        rng = random.Random(seed + 99)
        y0 = (self.horizon + 0.08) * self.h
        for _ in range(9):
            x = rng.uniform(0, breed)
            yy = y0 + rng.uniform(-0.06, 0.07) * self.h
            rx = rng.uniform(0.35, 0.7) * self.w
            ry = rng.uniform(0.02, 0.05) * self.h
            a = rng.randint(50, 95)
            for dx in (-breed, 0, breed):           # om de naad heen tekenen
                d.ellipse([x + dx - rx, yy - ry, x + dx + rx, yy + ry], fill=(*nevel, a))
        return strook.filter(ImageFilter.GaussianBlur(self.h * 0.03))

    # -- per beeldje --------------------------------------------------------

    def draw_stars(self, frame: Image.Image, t: float, to_screen) -> None:
        for x, y, snelheid, fase in self.stars:
            sx, sy = to_screen(x, y)
            twinkel = 0.5 + 0.5 * math.sin(t * snelheid + fase)
            paste_glow(frame, self.star_sprites, sx, sy, 0.25 + 0.75 * twinkel ** 2)

    def draw_mist(self, frame: Image.Image, t: float) -> None:
        if self.mist is None:
            return
        verschuif = int((t * self.w * 0.025) % self.w)
        frame.alpha_composite(self.mist.crop((verschuif, 0, verschuif + self.w, self.h)))

    def draw_motes(self, frame: Image.Image, t: float) -> None:
        if not self.motes:
            return
        w, h = self.w, self.h
        for x0, y0, snelheid, fase, helder in self.motes:
            if self.mote_kind == "firefly":
                # Dwalen in de onderste helft, en af en toe uit- en aangaan.
                x = (x0 + 0.03 * math.sin(t * 0.5 * snelheid + fase)
                     + 0.012 * math.sin(t * 1.7 + fase * 2)) % 1.0
                y = 0.55 + 0.38 * y0 + 0.025 * math.sin(t * 0.7 * snelheid + fase * 1.3)
                puls = 0.5 + 0.5 * math.sin(t * 1.6 * snelheid + fase)
                alpha = min(1.0, 0.15 + helder * puls ** 1.5)
            elif self.mote_kind == "ember":
                # Stijgen op, wiebelend, en doven naar boven toe.
                y = (y0 - t * 0.045 * snelheid) % 1.0
                x = (x0 + 0.02 * math.sin(t * 1.3 * snelheid + fase)) % 1.0
                flakker = 0.7 + 0.3 * math.sin(t * 9 * snelheid + fase)
                alpha = helder * flakker * clamp(y * 1.6)
            else:
                # Stof: drijft traag schuin omhoog door het licht.
                y = (y0 - t * 0.012 * snelheid) % 1.0
                x = (x0 + t * 0.006 * snelheid + 0.01 * math.sin(t * 0.8 + fase)) % 1.0
                alpha = helder * (0.40 + 0.30 * math.sin(t * 1.1 * snelheid + fase))
            paste_glow(frame, self.mote_sprites, x * w, y * h, alpha)

    def draw_weather(self, frame: Image.Image, t: float) -> None:
        w, h = self.w, self.h
        for x0, y0, ver, snelheid, fase in self.flakes:
            val = (0.035 if ver else 0.075) * snelheid
            y = (y0 + t * val) % 1.0
            x = (x0 + 0.018 * math.sin(t * 0.9 * snelheid + fase) + t * 0.004) % 1.0
            sprites = self.flake_far if ver else self.flake_near
            paste_glow(frame, sprites, x * w, y * h, 0.75 if ver else 0.9)

        if self.drops:
            d = ImageDraw.Draw(frame, "RGBA")
            lengte = h * 0.032
            for x0, y0, snelheid, alpha in self.drops:
                y = ((y0 + t * 1.15 * snelheid) % 1.0) * h
                x = ((x0 - t * 0.28 * snelheid) % 1.2 - 0.1) * w
                d.line([(x, y), (x - lengte * 0.25, y + lengte)],
                       fill=(205, 218, 236, alpha), width=max(1, w // 900))


# ---------------------------------------------------------------------------
#  Tekst
# ---------------------------------------------------------------------------


def word_times(text: str, start: float, end: float) -> list[tuple[str, float, float]]:
    """Wanneer elk woord in een stukje ondertitel uitgesproken wordt.

    Naar rato van de lengte van het woord, net als de stukjes zelf: een
    lang woord duurt langer. Elk woord krijgt er een paar tekens bij voor
    de adem ertussen, anders vliegen korte woorden voorbij.
    """
    woorden = text.split()
    if not woorden:
        return []
    gewichten = [len(w) + 2 for w in woorden]
    totaal = sum(gewichten)
    uit, t = [], start
    for woord, g in zip(woorden, gewichten):
        duur = (end - start) * g / totaal
        uit.append((woord, t, t + duur))
        t += duur
    return uit


def wrap_words(d: ImageDraw.ImageDraw, woorden: list[str], font, max_breedte: float) -> list[list[int]]:
    """Verdeelt woorden (als indexen) over regels die binnen de breedte passen."""
    regels: list[list[int]] = [[]]
    for i, woord in enumerate(woorden):
        kandidaat = " ".join(woorden[j] for j in regels[-1] + [i])
        if regels[-1] and d.textlength(kandidaat, font=font) > max_breedte:
            regels.append([i])
        else:
            regels[-1].append(i)
    return regels


def balance_lines(d: ImageDraw.ImageDraw, woorden: list[str], regels: list[list[int]],
                  font) -> list[list[int]]:
    """Twee regels even lang maken: 'She played one night / under the' leest
    als een fout, 'She played one / night under the' als een zin."""
    if len(regels) != 2 or len(woorden) < 3:
        return regels
    beste, beste_breedte = regels, float("inf")
    for k in range(1, len(woorden)):
        links = d.textlength(" ".join(woorden[:k]), font=font)
        rechts = d.textlength(" ".join(woorden[k:]), font=font)
        if max(links, rechts) < beste_breedte:
            beste_breedte = max(links, rechts)
            beste = [list(range(k)), list(range(k, len(woorden)))]
    return beste


def spoken_index(tijden: list[tuple[str, float, float]], t: float) -> int:
    """Welk woord er nu klinkt: het laatste dat al begonnen is.

    In een adempauze blijft het vorige woord oplichten tot het volgende
    begint; voor het eerste woord is er nog niets (-1).
    """
    actief = -1
    for i, (_, begin, _) in enumerate(tijden):
        if begin <= t:
            actief = i
        else:
            break
    return actief


def draw_kinetic_caption(frame: Image.Image, text: str, start: float, end: float,
                         t: float, y_frac: float = 0.61,
                         words: list[tuple[str, float, float]] | None = None,
                         size: float = 0.074) -> None:
    """Ondertitel in Shorts-stijl: de regel springt op, het woord licht op.

    Groot, vet, wit met een dikke donkere rand: leesbaar op een telefoon in
    de zon. Het woord dat nu gesproken wordt kleurt goud, zodat het oog de
    stem kan volgen, ook als het geluid uit staat. Met `words` licht het op
    precies wanneer de stem het zegt; zonder wordt dat geschat. `size` is de
    letterhoogte als deel van de beeldbreedte.
    """
    w, h = frame.size
    if words and len(words) == len(text.split()):
        tijden = list(words)
    else:
        tijden = word_times(text, start, end)
    woorden = [x[0] for x in tijden]
    nu = max(0, spoken_index(tijden, t))

    pop = ease_out_back((t - start) / 0.18)
    alpha = clamp((t - start) / 0.08)
    if alpha <= 0:
        return

    basis = int(w * size)
    meet = ImageDraw.Draw(frame)
    font = load_font(basis, "IBMPlexSans", 700)
    regels = wrap_words(meet, woorden, font, w * 0.84)
    while len(regels) > 2 and basis > 24:
        basis = int(basis * 0.9)
        font = load_font(basis, "IBMPlexSans", 700)
        regels = wrap_words(meet, woorden, font, w * 0.84)
    regels = balance_lines(meet, woorden, regels, font)

    grootte = max(10, int(basis * (0.82 + 0.18 * pop)))
    font = load_font(grootte, "IBMPlexSans", 700)
    rand = max(3, grootte // 9)
    spatie = meet.textlength(" ", font=font)
    regelhoogte = grootte * 1.16

    d = ImageDraw.Draw(frame, "RGBA")
    y0 = h * y_frac - (len(regels) - 1) * regelhoogte / 2
    a = int(255 * alpha)
    for r, regel in enumerate(regels):
        breedtes = [meet.textlength(woorden[i], font=font) for i in regel]
        totaal = sum(breedtes) + spatie * (len(regel) - 1)
        x = w / 2 - totaal / 2
        y = y0 + r * regelhoogte
        for i, breedte in zip(regel, breedtes):
            actief = i == nu
            gezegd = i < nu
            if actief:
                kleur = (*HIGHLIGHT, a)
            elif gezegd:
                kleur = (255, 255, 255, a)
            else:
                kleur = (255, 255, 255, int(a * 0.82))
            schaduw = max(2, grootte // 14)
            d.text((x, y + schaduw), woorden[i], font=font, anchor="lm",
                   fill=(0, 0, 0, int(a * 0.45)), stroke_width=rand,
                   stroke_fill=(0, 0, 0, int(a * 0.45)))
            d.text((x, y), woorden[i], font=font, anchor="lm", fill=kleur,
                   stroke_width=rand, stroke_fill=(8, 8, 14, a))
            x += breedte + spatie


@lru_cache(maxsize=16)
def _backdrop_mask(breedte: int, hoogte: int, rand_x: int, rand_y: int) -> Image.Image:
    """Een afgeronde vlek ter grootte van de tekst, met een zachte rand eromheen."""
    masker = Image.new("L", (breedte, hoogte), 0)
    binnen = [rand_x, rand_y, breedte - rand_x, hoogte - rand_y]
    ImageDraw.Draw(masker).rounded_rectangle(binnen, radius=max(1, (hoogte - 2 * rand_y) // 2),
                                             fill=255)
    return masker.filter(ImageFilter.GaussianBlur(rand_y * 0.5))


def text_backdrop(frame: Image.Image, box: tuple[float, float, float, float], f: float) -> None:
    """Een zachte donkere waas achter tekst, alleen als de ondergrond licht is.

    `box` is waar de tekst staat; de waas loopt daar zacht buiten uit. Witte
    letters op een sneeuwvlakte of een bleke lucht zijn anders onleesbaar
    (de titel van de Baychimo-test). Op een donker beeld blijft hij weg.
    """
    w, h = frame.size
    if f <= 0:
        return
    tx0, ty0, tx1, ty1 = (max(0, int(box[0])), max(0, int(box[1])),
                          min(w, int(box[2])), min(h, int(box[3])))
    if tx1 - tx0 < 8 or ty1 - ty0 < 8:
        return
    stuk = frame.crop((tx0, ty0, tx1, ty1)).convert("L").resize((24, 6))
    licht = ImageStat.Stat(stuk).mean[0] / 255
    sterkte = clamp((licht - 0.22) / 0.45) * 0.72 * clamp(f)
    if sterkte < 0.02:
        return
    rand_y = max(12, int((ty1 - ty0) * 0.55))
    rand_x = int(rand_y * 1.2)
    x0, y0 = tx0 - rand_x, ty0 - rand_y
    masker = _backdrop_mask(tx1 - tx0 + 2 * rand_x, ty1 - ty0 + 2 * rand_y, rand_x, rand_y)
    masker = masker.point(lambda v: int(v * sterkte))
    laag = Image.new("RGBA", masker.size, (4, 6, 12, 0))
    laag.putalpha(masker)
    # Deels buiten beeld mag: dan valt dat stuk gewoon weg.
    frame.alpha_composite(laag.crop((max(0, -x0), max(0, -y0), masker.width, masker.height)),
                          (max(0, x0), max(0, y0)))


def draw_animated_title(frame: Image.Image, title: str, subtitle: str, t: float) -> None:
    """De titel bouwt zich letter voor letter op, daarna groeit de lijn eronder."""
    w, h = frame.size
    d = ImageDraw.Draw(frame, "RGBA")

    grootte = int(min(h, w * 1.6) * 0.088 * (0.72 if h > w else 1.0))
    font = load_font(grootte, "Cinzel", 600)
    letters = " ".join(title.upper()) if len(title) <= 22 else title.upper()
    while grootte > 22 and d.textlength(letters, font=font) > w * 0.84:
        grootte = int(grootte * 0.94)
        font = load_font(grootte, "Cinzel", 600)

    y = h * (0.44 if subtitle else 0.48)
    breedte = d.textlength(letters, font=font)
    x = w / 2 - breedte / 2
    # Eerst de waas, dan pas de letters erop.
    onder = y + grootte * (1.85 if subtitle else 1.05)
    text_backdrop(frame, (x - grootte * 0.3, y - grootte * 0.6, x + breedte + grootte * 0.3,
                          onder), ease_out(t / 0.6))
    d = ImageDraw.Draw(frame, "RGBA")
    rand = max(1, grootte // 45)
    zichtbaar = [ch for ch in letters if ch != " "]
    vertraging = min(0.06, 1.1 / max(1, len(zichtbaar)))
    n = 0
    for index, ch in enumerate(letters):
        if ch == " ":
            continue
        f = ease_out((t - 0.15 - n * vertraging) / 0.55)
        n += 1
        if f <= 0:
            continue
        lx = x + d.textlength(letters[:index], font=font)
        dy = (1 - f) * grootte * 0.35
        a = int(255 * f)
        d.text((lx, y + dy + 3), ch, font=font, anchor="lm", fill=(0, 0, 0, int(a * 0.45)))
        d.text((lx, y + dy), ch, font=font, anchor="lm", fill=(242, 236, 222, a),
               stroke_width=rand, stroke_fill=(0, 0, 0, int(a * 0.55)))

    lijn = ease_in_out((t - 0.15 - n * vertraging) / 0.8)
    if lijn > 0:
        ly = y + grootte * 0.95
        half = w * 0.16 * lijn
        d.line([(w / 2 - half, ly), (w / 2 + half, ly)], fill=(214, 198, 160, int(200 * lijn)), width=2)
        if subtitle:
            sf = ease_out((t - 0.45 - n * vertraging) / 0.7)
            if sf > 0:
                sub = load_font(int(grootte * 0.42), "EBGaramond-Italic", 400)
                d.text((w / 2, ly + grootte * 0.62 + (1 - sf) * 10), subtitle, font=sub,
                       anchor="mm", fill=(226, 218, 200, int(235 * sf)),
                       stroke_width=1, stroke_fill=(0, 0, 0, int(140 * sf)))


def draw_place_caption(frame: Image.Image, text: str, t: float) -> None:
    """Een plaatsnaam schuift zacht omhoog in beeld en verdwijnt weer."""
    w, h = frame.size
    f = ease_out((t - 0.4) / 0.9) * (1 - ease_in_out((t - 4.2) / 0.9))
    if f <= 0.01:
        return
    d = ImageDraw.Draw(frame, "RGBA")
    staand = h > w
    font = load_font(int(min(h * 0.040, w * 0.058)), "EBGaramond-Italic", 400)
    y = h * (0.22 if staand else 0.88) + (1 - f) * h * 0.012
    a = int(230 * f)
    breedte_tekst = d.textlength(text, font=font)
    text_backdrop(frame, (w / 2 - breedte_tekst * 0.55, y - font.size * 0.6,
                          w / 2 + breedte_tekst * 0.55, y + font.size * 0.9), f)
    d = ImageDraw.Draw(frame, "RGBA")
    d.text((w / 2, y + 2), text, font=font, anchor="mm", fill=(0, 0, 0, int(a * 0.55)))
    d.text((w / 2, y), text, font=font, anchor="mm", fill=(232, 224, 206, a))
    breedte = d.textlength(text, font=font) * 0.5 * f
    ly = y + font.size * 0.75
    d.line([(w / 2 - breedte, ly), (w / 2 + breedte, ly)], fill=(214, 198, 160, int(a * 0.6)), width=1)


# ---------------------------------------------------------------------------
#  Een beeld klaarzetten en tekenen
# ---------------------------------------------------------------------------


def vignette_overlay(size: tuple[int, int], sterkte: float) -> Image.Image:
    w, h = size
    masker = Image.new("L", (w, h), 0)
    ImageDraw.Draw(masker).ellipse([-w * 0.28, -h * 0.30, w * 1.28, h * 1.30], fill=255)
    masker = masker.filter(ImageFilter.GaussianBlur(min(w, h) * 0.10))
    laag = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    laag.putalpha(masker.point(lambda v: int((255 - v) * sterkte)))
    return laag


def grain_tiles(size: tuple[int, int], count: int = 4, strength: int = 6,
                seed: int = 0) -> list[Image.Image]:
    """Een paar korrelbeelden om af te wisselen: geeft het geheel film.

    Vlakke digitale kleurverlopen gaan bij YouTube-compressie in banden
    staan; een vleug korrel breekt die banden en maakt het beeld warmer.

    Bewust heel zacht. Korrel die elk beeldje anders is, is voor een
    encoder pure informatie: bij sterkte 14 werd een Short veertig keer zo
    groot. Bij 6 is het verschil met helemaal geen korrel een factor twee.
    """
    w, h = size
    tegels = []
    import numpy as np

    for i in range(count):
        # Met een vaste seed: elk werkproces moet dezelfde korrel tekenen,
        # anders flikkert het beeld op de naad tussen twee stukken.
        rng = np.random.default_rng(seed * 1009 + i)
        ruis = Image.fromarray(rng.normal(128, 64, (h, w)).clip(0, 255).astype(np.uint8), "L")
        laag = Image.merge("RGBA", (ruis, ruis, ruis, Image.new("L", (w, h), strength)))
        tegels.append(laag)
    return tegels


class ClipFrames:
    """Een bewegend openingsbeeld: de beeldjes van een filmpje, op tijd.

    De beeldjes staan al op het formaat en tempo van de video klaar (zie
    render/animate.py). Is het filmpje korter dan het beeld in beeld is, dan
    blijft het laatste beeldje staan en duwt de camera rustig verder.
    """

    def __init__(self, folder: Path, size: tuple[int, int], fps: int) -> None:
        self.paths = sorted(Path(folder).glob("*.jpg"))
        self.size = size
        self.fps = max(1, int(fps))
        self._last: Image.Image | None = None

    @property
    def seconds(self) -> float:
        return len(self.paths) / self.fps

    def _open(self, path: Path) -> Image.Image:
        with Image.open(path) as beeld:
            beeld = beeld.convert("RGB")
            if beeld.size != self.size:
                beeld = beeld.resize(self.size, Image.LANCZOS)
            return beeld

    def at(self, lokaal: float) -> Image.Image | None:
        """Het beeldje op `lokaal` seconden na het begin, of None zonder beeldjes."""
        if not self.paths:
            return None
        from ..render.animate import HOLD_MAX, HOLD_PUSH

        index = int(max(0.0, lokaal) * self.fps + 1e-6)
        if index < len(self.paths):
            return self._open(self.paths[index]).convert("RGBA")
        if self._last is None:
            self._last = self._open(self.paths[-1])
        zoom = 1 + min(HOLD_MAX, HOLD_PUSH * (lokaal - self.seconds))
        w, h = self.size
        vw, vh = w / zoom, h / zoom
        box = ((w - vw) / 2, (h - vh) / 2, (w + vw) / 2, (h + vh) / 2)
        return self._last.resize(self.size, Image.BILINEAR, box=box).convert("RGBA")


class Look:
    """Alles wat één beeld nodig heeft om te bewegen, één keer klaargezet."""

    def __init__(self, group: Group, size: tuple[int, int], seed: int) -> None:
        self.group = group
        self.size = size
        w, h = size
        groot = (int(w * MARGIN), int(h * MARGIN))
        visual = group.visual

        self.shot_cam = None
        if visual.get("kind") == "story" and has_shots(group) and not visual.get("image"):
            subjects = visual.get("subjects", [])[:6]
            self.shot_cam = shot_path(group, subjects, visual.get("setting", "hills"))
            # Inzoomen op een laag van gewone grootte geeft een wazig figuur.
            # Daarom wordt hij groter getekend, tot de diepste zoom van de
            # groep weer scherp is (met een plafond voor het geheugen).
            diepst = max(shot_target(shot, subjects, visual.get("setting", "hills"))[0]
                         for _, shot in group.shots)
            factor = min(2.0, max(1.0, diepst * BASE_ZOOM / MARGIN))
            groot = (int(groot[0] * factor), int(groot[1] * factor))

        if visual.get("kind") == "story":
            lagen = story_layers(visual, groot, seed=seed + group.first)
            # De lucht is dekkend en kan als RGB; de andere twee worden
            # voorvermenigvuldigd bewaard. Zo schaalt Pillow ze zonder ze
            # elk beeldje eerst om te rekenen, en dat scheelt de helft.
            self.layers = {"back": lagen["back"].convert("RGB"),
                           "mid": lagen["mid"].convert("RGBa"),
                           "front": lagen["front"].convert("RGBa")}
            self.ambience = Ambience(size, lagen["time"], lagen["weather"],
                                     lagen["horizon"], seed + group.first)
            self.vignette = vignette_overlay(size, lagen["vignette"])
        else:
            # Leervideo's en alles zonder lagen: één laag, wel een camera.
            beeld = render_frame(visual, groot, seed=seed + group.first).convert("RGB")
            self.layers = {"front": beeld}
            self.ambience = None
            self.vignette = None

        self.title = (visual.get("title") or {}).get("text")
        self.subtitle = (visual.get("subtitle") or {}).get("text", "")
        self.place = visual.get("caption")

        # Een bewegend openingsbeeld speelt af in plaats van de camera.
        klip = visual.get("clip") or {}
        self.clip = (ClipFrames(Path(klip["frames"]), size, int(klip.get("fps", 30)))
                     if klip.get("frames") else None)

    def _view(self, layer: str, zoom: float, px: float, py: float) -> tuple[float, float, float, float]:
        """Welk stuk van een laag in beeld is: links, boven, breedte, hoogte."""
        lw, lh = self.layers[layer].size
        pan_f, zoom_f = PARALLAX.get(layer, (1.0, 1.0)) if len(self.layers) > 1 else (1.0, 1.0)
        z = BASE_ZOOM * (1 + (zoom - 1) * zoom_f)
        vw, vh = lw / z, lh / z
        cx = lw / 2 + px * pan_f * (lw - vw) / 2
        cy = lh / 2 + py * pan_f * (lh - vh) / 2
        return cx - vw / 2, cy - vh / 2, vw, vh

    def _shot_view(self, layer: str, zoom: float, cx: float, cy: float) -> tuple[float, float, float, float]:
        """Als `_view`, maar met een middelpunt in plaats van een verschuiving."""
        lw, lh = self.layers[layer].size
        pan_f, zoom_f = SHOT_PARALLAX.get(layer, (1.0, 1.0))
        z = BASE_ZOOM * (1 + (zoom - 1) * zoom_f)
        vw, vh = lw / z, lh / z
        mx = (0.5 + (cx - 0.5) * pan_f) * lw
        my = (0.5 + (cy - 0.5) * pan_f) * lh
        # Nooit buiten de laag: dan schuift het figuur liever uit het midden.
        mx = min(max(mx, vw / 2), lw - vw / 2)
        my = min(max(my, vh / 2), lh - vh / 2)
        return mx - vw / 2, my - vh / 2, vw, vh

    def view_at(self, layer: str, cam: tuple[str, float, float, float]):
        soort, zoom, a, b = cam
        if soort == "shot":
            return self._shot_view(layer, zoom, a, b)
        return self._view(layer, zoom, a, b)

    def camera_at(self, t: float) -> tuple[str, float, float, float]:
        if self.shot_cam is not None:
            return ("shot", *self.shot_cam(t))
        g = self.group
        u = (t - g.start) / max(1e-6, g.end - g.start)
        return ("move", *camera(g.move, u))

    def _project(self, layer: str, zoom: float, px: float, py: float,
                 soort: str = "move") -> Image.Image:
        x, y, vw, vh = self.view_at(layer, (soort, zoom, px, py))
        # resize met een box rekent met subpixels, dus de camera glijdt in
        # plaats van per hele pixel te verspringen, en het is twee keer zo
        # snel als een affine transform.
        uit = self.layers[layer].resize(self.size, Image.BILINEAR, box=(x, y, x + vw, y + vh))
        return uit.convert("RGBA")

    def frame(self, t: float) -> Image.Image:
        g = self.group
        lokaal = t - g.start
        soort, zoom, px, py = self.camera_at(t)
        filmpje = self.clip.at(lokaal) if self.clip is not None else None

        if filmpje is not None:
            # Zoals bij een schilderij: alleen het weer komt eroverheen, de
            # rest van de sfeer zou achter het beeld vallen.
            beeld = filmpje
            if self.ambience:
                self.ambience.draw_weather(beeld, t)
        elif "back" in self.layers:
            beeld = self._project("back", zoom, px, py, soort)
            if self.ambience and self.ambience.stars:
                x, y, vw, vh = self.view_at("back", (soort, zoom, px, py))
                lw, lh = self.layers["back"].size
                w, h = self.size

                def naar_scherm(fx: float, fy: float) -> tuple[float, float]:
                    return (fx * lw - x) * w / vw, (fy * lh - y) * h / vh

                self.ambience.draw_stars(beeld, t, naar_scherm)
            beeld.alpha_composite(self._project("mid", zoom, px, py, soort))
            if self.ambience:
                self.ambience.draw_mist(beeld, t)
                self.ambience.draw_motes(beeld, t)
            beeld.alpha_composite(self._project("front", zoom, px, py, soort))
            if self.ambience:
                self.ambience.draw_weather(beeld, t)
        else:
            beeld = self._project("front", zoom, px, py, soort)

        if self.vignette is not None:
            beeld.alpha_composite(self.vignette)
        if self.title:
            draw_animated_title(beeld, self.title, self.subtitle, lokaal)
        elif self.place:
            draw_place_caption(beeld, str(self.place), lokaal)
        return beeld


# ---------------------------------------------------------------------------
#  De hele video
# ---------------------------------------------------------------------------


@dataclass
class Plan:
    """Alles wat een werkproces nodig heeft; klein genoeg om door te geven."""

    size: tuple[int, int]
    fps: int
    seed: int
    windows: list[Window]
    groups: list[Group]
    scene_group: list[int]
    # (begin, eind, tekst, woordtijden of None)
    captions: list[tuple[float, float, str, list | None]]
    caption_y: float
    grain: bool
    encoder: list[str]
    # Letterhoogte van de ondertitels als deel van de beeldbreedte.
    caption_size: float = 0.074

    @property
    def total(self) -> float:
        return self.windows[-1].end if self.windows else 0.0

    @property
    def frame_count(self) -> int:
        return max(1, int(round(self.total * self.fps)))


class Renderer:
    """Tekent elk willekeurig moment van de video. Eén per werkproces."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self._looks: dict[int, Look] = {}
        self._grain = grain_tiles(plan.size, seed=plan.seed) if plan.grain else []

    def look(self, index: int) -> Look:
        if index not in self._looks:
            # Een proces tekent een aaneengesloten stuk; wat achter ons ligt
            # komt niet meer terug en hoeft geen geheugen meer te houden.
            for oud in [k for k in self._looks if k < index - 1]:
                del self._looks[oud]
            self._looks[index] = Look(self.plan.groups[index], self.plan.size, self.plan.seed)
        return self._looks[index]

    def window_at(self, t: float) -> Window:
        vensters = self.plan.windows
        lo, hi = 0, len(vensters) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if vensters[mid].end <= t:
                lo = mid + 1
            else:
                hi = mid
        return vensters[lo]

    def frame(self, index: int) -> Image.Image:
        plan = self.plan
        t = index / plan.fps
        venster = self.window_at(t)
        groep = plan.scene_group[venster.scene]

        if venster.kind == "xfade" and venster.scene + 1 < len(plan.scene_group) \
                and plan.scene_group[venster.scene + 1] != groep:
            volgende = plan.scene_group[venster.scene + 1]
            f = ease_in_out((t - venster.start) / max(1e-6, venster.end - venster.start))
            a = self.look(groep).frame(t).convert("RGB")
            b = self.look(volgende).frame(t).convert("RGB")
            beeld = Image.blend(a, b, f).convert("RGBA")
        else:
            beeld = self.look(groep).frame(t)

        for start, end, tekst, woorden in plan.captions:
            if start <= t < end:
                draw_kinetic_caption(beeld, tekst, start, end, t, plan.caption_y, woorden,
                                     size=plan.caption_size)
                break

        if self._grain:
            beeld.alpha_composite(self._grain[index % len(self._grain)])
        return beeld.convert("RGB")


def build_plan(cfg: Config, timeline, seed: int = 0) -> Plan:
    from .assemble import _encoder_args, caption_plan

    fade = float(cfg.video.get("crossfade_seconds", 0.6))
    windows = windows_for(list(timeline.holds), fade)
    visuals = [scene.visual for scene in timeline.scenes]
    groups = group_scenes(visuals, windows, seed=seed)

    scene_group = [0] * len(visuals)
    for groep in groups:
        for i in range(groep.first, groep.last + 1):
            scene_group[i] = groep.index

    captions: list[tuple[float, float, str, list | None]] = []
    if cfg.video.get("captions"):
        for chunks in caption_plan(cfg, timeline):
            captions += [(c.start, c.end, c.text, c.words) for c in chunks]

    return Plan(
        size=cfg.resolution, fps=cfg.fps, seed=seed, windows=windows,
        groups=groups, scene_group=scene_group, captions=captions,
        caption_y=float(cfg.video.get("caption_y", 0.61)),
        grain=bool(cfg.video.get("grain", True)),
        encoder=_encoder_args(cfg),
        caption_size=float(cfg.video.get("caption_size", 0.074)),
    )


_RENDERER: Renderer | None = None


def _init_worker(plan: Plan) -> None:
    global _RENDERER
    _RENDERER = Renderer(plan)


def _render_range(job: tuple[int, int, str]) -> str:
    """Tekent beeldje `begin` tot `eind` en codeert ze naar één bestand."""
    begin, eind, doel = job
    renderer = _RENDERER
    plan = renderer.plan
    w, h = plan.size
    opdracht = [ffmpeg_bin(), "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s", f"{w}x{h}", "-r", str(plan.fps), "-i", "-",
                "-frames:v", str(eind - begin), *plan.encoder, doel]
    proces = subprocess.Popen(opdracht, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for index in range(begin, eind):
            proces.stdin.write(renderer.frame(index).tobytes())
    finally:
        proces.stdin.close()
        fout = proces.stderr.read().decode("utf-8", "replace")
        proces.wait()
    if proces.returncode != 0:
        raise RuntimeError(f"ffmpeg mislukt:\n{fout[-2000:]}")
    return doel


def split_frames(total: int, parts: int) -> list[tuple[int, int]]:
    parts = max(1, min(parts, total))
    grenzen = [round(i * total / parts) for i in range(parts + 1)]
    return [(grenzen[i], grenzen[i + 1]) for i in range(parts) if grenzen[i + 1] > grenzen[i]]


def build_motion_video(
    cfg: Config,
    timeline,
    audio_path: Path,
    out_path: Path,
    workdir: Path,
    seed: int = 0,
    progress: Progress = _noop,
    workers: int | None = None,
) -> Path:
    """Tekent de video beeldje voor beeldje en legt het geluid eronder."""
    from .assemble import _run_ffmpeg, mux_audio

    plan = build_plan(cfg, timeline, seed=seed)
    deel_dir = workdir / "segments"
    if deel_dir.exists():
        shutil.rmtree(deel_dir)
    deel_dir.mkdir(parents=True)

    workers = workers or max(1, min(6, (os.cpu_count() or 2)))
    # Meer stukken dan processen, zodat een stuk met veel regen of een
    # titel niet in zijn eentje de rest laat wachten.
    stukken = split_frames(plan.frame_count, workers * 3)
    jobs = [(b, e, str(deel_dir / f"{n:04d}.mp4")) for n, (b, e) in enumerate(stukken)]

    klaar = 0

    def gedaan() -> None:
        nonlocal klaar
        klaar += 1
        progress("beweging tekenen", 0.72 + 0.24 * klaar / len(jobs))

    try:
        if workers == 1:
            raise BrokenProcessPool("één proces gevraagd")
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                 initargs=(plan,)) as pool:
            for _ in pool.map(_render_range, jobs):
                gedaan()
    except (BrokenProcessPool, OSError, PermissionError):
        # Sommige omgevingen staan geen extra processen toe. Dan gewoon
        # achter elkaar: trager, maar het resultaat is hetzelfde.
        klaar = 0
        _init_worker(plan)
        for job in jobs:
            _render_range(job)
            gedaan()

    lijst = deel_dir / "delen.txt"
    lijst.write_text("".join(f"file '{Path(j[2]).name}'\n" for j in jobs), encoding="utf-8")
    beeldspoor = deel_dir / "beeld.mp4"
    _run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lijst), "-c", "copy", str(beeldspoor)])

    progress("geluid eronder", 0.97)
    mux_audio(cfg, beeldspoor, audio_path, out_path)
    shutil.rmtree(deel_dir, ignore_errors=True)
    progress("klaar", 1.0)
    return out_path


def preview_frames(cfg: Config, timeline, times: list[float], seed: int = 0) -> list[Image.Image]:
    """Losse beeldjes op gekozen momenten, om te bekijken zonder te coderen."""
    plan = build_plan(cfg, timeline, seed=seed)
    renderer = Renderer(plan)
    return [renderer.frame(min(plan.frame_count - 1, int(t * plan.fps))) for t in times]
