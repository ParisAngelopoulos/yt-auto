"""Opdrachtregel voor de pipeline.

    ytauto setup      sleutels invoeren en meteen testen
    ytauto panel      bedieningspagina openen (twee knoppen)
    ytauto script     laat een aflevering schrijven
    ytauto short      maak een Short: staand beeld, rond de minuut
    ytauto descent    maak een afdaling: doorlopende beweging
    ytauto video      maak de video van het laatste script
    ytauto publish    zet die video op YouTube
    ytauto run        alles achter elkaar, zonder tussenkomst
    ytauto library    alles wat er ooit geschreven is
    ytauto open KEY   een oudere aflevering terughalen
    ytauto find TEXT  zoek in alle gesproken tekst
    ytauto sql "..."  een eigen SELECT op de database
    ytauto export     alles als JSON wegschrijven
    ytauto status     wat is er gemaakt en wat staat er klaar
    ytauto voice      de gratis stem bekijken en testen
    ytauto beeldproef dezelfde beelden met twee modellen naast elkaar
    ytauto scriptproef alleen scripts laten schrijven, om ze te lezen
    ytauto kanaal     de kanaalpagina op YouTube bekijken en bijwerken
    ytauto kanaalbeeld bannervoorstellen voor de kanaalpagina schilderen
    ytauto check      controleer de sleutels en de omgeving
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from .config import load_config, write_secrets
from .pipeline import (adopt_loose_scripts, load_current, make_script, make_video,
                       open_episode, publish, run_once)
from .db import Store


def _progress(message: str, fraction: float) -> None:
    bar = "#" * int(fraction * 28)
    sys.stdout.write(f"\r  [{bar:<28}] {fraction * 100:3.0f}%  {message[:44]:<44}")
    sys.stdout.flush()
    if fraction >= 1.0:
        print()


def cmd_panel(args) -> int:
    from .ui.server import serve

    serve(port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_script(args) -> int:
    cfg = load_config()
    episode = make_script(cfg, hint=args.hint)
    bp = episode.blueprint
    print(f"\n  {bp.title}")
    print(f"  {bp.idea}")
    print(f"  {len(bp.beats)} scenes, {bp.word_count} woorden, "
          f"ongeveer {bp.estimated_duration / 60:.1f} minuten\n")
    print(bp.transcript())
    print(f"\n  Opgeslagen in {episode.workdir / 'blueprint.json'}")
    return 0


SLOT_HELP = "vaste tijd uit de dagplanning (ISO, UTC); YouTube zet hem dan op die tijd online"


def _slot(waarde: str) -> datetime:
    moment = datetime.fromisoformat(waarde)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def cmd_short(args) -> int:
    """Schrijft en maakt een Short in één keer: staand, rond de minuut."""
    from .pipeline import make_short, publish, start_publishing

    cfg = load_config()
    if args.publish:
        if not cfg.secrets.can_upload():
            print("  Geen YouTube-sleutels: de Short wordt alleen gemaakt.")
            args.publish = False
        else:
            reden = start_publishing(cfg, Store(), shorts=True, slot=args.slot)
            if reden:
                print(f"  Overgeslagen: {reden}")
                return 0
    staand, episode = make_short(cfg, hint=args.hint, moment=args.slot)
    bp = episode.blueprint
    print(f"\n  {bp.title}")
    print(f"  {len(bp.beats)} beats, {bp.word_count} woorden, "
          f"ongeveer {bp.estimated_duration:.0f} seconden\n")
    print(bp.transcript())

    if args.script_only:
        print(f"\n  Opgeslagen. Video maken met: ytauto video")
        return 0

    print()
    make_video(staand, episode, progress=_progress)
    print(f"  Klaar: {episode.video_path}")
    if args.publish:
        publish(staand, episode, slot=args.slot)
    return 0


def cmd_stats(args) -> int:
    """Haalt de YouTube-cijfers op en laat zien welke soort er vaker komt."""
    from .scripting.genres import describe_weights, proef_regels, score, watch_time
    from .youtube.stats import refresh_stats, refresh_watch_time, watch_time_problem

    cfg = load_config()
    store = Store()
    if cfg.secrets.can_upload():
        try:
            print(f"  cijfers bijgewerkt voor {refresh_stats(cfg, store)} video's")
        except Exception as exc:                                # noqa: BLE001
            print(f"  cijfers ophalen lukte niet: {exc}")
        try:
            print(f"  kijkduur bijgewerkt voor {refresh_watch_time(cfg, store)} video's")
        except Exception as exc:                                # noqa: BLE001
            print(f"  kijkduur overgeslagen: {watch_time_problem(exc)}")
    else:
        print("  Geen YouTube-sleutels; de bestaande cijfers worden getoond.")

    rijen = [r for r in store.published_videos() if r["views"] is not None]
    rijen.sort(key=lambda r: score(r) or 0, reverse=True)
    for r in rijen[:args.top]:
        soort = "short" if r["shorts"] else "video"
        kijk = watch_time(r)
        deel = f"{kijk[1]:>4.0f}%" if kijk else "    -"
        print(f"  {r['views']:>7} weergaven {deel}  {r['genre']:<8} {soort:<5}  {r['title']}")
    proef = proef_regels(store.published_videos())
    if proef:
        print()
        print("\n".join(proef))
    print("\n  Kans per soort bij de volgende keer:")
    print(describe_weights(cfg, store.published_videos()))
    return 0


def cmd_beeldproef(args) -> int:
    """Zet de beelden van de huidige aflevering per model naast elkaar."""
    from .pipeline import episode_seed, shorts_config
    from .render import illustrate
    from .render.compare import compare_models, default_models

    cfg = load_config()
    if not illustrate.available(cfg):
        print("  Geen FAL_KEY: er kunnen geen beelden gemaakt worden.")
        return 1
    episode = load_current(cfg)
    if episode is None:
        print("  Nog geen aflevering. Maak er eerst een, bijvoorbeeld met: ytauto short")
        return 1
    bp = episode.blueprint
    if bp.shorts:
        cfg = shorts_config(cfg)
    modellen = [m.strip() for m in (args.modellen or "").split(",") if m.strip()]
    if not modellen:
        modellen = default_models(illustrate.settings(cfg)["model"])
    pad = compare_models(cfg, bp, modellen, seed=episode_seed(bp.key),
                         cache_dir=episode.workdir.parent / "image-cache",
                         out_path=episode.workdir / "beeldproef.jpg", aantal=args.aantal)
    print(f"  Beeldproef: {pad}")
    return 0


def cmd_scriptproef(args) -> int:
    """Laat Claude alleen scripts schrijven: niets inspreken, maken of opslaan."""
    from .scriptproef import lees_onderdelen, scriptproef

    try:
        onderdelen = lees_onderdelen(args.onderdelen)
    except ValueError as exc:
        print(f"  {exc}")
        return 2
    return scriptproef(load_config(), onderdelen)


def cmd_kanaal(args) -> int:
    """Laat zien wat er op de kanaalpagina staat en wat er zou veranderen;
    met --toepassen gebeurt dat ook."""
    from .config import ROOT
    from .youtube.kanaal import (KanaalFout, gewenst, lees_kanaal, pas_toe, plan, toon,
                                 toon_plan)
    from .youtube.upload import build_client

    cfg = load_config()
    if not cfg.secrets.can_upload():
        print("  Geen YouTube-sleutels: de kanaalpagina is niet te lezen.")
        return 1
    youtube = build_client(cfg)
    try:
        stand = lees_kanaal(youtube)
    except KanaalFout as exc:
        print(f"  {exc}")
        return 1
    print("\n".join(toon(stand)))
    from .youtube.upload import playlist_for

    uploads = [{"id": r["video_id"], "titel": r["title"], "wanneer": r["published_at"],
                "lijst": playlist_for(cfg, bool(r["shorts"]), r["genre"])}
               for r in Store().published_videos() if r["video_id"]]
    wijzigingen, notities = plan(youtube, stand, gewenst(cfg), ROOT, uploads)
    print("\n  Bijwerken volgens channel.yaml:" if args.toepassen
          else "\n  Wat 'ytauto kanaal --toepassen' zou veranderen:")
    print("\n".join(toon_plan(wijzigingen, notities)))
    if not args.toepassen or not wijzigingen:
        return 0
    print()
    return 1 if pas_toe(wijzigingen) else 0


def cmd_kanaalbeeld(args) -> int:
    """Schildert bannervoorstellen voor de kanaalpagina, met de naam erop."""
    from .config import ROOT
    from .render import illustrate
    from .render.banner import voorstellen

    cfg = load_config()
    if not illustrate.available(cfg):
        print("  Geen FAL_KEY: er kunnen geen landschappen geschilderd worden.")
        return 1
    tekst = (cfg.raw.get("kanaal") or {}).get("banner_text") or {}
    naam = str(tekst.get("name") or cfg.channel["name"])
    soorten = [str(s) for s in (tekst.get("kinds") or [])]
    regel = str(tekst.get("line") or "")
    gemaakt = voorstellen(cfg, naam, soorten, regel, args.aantal,
                          ROOT / "assets" / "kanaal", ROOT / "out" / "kanaal-cache")
    print(f"  {len(gemaakt)} voorstellen in assets/kanaal/. Kies er een en zet die "
          "bij kanaal -> banner in channel.yaml; workflow-soort kanaal-bijwerken zet "
          "hem op YouTube.")
    return 0


def cmd_descent(args) -> int:
    """Een afdaling: doorlopende beweging, geen diashow."""
    from .pipeline import load_journeys, make_descent

    cfg = load_config()
    if args.list:
        for reis in load_journeys():
            print(f"  {reis['key']:12} {reis['title']}")
        return 0

    video = make_descent(cfg, key=args.key or "", progress=_progress,
                         preview_seconds=args.preview or 0.0)
    print(f"  Klaar: {video}")
    return 0


def cmd_video(args) -> int:
    cfg = load_config()
    episode = load_current(cfg)
    if episode is None:
        print("Geen script gevonden. Draai eerst: ytauto script")
        return 1
    print(f"  {episode.blueprint.title}")
    make_video(cfg, episode, progress=_progress)
    print(f"  Klaar: {episode.video_path}")
    return 0


def cmd_publish(args) -> int:
    cfg = load_config()
    episode = load_current(cfg)
    if episode is None or not episode.has_video:
        print("Geen video gevonden. Draai eerst: ytauto video")
        return 1
    video_id = publish(cfg, episode)
    print(f"  https://youtu.be/{video_id}")
    return 0


def cmd_run(args) -> int:
    cfg = load_config()
    result = run_once(cfg, progress=_progress, do_publish=not args.no_publish, slot=args.slot)
    print(f"\n  {result['status']}: {result.get('title', '')}")
    if result.get("reason"):
        print(f"  {result['reason']}")
    if result.get("video_id"):
        print(f"  https://youtu.be/{result['video_id']}")
    return 0


def cmd_setup(args) -> int:
    """Vraagt de sleutels, slaat ze op en test ze meteen."""
    from getpass import getpass

    from .config import Secrets
    from .ui.server import test_all_keys

    cfg = load_config()
    huidig = cfg.secrets

    print("\n  Sleutels instellen. Enter overslaan laat een bestaande sleutel staan.")
    print("  Alles is optioneel: zonder sleutels draait de studio gratis.\n")
    vragen = [
        ("ANTHROPIC_API_KEY", "Claude (schrijft de scripts; zonder sleutel doet de verteller het)",
         "console.anthropic.com/settings/keys", bool(huidig.anthropic_api_key)),
        ("ELEVENLABS_API_KEY", "ElevenLabs (spreekt in; zonder sleutel doet Piper het)",
         "elevenlabs.io -> Settings -> API Keys", bool(huidig.elevenlabs_api_key)),
        ("YOUTUBE_CLIENT_ID", "YouTube client id",
         "python scripts/get_youtube_token.py", bool(huidig.youtube_client_id)),
        ("YOUTUBE_CLIENT_SECRET", "YouTube client secret", "", bool(huidig.youtube_client_secret)),
        ("YOUTUBE_REFRESH_TOKEN", "YouTube refresh token", "", bool(huidig.youtube_refresh_token)),
    ]

    ingevoerd: dict[str, str] = {}
    for naam, omschrijving, bron, aanwezig in vragen:
        status = "al ingesteld" if aanwezig else "nog leeg"
        print(f"  {omschrijving}  [{status}]")
        if bron:
            print(f"    {bron}")
        waarde = getpass("    waarde: ").strip()
        if waarde:
            ingevoerd[naam] = waarde
        print()

    opgeslagen = write_secrets(ingevoerd)
    if opgeslagen:
        print(f"  Opgeslagen in .env: {', '.join(opgeslagen)}\n")
    else:
        print("  Niets gewijzigd. Bestaande sleutels worden nu getest.\n")

    cfg.secrets = Secrets.from_env()
    for naam, info in test_all_keys(cfg).items():
        if info.get("ok"):
            extra = info.get("detail") or info.get("warning") or ""
            print(f"  {naam:12} werkt {('- ' + extra) if extra else ''}")
        else:
            print(f"  {naam:12} FOUT: {info['reason']}")
    print()
    return 0


def cmd_status(args) -> int:
    cfg = load_config()
    store = Store()
    rows = store.all_episodes()
    print(f"  Kanaal: {cfg.channel['name']}")
    print(f"  Deze week gepubliceerd: {store.published_since(7)}/"
          f"{cfg.publish.get('max_per_week', 4)}")
    print(f"  Afleveringen in de boekhouding: {len(rows)}\n")
    for row in rows[:20]:
        marker = {"uploaded": "online", "produced": "klaar", "planned": "script",
                  "failed": "MISLUKT"}.get(row["status"], row["status"])
        print(f"  {marker:8} {row['title'][:64]}")
    return 0


def cmd_library(args) -> int:
    """Alles wat er ooit geschreven is, uit de database."""
    store = Store()
    adopt_loose_scripts(store)
    rijen = store.library(limit=args.limit, search=args.search or "")

    if not rijen:
        print("  Nog niets geschreven. Draai: ytauto script")
        return 0

    merk = {"uploaded": "online", "produced": "klaar ", "planned": "script",
            "failed": "MISLUK"}
    print()
    for rij in rijen:
        minuten = (rij["duration_s"] or rij["estimated_seconds"] or 0) / 60
        print(f"  {merk.get(rij['status'], rij['status']):6}  {minuten:4.1f}m  "
              f"{rij['beats']:3} sc  {rij['title'][:56]}")
        print(f"          {rij['key']}")

    s = store.stats()
    print(f"\n  {s['afleveringen']} afleveringen, {s['zinnen']} zinnen, "
          f"{s['woorden']} woorden, {s['online']} online\n")
    return 0


def cmd_open(args) -> int:
    episode = open_episode(args.key)
    if episode is None:
        print(f"  Geen aflevering met sleutel {args.key!r}. Kijk met: ytauto library")
        return 1
    print(f"\n  {episode.blueprint.title}\n")
    print(episode.blueprint.transcript())
    print(f"\n  Staat nu klaar. Video maken met: ytauto video")
    return 0


def cmd_find(args) -> int:
    """Zoekt in alle gesproken tekst van alle afleveringen."""
    rijen = Store().search_lines(args.text, limit=args.limit)
    if not rijen:
        print(f"  Niets gevonden voor {args.text!r}.")
        return 0
    print()
    for rij in rijen:
        print(f"  {rij['title'][:44]:46} [{rij['mode']:13}] {rij['narration']}")
    print(f"\n  {len(rijen)} regels\n")
    return 0


def cmd_sql(args) -> int:
    """Een eigen SELECT op de database."""
    try:
        rijen = Store().query(args.query)
    except Exception as exc:                                    # noqa: BLE001
        print(f"  {exc}")
        return 1
    if not rijen:
        print("  Geen rijen.")
        return 0

    kolommen = rijen[0].keys()
    breedtes = [max(len(k), max(len(str(r[k])) for r in rijen)) for k in kolommen]
    print()
    print("  " + "  ".join(k.ljust(b) for k, b in zip(kolommen, breedtes)))
    print("  " + "  ".join("-" * b for b in breedtes))
    for rij in rijen:
        print("  " + "  ".join(str(rij[k]).ljust(b) for k, b in zip(kolommen, breedtes)))
    print(f"\n  {len(rijen)} rijen\n")
    return 0


def cmd_export(args) -> int:
    doel = Path(args.path)
    aantal = Store().export_all(doel)
    print(f"  {aantal} afleveringen weggeschreven naar {doel}")
    return 0


def cmd_check(args) -> int:
    from .pipeline import PAID_PROVIDERS, resolve_script_provider, script_chain
    from .tts import voice_status

    cfg = load_config()
    secrets = cfg.secrets

    schrijver = resolve_script_provider(cfg)
    stem = voice_status(cfg)
    gratis = schrijver not in PAID_PROVIDERS and stem["free"]

    ingesteld = cfg.script.get("provider", "auto")
    keten = "" if schrijver == ingesteld else \
        f"  (ingesteld: {ingesteld} — {' -> '.join(script_chain(cfg))})"

    print(f"  Kanaal      : {cfg.channel['name']} ({cfg.channel['language']})")
    print(f"  Scripts     : {schrijver}{keten}")
    print(f"  Stem        : {stem['label']}"
          f"{' — ' + stem['detail'] if stem.get('detail') else ''}")
    if stem.get("reason"):
        print(f"                {stem['reason']}")
    if isinstance(cfg.raw.get("shorts", {}).get("tts"), dict):
        from .pipeline import shorts_config

        kort = voice_status(shorts_config(cfg))
        gratis = gratis and kort["free"]
        print(f"  Stem Shorts : {kort['label']}"
              f"{' — ' + kort['detail'] if kort.get('detail') else ''}")
        if kort.get("reason"):
            print(f"                {kort['reason']}")
    print(f"  Kosten      : {'niets — alles draait lokaal' if gratis else 'er wordt een betaalde dienst gebruikt'}")
    print()
    print(f"  Anthropic   : {'gevonden' if secrets.anthropic_api_key else 'niet ingesteld (optioneel)'}")
    print(f"  ElevenLabs  : {'gevonden' if secrets.elevenlabs_api_key else 'niet ingesteld (optioneel)'}")
    print(f"  YouTube     : {'compleet' if secrets.can_upload() else 'ONTBREEKT — publiceren kan nog niet'}")

    from .scripting.ollama_writer import check_credentials as ollama_check

    info = ollama_check(cfg)
    print(f"  Ollama      : {info.get('detail') or info['reason']}")

    if secrets.elevenlabs_api_key:
        from .tts.elevenlabs import check_credentials

        info = check_credentials(cfg)
        if info["ok"]:
            reset = f", vernieuwt op {info['reset']}" if info.get("reset") else ""
            print(f"  ElevenLabs tegoed: {info['remaining']:,} van "
                  f"{info['limit']:,} tekens ({info['tier']}{reset})")
        else:
            print(f"  ElevenLabs: {info['reason']}")

    if secrets.can_upload():
        from .youtube.upload import check_credentials as yt_check

        info = yt_check(cfg)
        print(f"  YouTube-kanaal: {info.get('channel') or info.get('reason')}")
        if "rights" in info:
            print(f"  YouTube-rechten: {', '.join(info['rights']) or 'geen'}")
            if info["missing"]:
                print(f"  Ontbreekt     : {', '.join(info['missing'])} — haal een nieuw "
                      "token op met scripts/get_youtube_token.py")

    from .media import MediaError, describe

    try:
        print(f"  ffmpeg      : {describe()}")
    except MediaError as exc:
        print(f"  ffmpeg      : ONTBREEKT — {exc}")

    from .scripting.local_writer import available

    bank = available()
    print(f"  Verteller   : {len(bank['traditions'])} tradities x "
          f"{len(bank['patterns'])} verhaalvormen, altijd beschikbaar")
    return 0


PROEFZIN = ("There was once a ferryman who knew the river better than he "
            "knew his own hands.")


def _voice_module(provider: str):
    from .tts import kokoro, piper

    return {"kokoro": kokoro, "piper": piper}.get(provider)


# Voor de ElevenLabs-stemproef: een stukje verhaal zoals in een video, met
# een jaartal, een naam en een regel dialoog.
PROEFVERHAAL = [
    "In the winter of 1847, the ferryman of Saltash found a stranger waiting on the far bank.",
    "The man wore no coat, and the snow did not settle on his shoulders.",
    "\"Take me across,\" he said quietly, \"and I will tell you the hour of your death.\"",
    "The ferryman looked at the black water, then at the stranger, and picked up his oars.",
]


def _compare_elevenlabs(cfg, tekst: str | None, modellen: list[str]) -> int:
    """Hetzelfde stukje verhaal in elke voorgestelde ElevenLabs-stem."""
    from .pipeline import OUT_DIR
    from .tts import TTSError, elevenlabs, sample
    from .tts.text import prepare_for_speech

    if not cfg.secrets.elevenlabs_api_key:
        print("  ELEVENLABS_API_KEY ontbreekt: zet hem in .env of als GitHub-secret.")
        return 1
    info = elevenlabs.check_credentials(cfg)
    if info.get("ok"):
        print(f"  Tegoed: {elevenlabs.dots(info['remaining'])} van "
              f"{elevenlabs.dots(info['limit'])} ({info['tier']})")
    else:
        print(f"  Tegoed: {info['reason']}")

    zinnen = [tekst] if tekst else PROEFVERHAAL
    tekens = sum(len(prepare_for_speech(z)) for z in zinnen)
    modellen = modellen or [elevenlabs.model_id(cfg)]
    map_ = OUT_DIR / "stemmen"
    basis = dict(cfg.tts)
    print(f"\n  Hetzelfde stukje ({tekens} tekens) in elke voorgestelde stem, in {map_}:")
    nummer, gelukt = 0, 0
    for model in modellen:
        for stem, omschrijving in elevenlabs.SUGGESTED.items():
            nummer += 1
            naam = elevenlabs.voice_label(stem)
            cfg.raw["tts"] = {**basis, "provider": "elevenlabs", "voice_id": stem, "model_id": model}
            doel = map_ / f"{nummer:02d}-{naam.lower()}-{model}.mp3"
            voor = elevenlabs.USAGE["credits"]
            try:
                seconden = sample(cfg, zinnen, doel, cache_dir=OUT_DIR / "voice-cache")
            except (elevenlabs.ElevenLabsError, TTSError) as exc:
                print(f"   {nummer:2}. {naam:7} {model:24} overgeslagen: {exc}")
                continue
            gelukt += 1
            kosten = elevenlabs.USAGE["credits"] - voor
            print(f"   {nummer:2}. {naam:7} {model:24} {seconden:5.1f} s  "
                  f"{elevenlabs.dots(kosten):>5} tegoed  {omschrijving.split(': ', 1)[-1]}")
    cfg.raw["tts"] = basis
    print(f"\n  Samen {elevenlabs.dots(elevenlabs.USAGE['credits'])} tegoed afgeschreven "
          f"voor {elevenlabs.USAGE['requests']} zinnen.")
    if gelukt:
        print("  Kies er een: zet tts.voice_id en tts.model_id in channel.yaml, en "
              "tts.provider (of shorts.tts.provider) op elevenlabs.\n")
    return 0 if gelukt else 1


def _compare_voices(cfg, provider: str, tekst: str | None,
                    modellen: list[str] | None = None) -> int:
    """Dezelfde zin in elke voorgestelde stem, om naast elkaar te horen."""
    from .pipeline import OUT_DIR
    from .tts import synthesize

    if provider == "elevenlabs":
        return _compare_elevenlabs(cfg, tekst, modellen or [])
    module = _voice_module(provider)
    if module is None:
        print("  Vergelijken werkt alleen met de gratis stemmen (kokoro of piper).")
        return 1
    sleutel = "kokoro_voice" if provider == "kokoro" else "voice_model"
    map_ = OUT_DIR / "stemmen"
    zin = tekst or PROEFZIN
    print(f"\n  Dezelfde zin in elke voorgestelde stem, in {map_}:")
    for naam, omschrijving in module.SUGGESTED.items():
        if provider == "piper" and not naam.startswith("en_"):
            continue
        cfg.raw["tts"] = {**cfg.tts, "provider": provider, sleutel: naam}
        try:
            if provider == "piper":
                module.ensure_model(naam)
            seconden = synthesize(cfg, zin, map_ / f"{provider}-{naam}.mp3",
                                  cache_dir=OUT_DIR / "voice-cache")
        except RuntimeError as exc:
            print(f"   - {naam:38} overgeslagen: {exc}")
            continue
        print(f"   - {naam:38} {seconden:4.1f} s  {omschrijving}")
    print(f"\n  Kies er een en zet de naam bij tts.{sleutel} in channel.yaml.\n")
    return 0


def cmd_voice(args) -> int:
    """De gratis stem: staat hij klaar, en hoe klinkt hij."""
    from .tts import voice_status

    cfg = load_config()
    stem = voice_status(cfg)
    provider = stem["provider"]
    module = _voice_module(provider)
    print(f"\n  Stem in gebruik: {stem['label']}")
    if stem.get("detail"):
        print(f"  {stem['detail']}")
    if stem.get("reason"):
        print(f"  {stem['reason']}")

    if args.text:
        args.test = True
    if args.compare:
        modellen = [m.strip() for m in (args.models or "").split(",") if m.strip()]
        return _compare_voices(cfg, args.provider or provider, args.text, modellen)

    if args.download or args.test:
        if module is None:
            print("  Dit werkt alleen met de gratis stemmen (tts.provider: kokoro of piper).")
            return 1
        try:
            if provider == "kokoro":
                module.ensure_model()
            else:
                module.ensure_model(module.model_name(cfg))
        except RuntimeError as exc:
            print(f"  {exc}")
            return 1

    if args.test:
        from .pipeline import OUT_DIR
        from .tts import synthesize
        from .tts.text import prepare_for_speech

        doel = OUT_DIR / "stemtest.mp3"
        zin = args.text or PROEFZIN
        uitgesproken = prepare_for_speech(zin)
        if uitgesproken != zin:
            print(f"  Uitgesproken als: {uitgesproken}")
        seconden = synthesize(cfg, zin, doel, cache_dir=OUT_DIR / "voice-cache")
        print(f"  Proefzin ingesproken: {doel} ({seconden:.1f} seconden)")
        return 0

    if module is None:
        return 0
    if provider == "kokoro":
        huidig, sleutel = module.voice_name(cfg), "kokoro_voice"
        bron = "Allemaal naast elkaar horen: ytauto voice --compare"
    else:
        huidig, sleutel = module.model_name(cfg), "voice_model"
        bron = "Alles beluisteren: https://rhasspy.github.io/piper-samples"
    print(f"\n  Andere stemmen (zet de naam bij tts.{sleutel} in channel.yaml):")
    for naam, omschrijving in module.SUGGESTED.items():
        merk = "*" if naam == huidig else " "
        print(f"   {merk} {naam:38} {omschrijving}")
    print(f"\n  {bron}\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="ytauto", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command")

    panel = subparsers.add_parser("panel", help="bedieningspagina openen")
    panel.add_argument("--port", type=int, default=8765)
    panel.add_argument("--no-browser", action="store_true")
    panel.set_defaults(func=cmd_panel)

    script = subparsers.add_parser("script", help="laat een aflevering schrijven")
    script.add_argument("--hint", help="optionele wens voor het onderwerp")
    script.set_defaults(func=cmd_script)

    short = subparsers.add_parser("short", help="maak een Short (staand, ~1 minuut)")
    short.add_argument("--hint", help="optionele wens voor het onderwerp")
    short.add_argument("--script-only", action="store_true",
                       help="alleen schrijven, nog niet renderen")
    short.add_argument("--publish", action="store_true",
                       help="na het maken meteen op YouTube zetten")
    short.add_argument("--slot", type=_slot, help=SLOT_HELP)
    short.set_defaults(func=cmd_short)

    stats = subparsers.add_parser("stats", help="YouTube-cijfers ophalen en tonen")
    stats.add_argument("--top", type=int, default=15, help="hoeveel video's tonen")
    stats.set_defaults(func=cmd_stats)

    descent = subparsers.add_parser("descent", help="maak een afdaling (staand, doorlopend)")
    descent.add_argument("--key", help="welke reis uit config/journeys.yaml")
    descent.add_argument("--list", action="store_true", help="toon de beschikbare reizen")
    descent.add_argument("--preview", type=float, nargs="?", const=20.0, metavar="SEC",
                         help="stille proefversie van zoveel seconden (standaard 20)")
    descent.set_defaults(func=cmd_descent)

    subparsers.add_parser("video", help="maak de video").set_defaults(func=cmd_video)
    subparsers.add_parser("publish", help="publiceer op YouTube").set_defaults(func=cmd_publish)

    run = subparsers.add_parser("run", help="alles achter elkaar")
    run.add_argument("--no-publish", action="store_true", help="wel maken, niet uploaden")
    run.add_argument("--slot", type=_slot, help=SLOT_HELP)
    run.set_defaults(func=cmd_run)

    subparsers.add_parser("setup", help="sleutels invoeren en testen").set_defaults(func=cmd_setup)

    library = subparsers.add_parser("library", help="alles wat er geschreven is")
    library.add_argument("--limit", type=int, default=50)
    library.add_argument("--search", help="zoek in titel en idee")
    library.set_defaults(func=cmd_library)

    openen = subparsers.add_parser("open", help="een oudere aflevering terughalen")
    openen.add_argument("key", help="de sleutel uit 'ytauto library'")
    openen.set_defaults(func=cmd_open)

    find = subparsers.add_parser("find", help="zoek in alle gesproken tekst")
    find.add_argument("text")
    find.add_argument("--limit", type=int, default=40)
    find.set_defaults(func=cmd_find)

    sql = subparsers.add_parser("sql", help="een eigen SELECT op de database")
    sql.add_argument("query")
    sql.set_defaults(func=cmd_sql)

    export = subparsers.add_parser("export", help="alles als JSON wegschrijven")
    export.add_argument("path", nargs="?", default="export.json")
    export.set_defaults(func=cmd_export)
    voice = subparsers.add_parser("voice", help="de gratis stem bekijken en testen")
    voice.add_argument("--download", action="store_true", help="stemmodel nu ophalen")
    voice.add_argument("--test", action="store_true", help="een proefzin inspreken")
    voice.add_argument("--compare", action="store_true",
                       help="dezelfde zin in elke voorgestelde Engelse stem inspreken")
    voice.add_argument("--provider", choices=["kokoro", "piper", "elevenlabs"],
                       help="bij --compare: welke stemmen (standaard: die in gebruik)")
    voice.add_argument("--models", default="",
                       help="bij --compare met elevenlabs: modellen, met komma's, "
                            "bv. eleven_v4,eleven_multilingual_v2")
    voice.add_argument("text", nargs="?", help="eigen zin om in te spreken")
    voice.set_defaults(func=cmd_voice)

    proef = subparsers.add_parser("beeldproef",
                                  help="dezelfde beelden met twee modellen naast elkaar")
    proef.add_argument("--modellen", help="komma-gescheiden fal-modellen (standaard: "
                                          "het huidige en het andere van schnell en Klein)")
    proef.add_argument("--aantal", type=int, default=8, help="hoeveel beelden per model")
    proef.set_defaults(func=cmd_beeldproef)

    scriptproef = subparsers.add_parser(
        "scriptproef", help="alleen scripts laten schrijven, om ze te lezen")
    scriptproef.add_argument(
        "onderdelen", nargs="?", default="short | video",
        help="bijvoorbeeld 'short: King Labraid | video folklore high: Godfather Death | short'")
    scriptproef.set_defaults(func=cmd_scriptproef)

    kanaal = subparsers.add_parser(
        "kanaal", help="de kanaalpagina op YouTube bekijken (en bijwerken)")
    kanaal.add_argument("--toepassen", action="store_true",
                        help="zet wat onder 'kanaal' in channel.yaml staat op YouTube")
    kanaal.set_defaults(func=cmd_kanaal)

    kanaalbeeld = subparsers.add_parser(
        "kanaalbeeld", help="bannervoorstellen voor de kanaalpagina schilderen")
    kanaalbeeld.add_argument("--aantal", type=int, default=4, help="hoeveel voorstellen")
    kanaalbeeld.set_defaults(func=cmd_kanaalbeeld)

    subparsers.add_parser("status", help="wat is er gemaakt").set_defaults(func=cmd_status)
    subparsers.add_parser("check", help="controleer sleutels en omgeving").set_defaults(func=cmd_check)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
