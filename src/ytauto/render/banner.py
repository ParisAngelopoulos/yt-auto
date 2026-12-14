"""Een banner voor de kanaalpagina: een geschilderd landschap met de naam en
wat het kanaal maakt.

YouTube laat de banner op elk scherm anders zien: een tv het hele beeld
(2560x1440), een computer een strook over de volle breedte (2560x423) en een
telefoon alleen het midden daarvan (1546x423). De tekst staat daarom binnen
1235x338 in het midden; dat is overal te zien.

Het landschap komt van hetzelfde model als de beelden in de video's (FLUX bij
fal.ai), zodat de pagina eruitziet als wat je er te zien krijgt. Zonder
sleutel wordt het een donker verloop.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .scene import gradient
from .story_scene import load_font
from .thumbnail import ACCENT, TEXT_COLOR

BANNER = (2560, 1440)
STROOK = (2560, 423)            # wat een computer laat zien
VEILIG = (1235, 338)            # tekst: op elk scherm te zien
# Gevraagd bij fal: 16:9 en zo groot als het model wil maken. Lukt dat niet,
# dan de gewone maat van de video's, opgeschaald.
VRAAG = (2048, 1152)

PROMPT = (
    "a wide moonlit panorama of an old northern landscape at dusk, the horizon "
    "running straight across the middle of the picture: on the left a dark "
    "forest edge with a single glowing lantern on a winding path, in the middle "
    "open misty hills under a calm sky with the first stars, on the right a "
    "viking longship drawn up on a quiet shore and a lonely lighthouse on a "
    "distant cliff, soft fog, deep blue and amber tones"
)


def _achtergrond(pad: Path | None) -> Image.Image:
    if pad is not None and Path(pad).exists():
        beeld = Image.open(pad).convert("RGB")
        beeld = ImageOps.fit(beeld, BANNER, method=Image.LANCZOS, centering=(0.5, 0.5))
        beeld = ImageEnhance.Contrast(beeld).enhance(1.06)
        return ImageEnhance.Color(beeld).enhance(1.08)
    return gradient(BANNER, "#0B1026", "#2A2B52")


def _donker_achter_tekst(beeld: Image.Image) -> Image.Image:
    """Een zachte donkere wolk achter de tekst, zodat die op elk schilderij
    leesbaar blijft. Breed in het midden, naar de randen toe weg."""
    breed, hoog = BANNER
    klein = (breed // 8, hoog // 8)
    masker = Image.new("L", klein, 0)
    d = ImageDraw.Draw(masker)
    mb, mh = VEILIG[0] * 1.25 / 8, VEILIG[1] * 1.35 / 8
    cx, cy = klein[0] / 2, klein[1] / 2
    d.ellipse([cx - mb / 2, cy - mh / 2, cx + mb / 2, cy + mh / 2], fill=185)
    masker = masker.filter(ImageFilter.GaussianBlur(26)).resize(BANNER, Image.BILINEAR)
    zwart = Image.new("RGB", BANNER, (6, 8, 14))
    return Image.composite(zwart, beeld, masker)


def _spatieer(tekst: str, ruimte: int) -> str:
    return (" " * ruimte).join(tekst)


def maak_banner(uit: Path, naam: str, soorten: list[str], regel: str = "",
                achtergrond: Path | None = None) -> Path:
    """Tekent de banner en slaat hem op als JPEG (ruim onder de 6 MB)."""
    breed, hoog = BANNER
    beeld = _donker_achter_tekst(_achtergrond(achtergrond)).convert("RGBA")
    d = ImageDraw.Draw(beeld, "RGBA")
    cx, cy = breed / 2, hoog / 2

    # De naam, zo groot als in de veilige strook past met ruimte eronder.
    titel = naam.upper()
    grootte = 168
    font = load_font(grootte, "Cinzel", 900)
    while grootte > 24 and d.textlength(titel, font=font) > VEILIG[0] * 0.86:
        grootte = int(grootte * 0.94)
        font = load_font(grootte, "Cinzel", 900)

    # De soorten eronder, met wat lucht tussen de letters. Past dat niet, dan
    # eerst kleiner, daarna zonder die lucht: altijd binnen de veilige strook.
    onder = "   ·   ".join(s.upper() for s in soorten)
    tekst_onder = _spatieer(onder, 1)
    klein = 44
    while True:
        font_onder = load_font(klein, "Cinzel", 700)
        if d.textlength(tekst_onder, font=font_onder) <= VEILIG[0] * 0.98 or klein <= 10:
            break
        if klein <= 26 and tekst_onder != onder:
            tekst_onder, klein = onder, 36
            continue
        klein -= 2
    font_regel = load_font(int(min(klein, 40) * 1.05), "EBGaramond-Italic", 400)

    blokken = [grootte, klein * 1.2] + ([klein * 1.1] if regel else [])
    tussen = [grootte * 0.22, klein * 0.55]
    totaal = sum(blokken) + sum(tussen[:len(blokken) - 1])
    y = cy - totaal / 2

    rand = max(3, grootte // 22)
    titel_y = y + grootte / 2
    d.text((cx + rand, titel_y + rand * 1.4), titel, font=font, anchor="mm",
           fill=(0, 0, 0, 140), stroke_width=rand, stroke_fill=(0, 0, 0, 140))
    d.text((cx, titel_y), titel, font=font, anchor="mm", fill=TEXT_COLOR,
           stroke_width=rand, stroke_fill=(10, 10, 16))

    y += grootte + tussen[0]
    lijn_y = y - tussen[0] / 2
    lijn = d.textlength(titel, font=font) * 0.36
    d.line([(cx - lijn, lijn_y), (cx + lijn, lijn_y)], fill=(*ACCENT, 170), width=3)

    onder_y = y + klein * 0.6
    d.text((cx + 2, onder_y + 3), tekst_onder, font=font_onder, anchor="mm",
           fill=(0, 0, 0, 170))
    d.text((cx, onder_y), tekst_onder, font=font_onder, anchor="mm", fill=ACCENT,
           stroke_width=1, stroke_fill=(20, 14, 6))

    if regel:
        regel_y = y + klein * 1.2 + tussen[1] + klein * 0.55
        d.text((cx + 2, regel_y + 3), regel, font=font_regel, anchor="mm", fill=(0, 0, 0, 170))
        d.text((cx, regel_y), regel, font=font_regel, anchor="mm", fill=(*TEXT_COLOR, 235))

    uit.parent.mkdir(parents=True, exist_ok=True)
    beeld.convert("RGB").save(uit, quality=90, optimize=True, progressive=True)
    return uit


def zoals_te_zien(banner: Path, uit: Path) -> Path:
    """De banner zoals een computer en een telefoon hem laten zien, onder
    elkaar: om te controleren of de tekst overal past."""
    beeld = Image.open(banner).convert("RGB")
    breed, hoog = BANNER
    boven = (hoog - STROOK[1]) // 2
    computer = beeld.crop((0, boven, breed, boven + STROOK[1]))
    links = (breed - 1546) // 2
    telefoon = beeld.crop((links, boven, links + 1546, boven + STROOK[1]))
    vel = Image.new("RGB", (breed, STROOK[1] * 2 + 40), (30, 30, 30))
    vel.paste(computer, (0, 0))
    vel.paste(telefoon, ((breed - 1546) // 2, STROOK[1] + 40))
    uit.parent.mkdir(parents=True, exist_ok=True)
    vel.save(uit, quality=85)
    return uit


def voorstellen(cfg, naam: str, soorten: list[str], regel: str, aantal: int,
                map_: Path, cache: Path) -> list[Path]:
    """Maakt `aantal` bannervoorstellen met elk een eigen geschilderd landschap.

    Bewaart per voorstel het kale landschap (achtergrond-N.jpg) en de banner
    (voorstel-N.jpg), en voor elke banner hoe een computer en een telefoon hem
    laten zien (strook-N.jpg). Kost per landschap een paar cent bij fal.
    """
    from . import illustrate

    gemaakt = []
    for nummer in range(1, aantal + 1):
        seed = 7100 + nummer
        try:
            pad = illustrate.generate(cfg, PROMPT, BANNER, seed, cache, vraag=VRAAG)
        except illustrate.IllustrationError as exc:
            print(f"  landschap {nummer} op {VRAAG[0]}x{VRAAG[1]} lukte niet ({exc}); "
                  "nog eens op de gewone maat")
            pad = illustrate.generate(cfg, PROMPT, BANNER, seed, cache)
        map_.mkdir(parents=True, exist_ok=True)
        achtergrond = map_ / f"achtergrond-{nummer}.jpg"
        achtergrond.write_bytes(Path(pad).read_bytes())
        banner = maak_banner(map_ / f"voorstel-{nummer}.jpg", naam, soorten, regel, achtergrond)
        zoals_te_zien(banner, map_ / f"strook-{nummer}.jpg")
        print(f"  voorstel {nummer}: {banner} ({banner.stat().st_size // 1024} kB)")
        gemaakt.append(banner)
    return gemaakt
