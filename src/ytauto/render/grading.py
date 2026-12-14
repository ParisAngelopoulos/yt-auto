"""Geschilderde beelden bijwerken voordat er iets gerenderd wordt.

Twee dingen gaan bij FLUX regelmatig mis:

  - Het tekent zwarte balken boven en onder het beeld, alsof het een
    filmstill is. Schuift de camera dan over het beeld, dan komt er een
    zwarte streep in beeld (in de Baychimo-test acht seconden lang).
  - De belichting springt. Een sneeuwvlakte op klaarlichte dag (0.74)
    gevolgd door een donkere hut (0.24) is hard voor het oog, en de
    flitscontrole keurde daarom een complete video af nadat hij al een half
    uur gerenderd was.

Daarom gaan de balken eraf en wordt elk beeld zo belicht dat het binnen een
vaste band blijft en nooit te ver van het vorige beeld afstaat. Een lichte
gamma-correctie: wit blijft wit en zwart blijft zwart, alleen de middentonen
schuiven. Het resultaat komt als kopie in de cache, het origineel blijft.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

# Een rand telt als balk als hij vrijwel zwart en egaal is, en het beeld er
# met een duidelijke stap na begint. Een donkere nachtlucht loopt geleidelijk
# op en wordt dus niet afgesneden.
BAR_MEAN = 14
BAR_MAX = 40
BAR_STEP = 22
BAR_MIN = 3
BAR_LIMIT = 0.2       # nooit meer dan een vijfde van een kant
BAR_EXTRA = 2         # de overgangsrij van de JPEG ook mee

# De band waarbinnen een beeld blijft. Donkerder dan dit mag een nacht best
# zijn; lichter dan dit is een witte flits op een donker kanaal.
LOW = 0.10
HIGH = 0.58
# Hoeveel van de veiligheidsgrens een stap tussen twee beelden mag gebruiken.
# Het vignet en de tekst op het controlebeeld verschuiven het nog een beetje.
STEP_SHARE = 0.6


def _bar(gemiddeld: np.ndarray, hoogste: np.ndarray) -> int:
    n = len(gemiddeld)
    grens = int(n * BAR_LIMIT)
    k = 0
    while k < grens and gemiddeld[k] <= BAR_MEAN and hoogste[k] <= BAR_MAX:
        k += 1
    if k < BAR_MIN or k >= grens:
        return 0
    if gemiddeld[k:k + 3].mean() < BAR_STEP:
        return 0
    return k + BAR_EXTRA


def border_box(beeld: Image.Image) -> tuple[int, int, int, int] | None:
    """Het deel zonder zwarte balken, of None als er geen balken zijn."""
    grijs = np.asarray(beeld.convert("L"), dtype=np.float32)
    h, w = grijs.shape
    rij_m, rij_x = grijs.mean(axis=1), grijs.max(axis=1)
    kol_m, kol_x = grijs.mean(axis=0), grijs.max(axis=0)
    boven = _bar(rij_m, rij_x)
    onder = _bar(rij_m[::-1], rij_x[::-1])
    links = _bar(kol_m, kol_x)
    rechts = _bar(kol_m[::-1], kol_x[::-1])
    if not (boven or onder or links or rechts):
        return None
    return links, boven, w - rechts, h - onder


def trim_borders(beeld: Image.Image) -> Image.Image:
    box = border_box(beeld)
    return beeld.crop(box) if box else beeld


def luminance(beeld: Image.Image) -> float:
    """Gemeten zoals de flitscontrole het meet (safety.check_frames)."""
    klein = beeld.convert("L").resize((32, 18))
    return float(np.asarray(klein, dtype=np.float32).mean() / 255.0)


def _lut(gamma: float) -> list[int]:
    return [min(255, max(0, round(255 * (v / 255) ** gamma))) for v in range(256)] * 3


def grade(beeld: Image.Image, doel: float) -> Image.Image:
    """Zelfde beeld, met de middentonen zo verschoven dat het `doel` meet."""
    rgb = beeld.convert("RGB")
    # Zoeken op een verkleinde kopie, maar niet té klein: de gamma werkt per
    # pixel, en een thumbnail van 64 breed heeft de details al uitgemiddeld.
    klein = rgb.resize((320, max(1, round(320 * rgb.height / rgb.width))))
    laag, hoog = 0.3, 3.5
    for _ in range(18):
        midden = (laag + hoog) / 2
        if luminance(klein.point(_lut(midden))) > doel:
            laag = midden
        else:
            hoog = midden
    return rgb.point(_lut((laag + hoog) / 2))


def targets(helderheden: list[float], stap: float, laag: float = LOW,
            hoog: float = HIGH) -> list[float]:
    """Per beeld de helderheid waar het naartoe moet."""
    uit: list[float] = []
    for waarde in helderheden:
        doel = min(hoog, max(laag, waarde))
        if uit and abs(doel - uit[-1]) > stap:
            doel = uit[-1] + (stap if doel > uit[-1] else -stap)
        uit.append(doel)
    return uit


def prepared_copy(bron: Path, doel: float | None, cache_dir: Path) -> Path:
    """Kopie zonder balken en (als `doel` gegeven is) op die helderheid."""
    sleutel = f"{bron.name}|{bron.stat().st_size}|{'-' if doel is None else round(doel, 3)}"
    naam = hashlib.sha256(sleutel.encode()).hexdigest()[:20]
    pad = cache_dir / "graded" / f"{naam}.jpg"
    if pad.exists() and pad.stat().st_size > 1024:
        return pad
    with Image.open(bron) as origineel:
        beeld = trim_borders(origineel.convert("RGB"))
        if doel is not None:
            beeld = grade(beeld, doel)
        pad.parent.mkdir(parents=True, exist_ok=True)
        beeld.save(pad, quality=94)
    return pad


def balance_paintings(scenes: list[Any], cache_dir: Path, limit: float,
                      hoog: float = HIGH) -> int:
    """Haalt balken weg en trekt de belichting gelijk, in de volgorde van de video.

    `scenes` zijn de scenes van de tijdlijn; wie een geschilderd beeld heeft,
    krijgt de bijgewerkte kopie. `hoog` is hoe licht een beeld hooguit mag
    zijn (een cartoon mag lichter dan een schilderij). Geeft terug hoeveel
    beelden er van helderheid veranderd zijn.
    """
    reeksen: list[tuple[Path, list[Any]]] = []
    for scene in scenes:
        pad = scene.visual.get("image")
        if not pad:
            continue
        if reeksen and str(reeksen[-1][0]) == pad:
            reeksen[-1][1].append(scene)
        else:
            reeksen.append((Path(pad), [scene]))
    if not reeksen:
        return 0

    helderheden = []
    for pad, _ in reeksen:
        with Image.open(pad) as beeld:
            helderheden.append(luminance(trim_borders(beeld.convert("RGB"))))
    doelen = targets(helderheden, stap=limit * STEP_SHARE, hoog=hoog)

    veranderd = 0
    for (pad, groep), gemeten, doel in zip(reeksen, helderheden, doelen):
        nodig = abs(doel - gemeten) > 0.02
        veranderd += nodig
        nieuw = prepared_copy(pad, doel if nodig else None, cache_dir)
        for scene in groep:
            scene.visual["image"] = str(nieuw)
    return veranderd


def pick_cover(scenes: list[Any]) -> Path | None:
    """Het beeld uit de video dat het meeste zegt op een thumbnail.

    Contrast trekt het oog; een beeld dat bijna wit of bijna zwart is valt
    weg tussen de andere thumbnails. Alleen de eerste driekwart telt mee:
    het slotbeeld verraadt vaak de afloop.
    """
    paden = list(dict.fromkeys(s.visual.get("image") for s in scenes if s.visual.get("image")))
    paden = paden[:math.ceil(len(paden) * 0.75)]
    beste, score = None, -1.0
    for pad in paden:
        with Image.open(pad) as beeld:
            grijs = np.asarray(beeld.convert("L").resize((64, 36)), dtype=np.float32) / 255.0
        waarde = float(grijs.std()) - 0.6 * abs(float(grijs.mean()) - 0.38)
        if waarde > score:
            beste, score = Path(pad), waarde
    return beste
