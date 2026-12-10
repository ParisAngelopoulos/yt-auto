"""Thumbnail van 1280x720.

Twee soorten. Voor de leervideo's klikt de ouder, maar herkent het kind het
plaatje: één groot figuur, één kort woord, veel contrast.

Voor de verhalen (volksverhaal, mysterie, wist-je-dat) is de thumbnail het
belangrijkste beeld van de hele video: er wordt op geklikt of niet. Daarom:
het geschilderde beeld paginabreed, links een donkere kant voor de tekst,
twee tot vier grote woorden met een dikke rand, het laatste woord in goud.
Leesbaar op een telefoon, waar de thumbnail zo groot is als een postzegel.
"""

from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat

from ..scripting.blueprint import Blueprint
from .objects import render_object
from .palette import INK, to_rgb
from .scene import gradient, load_font

SIZE = (1280, 720)


def build_thumbnail(bp: Blueprint, out_path: Path, background: Path | None = None) -> Path:
    if bp.format == "folklore":
        return build_story_thumbnail(bp, out_path, background)
    width, height = SIZE
    canvas = gradient(SIZE, bp.backdrop_top, bp.backdrop_bottom).convert("RGBA")
    draw = ImageDraw.Draw(canvas, "RGBA")

    # zachte grondtoon onderin, zodat het figuur niet zweeft
    draw.ellipse([-width * 0.2, height * 0.62, width * 1.2, height * 1.6],
                 fill=(*to_rgb(bp.backdrop_bottom), 120))

    items = bp.items[:5] or []
    if items:
        hero = items[0]
        size = int(height * 0.66)
        tile = render_object(hero.draw, size, hero.color)
        shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 70), (int(width * 0.30) - size // 2 + 8,
                                     int(height * 0.44) - size // 2 + 16), tile)
        canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
        canvas.alpha_composite(tile, (int(width * 0.30) - size // 2,
                                      int(height * 0.44) - size // 2))

        # kleine rij metgezellen rechtsonder
        for i, item in enumerate(items[1:4]):
            small = render_object(item.draw, int(height * 0.20), item.color)
            canvas.alpha_composite(small, (int(width * 0.60) + i * int(width * 0.12),
                                           int(height * 0.66)))

    headline = _headline(bp)
    font_size = int(height * 0.155)
    font = load_font(font_size)
    while font_size > 40 and draw.textlength(headline, font=font) > width * 0.60:
        font_size = int(font_size * 0.92)
        font = load_font(font_size)

    cx, cy = int(width * 0.68), int(height * 0.30)
    box = draw.textbbox((cx, cy), headline, font=font, anchor="mm")
    pad = font_size * 0.34
    draw.rounded_rectangle(
        [box[0] - pad, box[1] - pad * 0.7, box[2] + pad, box[3] + pad * 0.7],
        radius=int(pad), fill=(255, 255, 255, 242),
    )
    draw.text((cx, cy), headline, font=font, fill=INK, anchor="mm")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, quality=90, optimize=True)
    return out_path


def _headline(bp: Blueprint) -> str:
    """Kort en in hoofdletters. Twee regels als het niet op één past."""
    words = {
        "colors": "LEARN\nCOLORS",
        "counting": "LET'S\nCOUNT!",
        "shapes": "LEARN\nSHAPES",
    }.get(bp.lesson_kind)
    if words:
        return words.replace("\n", " ")
    return "LEARN " + (bp.items[0].label if bp.items else "WITH ME")


# ---------------------------------------------------------------------------
#  Verhalen
# ---------------------------------------------------------------------------

TEXT_COLOR = (250, 244, 230)
ACCENT = (255, 205, 96)


def headline_words(bp: Blueprint, max_woorden: int = 4) -> list[str]:
    """De woorden op de thumbnail: wat Claude ervoor gaf, anders uit de titel."""
    tekst = (bp.thumbnail_text or "").strip()
    if not tekst:
        # "The Ghost Ship Baychimo — a true Arctic mystery": het deel voor
        # het streepje is de naam, de rest staat al in de titel eronder.
        tekst = re.split(r"\s[—–|:-]\s|:\s", bp.title.strip())[0]
    woorden = [w for w in re.sub(r"\s+", " ", tekst).split(" ") if w]
    return [w.upper() for w in woorden[:max_woorden]]


def _cover(pad: Path | None, size: tuple[int, int], bp: Blueprint) -> Image.Image:
    from .story_scene import load_illustration, render_story_scene

    if pad is not None:
        beeld = load_illustration(str(pad), size)
        if beeld is not None:
            return beeld.convert("RGB")
    # Geen geschilderd beeld: de getekende openingsscene, zonder titeltekst.
    if bp.scenes:
        spec = {k: v for k, v in vars(bp.scenes[0]).items()
                if k not in ("caption", "illustration")}
        return render_story_scene(spec, size).convert("RGB")
    return gradient(size, bp.backdrop_top, bp.backdrop_bottom).convert("RGB")


# Zoveel drukker moet de linkerhelft zijn voor we spiegelen. Ruim, want een
# lucht of zee vol textuur mag een onderwerp rechts niet naar links duwen.
MIRROR_RATIO = 1.3


def _interest(beeld: Image.Image) -> Image.Image:
    """Waar iets te zien is: randen, en wat veel lichter of donkerder is dan het geheel."""
    grijs = beeld.convert("L").resize((96, 54), Image.BILINEAR).filter(ImageFilter.GaussianBlur(1))
    randen = grijs.filter(ImageFilter.FIND_EDGES).crop((2, 2, 94, 52))
    gemiddeld = ImageStat.Stat(grijs).mean[0]
    afwijking = grijs.point(lambda v: min(255, int(abs(v - gemiddeld) * 1.5))).crop((2, 2, 94, 52))
    return ImageChops.add(randen, afwijking, scale=2.0)


def subject_on_left(beeld: Image.Image, ratio: float = MIRROR_RATIO) -> bool:
    """Staat het onderwerp links, waar de tekst van de thumbnail komt?"""
    kaart = _interest(beeld)
    breedte, hoogte = kaart.size
    links = ImageStat.Stat(kaart.crop((0, 0, breedte // 2, hoogte))).mean[0]
    rechts = ImageStat.Stat(kaart.crop((breedte - breedte // 2, 0, breedte, hoogte))).mean[0]
    return links > rechts * ratio


def _lines(woorden: list[str]) -> list[list[str]]:
    """Twee regels als het er meer dan twee zijn, de langste helft onder."""
    if len(woorden) <= 2:
        return [woorden]
    midden = len(woorden) // 2
    return [woorden[:midden], woorden[midden:]]


def build_story_thumbnail(bp: Blueprint, out_path: Path, background: Path | None = None) -> Path:
    from .story_scene import load_font as story_font

    width, height = SIZE
    beeld = _cover(background, SIZE, bp)
    # De tekst staat links. Staat het onderwerp daar ook, dan spiegelen we het
    # schilderij; er staat geen tekst in, dus dat valt niemand op.
    if background is not None and subject_on_left(beeld):
        beeld = ImageOps.mirror(beeld)
    # Iets meer contrast en kleur: tussen andere thumbnails valt een
    # gedempt schilderij anders weg.
    beeld = ImageEnhance.Contrast(beeld).enhance(1.12)
    beeld = ImageEnhance.Color(beeld).enhance(1.12).convert("RGBA")

    # Links donker, voor de tekst; rechts blijft het onderwerp in het licht.
    schaduw = Image.new("L", (width, 1))
    for x in range(width):
        f = max(0.0, 1.0 - x / (width * 0.68))
        schaduw.putpixel((x, 0), int(215 * f ** 1.4))
    schaduw = schaduw.resize(SIZE)
    zwart = Image.new("RGBA", SIZE, (6, 8, 14, 255))
    beeld = Image.composite(zwart, beeld, schaduw).convert("RGBA")
    vignet = Image.new("L", SIZE, 0)
    ImageDraw.Draw(vignet).ellipse([-width * 0.25, -height * 0.35, width * 1.25, height * 1.35], fill=255)
    vignet = vignet.filter(ImageFilter.GaussianBlur(70)).point(lambda v: int((255 - v) * 0.55))
    beeld.alpha_composite(Image.merge("RGBA", (*Image.new("RGB", SIZE, (0, 0, 0)).split(), vignet)))

    regels = _lines(headline_words(bp))
    d = ImageDraw.Draw(beeld, "RGBA")
    grootte = int(height * 0.21)
    font = story_font(grootte, "Cinzel", 900)

    def breedste(f) -> float:
        return max(d.textlength(" ".join(r), font=f) for r in regels)

    while grootte > 48 and (breedste(font) > width * 0.58
                            or grootte * 1.08 * len(regels) > height * 0.62):
        grootte = int(grootte * 0.94)
        font = story_font(grootte, "Cinzel", 900)

    rand = max(3, grootte // 13)
    regelhoogte = grootte * 1.08
    y = height * 0.5 - regelhoogte * (len(regels) - 1) / 2
    x = width * 0.055
    laatste = (len(regels) - 1, len(regels[-1]) - 1)
    for r, regel in enumerate(regels):
        lx = x
        for i, woord in enumerate(regel):
            kleur = ACCENT if (r, i) == laatste and len(regels[0]) + len(regels[-1]) > 1 else TEXT_COLOR
            d.text((lx + rand * 0.6, y + rand * 0.9), woord, font=font, anchor="lm",
                   fill=(0, 0, 0, 150), stroke_width=rand, stroke_fill=(0, 0, 0, 150))
            d.text((lx, y), woord, font=font, anchor="lm", fill=kleur,
                   stroke_width=rand, stroke_fill=(10, 10, 16))
            lx += d.textlength(woord + " ", font=font)
        y += regelhoogte

    out_path.parent.mkdir(parents=True, exist_ok=True)
    beeld.convert("RGB").save(out_path, quality=92, optimize=True)
    return out_path
