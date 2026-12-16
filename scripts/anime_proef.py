"""Proef: kort anime-gevecht met Wan 2.2 (open model, draait ook lokaal op een RTX 3060).

Eenmalig proefje, geen onderdeel van de pipeline. Maakt drie sleutelbeelden met
FLUX 3 Klein, laat Wan 2.2 A14B (480p, wat een 3060 lokaal aankan) er elk vijf
seconden beweging van maken, plus één vergelijking met LTX-Video, en plakt de
Wan-shots aan elkaar.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import requests

KEY = os.environ["FAL_KEY"]
KOP = {"Authorization": f"Key {KEY}"}
UIT = Path(sys.argv[1] if len(sys.argv) > 1 else "proef/anime")
UIT.mkdir(parents=True, exist_ok=True)

STIJL = ("anime key visual, 2D hand-drawn cel animation style, clean line art, cel shading, "
         "dramatic lighting, dynamic composition, vertical 9:16 frame, highly detailed background, "
         "no text, no letters, no watermark")
FIGUREN = ("an original young swordswoman with short white hair, a long crimson coat and a thin katana, "
           "facing an original masked brawler in dark armour with glowing blue gauntlets")
PLEK = "in a ruined stone temple courtyard at dusk, light rain, falling cherry blossom petals"

SHOTS = [
    ("1-standoff",
     f"Wide shot, {FIGUREN}, standing apart ready to fight, {PLEK}, wind blowing her coat. {STIJL}",
     "anime action scene, the two fighters stare each other down, wind whips the crimson coat and hair, "
     "rain and petals blow past, the brawler's gauntlets pulse with blue light, then both dash forward, "
     "slow camera push-in, fluid 2D anime animation"),
    ("2-botsing",
     f"Dynamic close shot, the white-haired swordswoman's katana clashes against the masked brawler's "
     f"glowing blue gauntlet, bright sparks and a shockwave ring, rain droplets frozen in the air, {PLEK}. {STIJL}",
     "anime action scene, katana and glowing gauntlet clash again and again, sparks burst, shockwave pushes "
     "rain and petals outward, fast impact frames, camera shakes, fluid 2D anime animation"),
    ("3-sprong",
     f"Low angle shot, the white-haired swordswoman in a crimson coat leaps high into the air above the "
     f"masked brawler, katana raised, a bright arc of light trailing the blade, {PLEK}. {STIJL}",
     "anime action scene, the swordswoman spins in mid-air and slashes down, a glowing arc of light follows "
     "the blade, the brawler raises his blue gauntlets to block, energy explodes, camera follows the jump, "
     "fluid 2D anime animation"),
]
NEG = ("3d render, realistic photo, blurry, deformed hands, extra limbs, morphing faces, static, "
       "text, watermark")


def wachtrij(model: str, body: dict) -> dict:
    a = requests.post(f"https://queue.fal.run/{model}", headers=KOP, json=body, timeout=120)
    a.raise_for_status()
    o = a.json()
    begin = time.time()
    while True:
        s = requests.get(o["status_url"], headers=KOP, timeout=60).json()
        if s.get("status") == "COMPLETED":
            break
        if time.time() - begin > 1500:
            raise SystemExit(f"{model} duurde te lang")
        time.sleep(5)
    r = requests.get(o["response_url"], headers=KOP, timeout=120)
    if r.status_code != 200:
        raise SystemExit(f"{model} gaf {r.status_code}: {r.text[:800]}")
    print(f"  {model}: {time.time() - begin:.0f} s")
    return r.json()


def haal(url: str, pad: Path) -> Path:
    pad.write_bytes(requests.get(url, timeout=300).content)
    return pad


import base64


def data_uri(pad: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(pad.read_bytes()).decode()


beelden = []
for naam, beeld, _ in SHOTS:
    pad = UIT / f"{naam}.jpg"
    if not pad.exists():
        print("beeld", naam)
        r = wachtrij("blackforestlabs/flux-3/klein/text-to-image",
                     {"prompt": beeld, "image_size": {"width": 720, "height": 1280}, "seed": 7,
                      "num_images": 1, "enable_safety_checker": True, "output_format": "jpeg",
                      "enable_prompt_expansion": False})
        haal(r["images"][0]["url"], pad)
    beelden.append((naam, data_uri(pad)))

RUSTIG = "gentle wind moves the hair and the coat, petals drift, slow camera push-in"
POGINGEN = [
    ("wan14", "fal-ai/wan/v2.2-a14b/image-to-video",
     {"resolution": "480p", "num_frames": 81, "frames_per_second": 16, "aspect_ratio": "9:16"}),
    ("wan5", "fal-ai/wan/v2.2-5b/image-to-video",
     {"resolution": "720p", "num_frames": 121, "frames_per_second": 24, "aspect_ratio": "9:16"}),
]

clips = []
for (naam, _, beweging), (_, url) in zip(SHOTS, beelden):
    for label, model, extra in POGINGEN:
        print(label, naam)
        try:
            r = wachtrij(model, {"prompt": beweging, "negative_prompt": NEG, "image_url": url,
                                 "seed": 7, **extra})
            clips.append(haal(r["video"]["url"], UIT / f"{label}-{naam}.mp4"))
            break
        except SystemExit as fout:
            print("  mislukt:", str(fout)[:160])
    else:
        if naam.startswith("1"):
            print("diagnose: rustige opdracht op hetzelfde beeld")
            try:
                r = wachtrij(POGINGEN[0][1], {"prompt": RUSTIG, "image_url": url, "seed": 7,
                                              **POGINGEN[0][2]})
                haal(r["video"]["url"], UIT / f"diagnose-{naam}.mp4")
                print("  rustige opdracht ging wel: het ligt aan de woorden")
            except SystemExit as fout:
                print("  ook rustig mislukt: het ligt aan het beeld:", str(fout)[:160])
if not clips:
    raise SystemExit("geen enkel filmpje")

lijst = UIT / "lijst.txt"
lijst.write_text("".join(f"file '{c.name}'\n" for c in clips))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lijst),
                "-vf", "scale=720:1280:flags=lanczos,fps=24", "-c:v", "libx264", "-crf", "20",
                "-pix_fmt", "yuv420p", "-an", str(UIT / "anime-gevecht.mp4")], check=True)
lijst.unlink()
print("klaar")
