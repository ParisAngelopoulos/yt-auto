"""Bewegend openingsbeeld: het eerste geschilderde beeld van een Short leeft.

Kling 4.0 Flash bij fal.ai maakt van dat beeld een filmpje van een paar
seconden (720p, $0,094 per seconde: hooguit $0,47 per Short). De
motion-renderer speelt het af waar de camera anders over het stilstaande
beeld zou schuiven; ondertitels, vignet en korrel komen er gewoon overheen.

Zonder sleutel, bij een fout, als het te lang duurt of als het filmpje
flitst, blijft het stilstaande beeld. Een kapotte dienst mag nooit een run
laten vastlopen.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageStat

from ..config import Config
from ..media import ffmpeg_bin

QUEUE = "https://queue.fal.run/{model}"
DEFAULTS: dict[str, Any] = {
    "model": "kling/v4/flash/image-to-video",
    # Korter dan drie seconden maakt het model niet; vijf is de grens die
    # bij het budget hoort (2 Shorts per dag x 5 s x $0,094 = rond $28 per maand).
    "min_seconds": 3,
    "max_seconds": 5,
    "timeout_seconds": 480,
    "poll_seconds": 5,
    "price_per_second": 0.094,   # alleen voor de regel in het logboek
    "prompt": ("The painting slowly comes to life with subtle, natural movement: "
               "cloth and hair stir, water ripples, smoke and mist drift, flames "
               "flicker softly, people breathe and move a little. Slow, steady "
               "camera push-in. Keep the painted gouache look, the colours, the "
               "light and the composition exactly as they are. No new people or "
               "objects, no text, no cuts, no flashes."),
}

# Na het filmpje blijft het laatste beeld staan en duwt de camera langzaam
# verder, zodat de beweging niet ineens stopt.
HOLD_PUSH = 0.012        # per seconde
HOLD_MAX = 0.06

# Flitsen: zo veel verandert de helderheid minstens voordat het meetelt
# (de grens die ook voor gevoelige kijkers gebruikt wordt), en twee keer
# heen en weer binnen één seconde is al te veel. Dat is strenger dan de
# richtlijn, die tot drie flitsen per seconde toestaat.
FLASH_STEP = 0.10
MAX_TURNS_PER_SECOND = 1
# Eén sprong tussen twee beeldjes, of een filmpje dat veel lichter of
# donkerder wordt dan het schilderij waarmee het begint.
MAX_JUMP = 0.20
MAX_DRIFT = 0.25


class ClipError(RuntimeError):
    pass


def settings(cfg: Config) -> dict[str, Any]:
    return {**DEFAULTS, **(cfg.raw.get("clips") or {})}


def wanted(cfg: Config) -> bool:
    """Of deze video een bewegend openingsbeeld krijgt: aan, bewegend en met sleutel."""
    from . import illustrate

    return (bool(cfg.video.get("opening_clip"))
            and bool(cfg.video.get("motion", True))
            and illustrate.available(cfg))


def clip_seconds(on_screen: float, instelling: dict[str, Any]) -> int:
    """Hoe lang het filmpje wordt: zo lang als het beeld in beeld is, binnen de grenzen."""
    laag = int(instelling.get("min_seconds", 3))
    hoog = max(laag, int(instelling.get("max_seconds", 5)))
    return max(laag, min(hoog, math.ceil(max(0.0, on_screen) - 1e-6)))


def _data_uri(image: Path) -> str:
    soort = "png" if image.suffix.lower() == ".png" else "jpeg"
    return f"data:image/{soort};base64," + base64.b64encode(image.read_bytes()).decode("ascii")


def request_body(image: Path, prompt: str, seconds: int) -> dict[str, Any]:
    return {"start_image_url": _data_uri(image), "prompt": prompt,
            "duration": int(seconds), "resolution": "720p"}


def _cache_path(cache_dir: Path, image: Path, prompt: str, seconds: int, model: str) -> Path:
    beeld = hashlib.sha256(image.read_bytes()).hexdigest()
    sleutel = json.dumps({"i": beeld, "p": prompt, "s": seconds, "m": model}, sort_keys=True)
    return cache_dir / f"clip-{hashlib.sha256(sleutel.encode()).hexdigest()[:20]}.mp4"


def generate_clip(cfg: Config, image: Path, seconds: int, cache_dir: Path,
                  sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic) -> Path:
    """Laat fal het filmpje maken, of haalt het uit de cache.

    Video maken duurt langer dan een gewone vraag mag duren, dus gaat het via
    de wachtrij: opdracht geven, af en toe vragen hoe het staat, ophalen.
    """
    import requests

    instelling = settings(cfg)
    model = str(instelling["model"])
    prompt = str(instelling["prompt"]).strip()
    cache_dir.mkdir(parents=True, exist_ok=True)
    pad = _cache_path(cache_dir, image, prompt, seconds, model)
    if pad.exists() and pad.stat().st_size > 10_000:
        return pad

    kop = {"Authorization": f"Key {cfg.secrets.fal_api_key}"}
    antwoord = requests.post(QUEUE.format(model=model), headers=kop,
                             json=request_body(image, prompt, seconds), timeout=120)
    if antwoord.status_code not in (200, 201, 202):
        raise ClipError(f"fal gaf {antwoord.status_code}: {antwoord.text[:300]}")
    opdracht = antwoord.json()
    status_url, response_url = opdracht.get("status_url"), opdracht.get("response_url")
    if not status_url or not response_url:
        raise ClipError(f"fal gaf geen wachtrij terug: {str(opdracht)[:300]}")

    grens = clock() + float(instelling["timeout_seconds"])
    while True:
        stand = requests.get(status_url, headers=kop, timeout=60)
        if stand.status_code not in (200, 202):
            raise ClipError(f"fal-status gaf {stand.status_code}: {stand.text[:300]}")
        gegevens = stand.json()
        if gegevens.get("status") == "COMPLETED":
            if gegevens.get("error"):
                raise ClipError(f"fal kon het filmpje niet maken: {str(gegevens['error'])[:300]}")
            break
        if clock() > grens:
            # Niet laten doorlopen: een filmpje dat niemand meer gebruikt kost ook geld.
            if opdracht.get("cancel_url"):
                try:
                    requests.put(opdracht["cancel_url"], headers=kop, timeout=30)
                except requests.RequestException:
                    pass
            raise ClipError("fal deed er te lang over")
        sleep(float(instelling["poll_seconds"]))

    uitkomst = requests.get(response_url, headers=kop, timeout=60)
    if uitkomst.status_code != 200:
        raise ClipError(f"fal gaf {uitkomst.status_code}: {uitkomst.text[:300]}")
    url = ((uitkomst.json() or {}).get("video") or {}).get("url")
    if not url:
        raise ClipError(f"fal gaf geen filmpje terug: {uitkomst.text[:300]}")
    download = requests.get(url, timeout=180)
    download.raise_for_status()
    if len(download.content) < 10_000:
        raise ClipError("fal gaf een leeg filmpje terug")
    tijdelijk = pad.with_suffix(".tmp")
    tijdelijk.write_bytes(download.content)
    tijdelijk.replace(pad)
    return pad


def decode_frames(clip: Path, size: tuple[int, int], fps: int, out_dir: Path,
                  seconds: float) -> list[Path]:
    """Het filmpje als losse beeldjes op het formaat en tempo van de video.

    Eén keer vooraf, zodat elk werkproces alleen nog een plaatje hoeft te
    openen. Opschalen gebeurt hier met lanczos, mooier dan per beeldje.
    """
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    w, h = size
    filters = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
               f"crop={w}:{h},format=yuvj444p")
    opdracht = [ffmpeg_bin(), "-y", "-v", "error", "-i", str(clip), "-an", "-vf", filters,
                "-frames:v", str(max(1, int(round(seconds * fps)))), "-q:v", "2",
                str(out_dir / "%04d.jpg")]
    proces = subprocess.run(opdracht, capture_output=True, text=True)
    if proces.returncode != 0:
        raise ClipError(f"ffmpeg kon het filmpje niet lezen: {proces.stderr[-500:]}")
    beeldjes = sorted(out_dir.glob("*.jpg"))
    if not beeldjes:
        raise ClipError("het filmpje had geen beeldjes")
    return beeldjes


def luminances(frames: list[Path]) -> list[float]:
    uit = []
    for pad in frames:
        with Image.open(pad) as beeld:
            klein = beeld.convert("L").resize((32, 18))
            uit.append(ImageStat.Stat(klein).mean[0] / 255.0)
    return uit


def flash_problem(lum: list[float], fps: int) -> str | None:
    """Waarom dit filmpje niet veilig is, of None als het rustig genoeg is."""
    if not lum:
        return "geen beeldjes"
    for i in range(1, len(lum)):
        if abs(lum[i] - lum[i - 1]) > MAX_JUMP:
            return f"helderheidssprong bij beeldje {i} ({lum[i - 1]:.2f} -> {lum[i]:.2f})"
    afwijking = max(abs(x - lum[0]) for x in lum)
    if afwijking > MAX_DRIFT:
        return f"wordt veel lichter of donkerder dan het schilderij ({afwijking:.2f})"

    wissels = turns(lum, FLASH_STEP)
    venster = max(1, int(fps))
    for a in range(len(wissels)):
        binnen = [w for w in wissels[a:] if w - wissels[a] < venster]
        if len(binnen) > MAX_TURNS_PER_SECOND:
            return f"flikkert ({len(binnen)} keer lichter en donkerder binnen een seconde)"
    return None


def turns(lum: list[float], step: float) -> list[int]:
    """Bij welke beeldjes de helderheid minstens `step` een kant op is gegaan.

    Elke keer telt vanaf het vorige uiterste: van het lichtste punt omlaag of
    van het donkerste punt omhoog. Langzaam drijven telt dus niet, heen en
    weer wel.
    """
    uit: list[int] = []
    if not lum:
        return uit
    hoog = laag = extreem = lum[0]
    richting = 0
    for i, x in enumerate(lum[1:], start=1):
        if richting == 0:
            hoog, laag = max(hoog, x), min(laag, x)
            if x - laag >= step:
                richting, extreem = 1, x
                uit.append(i)
            elif hoog - x >= step:
                richting, extreem = -1, x
                uit.append(i)
        elif richting > 0:
            if x > extreem:
                extreem = x
            elif extreem - x >= step:
                richting, extreem = -1, x
                uit.append(i)
        else:
            if x < extreem:
                extreem = x
            elif x - extreem >= step:
                richting, extreem = 1, x
                uit.append(i)
    return uit


def clip_groups(cfg: Config, timeline, seed: int = 0) -> list[tuple[list[int], float]]:
    """Per beeld, in de volgorde van de video: welke scenes het delen, en hoe
    lang het in beeld is (van het begin van de overgang erin tot het eind van
    de overgang eruit)."""
    from ..scripting.blueprint import visual_stamp
    from ..video.motion import group_scenes, windows_for

    fade = float(cfg.video.get("crossfade_seconds", 0.6))
    vensters = windows_for(list(timeline.holds), fade)
    groepen = group_scenes([s.visual for s in timeline.scenes], vensters, seed=seed)
    uit: list[tuple[list[int], float]] = []
    for groep in groepen:
        stempel = visual_stamp(timeline.scenes[groep.first].visual)
        leden = [i for i in range(groep.first, groep.last + 1)
                 if visual_stamp(timeline.scenes[i].visual) == stempel]
        uit.append((leden, groep.end - groep.start))
    return uit


def opening_extent(cfg: Config, timeline, seed: int = 0) -> tuple[list[int], float]:
    """Welke scenes het eerste beeld delen, en hoe lang dat beeld in beeld is."""
    groepen = clip_groups(cfg, timeline, seed=seed)
    return groepen[0] if groepen else ([], 0.0)


def attach_opening_clip(cfg: Config, timeline, workdir: Path, seed: int = 0,
                        progress: Callable[[str, float], None] | None = None) -> bool:
    """Geeft het eerste beeld een filmpje, als dat kan. True als het gelukt is.

    De scenes met dat beeld krijgen `clip` in hun visual (waar de beeldjes
    staan en met welk tempo); de motion-renderer speelt die dan af.
    """
    if not wanted(cfg) or not timeline.scenes:
        return False
    beeld = timeline.scenes[0].visual.get("image")
    if not beeld or not Path(beeld).exists():
        return False
    leden, in_beeld = opening_extent(cfg, timeline, seed=seed)
    if not leden:
        return False

    instelling = settings(cfg)
    seconden = clip_seconds(in_beeld, instelling)
    if progress:
        progress("openingsbeeld laten bewegen", 0.56)
    try:
        filmpje = generate_clip(cfg, Path(beeld), seconden, workdir.parent / "clip-cache")
        beeldjes = decode_frames(filmpje, cfg.resolution, cfg.fps, workdir / "clip-frames",
                                 seconds=min(seconden, in_beeld))
        probleem = flash_problem(luminances(beeldjes), cfg.fps)
        if probleem:
            raise ClipError(f"filmpje afgekeurd: {probleem}")
    except Exception as fout:  # noqa: BLE001 - nooit de run laten vallen
        print(f"openingsbeeld: blijft stilstaand ({fout})")
        return False

    _attach(timeline, leden, workdir / "clip-frames", cfg.fps)
    prijs = seconden * float(instelling.get("price_per_second", 0.094))
    print(f"openingsbeeld: {seconden} s bewegend ({len(beeldjes)} beeldjes, ~${prijs:.2f})")
    return True


def _attach(timeline, leden: list[int], frames: Path, fps: int) -> None:
    for i in leden:
        scene = timeline.scenes[i]
        # Een nieuwe dict: een latere scene die toevallig dezelfde dict deelt,
        # mag het filmpje niet nog een keer afspelen.
        scene.visual = {**scene.visual, "clip": {"frames": str(frames), "fps": int(fps)}}


def attach_clips(cfg: Config, timeline, workdir: Path, seed: int = 0,
                 progress: Callable[[str, float], None] | None = None) -> int:
    """Laat elk geschilderd beeld bewegen, niet alleen het eerste.

    Voor de cartoon-Shorts (video.all_clips). Van voor naar achter, tot het
    budget per Short op is (clips.max_seconds_per_short): wat daarna komt,
    blijft een stilstaand beeld met de gewone camera. Een filmpje dat mislukt
    of flitst, laat alleen dat ene beeld stilstaan. Geeft terug hoeveel
    beelden er bewegen.
    """
    from concurrent.futures import ThreadPoolExecutor

    if not wanted(cfg) or not timeline.scenes:
        return 0
    instelling = settings(cfg)
    budget = float(instelling.get("max_seconds_per_short", 45))
    taken: list[tuple[int, list[int], Path, int, float]] = []
    besteed = 0
    for n, (leden, in_beeld) in enumerate(clip_groups(cfg, timeline, seed=seed)):
        beeld = timeline.scenes[leden[0]].visual.get("image") if leden else None
        if not beeld or not Path(beeld).exists():
            continue
        seconden = clip_seconds(in_beeld, instelling)
        if besteed + seconden > budget:
            break
        besteed += seconden
        taken.append((n, leden, Path(beeld), seconden, in_beeld))
    if not taken:
        return 0

    if progress:
        progress(f"{len(taken)} beelden laten bewegen", 0.56)
    cache = workdir.parent / "clip-cache"

    def maak(taak: tuple[int, list[int], Path, int, float]) -> tuple[Path, int] | str:
        n, _, beeld, seconden, in_beeld = taak
        try:
            filmpje = generate_clip(cfg, beeld, seconden, cache)
            map_ = workdir / f"clip-frames-{n:02d}"
            beeldjes = decode_frames(filmpje, cfg.resolution, cfg.fps, map_,
                                     seconds=min(seconden, in_beeld))
            probleem = flash_problem(luminances(beeldjes), cfg.fps)
            if probleem:
                shutil.rmtree(map_, ignore_errors=True)
                return f"afgekeurd: {probleem}"
            return map_, len(beeldjes)
        except Exception as fout:  # noqa: BLE001 - nooit de run laten vallen
            return str(fout)

    werkers = max(1, int(instelling.get("workers", 4)))
    with ThreadPoolExecutor(max_workers=werkers) as pool:
        uitkomsten = list(pool.map(maak, taken))

    gelukt = 0
    seconden_gemaakt = 0
    for (n, leden, _, seconden, _), uitkomst in zip(taken, uitkomsten):
        if isinstance(uitkomst, str):
            print(f"beeld {n + 1}: blijft stilstaand ({uitkomst})")
            continue
        _attach(timeline, leden, uitkomst[0], cfg.fps)
        gelukt += 1
        seconden_gemaakt += seconden
    prijs = sum(t[3] for t in taken) * float(instelling.get("price_per_second", 0.094))
    print(f"bewegende beelden: {gelukt} van {len(taken)} gelukt, "
          f"{seconden_gemaakt} s bewegend (gevraagd ~${prijs:.2f})")
    return gelukt

