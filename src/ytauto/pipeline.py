"""Orkestratie: van niets naar een gepubliceerde video.

Drie stappen die los van elkaar aan te roepen zijn, want dat is precies wat
de bedieningspagina nodig heeft: eerst het script laten schrijven en lezen,
daarna pas de video laten maken.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .config import ROOT, Config
from .planner import NothingToDo, check_rate_limit, pick_next
from .render.thumbnail import build_thumbnail
from .safety import SafetyReport, check_blueprint
from .scripting.blueprint import Blueprint
from .db import Store
from .video.assemble import THUMBNAIL_SOURCE, assemble, probe_duration

OUT_DIR = ROOT / "out"
CURRENT = OUT_DIR / "current.json"

Progress = Callable[[str, float], None]


def _noop(message: str, fraction: float) -> None:
    pass


@dataclass
class Episode:
    """Een aflevering met alles wat erbij hoort, op schijf."""

    blueprint: Blueprint
    workdir: Path

    @property
    def video_path(self) -> Path:
        return self.workdir / "video.mp4"

    @property
    def thumbnail_path(self) -> Path:
        return self.workdir / "thumbnail.jpg"

    @property
    def has_video(self) -> bool:
        return self.video_path.exists() and self.video_path.stat().st_size > 10_000


# ---------------------------------------------------------------------------
#  Stap 1: script
# ---------------------------------------------------------------------------


# Wie het script mag schrijven, en wat de terugval is als dat niet lukt.
# 'auto' is de standaard: hij pakt het beste wat beschikbaar is en eindigt
# altijd bij de ingebouwde verteller, zodat de knop nooit niets doet.
SCRIPT_CHAIN = {
    "auto":     ("claude", "ollama", "local"),
    "claude":   ("claude", "local"),
    "ollama":   ("ollama", "local"),
    "local":    ("local",),
    "template": ("template",),
}


def script_chain(cfg: Config) -> tuple[str, ...]:
    provider = str(cfg.script.get("provider", "auto"))
    return SCRIPT_CHAIN.get(provider, ("local",))


def resolve_script_provider(cfg: Config) -> str:
    """Wie het script straks werkelijk schrijft, zonder er een te laten schrijven.

    Gebruikt door 'ytauto check' en de bedieningspagina: die moeten kunnen
    zeggen of er iets afgeschreven gaat worden voordat je op de knop drukt.
    """
    for provider in script_chain(cfg):
        if provider == "claude":
            if not cfg.secrets.anthropic_api_key:
                continue
            try:
                import anthropic  # noqa: F401
            except ImportError:
                continue
            return "claude"
        if provider == "ollama":
            from .scripting.ollama_writer import is_available

            if not is_available(cfg):
                continue
            return "ollama"
        return provider
    return "local"


# Wat een schrijver kost. 'auto' zonder sleutel komt dus op niets uit.
PAID_PROVIDERS = {"claude"}


def plan_genre(cfg: Config, store: Store, kind: str) -> tuple[str, str]:
    """Welke soort er nu aan de beurt is, en wat Claude van eerdere cijfers leert."""
    from .scripting.genres import GENRES, choose_genre, feedback_lines, last_genre

    if cfg.channel.get("format", "kids") != "folklore":
        return "folklore", ""
    online = store.published_videos()
    gevraagd = os.getenv("YTAUTO_GENRE", "").strip().lower()
    if gevraagd in GENRES and not (gevraagd == "facts" and kind == "video"):
        soort = gevraagd                      # met de hand gekozen in de workflow
    else:
        soort = choose_genre(cfg, kind, online, last=last_genre(store.all_episodes(), kind))
    print(f"  soort: {soort}")
    return soort, feedback_lines(online, kind)


# Wat Claude te horen krijgt als de veiligheidscontrole zijn script afkeurt.
HERKANSING = ("\n\nJe vorige versie werd afgekeurd door de veiligheidscontrole: {reden}\n"
              "Schrijf een nieuwe versie zonder dat. Hetzelfde verhaal mag.")


def claude_met_herkansing(schrijf: Callable[[str], Blueprint], cfg: Config) -> Blueprint:
    """Laat Claude schrijven; keurt de controle het af, dan nog één keer.

    Meestal gaat het om één woord of zin ("kill himself" in een volksverhaal).
    Zonder herkansing nam de ingebouwde verteller het over, en die schrijft
    een Short die niet samenhangt. `schrijf` krijgt de extra tekst voor de
    opdracht mee: leeg bij de eerste poging.
    """
    blueprint = schrijf("")
    report = check_blueprint(cfg, blueprint)
    if report.ok:
        return blueprint
    reden = "; ".join(report.issues)
    print(f"  Claude's script afgekeurd ({reden}); Claude krijgt één herkansing.")
    return schrijf(HERKANSING.format(reden=reden))


def already_made(store: Store) -> list[str]:
    """Eerdere afleveringen voor de schrijver, nieuwste eerst.

    Met het idee erbij: een titel als "He Lived Twenty Years in One
    Afternoon" zegt niet welk verhaal het was, het idee wel.
    """
    uit = []
    for row in store.all_episodes():
        idee = (row["idea"] or "").strip()
        uit.append(f'{row["title"]} ({idee})' if idee else row["title"])
    return uit


def _write_with(cfg: Config, provider: str, store: Store,
                hint: str | None) -> Blueprint:
    """Laat één schrijver het proberen. Kan hij niet, dan volgt de volgende."""
    if provider == "claude":
        from .scripting.claude_writer import write_blueprint as claude_write

        made = already_made(store)
        soort, lessen = plan_genre(cfg, store, "video")
        return claude_met_herkansing(
            lambda extra: claude_write(cfg, already_made=made, hint=hint, genre=soort,
                                       feedback=lessen + extra), cfg)

    if provider == "ollama":
        from .scripting.ollama_writer import write_blueprint as ollama_write

        made = already_made(store)
        return ollama_write(cfg, already_made=made, hint=hint)

    verhalen = cfg.channel.get("format", "kids") == "folklore"

    if provider == "template":
        # De oude, kale terugval: alleen wat met de hand in de config staat.
        if verhalen:
            from .scripting.tale_writer import write_blueprint as tale_write

            return tale_write(cfg, taken=store.taken_keys())
        from .scripting.template_writer import write_blueprint as template_write

        return template_write(cfg, pick_next(cfg, store, enforce_rate_limit=False))

    if not verhalen:
        from .scripting.template_writer import write_blueprint as template_write

        return template_write(cfg, pick_next(cfg, store, enforce_rate_limit=False))

    # De drie verhalen uit config/tales.yaml zijn met de hand geschreven en
    # dus beter dan wat de generator maakt. Die gaan voor; is de bank op, dan
    # schrijft de verteller er zelf een, en die raakt nooit op.
    from .scripting.tale_writer import NoTalesLeft
    from .scripting.tale_writer import write_blueprint as tale_write

    try:
        return tale_write(cfg, taken=store.taken_keys())
    except NoTalesLeft:
        from .scripting.local_writer import write_blueprint as local_write

        return local_write(cfg, taken=store.taken_keys(), hint=hint)


def make_script(cfg: Config, hint: str | None = None, store: Store | None = None) -> Episode:
    """Bedenkt en schrijft een aflevering.

    Er is altijd een schrijver beschikbaar. Staat er een sleutel, dan schrijft
    Claude; draait er een lokaal model, dan doet dat het; en anders de
    ingebouwde verteller. Die laatste kost niets en raakt niet op.
    """
    store = store or Store()
    blueprint: Blueprint | None = None
    keten = script_chain(cfg)

    if cfg.script.get("provider", "auto") == "auto":
        # Bij 'auto' is het geen nieuws dat er geen sleutel staat: dan is dit
        # gewoon de gratis weg. Begin dus stil bij de eerste die er echt is,
        # zodat alleen een schrijver die het lát afweten een melding geeft.
        beschikbaar = resolve_script_provider(cfg)
        if beschikbaar in keten:
            keten = keten[keten.index(beschikbaar):]

    for index, provider in enumerate(keten):
        try:
            blueprint = _write_with(cfg, provider, store, hint)
            if index < len(keten) - 1:
                # Een script dat de controle niet doorkomt is net zo onbruikbaar
                # als geen script: dan mag de volgende schrijver het proberen.
                # Bij de laatste valt het hieronder alsnog af, met de reden.
                report = check_blueprint(cfg, blueprint)
                if not report.ok:
                    raise ValueError("afgekeurd door de veiligheidscontrole: " + report.summary())
            break
        except Exception as exc:                                # noqa: BLE001
            # Wat er ook misgaat bij een betaalde of externe schrijver — geen
            # sleutel, geen tegoed, geen netwerk, onbruikbare JSON — de
            # volgende in de rij mag het proberen. De laatste is de
            # ingebouwde verteller; gaat die stuk, dan hoor je het wel.
            if index == len(keten) - 1:
                raise
            print(f"  {provider} niet beschikbaar ({exc}); volgende schrijver.")

    if blueprint is None:                                       # pragma: no cover
        raise ValueError("Geen enkele scriptschrijver leverde iets op.")

    report = check_blueprint(cfg, blueprint)
    if not report.ok:
        raise ValueError("Script afgekeurd door de veiligheidscontrole:\n" + report.summary())

    workdir = OUT_DIR / blueprint.slug
    workdir.mkdir(parents=True, exist_ok=True)

    # De database is de bron; het bestand ernaast is er alleen om even in te
    # kunnen kijken. Wie out/ opruimt raakt dus niets kwijt.
    store.save_blueprint(blueprint)
    blueprint.save(workdir / "blueprint.json")

    set_current(blueprint.key)
    return Episode(blueprint=blueprint, workdir=workdir)


# ---------------------------------------------------------------------------
#  Shorts
# ---------------------------------------------------------------------------


def shorts_config(cfg: Config) -> Config:
    """Dezelfde config, maar staand en met een strakker tempo.

    De rest van de pipeline hoeft niets van Shorts te weten: hij leest de
    afmetingen uit `video`, en die worden hier vervangen door wat er in de
    `shorts`-sectie staat.
    """
    import copy

    raw = copy.deepcopy(cfg.raw)
    shorts = raw.get("shorts", {})
    raw["video"].update({
        "width": int(shorts.get("width", 1080)),
        "height": int(shorts.get("height", 1920)),
        "crossfade_seconds": float(shorts.get("crossfade_seconds", 0.30)),
        # De aanloop is even lang als de overgang, zodat de ondertiteling
        # pas begint als het vorige beeld helemaal weg is.
        "lead_in": float(shorts.get("lead_in", shorts.get("crossfade_seconds", 0.30))),
        "captions": bool(shorts.get("captions", True)),
        # Korte stukjes die meelopen met de stem, zoals op een telefoon gelezen wordt.
        "caption_chars": int(shorts.get("caption_chars", 20)),
        "tail": float(shorts.get("tail", 0.25)),
        # Het beeld is vlak getekend werk; tussen 'medium' en 'veryfast' zit
        # bij deze crf geen zichtbaar verschil, wel de helft van de tijd.
        "encoder_preset": str(shorts.get("encoder_preset", "veryfast")),
        # Beweging en korrel: wat de Short zegt, anders wat de lange video zegt.
        "motion": bool(shorts.get("motion", raw["video"].get("motion", True))),
        "grain": bool(shorts.get("grain", raw["video"].get("grain", True))),
        # Een bewegend eerste beeld: alleen waar het aan staat.
        "opening_clip": bool(shorts.get("opening_clip", raw["video"].get("opening_clip", False))),
    })
    # Een andere stem voor alleen de Shorts, bijvoorbeeld ElevenLabs:
    # shorts.tts gaat voor wat er onder tts staat.
    if isinstance(shorts.get("tts"), dict):
        raw["tts"] = {**raw["tts"], **shorts["tts"]}
    return Config(raw=raw, curriculum=cfg.curriculum, secrets=cfg.secrets)


# De stijlproef (vanaf 15-12-2026, met Paris afgesproken): een Short als
# raadsel, getekend als bewegende cartoon met grote losse woorden in beeld.
# Elk beeld beweegt, en dat kost rond $4 per Short; daarom hooguit
# shorts.proef_stijl.max van zulke Shorts, en pas daarna kiezen.
CARTOON: dict = {
    # Een eigen stijl: vlakke kleuren en dikke lijnen zoals een geanimeerde
    # uitleg-video, maar geen bestaand kanaal of figuur nagemaakt.
    "style": ("bold 2D cartoon illustration like a modern animated explainer, "
              "simple characters with big heads, large expressive eyes and clear "
              "emotions, thick clean dark outlines, flat bright saturated colours "
              "with soft cel shading, detailed colourful background, the characters "
              "large in the frame, full-bleed artwork filling the whole frame, no "
              "borders, no text, no letters, no numbers, no signature, no watermark"),
    "clip_prompt": ("The cartoon comes alive with lively, expressive 2D animation: the "
                    "characters act out the moment with clear, exaggerated cartoon "
                    "motion, gesture, turn their heads and change expression; hair, "
                    "clothes and background details move a little. Gentle camera "
                    "movement. Keep the flat cartoon look, the thick outlines, the "
                    "colours and the composition exactly as they are. No new "
                    "characters or objects, no text, no cuts, no flashes."),
    # Eén of twee woorden tegelijk, groot, net onder het midden.
    "caption_chars": 14,
    "caption_words": 2,
    "caption_size": 0.105,
    "caption_y": 0.64,
    # Hooguit zoveel seconden bewegend beeld per Short (x $0,094 = ~$4,20).
    "max_clip_seconds": 45,
    # Een cartoon is licht van zichzelf; niet dimmen tot een schilderij.
    "max_brightness": 0.70,
}

VARIANT_NAMEN = {"kort": "korte Short", "gewoon": "gewone Short",
                 "cartoon": "cartoon-Short (raadsel)",
                 # Proefvormen, alleen met de hand (workflow: variant).
                 "jij-kiest": "jij-kiest-Short", "quiz": "quiz-Short",
                 "top3": "top-drie-Short", "mythe": "mythe-tegen-waarheid-Short"}

# Hoe een Short eruitziet, met de hand te kiezen (workflow: stijl).
# Grote woorden: één of twee woorden tegelijk groot in beeld, zoals bij de
# cartoon, maar zonder betaald bewegend beeld.
GROTE_WOORDEN = {"caption_chars": 14, "caption_words": 2, "caption_size": 0.105,
                 "caption_y": 0.64}


# Beeldthema's voor Shorts (proef, vanaf 16-12-2026): elk beeld moet op een
# telefoon in één oogopslag te begrijpen zijn: één duidelijk onderwerp, groot
# in beeld, een rustige achtergrond. Altijd met grote woorden erbij.
THEMAS: dict[str, tuple[str, str]] = {
    "strip": ("stripverhaal", (
        "clean graphic novel illustration, confident black ink outlines, flat "
        "rich colours with simple shading, one clear subject large in the frame, "
        "readable expressions and gestures, simple uncluttered background, strong "
        "contrast between subject and background, full-bleed artwork filling the "
        "whole frame, no borders, no panels, no speech bubbles, no text, no "
        "letters, no signature, no watermark")),
    "papier": ("papieren collage", (
        "layered cut paper collage illustration, bold simple shapes cut from "
        "coloured paper with visible paper texture and soft drop shadows, one "
        "clear subject large in the centre, a few strong colours on a plain "
        "background, clean and graphic, easy to read at a glance, full-bleed "
        "artwork filling the whole frame, no borders, no text, no letters, no "
        "signature, no watermark")),
    "echt": ("realistisch", (
        "realistic historical scene like a high-end documentary reconstruction, "
        "natural light, sharp focus on one clear subject close to the camera, "
        "shallow depth of field, accurate period clothing and objects, rich but "
        "natural colours, full-bleed image filling the whole frame, no borders, "
        "no letterbox bars, no text, no letters, no signature, no watermark")),
}


def _grote_woorden(raw: dict) -> None:
    raw["video"].update(GROTE_WOORDEN)
    raw.setdefault("shorts", {}).update({"caption_chars": GROTE_WOORDEN["caption_chars"]})


def short_look(staand: Config) -> tuple[Config, str]:
    """De Short-config naar de met de hand gekozen stijl (YTAUTO_STIJL)."""
    import copy

    gekozen = os.getenv("YTAUTO_STIJL", "").strip().lower()
    if gekozen in ("houtsnede", "woodcut"):
        from .video.woodcut import woodcut_short_config

        return woodcut_short_config(staand), "staande houtsnede"
    if gekozen == "grote-woorden":
        raw = copy.deepcopy(staand.raw)
        _grote_woorden(raw)
        return Config(raw=raw, curriculum=staand.curriculum, secrets=staand.secrets), "grote woorden"
    if gekozen in THEMAS:
        naam, stijl = THEMAS[gekozen]
        raw = copy.deepcopy(staand.raw)
        raw["illustrations"] = {**(raw.get("illustrations") or {}), "style": stijl}
        _grote_woorden(raw)
        return (Config(raw=raw, curriculum=staand.curriculum, secrets=staand.secrets),
                f"{naam}, grote woorden")
    return staand, ""

# Per plek op de dag (twee per dag, zie short_variant): zo komt de cartoon
# één keer per dag, om en om 's ochtends en 's avonds, en blijven kort en
# gewoon allebei op beide tijden terugkomen.
ROOSTER_STIJL = ("cartoon", "kort", "gewoon", "cartoon",
                 "cartoon", "gewoon", "kort", "cartoon")


def cartoon_config(staand: Config) -> Config:
    """De Short-config, maar als cartoon: andere stijl, alles beweegt, grote woorden.

    Wat onder shorts.proef_stijl staat, gaat voor de standaard hierboven.
    """
    import copy

    raw = copy.deepcopy(staand.raw)
    eigen = (raw.get("shorts") or {}).get("proef_stijl") or {}
    stijl = {k: eigen.get(k, v) for k, v in CARTOON.items()}
    raw["illustrations"] = {**(raw.get("illustrations") or {}),
                            "style": " ".join(str(stijl["style"]).split()),
                            "max_brightness": float(stijl["max_brightness"])}
    raw["video"].update({
        "caption_chars": int(stijl["caption_chars"]),
        "caption_words": int(stijl["caption_words"]),
        "caption_size": float(stijl["caption_size"]),
        "caption_y": float(stijl["caption_y"]),
        # Korrel hoort bij een schilderij; op vlakke kleuren is het ruis.
        "grain": False,
        "motion": True,
        "opening_clip": True,
        "all_clips": True,
    })
    raw["clips"] = {**(raw.get("clips") or {}),
                    "prompt": " ".join(str(stijl["clip_prompt"]).split()),
                    "max_seconds_per_short": float(stijl["max_clip_seconds"])}
    # make_video past shorts_config nog een keer toe; die neemt deze waarden
    # uit `shorts` over, dus daar moeten ze ook staan (de proef-Short van
    # 14-12 kreeg zo stukjes van 20 tekens in plaats van 14).
    raw.setdefault("shorts", {}).update({
        "caption_chars": int(stijl["caption_chars"]),
        "grain": False,
        "motion": True,
        "opening_clip": True,
    })
    return Config(raw=raw, curriculum=staand.curriculum, secrets=staand.secrets)


def cartoons_made(store: Store) -> int:
    """Hoeveel cartoon-Shorts er al gemaakt zijn, ook mislukte: die kostten ook."""
    aantal = 0
    for rij in store.all_episodes():
        if not rij["shorts"]:
            continue
        try:
            variant = (json.loads(rij["raw_json"] or "{}") or {}).get("variant")
        except (TypeError, ValueError):
            continue
        aantal += variant == "cartoon"
    return aantal


def short_variant(cfg: Config, moment: datetime | None = None, cartoons: int = 0) -> str:
    """Welke helft van de proeven deze Short is: "kort", "gewoon", "cartoon",
    of leeg als er geen proef loopt.

    De proef met korte Shorts (shorts.proef_kort): om en om per plek, en elke
    dag andersom, zodat "kort" even vaak om 07:00 als om 18:00 komt. Loopt de
    stijlproef (shorts.proef_stijl) en zijn er nog geen `max` cartoons
    gemaakt (`cartoons`), dan volgt het ROOSTER_STIJL: één cartoon per dag.
    """
    shorts = cfg.raw.get("shorts") or {}
    kort = bool((shorts.get("proef_kort") or {}).get("aan"))
    stijl = shorts.get("proef_stijl") or {}
    cartoon = bool(stijl.get("aan")) and cartoons < int(stijl.get("max", 8))
    moment = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    middag = 1 if moment.hour >= 12 else 0
    dag = moment.date().toordinal()
    if cartoon:
        soort = ROOSTER_STIJL[(2 * dag + middag) % len(ROOSTER_STIJL)]
        return soort if soort == "cartoon" or kort else "gewoon"
    if not kort:
        return ""
    return "kort" if (dag + middag) % 2 == 0 else "gewoon"


def make_short(cfg: Config, hint: str | None = None,
               store: Store | None = None,
               moment: datetime | None = None) -> tuple[Config, Episode]:
    """Schrijft een Short en geeft de config terug waarmee hij gerenderd wordt.

    Staat er een Anthropic-sleutel, dan schrijft Claude de Short: één eigen
    verhaal van een minuut, geen ingekort lang verhaal. Anders, of als dat
    misgaat, schrijft de ingebouwde verteller hem. Ollama slaat Shorts over;
    een lokaal model houdt een verhaal in tien zinnen niet goed genoeg bij
    elkaar. `moment` is de plek waarvoor hij gemaakt wordt (anders nu); dat
    bepaalt welke helft van de proeven het wordt. Een cartoon-Short komt
    terug met de config van de cartoon (zie cartoon_config).
    """
    from .scripting.local_writer import write_short

    if cfg.channel.get("format", "kids") != "folklore":
        raise ValueError(
            "Shorts bestaan alleen voor de volksverhalen-vorm. "
            "Zet channel.format op 'folklore' in config/channel.yaml."
        )

    store = store or Store()
    staand = shorts_config(cfg)
    blueprint = None
    if resolve_script_provider(cfg) == "claude":
        from .scripting.claude_writer import write_short as claude_short

        try:
            made = already_made(store)
            soort, lessen = plan_genre(cfg, store, "short")
            # Met de hand te kiezen in de workflow (YTAUTO_VARIANT), anders
            # volgens het rooster van de proeven.
            gevraagd = os.getenv("YTAUTO_VARIANT", "").strip().lower()
            variant = (gevraagd if gevraagd in VARIANT_NAMEN
                       else short_variant(cfg, moment, cartoons=cartoons_made(store)))
            if variant:
                print(f"  proef: {VARIANT_NAMEN[variant]}")
            blueprint = claude_met_herkansing(
                lambda extra: claude_short(staand, already_made=made, hint=hint,
                                           genre=soort, feedback=lessen + extra,
                                           variant=variant), staand)
            if blueprint.key in store.taken_keys():
                blueprint.key = f"{blueprint.key}-{len(made) + 1}"
            report = check_blueprint(staand, blueprint)
            if not report.ok:
                raise ValueError("afgekeurd door de veiligheidscontrole: " + report.summary())
        except Exception as exc:                                # noqa: BLE001
            print(f"  claude niet bruikbaar voor de Short ({exc}); de verteller schrijft hem.")
            blueprint = None
    if blueprint is None:
        blueprint = write_short(staand, taken=store.taken_keys(), hint=hint)

    report = check_blueprint(staand, blueprint)
    if not report.ok:
        raise ValueError("Short afgekeurd door de veiligheidscontrole:\n" + report.summary())

    workdir = OUT_DIR / blueprint.slug
    workdir.mkdir(parents=True, exist_ok=True)
    store.save_blueprint(blueprint)
    blueprint.save(workdir / "blueprint.json")

    set_current(blueprint.key)
    if blueprint.variant == "cartoon":
        staand = cartoon_config(staand)
    else:
        staand, look = short_look(staand)
        if look:
            print(f"  stijl: {look}")
    return staand, Episode(blueprint=blueprint, workdir=workdir)


# ---------------------------------------------------------------------------
#  De afdaling
# ---------------------------------------------------------------------------

JOURNEYS = ROOT / "config" / "journeys.yaml"


def load_journeys(path: Path | None = None) -> list[dict]:
    """De reizen uit config/journeys.yaml."""
    import yaml

    pad = path or JOURNEYS
    if not pad.exists():
        return []
    return yaml.safe_load(pad.read_text(encoding="utf-8")).get("journeys", [])


def make_descent(cfg: Config, key: str = "", progress: Progress = _noop,
                 preview_seconds: float = 0.0) -> Path:
    """Maakt een afdaling: één doorlopende beweging van boven naar beneden.

    Dit gaat bewust buiten de boekhouding om. Een afdaling heeft geen beats
    en geen scenes; hem in het blueprint-model persen zou alleen maar een
    model kapotmaken dat voor verhalen bedoeld is.
    """
    from .video.descent_video import render

    reizen = load_journeys()
    if not reizen:
        raise ValueError("config/journeys.yaml bevat geen reizen.")

    gekozen = next((r for r in reizen if r["key"] == key), None) if key else reizen[0]
    if gekozen is None:
        beschikbaar = ", ".join(r["key"] for r in reizen)
        raise ValueError(f"Geen reis met sleutel {key!r}. Beschikbaar: {beschikbaar}")

    staand = shorts_config(cfg)
    workdir = OUT_DIR / f"{gekozen['key']}-descent"
    return render(staand, gekozen, workdir, seed=episode_seed(gekozen["key"]),
                  progress=progress, preview_seconds=preview_seconds)


# ---------------------------------------------------------------------------
#  Stap 2: video
# ---------------------------------------------------------------------------


def episode_seed(key: str) -> int:
    """Vaste seed per aflevering.

    Bewust niet hash(): die is per proces anders, waardoor dezelfde
    aflevering twee keer renderen een ander resultaat gaf.
    """
    import hashlib

    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % 100_000


def long_style(cfg: Config) -> str:
    """Welke beeldstijl een lange video krijgt: "houtsnede", of leeg voor de gewone.

    Met de hand te kiezen in de workflow (YTAUTO_STIJL), anders video.style
    in channel.yaml.
    """
    gevraagd = os.getenv("YTAUTO_STIJL", "").strip().lower()
    if gevraagd in ("houtsnede", "woodcut"):
        return "houtsnede"
    if gevraagd in ("gewoon", "geschilderd", "painted"):
        return ""
    return "houtsnede" if str(cfg.video.get("style", "")).strip().lower() in ("woodcut", "houtsnede") else ""


def long_config(cfg: Config, blueprint: Blueprint) -> tuple[Config, bool]:
    """De config voor een lange video, en of de blueprint nu pas houtsnede werd.

    Eén plek voor de keuze. Een blueprint die al houtsnede is, blijft dat (een
    herkansing ziet er hetzelfde uit); anders beslist long_style. Een gewone
    video krijgt nooit de houtsnede, ook niet als channel.yaml video.style:
    woodcut zegt en er met de hand 'gewoon' gekozen is.
    """
    from .video.woodcut import painted_config, woodcut_config

    gekozen = False
    if not blueprint.variant and long_style(cfg) == "houtsnede":
        blueprint.variant = "houtsnede"
        gekozen = True
    if blueprint.variant == "houtsnede":
        return woodcut_config(cfg), gekozen
    return painted_config(cfg), gekozen


def make_video(cfg: Config, episode: Episode, progress: Progress = _noop) -> Episode:
    if episode.blueprint.shorts:
        # Een Short is staand, ook als hij later met 'ytauto video' of via de
        # pagina gemaakt wordt in plaats van meteen met 'ytauto short'.
        # shorts_config is herhaalbaar: twee keer toepassen geeft hetzelfde.
        cfg = shorts_config(cfg)
    else:
        cfg, gekozen = long_config(cfg, episode.blueprint)
        if gekozen:
            print("  stijl: houtsnede")
            Store().save_blueprint(episode.blueprint)
            episode.blueprint.save(episode.workdir / "blueprint.json")
    seed = episode_seed(episode.blueprint.key)
    stijl = episode.blueprint.variant
    # assemble keurt het beeld zelf af (flitscontrole) voordat hij rendert.
    video, planned = assemble(cfg, episode.blueprint, episode.workdir,
                              seed=seed, progress=progress)
    if episode.blueprint.variant != stijl:
        # De houtsnede lukte niet en het werd de gewone video: zo telt hij
        # bij het vergelijken ook als gewone.
        Store().save_blueprint(episode.blueprint)
        episode.blueprint.save(episode.workdir / "blueprint.json")

    omslag = episode.workdir / THUMBNAIL_SOURCE
    build_thumbnail(episode.blueprint, episode.thumbnail_path,
                    background=omslag if omslag.exists() else None)

    # Wat er bij het uploaden in de beschrijving komt, met de hoofdstukken.
    # Handig bij een proef zonder upload: dan staat het bij de downloads.
    from .youtube.chapters import for_upload

    (episode.workdir / "beschrijving.txt").write_text(
        for_upload(episode.blueprint, episode.workdir).description, encoding="utf-8")

    Store().mark_produced(episode.blueprint.key, probe_duration(video))
    return episode


# ---------------------------------------------------------------------------
#  Stap 3: publiceren
# ---------------------------------------------------------------------------


def start_publishing(cfg: Config, store: Store, shorts: bool,
                     slot: datetime | None = None) -> str | None:
    """Mag er nu iets gemaakt worden om te publiceren? Zo niet, waarom niet.

    Met een vaste plek uit de dagplanning bepaalt die planning het tempo; dan
    wordt alleen een plek overgeslagen die al gevuld is. Zonder plek geldt de
    uploadrem. Wat doorgaat, telt als poging.
    """
    if slot is not None:
        if store.slot_filled(slot, shorts):
            return f"De plek van {slot:%Y-%m-%d %H:%M} UTC is al gevuld."
    else:
        try:
            check_rate_limit(cfg, store, shorts=shorts)
        except NothingToDo as exc:
            return str(exc)
    store.record_attempt(shorts=shorts, slot=slot)
    return None


def publish(cfg: Config, episode: Episode, store: Store | None = None,
            slot: datetime | None = None) -> str:
    from .youtube.upload import privacy_status, upload_video

    store = store or Store()
    if slot is None:
        check_rate_limit(cfg, store, shorts=bool(episode.blueprint.shorts))

    if not episode.has_video:
        raise ValueError("Er is nog geen video om te publiceren.")

    # Een Short krijgt geen eigen thumbnail: YouTube toont daar een beeld uit
    # de video zelf, en een aparte afbeelding instellen kan bij Shorts niet.
    thumbnail = None if episode.blueprint.shorts else episode.thumbnail_path
    # Op tijd klaar: YouTube zet hem zelf op de vaste tijd online. Te laat, of
    # bewust niet openbaar: dan gaat hij meteen online zoals ingesteld.
    publish_at = None
    if slot is not None and privacy_status(cfg) == "public":
        if slot > datetime.now(timezone.utc) + timedelta(minutes=10):
            publish_at = slot
    # Bij een lange video komen de hoofdstukken met de echte tijden onderaan
    # de beschrijving; de blueprint zelf blijft zoals Claude hem schreef.
    from .youtube.chapters import for_upload

    video_id = upload_video(cfg, for_upload(episode.blueprint, getattr(episode, "workdir", None)),
                            episode.video_path, thumbnail, publish_at=publish_at)
    store.mark_uploaded(episode.blueprint.key, video_id, published_at=publish_at, slot=slot)
    return video_id


# ---------------------------------------------------------------------------
#  Huidige aflevering
# ---------------------------------------------------------------------------


def adopt_loose_scripts(store: Store | None = None) -> list[str]:
    """Neemt scripts die nog los op schijf staan alsnog op in de database.

    Draait bij het opstarten. Wie de studio al gebruikte voordat de database
    er was, raakt zo niets kwijt.
    """
    return (store or Store()).import_json_files(OUT_DIR)


def set_current(key: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    CURRENT.write_text(json.dumps({
        "key": key,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }), encoding="utf-8")


def load_current(cfg: Config, store: Store | None = None) -> Episode | None:
    """De aflevering waar je nu aan werkt, uit de database."""
    if not CURRENT.exists():
        return None
    key = json.loads(CURRENT.read_text(encoding="utf-8")).get("key")
    if not key:
        return None

    blueprint = (store or Store()).load_blueprint(key)
    if blueprint is None:
        return None
    return Episode(blueprint=blueprint, workdir=OUT_DIR / blueprint.slug)


def open_episode(key: str, store: Store | None = None) -> Episode | None:
    """Haalt een oudere aflevering uit het archief en maakt hem de huidige."""
    blueprint = (store or Store()).load_blueprint(key)
    if blueprint is None:
        return None
    workdir = OUT_DIR / blueprint.slug
    workdir.mkdir(parents=True, exist_ok=True)
    set_current(key)
    return Episode(blueprint=blueprint, workdir=workdir)


def run_once(cfg: Config, progress: Progress = _noop, do_publish: bool = True,
             slot: datetime | None = None) -> dict:
    """Volautomatisch: bedenk, schrijf, maak en publiceer. Voor de planner."""
    store = Store()
    # Alleen remmen als er echt geüpload wordt: een testrun zonder upload
    # moet altijd een video opleveren.
    if do_publish:
        reden = start_publishing(cfg, store, shorts=False, slot=slot)
        if reden:
            return {"status": "skipped", "reason": reden}

    episode = make_script(cfg, store=store)
    progress("script klaar", 0.05)
    make_video(cfg, episode, progress=progress)

    result = {
        "status": "produced",
        "key": episode.blueprint.key,
        "title": episode.blueprint.title,
        "video": str(episode.video_path),
        "duration": probe_duration(episode.video_path),
    }
    if do_publish:
        result["video_id"] = publish(cfg, episode, store=store, slot=slot)
        result["status"] = "published"
    return result


def run_short(cfg: Config, progress: Progress = _noop, do_publish: bool = True,
              hint: str | None = None, slot: datetime | None = None) -> dict:
    """Volautomatisch een Short: schrijven, maken en publiceren.

    De weeklimiet wordt eerst gecontroleerd, zodat er geen script of beelden
    betaald worden voor een Short die toch niet online mag.
    """
    store = Store()
    if do_publish:
        reden = start_publishing(cfg, store, shorts=True, slot=slot)
        if reden:
            return {"status": "skipped", "reason": reden}

    staand, episode = make_short(cfg, hint=hint, store=store, moment=slot)
    progress("script klaar", 0.05)
    make_video(staand, episode, progress=progress)

    result = {
        "status": "produced",
        "key": episode.blueprint.key,
        "title": episode.blueprint.title,
        "video": str(episode.video_path),
        "duration": probe_duration(episode.video_path),
    }
    if do_publish:
        result["video_id"] = publish(staand, episode, store=store, slot=slot)
        result["status"] = "published"
    return result
