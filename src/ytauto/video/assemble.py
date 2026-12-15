"""Zet een blueprint om in een afgemonteerde mp4.

De opbouw in drie stappen:
  1. per scene een PNG renderen en de zin laten inspreken;
  2. één audiospoor bouwen waarin elke zin op zijn eigen tijdstip staat,
     met het muziekbed eronder;
  3. ffmpeg de beelden aan elkaar laten vloeien en het geheel encoderen.

De tijdlijn wordt in stap 2 exact vastgelegd. Stap 3 volgt die tijdlijn,
zodat beeld en geluid niet uit elkaar kunnen lopen bij een lange video.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from ..audio.music import SAMPLE_RATE, bed_for, pick_library_track, write_wav
from ..config import ROOT, Config
from ..media import duration as media_duration
from ..media import ffmpeg_bin
from ..render.frame import render_frame
from ..script_builder import Scene
from ..scripting.blueprint import Blueprint, picture_prompt, to_scenes, visual_stamp
from ..tts import narrate
from ..tts.timing import word_times_for

LEAD_IN = 0.35        # stilte voor de zin begint
TAIL = 0.45           # stilte na de zin, voor de overgang

Progress = Callable[[str, float], None]


def _noop(message: str, fraction: float) -> None:
    pass


# Het geschilderde beeld waar de thumbnail op gebouwd wordt (in de werkmap).
THUMBNAIL_SOURCE = "thumbnail-source.jpg"


@dataclass
class Timeline:
    scenes: list[Scene]
    starts: list[float]        # startmoment van elke scene op de tijdlijn
    holds: list[float]         # hoe lang elke scene in beeld blijft
    total: float


# ---------------------------------------------------------------------------
#  Stap 1: beeld en stem
# ---------------------------------------------------------------------------


def prepare_assets(
    cfg: Config,
    blueprint: Blueprint,
    workdir: Path,
    seed: int = 0,
    progress: Progress = _noop,
) -> Timeline:
    scenes = to_scenes(blueprint, seed=seed)
    frames_dir = workdir / "frames"
    voice_dir = workdir / "voice"
    frames_dir.mkdir(parents=True, exist_ok=True)
    voice_dir.mkdir(parents=True, exist_ok=True)

    resolution = cfg.resolution
    holds: list[float] = []
    attach_illustrations(cfg, blueprint, scenes, workdir, seed, progress)

    # Eerst de stem van het hele verhaal, in één keer: zo houdt de hele
    # aflevering één stem, ook als ElevenLabs halverwege uitvalt (dan doet
    # de gratis stem alles opnieuw). De beelden komen daarna.
    regels = [(scene.narration, voice_dir / f"{scene.id}.mp3", scene.pace) for scene in scenes]
    duren = narrate(cfg, regels, cache_dir=workdir.parent / "voice-cache",
                    progress=lambda i, n: progress(f"stem {i}/{n}", i / n * 0.3))
    for scene, (_, mp3, _), spoken in zip(scenes, regels, duren):
        scene.audio_path = str(mp3)
        scene.duration = spoken
        scene.words = word_times_for(scene.narration, mp3)

    # Opeenvolgende beats delen meestal hetzelfde beeld. Dat beeld twee keer
    # tekenen kost bij een lang verhaal tientallen seconden voor een bestand
    # dat er al is; de bytes kopiëren kost een milliseconde.
    getekend: dict[str, Path] = {}

    for index, scene in enumerate(scenes):
        png = frames_dir / f"{scene.id}.png"
        if not png.exists():
            stempel = visual_stamp(scene.visual)
            eerder = getekend.get(stempel)
            if eerder is not None and eerder.exists():
                png.write_bytes(eerder.read_bytes())
            else:
                render_frame(scene.visual, resolution, seed=seed + index).save(png, optimize=False)
                getekend[stempel] = png

        spoken = scene.duration

        # Bij een Short is de adem voor en na de zin korter; daar is stilte
        # geen rust maar dode tijd.
        lucht = float(cfg.video.get("lead_in", LEAD_IN)) + float(cfg.video.get("tail", TAIL))
        hold = max(scene.min_duration, lucht + spoken) + scene.pause_after
        hold = max(hold, float(cfg.safety.get("min_scene_seconds", 2.5)))
        holds.append(hold)

        progress(f"scene {index + 1}/{len(scenes)}", 0.3 + (index + 1) / len(scenes) * 0.25)

    starts, running = [], 0.0
    for hold in holds:
        starts.append(running)
        running += hold

    return Timeline(scenes=scenes, starts=starts, holds=holds, total=running)


# Wanneer elke zin in beeld komt. Het uploaden leest dit om de hoofdstukken
# met de echte tijden in de beschrijving te zetten.
TIMELINE_FILE = "tijdlijn.json"


def save_timeline(timeline: Timeline, workdir: Path) -> Path:
    pad = workdir / TIMELINE_FILE
    pad.write_text(json.dumps({
        "starts": [round(t, 3) for t in timeline.starts],
        "total": round(timeline.total, 3),
        "ids": [scene.id for scene in timeline.scenes],
    }), encoding="utf-8")
    return pad


def attach_illustrations(cfg: Config, blueprint: Blueprint, scenes: list[Scene],
                         workdir: Path, seed: int, progress: Progress = _noop) -> int:
    """Hangt geschilderde beelden aan de scenes, als dat kan.

    Een scene zonder gelukt beeld krijgt het vorige; lukt het geheel niet,
    dan blijft alles bij de silhouetten. Geeft het aantal beelden terug.
    """
    from ..render import illustrate

    # Een thumbnailbeeld van een vorige keer mag nooit blijven hangen.
    (workdir / THUMBNAIL_SOURCE).unlink(missing_ok=True)
    prompts = [scene.visual.get("picture") for scene in scenes]
    if not any(prompts) or not illustrate.available(cfg):
        for scene in scenes:
            scene.visual.pop("picture", None)
        return 0

    instelling = illustrate.settings(cfg)
    grens = int(instelling["max_per_short" if blueprint.shorts else "max_per_video"])
    # Het beeld voor de thumbnail gaat in dezelfde ronde mee, als laatste:
    # komt het boven de grens uit, dan valt alleen dat beeld weg.
    duim = "" if blueprint.shorts else (getattr(blueprint, "thumbnail_picture", "") or "").strip()
    duim = picture_prompt(blueprint, duim) or ""
    lijst = [p for p in prompts if p] + ([duim] if duim else [])
    progress("illustraties maken", 0.02)
    beelden = illustrate.illustrate_all(cfg, lijst, cfg.resolution, seed,
                                       workdir.parent / "image-cache", grens)
    vorige: str | None = None
    for scene in scenes:
        prompt = scene.visual.pop("picture", None)
        pad = beelden.get(prompt) if prompt else None
        if pad is not None:
            vorige = str(pad)
        if beelden and vorige:
            scene.visual["image"] = vorige
    if beelden and not vorige:
        return 0
    # De eerste scenes voor het eerste gelukte beeld krijgen dat beeld ook.
    eerste = next((scene.visual["image"] for scene in scenes if "image" in scene.visual), None)
    if eerste:
        for scene in scenes:
            scene.visual.setdefault("image", eerste)

    # Zwarte filmbalken eraf en de belichting gelijk trekken, nu het nog
    # niets kost: na het renderen keurde de flitscontrole anders de hele
    # video af.
    from ..render.grading import HIGH, balance_paintings, pick_cover, prepared_copy

    balance_paintings(scenes, workdir.parent / "image-cache",
                      float(cfg.safety.get("max_luminance_delta", 0.35)),
                      hoog=float(instelling.get("max_brightness", HIGH)))

    # Waar de thumbnail op komt: het eigen beeld, anders het sterkste uit de video.
    omslag = workdir / THUMBNAIL_SOURCE
    if not blueprint.shorts:
        bron = beelden.get(duim) if duim else None
        bron = prepared_copy(bron, None, workdir.parent / "image-cache") if bron else pick_cover(scenes)
        if bron:
            omslag.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bron, omslag)
    return len(beelden)


# ---------------------------------------------------------------------------
#  Stap 2: audiospoor
# ---------------------------------------------------------------------------


def decode_audio(path: Path) -> np.ndarray:
    """Leest een audiobestand als mono float32 op 44,1 kHz."""
    result = subprocess.run(
        [ffmpeg_bin(), "-v", "error", "-i", str(path), "-f", "f32le",
         "-ar", str(SAMPLE_RATE), "-ac", "1", "-"],
        capture_output=True, check=True,
    )
    return np.frombuffer(result.stdout, dtype="<f4").copy()


def build_audio_track(
    cfg: Config,
    timeline: Timeline,
    out_path: Path,
    seed: int = 0,
    progress: Progress = _noop,
) -> Path:
    total_samples = int((timeline.total + 1.0) * SAMPLE_RATE)
    voice = np.zeros(total_samples, dtype=np.float32)

    for index, (scene, start) in enumerate(zip(timeline.scenes, timeline.starts)):
        if not scene.audio_path:
            continue
        samples = decode_audio(Path(scene.audio_path))
        # Dezelfde aanloop als waarmee de schermtijd berekend is. Stond hier
        # de vaste LEAD_IN, dan zou een Short zijn eigen kortere aanloop niet
        # terugzien en zou de staart korter uitvallen dan bedoeld.
        offset = int((start + float(cfg.video.get("lead_in", LEAD_IN))) * SAMPLE_RATE)
        end = min(total_samples, offset + len(samples))
        if end > offset:
            voice[offset:end] += samples[:end - offset]
        progress("audio", 0.55 + (index + 1) / len(timeline.scenes) * 0.15)

    # Stem eerst op een vaste piek zetten, daarna pas de muziek eronder.
    peak = float(np.max(np.abs(voice))) or 1.0
    voice = voice / peak * 0.82

    source = cfg.music.get("source", "synth")
    if source != "none":
        gain = 10 ** (float(cfg.music.get("volume_db", -26)) / 20.0)
        bed = _music_bed(cfg, timeline.total + 1.0, seed, source)
        length = min(len(bed), total_samples)
        voice[:length] += bed[:length] * gain

    write_wav(out_path, np.clip(voice, -1.0, 1.0))
    return out_path


def _music_bed(cfg: Config, duration: float, seed: int, source: str) -> np.ndarray:
    if source == "library":
        track = pick_library_track(ROOT / "assets" / "music")
        if track:
            bed = decode_audio(track)
            needed = int(duration * SAMPLE_RATE)
            if len(bed) < needed:                      # herhalen tot het past
                bed = np.tile(bed, int(needed / max(1, len(bed))) + 1)
            return bed[:needed]
    return bed_for(cfg.music.get("mood", "kids"), duration, seed)


# ---------------------------------------------------------------------------
#  Stap 3: monteren
# ---------------------------------------------------------------------------


def _run_ffmpeg(args: list[str]) -> None:
    result = subprocess.run([ffmpeg_bin(), "-y", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg mislukt:\n{result.stderr[-2000:]}")


def _encoder_args(cfg: Config) -> list[str]:
    return [
        "-c:v", "libx264",
        "-preset", str(cfg.video.get("encoder_preset", "medium")),
        "-crf", str(int(cfg.video.get("crf", 20))),
        "-pix_fmt", "yuv420p",
        "-r", str(cfg.fps),
        "-an",
        # Eén thread per stuk. De stukken draaien al naast elkaar, en x264 er
        # binnen ook nog eens laten threaden levert alleen wisselwerk op:
        # gemeten scheelt dit ruim een tiende van de montagetijd.
        "-threads", "1",
    ]


def plan_segments(holds: list[float], fade: float) -> list[tuple[str, int, float]]:
    """Deelt de tijdlijn op in stukken die los gecodeerd kunnen worden.

    Een beeld staat eerst stil ('hold') en vloeit daarna over in het volgende
    ('xfade'). Het eerste en het laatste beeld staan langer stil, omdat daar
    maar aan één kant een overgang zit.

    Wat eruit komt is per stuk: wat het is, welke scene het betreft, en hoe
    lang het duurt. De optelsom is precies sum(holds) + fade, net als
    voorheen, zodat beeld en geluid gelijk blijven lopen.
    """
    aantal = len(holds)
    if aantal == 1:
        return [("hold", 0, holds[0] + fade)]

    stukken: list[tuple[str, int, float]] = []
    for index, hold in enumerate(holds):
        stil = hold if index in (0, aantal - 1) else hold - fade
        stukken.append(("hold", index, max(stil, 1 / 30)))
        if index < aantal - 1:
            stukken.append(("xfade", index, fade))
    return stukken


@dataclass
class Shot:
    """Eén stuk video: welk beeld, hoe lang, en welk bestand het gebruikt."""

    kind: str                   # hold | xfade
    scene: int
    seconds: float
    image: Path | None = None   # afwijkend beeld, bijvoorbeeld met tekst erin


def caption_plan(cfg: Config, timeline: Timeline) -> list[list]:
    """Per beat de stukjes tekst met hun tijd op de tijdlijn."""
    from .captions import MAX_CHARS, time_chunks

    lead = float(cfg.video.get("lead_in", LEAD_IN))
    tekens = int(cfg.video.get("caption_chars", MAX_CHARS))
    woorden = int(cfg.video.get("caption_words", 0) or 0)
    plan = []
    for scene, start in zip(timeline.scenes, timeline.starts):
        plan.append(time_chunks(scene.narration, start + lead, scene.duration,
                                max_chars=tekens, words=scene.words, max_words=woorden))
    return plan


def with_captions(cfg: Config, timeline: Timeline, stukken: list[tuple[str, int, float]],
                  fade: float, frames_dir: Path, deel_dir: Path) -> list[Shot]:
    """Knipt de stilstaande stukken op waar de ondertiteling wisselt.

    Elk stukje krijgt zijn eigen beeld met de tekst er al in gebrand. Dat is
    bewust: zo blijft elk stuk een stilstaand beeld en verandert er niets aan
    de manier waarop er gecodeerd wordt.
    """
    from PIL import Image

    from .captions import burn_in

    if not cfg.video.get("captions"):
        return [Shot(kind=k, scene=i, seconds=s) for k, i, s in stukken]

    plan = caption_plan(cfg, timeline)
    geopend: dict[int, Image.Image] = {}       # elk beeld één keer inlezen
    minimum = 2.0 / cfg.fps
    shots: list[Shot] = []
    verstreken = 0.0
    teller = 0

    for soort, index, seconden in stukken:
        begin, eind = verstreken, verstreken + seconden
        verstreken = eind

        if soort != "hold":
            shots.append(Shot(kind=soort, scene=index, seconds=seconden))
            continue

        # De grenzen binnen dit stuk: waar tekst begint en waar hij ophoudt.
        stukjes = [c for c in plan[index] if c.end > begin and c.start < eind]
        grenzen: list[tuple[float, float, str]] = []
        loop = begin
        for chunk in stukjes:
            start = max(chunk.start, begin)
            stop = min(chunk.end, eind)
            if start > loop:
                grenzen.append((loop, start, ""))
            grenzen.append((start, stop, chunk.text))
            loop = stop
        if loop < eind:
            grenzen.append((loop, eind, ""))
        if not grenzen:
            grenzen = [(begin, eind, "")]

        # Snippers van minder dan twee beeldjes zijn niet te zien en
        # verstoren alleen de afrondingen; die gaan bij de buurman.
        samengevoegd: list[list] = []
        for start, stop, tekst in grenzen:
            if samengevoegd and stop - start < minimum:
                samengevoegd[-1][1] = stop
            else:
                samengevoegd.append([start, stop, tekst])

        basis = frames_dir / f"{timeline.scenes[index].id}.png"
        if index not in geopend:
            with Image.open(basis) as origineel:
                geopend[index] = origineel.convert("RGB")

        for start, stop, tekst in samengevoegd:
            beeld = None
            if tekst:
                beeld = deel_dir / f"cap-{teller:04d}.png"
                teller += 1
                # compress_level=1: deze bestanden leven een halve minuut en
                # worden daarna weggegooid. Comprimeren is hier tijd weggooien.
                burn_in(geopend[index], tekst).save(
                    beeld, optimize=False, compress_level=1)
            shots.append(Shot(kind="hold", scene=index,
                              seconds=stop - start, image=beeld))

    return shots


def _frame_counts(seconden: list[float], fps: int) -> list[int]:
    """Zet seconden om in hele beeldjes zonder dat de afrondingen oplopen.

    Per stuk afronden zou bij zestig scenes een seconde kunnen schelen, en
    dan loopt het beeld uit de pas met de stem. Daarom wordt de grens van
    elk stuk afgerond, niet de lengte.
    """
    aantallen: list[int] = []
    verstreken = 0.0
    vorige = 0
    for seconden in seconden:
        verstreken += seconden
        grens = round(verstreken * fps)
        aantallen.append(max(1, grens - vorige))
        vorige = grens
    return aantallen


def build_video(
    cfg: Config,
    timeline: Timeline,
    audio_path: Path,
    out_path: Path,
    workdir: Path,
    progress: Progress = _noop,
) -> Path:
    """Vloeit de PNG's aan elkaar en encodeert samen met het audiospoor.

    Dit gebeurt in stukjes en niet in één aanroep. Eén ffmpeg-opdracht met
    alle beelden tegelijk vraagt geheugen naar rato van het aantal scenes:
    elk beeld is een eigen invoer die vanaf seconde nul staat te decoderen
    terwijl de eerste overgang nog bezig is. Bij een verhaal van acht
    minuten (ruim zestig beelden) liep dat op tot dertien gigabyte en werd
    ffmpeg door het systeem afgeschoten, halverwege het encoderen.

    Nu wordt elk stuk apart gecodeerd — nooit meer dan twee beelden tegelijk
    in het geheugen — en worden de stukken daarna aan elkaar geplakt zonder
    opnieuw te coderen. Het resultaat is beeld voor beeld hetzelfde; alleen
    het geheugengebruik hangt niet meer af van de lengte van het verhaal.
    """
    fps = cfg.fps
    fade = float(cfg.video.get("crossfade_seconds", 0.6))
    frames_dir = workdir / "frames"
    deel_dir = workdir / "segments"
    if deel_dir.exists():
        shutil.rmtree(deel_dir)
    deel_dir.mkdir(parents=True)

    stukken = plan_segments(list(timeline.holds), fade)
    shots = with_captions(cfg, timeline, stukken, fade, frames_dir, deel_dir)
    beeldjes = _frame_counts([shot.seconds for shot in shots], fps)
    encoder = _encoder_args(cfg)
    filters = f"fps={fps},format=yuv420p,setsar=1"

    def opdracht(nummer: int, shot: Shot, aantal: int) -> list[str]:
        doel = deel_dir / f"{nummer:04d}.mp4"
        eerste = shot.image or frames_dir / f"{timeline.scenes[shot.scene].id}.png"
        ruim = (aantal + 2) / fps          # iets langer invoeren dan we afnemen

        if shot.kind == "hold":
            return ["-loop", "1", "-t", f"{ruim:.3f}", "-i", str(eerste),
                    "-vf", filters, "-frames:v", str(aantal), *encoder, str(doel)]

        tweede = frames_dir / f"{timeline.scenes[shot.scene + 1].id}.png"
        return ["-loop", "1", "-t", f"{ruim:.3f}", "-i", str(eerste),
                "-loop", "1", "-t", f"{ruim:.3f}", "-i", str(tweede),
                "-filter_complex",
                f"[0:v]{filters}[a];[1:v]{filters}[b];"
                f"[a][b]xfade=transition=fade:duration={shot.seconds:.3f}:offset=0[v]",
                "-map", "[v]", "-frames:v", str(aantal), *encoder, str(doel)]

    delen = [deel_dir / f"{nummer:04d}.mp4" for nummer in range(len(shots))]
    opdrachten = [opdracht(n, shot, aantal)
                  for n, (shot, aantal) in enumerate(zip(shots, beeldjes))]

    # De stukken weten niets van elkaar, dus ze kunnen naast elkaar. Eén stuk
    # van een paar seconden houdt één kern nauwelijks bezig; vier tegelijk
    # scheelt het meeste van de wachttijd.
    klaar = 0
    with ThreadPoolExecutor(max_workers=min(4, (os.cpu_count() or 2))) as pool:
        for _ in pool.map(_run_ffmpeg, opdrachten):
            klaar += 1
            progress("encoderen", 0.75 + 0.2 * klaar / len(opdrachten))

    lijst = deel_dir / "delen.txt"
    lijst.write_text("".join(f"file '{deel.name}'\n" for deel in delen), encoding="utf-8")

    # Alle stukken hebben dezelfde encoder-instellingen, dus aan elkaar
    # plakken kan zonder opnieuw te coderen. Dat is bijna gratis.
    beeldspoor = deel_dir / "beeld.mp4"
    _run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lijst),
                 "-c", "copy", str(beeldspoor)])

    progress("geluid eronder", 0.97)
    mux_audio(cfg, beeldspoor, audio_path, out_path)

    shutil.rmtree(deel_dir, ignore_errors=True)
    progress("klaar", 1.0)
    return out_path


def mux_audio(cfg: Config, beeldspoor: Path, audio_path: Path, out_path: Path) -> None:
    """Legt het geluid onder het beeld, op YouTube-luidheid."""
    loudness = float(cfg.safety.get("loudness_lufs", -14))
    _run_ffmpeg([
        "-i", str(beeldspoor), "-i", str(audio_path),
        "-map", "0:v", "-map", "1:a",
        "-af", f"loudnorm=I={loudness}:TP=-1.5:LRA=11",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(out_path),
    ])


# ---------------------------------------------------------------------------
#  Alles achter elkaar
# ---------------------------------------------------------------------------


def assemble(
    cfg: Config,
    blueprint: Blueprint,
    workdir: Path,
    seed: int = 0,
    progress: Progress = _noop,
) -> tuple[Path, float]:
    workdir.mkdir(parents=True, exist_ok=True)

    if cfg.video.get("captions"):
        # Twee soorten tekst tegelijk in beeld is er één te veel: de
        # plaatsnaam staat toch al in de zin die erbij gesproken wordt.
        for scene in blueprint.scenes:
            scene.caption = None

    timeline = prepare_assets(cfg, blueprint, workdir, seed=seed, progress=progress)
    save_timeline(timeline, workdir)

    # De flitscontrole kijkt naar de stilstaande beelden, en die zijn er nu
    # al. Afkeuren kan dus voordat er een half uur gerenderd is.
    from ..safety import check_frames

    rapport = check_frames(cfg, workdir / "frames")
    if not rapport.ok:
        raise ValueError("Beeld afgekeurd:\n" + rapport.summary())

    # Een Short opent met een bewegend beeld, als dat aan staat en lukt;
    # anders blijft het het stilstaande schilderij. Bij een cartoon-Short
    # (video.all_clips) beweegt elk beeld, zolang het budget het toelaat.
    from ..render.animate import attach_clips, attach_opening_clip

    if cfg.video.get("all_clips"):
        attach_clips(cfg, timeline, workdir, seed=seed, progress=progress)
    else:
        attach_opening_clip(cfg, timeline, workdir, seed=seed, progress=progress)

    audio = build_audio_track(cfg, timeline, workdir / "mix.wav", seed=seed, progress=progress)
    houtsnede = (cfg.video.get("woodcut_short") if blueprint.shorts
                 else getattr(blueprint, "variant", "") == "houtsnede")
    if cfg.video.get("style") == "woodcut" and houtsnede:
        # Houtsnede: elk beeld wordt in code uitgesneden en gedrukt (woodcut/).
        # Lukt dat niet, dan wordt het de gewone video, met dezelfde beelden:
        # liever een gewone video op tijd dan geen.
        from .woodcut import build_woodcut_video

        try:
            video = build_woodcut_video(cfg, blueprint, timeline, audio, workdir / "video.mp4",
                                        workdir, seed=seed, progress=progress)
            return video, timeline.total
        except Exception as exc:                                # noqa: BLE001
            print(f"  houtsnede mislukt ({exc}); het wordt de gewone video.")
            if not blueprint.shorts and blueprint.variant == "houtsnede":
                blueprint.variant = ""
    if cfg.video.get("motion", True):
        # Bewegend beeld: parallax, camera, sfeer en geanimeerde tekst.
        from .motion import build_motion_video
        video = build_motion_video(cfg, timeline, audio, workdir / "video.mp4", workdir,
                                   seed=seed, progress=progress)
        # De losse beeldjes van de filmpjes zijn nu verwerkt; de filmpjes
        # zelf blijven in de cache voor een volgende keer.
        for map_ in workdir.glob("clip-frames*"):
            shutil.rmtree(map_, ignore_errors=True)
    else:
        video = build_video(cfg, timeline, audio, workdir / "video.mp4", workdir,
                            progress=progress)

    return video, timeline.total


def probe_duration(path: Path) -> float:
    return media_duration(path)
