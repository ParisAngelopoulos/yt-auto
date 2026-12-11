"""Beeldproef: dezelfde beeldopdrachten met twee of meer modellen naast elkaar.

Om te kiezen of een duurder model het waard is, moet je hetzelfde beeld
zien, niet twee verschillende video's. Deze proef neemt de opdrachten van de
huidige aflevering, met dezelfde seeds als bij het renderen (zodat de
beelden van het huidige model uit de cache komen en niets extra kosten), en
maakt er één overzicht van: per rij een opdracht, per kolom een model.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..config import ROOT, Config
from ..scripting.blueprint import Blueprint, picture_prompt, to_scenes
from . import illustrate

FONT = ROOT / "assets" / "fonts" / "IBMPlexSans.ttf"
KLEIN = "blackforestlabs/flux-3/klein/text-to-image"
SCHNELL = "fal-ai/flux/schnell"


def default_models(current: str) -> list[str]:
    """Het huidige model en het andere van de twee, om naast elkaar te zetten."""
    return [current, SCHNELL if current == KLEIN else KLEIN]


def prompts_as_rendered(cfg: Config, bp: Blueprint, seed: int) -> list[str]:
    """De opdrachten in dezelfde volgorde als bij het maken van de video.

    De volgorde bepaalt de seed van elk beeld (seed * 101 + plaats); alleen
    zo komen de beelden van de video zelf uit de cache.
    """
    lijst = [s.visual.get("picture") for s in to_scenes(bp, seed)]
    lijst = [p for p in lijst if p]
    if not bp.shorts:
        duim = picture_prompt(bp, (bp.thumbnail_picture or "").strip())
        if duim:
            lijst.append(duim)
    grens = int(illustrate.settings(cfg)["max_per_short" if bp.shorts else "max_per_video"])
    return list(dict.fromkeys(lijst))[:grens]


def _font(size: int):
    try:
        return ImageFont.truetype(str(FONT), size)
    except OSError:                                             # pragma: no cover
        return ImageFont.load_default()


def compare_models(cfg: Config, bp: Blueprint, models: list[str], seed: int,
                   cache_dir: Path, out_path: Path, aantal: int = 8) -> Path:
    """Maakt de beelden met elk model en zet ze in één overzicht."""
    opdrachten = prompts_as_rendered(cfg, bp, seed)[:aantal]
    if not opdrachten or not models:
        raise ValueError("Geen beeldopdrachten of modellen om te vergelijken.")
    formaat = illustrate.request_size(cfg.resolution)

    beelden: dict[tuple[int, str], Path | None] = {}
    for model in models:
        for index, opdracht in enumerate(opdrachten):
            try:
                beelden[(index, model)] = illustrate.generate(
                    cfg, opdracht, formaat, seed * 101 + index, cache_dir, model=model)
            except Exception as exc:                            # noqa: BLE001
                print(f"  {model}, beeld {index + 1}: {exc}")
                beelden[(index, model)] = None
        print(f"  beeldproef: {sum(1 for (i, m), p in beelden.items() if m == model and p)}"
              f" beelden met {model}")

    staand = formaat[1] > formaat[0]
    cel = (360, 640) if staand else (640, 360)
    rand, kop, onder = 12, 56, 30
    breedte = rand + len(models) * (cel[0] + rand)
    hoogte = kop + len(opdrachten) * (cel[1] + onder + rand)
    vel = Image.new("RGB", (breedte, hoogte), (24, 24, 28))
    teken = ImageDraw.Draw(vel)
    kopletter, kleinletter = _font(22), _font(16)

    for kolom, model in enumerate(models):
        x = rand + kolom * (cel[0] + rand)
        naam = model.split("/", 1)[-1] if model.count("/") > 1 else model
        teken.text((x, 16), naam[:44], fill=(240, 236, 228), font=kopletter)
        for rij in range(len(opdrachten)):
            y = kop + rij * (cel[1] + onder + rand)
            pad = beelden.get((rij, model))
            if pad is None:
                teken.rectangle([x, y, x + cel[0], y + cel[1]], outline=(120, 60, 60), width=2)
                teken.text((x + 12, y + 12), "mislukt", fill=(220, 120, 120), font=kleinletter)
                continue
            with Image.open(pad) as beeld:
                vel.paste(beeld.convert("RGB").resize(cel, Image.LANCZOS), (x, y))
            if kolom == 0:
                teken.text((x, y + cel[1] + 6), f"beeld {rij + 1}", fill=(170, 166, 158),
                           font=kleinletter)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    vel.save(out_path, quality=88)
    tekst = out_path.with_suffix(".txt")
    tekst.write_text("\n\n".join(f"beeld {i + 1}: {o}" for i, o in enumerate(opdrachten)),
                     encoding="utf-8")
    return out_path
