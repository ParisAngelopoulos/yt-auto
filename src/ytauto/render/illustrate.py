"""Illustraties: per beeld een geschilderde afbeelding in plaats van silhouetten.

De afbeeldingen komen van FLUX schnell bij fal.ai: snel en goedkoop (rond de
$0,003 per afbeelding). De scriptschrijver beschrijft wat er te zien is; hier
komt er een vaste stijl achter, zodat alle beelden van een kanaal bij elkaar
passen.

Zonder sleutel (FAL_KEY) of als er iets misgaat, valt de video terug op de
getekende silhouetten. Een kapotte dienst mag nooit een run laten vastlopen.
"""

from __future__ import annotations

import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..config import Config

ENDPOINT = "https://fal.run/{model}"
DEFAULTS: dict[str, Any] = {
    "provider": "fal",
    "model": "fal-ai/flux/schnell",
    # Geen "cinematic": daar tekent FLUX zwarte filmbalken bij.
    "style": ("painterly storybook illustration, muted earthy colours, soft light, "
              "textured gouache brushwork, balanced wide composition, full-bleed artwork "
              "filling the whole frame, no borders, no text, no letters, no signature, "
              "no watermark"),
    "steps": 4,
    "max_per_video": 60,
    "max_per_short": 14,
    "workers": 4,
}

# Hoe groot er gevraagd wordt. fal rekent per begonnen megapixel, dus net
# onder de één blijven scheelt de helft; de camera schaalt het daarna op.
SIZE_LANDSCAPE = (1280, 720)
SIZE_PORTRAIT = (720, 1280)


class IllustrationError(RuntimeError):
    pass


def settings(cfg: Config) -> dict[str, Any]:
    return {**DEFAULTS, **(cfg.raw.get("illustrations") or {})}


def available(cfg: Config) -> bool:
    """Of er illustraties gemaakt kunnen worden: aan en met sleutel."""
    instelling = settings(cfg)
    return (instelling.get("provider") == "fal"
            and bool(getattr(cfg.secrets, "fal_api_key", "")))


def full_prompt(cfg: Config, prompt: str) -> str:
    stijl = settings(cfg).get("style", "")
    return f"{prompt.strip().rstrip('.')}. {stijl}".strip()


def request_size(size: tuple[int, int]) -> tuple[int, int]:
    return SIZE_PORTRAIT if size[1] > size[0] else SIZE_LANDSCAPE


def _cache_path(cache_dir: Path, prompt: str, size: tuple[int, int], seed: int, model: str) -> Path:
    sleutel = json.dumps({"p": prompt, "s": size, "seed": seed, "m": model}, sort_keys=True)
    return cache_dir / f"{hashlib.sha256(sleutel.encode()).hexdigest()[:20]}.jpg"


def generate(cfg: Config, prompt: str, size: tuple[int, int], seed: int,
             cache_dir: Path) -> Path:
    """Maakt één afbeelding, of haalt hem uit de cache."""
    import requests

    instelling = settings(cfg)
    model = instelling["model"]
    tekst = full_prompt(cfg, prompt)
    breed, hoog = request_size(size)
    cache_dir.mkdir(parents=True, exist_ok=True)
    pad = _cache_path(cache_dir, tekst, (breed, hoog), seed, model)
    if pad.exists() and pad.stat().st_size > 1024:
        return pad

    antwoord = requests.post(
        ENDPOINT.format(model=model),
        headers={"Authorization": f"Key {cfg.secrets.fal_api_key}",
                 "Content-Type": "application/json"},
        json={"prompt": tekst,
              "image_size": {"width": breed, "height": hoog},
              "num_inference_steps": int(instelling["steps"]),
              "seed": int(seed) % 2**31,
              "num_images": 1,
              "enable_safety_checker": True,
              "output_format": "jpeg"},
        timeout=120,
    )
    if antwoord.status_code != 200:
        raise IllustrationError(f"fal gaf {antwoord.status_code}: {antwoord.text[:300]}")
    data = antwoord.json()
    if any(data.get("has_nsfw_concepts") or []):
        raise IllustrationError("fal hield de afbeelding tegen (veiligheidsfilter)")
    beelden = data.get("images") or []
    if not beelden or not beelden[0].get("url"):
        raise IllustrationError(f"fal gaf geen afbeelding terug: {str(data)[:300]}")

    url = beelden[0]["url"]
    if url.startswith("data:"):
        inhoud = base64.b64decode(url.split(",", 1)[1])
    else:
        download = requests.get(url, timeout=120)
        download.raise_for_status()
        inhoud = download.content
    if len(inhoud) < 1024:
        raise IllustrationError("fal gaf een lege afbeelding terug")
    pad.write_bytes(inhoud)
    return pad


def illustrate_all(cfg: Config, prompts: list[str], size: tuple[int, int], seed: int,
                   cache_dir: Path, limit: int) -> dict[str, Path]:
    """Maakt de afbeeldingen voor een hele video, een paar tegelijk.

    Geeft per prompt het pad terug. Gaat de eerste helft mis, dan komt er
    niets terug en blijft de video bij silhouetten: half geschilderd en half
    getekend is erger dan een van beide.
    """
    uniek = list(dict.fromkeys(p for p in prompts if p))[:limit]
    if not uniek:
        return {}

    def een(item: tuple[int, str]) -> tuple[str, Path | None, str]:
        index, prompt = item
        try:
            return prompt, generate(cfg, prompt, size, seed * 101 + index, cache_dir), ""
        except Exception as exc:                                # noqa: BLE001
            return prompt, None, str(exc)

    with ThreadPoolExecutor(max_workers=int(settings(cfg)["workers"])) as pool:
        uitkomsten = list(pool.map(een, enumerate(uniek)))

    gelukt = {p: pad for p, pad, _ in uitkomsten if pad is not None}
    fouten = [fout for _, pad, fout in uitkomsten if pad is None]
    if fouten:
        print(f"  illustraties: {len(fouten)} van {len(uniek)} mislukt, bv. {fouten[0]}")
    if len(gelukt) < len(uniek) / 2:
        print("  illustraties: te veel mislukt; de video gebruikt de silhouetten.")
        return {}
    print(f"  illustraties: {len(gelukt)} afbeeldingen ({settings(cfg)['model']})")
    return gelukt
