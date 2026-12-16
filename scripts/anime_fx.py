"""Proef: effectlaag voor anime-gevechten.

Neemt stilstaande sleutelbeelden en maakt er een korte montage van met
camerabeweging en effecten die in code getekend worden (niet door een AI):
snelheidslijnen, schokgolven, vonken, gloed, kleurschifting, schuddende
camera, hit-stop, impact-frames, regen en bloesem, plus zelf gemaakt geluid.

Impact-frames houden dezelfde gemiddelde helderheid als het beeld eromheen,
en tussen twee harde momenten zit steeds meer dan een seconde: geen flitsen.

Gebruik: python scripts/anime_fx.py <map met 1-standoff.jpg, 2-botsing.jpg, 3-sprong.jpg> <uit.mp4>
"""
from __future__ import annotations

import math
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

W, H, FPS = 1080, 1920, 24
RNG = np.random.default_rng(7)


def laad(pad: Path) -> np.ndarray:
    beeld = cv2.imread(str(pad), cv2.IMREAD_COLOR)
    # 30% groter dan het scherm, zodat de camera kan bewegen en schudden.
    groot = cv2.resize(beeld, (int(W * 1.3), int(H * 1.3)), interpolation=cv2.INTER_LANCZOS4)
    scherp = cv2.GaussianBlur(groot, (0, 0), 1.6)
    groot = cv2.addWeighted(groot, 1.55, scherp, -0.55, 0)   # lijnen scherper na het opschalen
    return groot.astype(np.float32) / 255.0


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- camera
def camera(beeld: np.ndarray, zoom: float, cx: float, cy: float, hoek: float = 0.0) -> np.ndarray:
    """Knipt een stuk uit het grote beeld: zoom 1 = het hele scherm, midden (cx, cy) in 0..1."""
    bh, bw = beeld.shape[:2]
    # Nooit buiten het beeld kijken: anders spiegelt de rand zichtbaar.
    zoom = max(zoom, 1.0)
    rand = 1 / (2.6 * zoom) + 0.012 * abs(hoek) + 0.01
    cx = min(1 - rand * (W / W), max(rand * (W / W), cx)) if rand < 0.5 else 0.5
    cy = min(1 - rand, max(rand, cy)) if rand < 0.5 else 0.5
    schaal = (W / bw) * 1.3 * zoom
    m = cv2.getRotationMatrix2D((cx * bw, cy * bh), hoek, schaal)
    m[0, 2] += W / 2 - cx * bw
    m[1, 2] += H / 2 - cy * bh
    return cv2.warpAffine(beeld, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def schud(kracht: float, t: float) -> tuple[float, float, float]:
    if kracht <= 0:
        return 0.0, 0.0, 0.0
    f = t * 37.0
    return (kracht * 0.018 * (math.sin(f * 1.7) + 0.6 * math.sin(f * 3.1)),
            kracht * 0.018 * (math.cos(f * 1.3) + 0.6 * math.sin(f * 2.7)),
            kracht * 1.4 * math.sin(f * 2.3))


# ---------------------------------------------------------------- lagen
def gloed(beeld: np.ndarray, drempel: float = 0.72, kracht: float = 0.9) -> np.ndarray:
    klein = cv2.resize(beeld, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
    licht = np.clip(klein - drempel, 0, None) / (1 - drempel)
    licht = cv2.GaussianBlur(licht, (0, 0), 9) + 0.5 * cv2.GaussianBlur(licht, (0, 0), 26)
    return beeld + kracht * cv2.resize(licht, (W, H), interpolation=cv2.INTER_LINEAR)


def kleur(beeld: np.ndarray) -> np.ndarray:
    """Fel en verzadigd, diepe zwarten: de kleuren van een moderne anime-aflevering."""
    hsv = cv2.cvtColor(np.clip(beeld, 0, 1), cv2.COLOR_BGR2HSV)
    hsv[..., 1] = np.clip(hsv[..., 1] * 1.35, 0, 1)
    b = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    b = np.clip((b - 0.5) * 1.12 + 0.5, 0, 1)
    b = b * b * (3 - 2 * b) * 0.35 + b * 0.65                  # zachte S-curve
    return b


_VIGNET = None


def vignet(beeld: np.ndarray) -> np.ndarray:
    global _VIGNET
    if _VIGNET is None:
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        r = np.sqrt(((x - W / 2) / (W * 0.62)) ** 2 + ((y - H / 2) / (H * 0.62)) ** 2)
        _VIGNET = (1 - 0.45 * np.clip(r - 0.55, 0, 1) ** 1.4)[..., None]
    return beeld * _VIGNET


def kleurschifting(beeld: np.ndarray, px: float) -> np.ndarray:
    if px < 0.5:
        return beeld
    uit = beeld.copy()
    m1 = np.float32([[1, 0, px], [0, 1, 0]])
    m2 = np.float32([[1, 0, -px], [0, 1, 0]])
    uit[..., 2] = cv2.warpAffine(beeld[..., 2], m1, (W, H), borderMode=cv2.BORDER_REFLECT)
    uit[..., 0] = cv2.warpAffine(beeld[..., 0], m2, (W, H), borderMode=cv2.BORDER_REFLECT)
    return uit


def snelheidslijnen(beeld: np.ndarray, cx: float, cy: float, kracht: float, seed: int) -> np.ndarray:
    """Concentratielijnen: witte wiggen vanaf de rand naar het midden van de actie."""
    if kracht <= 0:
        return beeld
    rng = np.random.default_rng(seed)
    laag = np.zeros((H, W), np.float32)
    mx, my = cx * W, cy * H
    for _ in range(int(70 * kracht) + 20):
        a = rng.uniform(0, 2 * math.pi)
        binnen = rng.uniform(0.28, 0.5) * H
        breed = rng.uniform(0.004, 0.014)
        ver = 1.5 * H
        p = np.array([[mx + math.cos(a) * binnen, my + math.sin(a) * binnen],
                      [mx + math.cos(a - breed) * ver, my + math.sin(a - breed) * ver],
                      [mx + math.cos(a + breed) * ver, my + math.sin(a + breed) * ver]], np.int32)
        cv2.fillConvexPoly(laag, p, rng.uniform(0.5, 1.0), lineType=cv2.LINE_AA)
    return beeld * (1 - 0.85 * kracht * laag[..., None]) + 0.85 * kracht * laag[..., None] * 0.97


def schokgolf(beeld: np.ndarray, cx: float, cy: float, leeftijd: float, kleur_bgr=(1.0, 0.85, 0.55)) -> np.ndarray:
    """Uitdijende ring die het beeld eromheen vervormt, met een lichtrand."""
    duur = 0.55
    if not 0 <= leeftijd < duur:
        return beeld
    t = leeftijd / duur
    straal = (0.05 + 0.75 * (1 - (1 - t) ** 2.4)) * H
    dikte = (0.06 * (1 - t) + 0.01) * H
    y, x = np.ogrid[0:H, 0:W]
    dx, dy = x - cx * W, y - cy * H
    r = np.sqrt(dx * dx + dy * dy) + 1e-3
    band = np.exp(-((r - straal) / dikte) ** 2).astype(np.float32)
    duw = band * (1 - t) * 34.0
    mapx = (x - dx / r * duw).astype(np.float32)
    mapy = (y - dy / r * duw).astype(np.float32)
    uit = cv2.remap(beeld, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    rand = (np.exp(-((r - straal) / (dikte * 0.25)) ** 2) * (1 - t) ** 1.5).astype(np.float32)
    return uit + rand[..., None] * np.array(kleur_bgr, np.float32) * 0.9


def impactframe(beeld: np.ndarray, toon: tuple, seed: int, doel: float | None = None) -> np.ndarray:
    """Twee-tonig inktbeeld met dezelfde gemiddelde helderheid: hard, maar geen flits."""
    grijs = cv2.cvtColor(np.clip(beeld, 0, 1), cv2.COLOR_BGR2GRAY)
    m = float(grijs.mean())
    donker, licht = 0.03, 0.92
    aandeel = min(0.95, max(0.05, (m - donker) / (licht - donker)))
    grens = np.quantile(grijs, 1 - aandeel)
    masker = (grijs > grens).astype(np.float32)
    # Lijnen van het origineel er dik overheen, zodat de figuren leesbaar blijven.
    g8 = (grijs * 255).astype(np.uint8)
    lijnen = cv2.Canny(cv2.GaussianBlur(g8, (0, 0), 1.5), 40, 110)
    lijnen = cv2.dilate(lijnen, np.ones((3, 3), np.uint8)).astype(np.float32) / 255.0
    masker = np.clip(masker - lijnen, 0, 1)
    masker = cv2.GaussianBlur(masker, (0, 0), 0.8)[..., None]
    inkt, papier = np.array(toon[0], np.float32), np.array(toon[1], np.float32)
    uit = inkt * (1 - masker) + papier * masker
    uit = snelheidslijnen(uit, 0.5, 0.5, 0.6, seed) * 0.92 + uit * 0.08
    if doel is not None:                       # precies even helder als het beeld ervoor
        for _ in range(3):
            nu = float(cv2.cvtColor(np.clip(uit, 0, 1), cv2.COLOR_BGR2GRAY).mean())
            uit = np.clip(uit + (doel - nu), 0, 1) if nu > 0 else uit
    return uit


@dataclass
class Vonken:
    pos: list = field(default_factory=list)

    def spat(self, cx: float, cy: float, n: int, kracht: float = 1.0) -> None:
        for _ in range(n):
            a = RNG.uniform(0, 2 * math.pi)
            v = RNG.uniform(400, 1500) * kracht
            self.pos.append([cx * W, cy * H, math.cos(a) * v, math.sin(a) * v - 200, RNG.uniform(0.25, 0.7), 0.0])

    def teken(self, beeld: np.ndarray, dt: float) -> np.ndarray:
        laag = np.zeros((H, W, 3), np.float32)
        nieuw = []
        for p in self.pos:
            x, y, vx, vy, leven, oud = p
            oud += dt
            if oud > leven:
                continue
            nx, ny = x + vx * dt, y + vy * dt
            vy += 1800 * dt
            vx *= 0.96
            k = 1 - oud / leven
            cv2.line(laag, (int(x), int(y)), (int(nx), int(ny)), (0.55 * k, 0.85 * k, 1.0 * k), 3, cv2.LINE_AA)
            nieuw.append([nx, ny, vx, vy, leven, oud])
        self.pos = nieuw
        return beeld + laag * 1.4


@dataclass
class Weer:
    regen: np.ndarray = field(default_factory=lambda: RNG.uniform(0, 1, (260, 3)))
    bloesem: np.ndarray = field(default_factory=lambda: RNG.uniform(0, 1, (45, 4)))

    def teken(self, beeld: np.ndarray, t: float, wind: float) -> np.ndarray:
        laag = np.zeros((H, W), np.float32)
        for x0, y0, s in self.regen:
            y = ((y0 + t * (1.6 + s)) % 1.1 - 0.05) * H
            x = ((x0 + t * 0.25 * wind) % 1.0) * W
            lengte = 40 + 50 * s
            cv2.line(laag, (int(x), int(y)), (int(x - 12 * wind), int(y + lengte)), 0.35 + 0.3 * s, 1, cv2.LINE_AA)
        uit = beeld + laag[..., None] * 0.35
        for x0, y0, s, f in self.bloesem:
            y = ((y0 + t * (0.12 + 0.1 * s)) % 1.1 - 0.05) * H
            x = ((x0 + t * (0.18 + 0.2 * s) * wind + 0.03 * math.sin(t * 3 + f * 9)) % 1.0) * W
            r = int(5 + 9 * s)
            cv2.ellipse(uit, (int(x), int(y)), (r, int(r * 0.6)), (t * 200 + f * 360) % 360, 0, 360,
                        (0.80, 0.70, 1.0), -1, cv2.LINE_AA)
        return uit


def korrel(beeld: np.ndarray) -> np.ndarray:
    ruis = RNG.normal(0, 0.018, (H // 2, W // 2)).astype(np.float32)
    return beeld + cv2.resize(ruis, (W, H))[..., None]


# ---------------------------------------------------------------- montage
_TEKST: dict = {}
FONT = "/usr/share/fonts/opentype/inter/InterDisplay-Black.otf"


def tekst(beeld: np.ndarray, regel: str, alpha: float, y: float = 0.82, grootte: float = 3.4) -> np.ndarray:
    """Dikke titel met zwarte rand, schuin zoals een anime-titelkaart."""
    if alpha <= 0:
        return beeld
    if regel not in _TEKST:
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype(FONT if Path(FONT).exists() else "DejaVuSans-Bold.ttf", int(grootte * 48))
        laag = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(laag)
        bx = d.textbbox((0, 0), regel, font=font, stroke_width=16)
        org = ((W - (bx[2] - bx[0])) // 2, int(y * H) - (bx[3] - bx[1]) // 2)
        d.text(org, regel, font=font, fill=(255, 214, 51, 255), stroke_width=16, stroke_fill=(0, 0, 0, 255))
        laag = laag.rotate(4, resample=Image.BICUBIC, center=(W / 2, y * H))
        arr = np.asarray(laag).astype(np.float32) / 255.0
        _TEKST[regel] = (arr[..., [2, 1, 0]], arr[..., 3:4])
    kleur_, a = _TEKST[regel]
    a = a * alpha
    return beeld * (1 - a) + kleur_ * a


def main(map_: Path, uit: Path) -> None:
    b1, b2, b3 = (laad(map_ / n) for n in ("1-standoff.jpg", "2-botsing.jpg", "3-sprong.jpg"))
    vonken, weer = Vonken(), Weer()
    BOTS = (0.54, 0.47)
    # Harde momenten (tijd, plek, beeld): steeds meer dan een seconde uit elkaar.
    klappen = [(3.40, BOTS, 2), (4.85, BOTS, 2), (6.30, BOTS, 2), (10.6, (0.47, 0.72), 3)]
    duur = 13.6
    frames = int(duur * FPS)
    geluid: list[tuple[str, float]] = [("regen", 0.0)]
    for k in klappen:
        geluid.append(("klap", k[0]))
    geluid += [("woesj", 2.95), ("woesj", 8.0), ("woesj", 9.9), ("stijg", 8.6), ("dreun", 10.6),
               ("puls", 1.2), ("puls", 2.2)]

    tmp = uit.with_suffix(".video.mp4")
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
                           "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", str(tmp)],
                          stdin=subprocess.PIPE)
    vorige_klap = -1
    for i in range(frames):
        t = i / FPS
        # hit-stop: na elke klap staat de tijd 0,17 s stil (alleen beweging, niet het geluid)
        laatste = max([k for k in klappen if k[0] <= t], key=lambda k: k[0], default=None)
        sinds = t - laatste[0] if laatste else 99.0
        bevroren = sinds < 0.17
        tk = laatste[0] if bevroren else t
        kracht = max(0.0, 1.0 - sinds / 0.6) if sinds < 0.6 else 0.0

        if t < 3.4:                                    # 1. tegenover elkaar
            p = t / 3.4
            zoom = 1.0 + 0.14 * ease(p)
            if t > 2.95:                               # de sprint: snel inzoomen
                zoom += 0.9 * ease((t - 2.95) / 0.45) ** 2
            beeld = camera(b1, zoom, 0.5 + 0.04 * ease(p), 0.52)
            ruw = beeld
            puls = 0.5 + 0.5 * math.sin(t * 5.5)
            beeld = gloed(beeld, 0.62 - 0.08 * puls, 0.8 + 0.6 * puls * ease(p))
            if t > 2.95:
                beeld = snelheidslijnen(beeld, 0.5, 0.5, ease((t - 2.95) / 0.45), seed=i)
            if t < 0.6:
                beeld = tekst(beeld, "WHO WINS?", 1.0 if t < 0.45 else (0.6 - t) / 0.15, 0.16, 3.0)
            wind = 1.0
        elif t < 8.0:                                  # 2. de botsing, drie keer
            p = (tk - 3.4) / 4.6
            zoom = 1.22 - 0.12 * ease(p) + 0.12 * kracht
            dx, dy, dh = schud(kracht * 1.6, t)
            beeld = camera(b2, zoom, BOTS[0] + dx, BOTS[1] + 0.02 + dy, dh)
            ruw = beeld
            beeld = gloed(beeld, 0.70, 0.7 + 0.5 * kracht)
            if t > 7.55:
                beeld = snelheidslijnen(beeld, 0.5, 0.25, ease((t - 7.55) / 0.45), seed=i)
            wind = 1.6
        else:                                          # 3. de sprong en de slotslag
            p = (tk - 8.0) / 5.6
            if tk < 10.6:
                q = ease((tk - 8.0) / 2.6)
                zoom, cy, hoek = 1.35 - 0.25 * q, 0.62 - 0.32 * q, -3 + 5 * q
            else:
                q = ease((tk - 10.6) / 3.0)
                zoom, cy, hoek = 1.1 + 0.35 * q, 0.30 + 0.38 * q, 2 - 2 * q
            dx, dy, dh = schud(kracht * 2.2, t)
            beeld = camera(b3, zoom, 0.5 + dx, cy + dy, hoek + dh)
            ruw = beeld
            beeld = gloed(beeld, 0.66, 0.9 + 0.6 * kracht)
            if 8.0 <= t < 8.45:
                beeld = snelheidslijnen(beeld, 0.5, 0.85, 1 - ease((t - 8.0) / 0.45), seed=i)
            if 9.9 <= t < 10.6:
                beeld = snelheidslijnen(beeld, 0.47, 0.6, ease((t - 9.9) / 0.7), seed=i)
            wind = 1.3

        beeld = weer.teken(beeld, t, wind)
        if laatste and sinds < 0.6:
            beeld = schokgolf(beeld, 0.5, 0.5 if laatste[2] == 2 else 0.55, sinds,
                              (1.0, 0.8, 0.45) if laatste[2] == 2 else (0.7, 0.85, 1.0))
            if laatste is not None and klappen.index(laatste) != vorige_klap:
                vorige_klap = klappen.index(laatste)
                vonken.spat(0.5, 0.5 if laatste[2] == 2 else 0.55, 140 if laatste[2] == 2 else 260,
                            1.0 if laatste[2] == 2 else 1.4)
        beeld = vonken.teken(beeld, 1 / FPS)
        beeld = kleurschifting(beeld, 9 * kracht)
        beeld = kleur(beeld)
        if laatste and sinds < 3 / FPS:                # drie beeldjes inkt
            toon = (((0.05, 0.02, 0.10), (0.75, 0.90, 1.0)) if laatste[2] == 2
                    else ((0.10, 0.02, 0.02), (0.55, 0.75, 1.0)))
            doel = float(cv2.cvtColor(np.clip(beeld, 0, 1), cv2.COLOR_BGR2GRAY).mean())
            beeld = impactframe(kleur(ruw), toon, seed=i, doel=doel)
        if t > 12.2:
            beeld *= max(0.0, 1 - (t - 12.2) / 0.6)
            if t > 12.6:
                beeld = tekst(beeld, "PART 2?", min(1.0, (t - 12.6) / 0.3), 0.52, 4.0)
        beeld = korrel(vignet(beeld))
        ff.stdin.write((np.clip(beeld, 0, 1) * 255).astype(np.uint8).tobytes())
    ff.stdin.close()
    ff.wait()

    wav = uit.with_suffix(".wav")
    maak_geluid(wav, duur, geluid)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-i", str(wav), "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-shortest", str(uit)], check=True)
    tmp.unlink()
    wav.unlink()


# ---------------------------------------------------------------- geluid
SR = 44100


def maak_geluid(pad: Path, duur: float, momenten: list[tuple[str, float]]) -> None:
    n = int(duur * SR)
    mix = np.zeros(n, np.float32)
    rng = np.random.default_rng(3)

    def leg(s: np.ndarray, t: float, vol: float) -> None:
        a = int(t * SR)
        b = min(n, a + len(s))
        mix[a:b] += s[: b - a] * vol

    def laagdoorlaat(x: np.ndarray, k: float) -> np.ndarray:
        from scipy.signal import lfilter
        return lfilter([k], [1, k - 1], x).astype(np.float32)

    for soort, t in momenten:
        if soort == "regen":
            ruis = rng.normal(0, 1, n).astype(np.float32)
            leg(laagdoorlaat(ruis, 0.25) * 0.5 + ruis * 0.05, 0, 0.12)
        elif soort == "woesj":
            d = int(0.5 * SR)
            ruis = rng.normal(0, 1, d).astype(np.float32)
            from scipy.signal import butter, sosfilt
            x = np.zeros(d, np.float32)
            for j, f in enumerate(np.linspace(300, 3500, 8)):
                sos = butter(2, [f * 0.8, f * 1.2], "bandpass", fs=SR, output="sos")
                stuk = sosfilt(sos, ruis).astype(np.float32)
                env = np.exp(-((np.arange(d) / d - (j + 1) / 9) / 0.12) ** 2)
                x += stuk * env
            leg(x / (np.abs(x).max() + 1e-6), t, 0.55)
        elif soort == "klap":
            d = int(1.4 * SR)
            tt = np.arange(d) / SR
            metaal = sum(np.sin(2 * np.pi * f * tt) * np.exp(-tt * v)
                         for f, v in ((1730, 5), (2410, 7), (3320, 9), (4890, 12), (987, 4)))
            stoot = rng.normal(0, 1, d) * np.exp(-tt * 40)
            bas = np.sin(2 * np.pi * (55 + 90 * np.exp(-tt * 18)) * tt) * np.exp(-tt * 5)
            x = (0.35 * metaal + 0.8 * stoot + 1.2 * bas).astype(np.float32)
            leg(np.tanh(x * 1.5), t, 0.7)
        elif soort == "dreun":
            d = int(2.6 * SR)
            tt = np.arange(d) / SR
            x = np.sin(2 * np.pi * (38 + 70 * np.exp(-tt * 9)) * tt) * np.exp(-tt * 1.6)
            x += laagdoorlaat(rng.normal(0, 1, d).astype(np.float32), 0.05) * np.exp(-tt * 2.2) * 3
            leg(np.tanh(x.astype(np.float32) * 2), t, 0.8)
        elif soort == "stijg":
            d = int(2.0 * SR)
            tt = np.arange(d) / SR
            x = np.sin(2 * np.pi * (120 * tt + 160 * tt ** 2)) * (tt / 2.0) ** 2
            x += rng.normal(0, 1, d) * (tt / 2.0) ** 3 * 0.4
            leg(x.astype(np.float32), t, 0.3)
        elif soort == "puls":
            d = int(0.9 * SR)
            tt = np.arange(d) / SR
            leg((np.sin(2 * np.pi * 48 * tt) * np.exp(-tt * 6)).astype(np.float32), t, 0.6)

    # trommels onder de botsing en de sprong (taiko-achtig, 140 bpm)
    tel = 60 / 140
    t = 3.4
    while t < 12.2:
        d = int(0.5 * SR)
        tt = np.arange(d) / SR
        x = np.sin(2 * np.pi * (70 + 40 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 9)
        leg(x.astype(np.float32), t, 0.35)
        t += tel
    stil = int(12.6 * SR)
    mix[stil:] *= np.linspace(1, 0, n - stil)
    mix = np.tanh(mix * 1.2) * 0.9
    stereo = np.stack([mix, mix], 1)
    with wave.open(str(pad), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((stereo * 32767).astype(np.int16).tobytes())


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
