"""Scriptproef: alleen scripts laten schrijven, om ze te lezen voor iets live gaat.

    ytauto scriptproef "short: King Labraid's horse's ears | video: Godfather Death | short"

Elk onderdeel begint met `short` of `video`, met daarachter desgewenst een
soort (folklore, mystery, facts) en een effort-niveau (low tot max), en na de
dubbele punt een wens voor het verhaal:

    short                          vrije keuze, zoals een gewone Short
    short mystery                  vrije keuze binnen de mysteries
    short facts kort               de korte versie uit de proef met Shorts
    video folklore high: Godfather Death

Er wordt niets ingesproken, gerenderd, geüpload of in de database gezet. De
scripts komen in out/scriptproef/, met wat elk script kostte. Met een wens
krijgt Claude de lijst van wat al gemaakt is niet te zien: het gaat er dan
juist om een bestaand verhaal opnieuw te laten schrijven, om te vergelijken.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .config import Config

# Dollars per miljoen tokens (in, uit). Denkwerk telt als uitvoer.
PRIJZEN = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-fable-5-2": (8.0, 40.0),
}

# Zes scripts is ruim genoeg om te vergelijken en houdt een proef onder de $5.
MAX_ONDERDELEN = 6


@dataclass
class Onderdeel:
    soort: str                      # "short" of "video"
    wens: str | None = None
    genre: str | None = None        # None: zoals de dagplanning kiest
    effort: str | None = None       # None: zoals in channel.yaml
    variant: str | None = None      # alleen Shorts: "kort", "gewoon" of "cartoon" (de proeven)

    def naam(self) -> str:
        delen = [self.soort, self.genre or "", self.effort or "", self.variant or ""]
        kop = " ".join(d for d in delen if d)
        return f"{kop}: {self.wens}" if self.wens else kop


def lees_onderdelen(tekst: str) -> list[Onderdeel]:
    """'short: wens | video high | short' wordt een lijst onderdelen."""
    from .scripting.claude_writer import EFFORTS, VARIANTEN
    from .scripting.genres import GENRES

    uit = []
    for stuk in (tekst or "").split("|"):
        stuk = stuk.strip()
        if not stuk:
            continue
        kop, _, wens = stuk.partition(":")
        woorden = kop.lower().split()
        if not woorden or woorden[0] not in ("short", "video"):
            raise ValueError(f"'{stuk}' begint niet met short of video")
        deel = Onderdeel(woorden[0], wens.strip() or None)
        for woord in woorden[1:]:
            if woord in GENRES:
                deel.genre = woord
            elif woord in EFFORTS:
                deel.effort = woord
            elif woord in VARIANTEN:
                deel.variant = woord
            else:
                raise ValueError(
                    f"'{woord}' in '{stuk}' is geen soort ({', '.join(GENRES)}), "
                    f"geen effort ({', '.join(EFFORTS)}) en geen versie "
                    f"({', '.join(VARIANTEN)})"
                )
        if deel.soort == "video" and deel.genre == "facts":
            raise ValueError("feiten bestaan alleen als Short, niet als lange video")
        if deel.soort == "video" and deel.variant:
            raise ValueError(f"{deel.variant} hoort bij de proef met Shorts, niet bij een lange video")
        uit.append(deel)
    if not uit:
        raise ValueError("geen onderdelen; bijvoorbeeld: short | video: Godfather Death")
    if len(uit) > MAX_ONDERDELEN:
        raise ValueError(f"hooguit {MAX_ONDERDELEN} scripts per proef, niet {len(uit)}")
    return uit


def kosten(aanroepen: list[tuple[str, int, int]]) -> float | None:
    """Wat de aanroepen kostten in dollars, of None bij een onbekend model."""
    totaal = 0.0
    for model, tokens_in, tokens_uit in aanroepen:
        if model not in PRIJZEN:
            return None
        prijs_in, prijs_uit = PRIJZEN[model]
        totaal += tokens_in * prijs_in / 1e6 + tokens_uit * prijs_uit / 1e6
    return totaal


def leesbaar(bp) -> str:
    """De tekst zoals hij uitgesproken wordt, met hoofdstukken als kopjes."""
    regels = []
    for beat in bp.beats:
        if beat.chapter:
            regels += ["", f"### {beat.chapter}", ""]
        if beat.mode == "title":
            regels.append(f"**{beat.narration}**")
        else:
            regels.append(beat.narration)
    return "\n".join(regels).strip()


def _met_effort(cfg: Config, effort: str | None) -> Config:
    if not effort:
        return cfg
    raw = dict(cfg.raw)
    raw["script"] = {**cfg.raw.get("script", {}), "effort": effort}
    return replace(cfg, raw=raw)


def schrijf_onderdeel(cfg: Config, deel: Onderdeel, store, gemaakt: list[str]):
    """Laat Claude één script schrijven, zoals de pipeline dat doet.

    Geeft (blueprint, config voor de controle) terug. Met herkansing, net als
    in productie, zodat de proef laat zien wat er echt online zou gaan.
    """
    from .pipeline import claude_met_herkansing, plan_genre, shorts_config
    from .scripting import claude_writer
    from .scripting.genres import feedback_lines

    basis = _met_effort(cfg, deel.effort)
    if deel.genre:
        genre, lessen = deel.genre, feedback_lines(store.published_videos(), deel.soort)
    else:
        genre, lessen = plan_genre(basis, store, deel.soort)
    al_gemaakt = [] if deel.wens else gemaakt

    if deel.soort == "short":
        staand = shorts_config(basis)

        def schrijf(extra: str):
            return claude_writer.write_short(staand, already_made=al_gemaakt, hint=deel.wens,
                                             genre=genre, feedback=lessen + extra,
                                             variant=deel.variant or "")
        return claude_met_herkansing(schrijf, staand), staand, genre

    def schrijf_lang(extra: str):
        return claude_writer.write_blueprint(basis, already_made=al_gemaakt, hint=deel.wens,
                                             genre=genre, feedback=lessen + extra)
    return claude_met_herkansing(schrijf_lang, basis), basis, genre


def verslag(nummer: int, deel: Onderdeel, bp, rapport, genre: str, effort: str | None,
            aanroepen: list[tuple[str, int, int]]) -> str:
    """Eén script als markdown: wat het is, wat het kostte, en de tekst."""
    prijs = kosten(aanroepen)
    tokens_in = sum(a[1] for a in aanroepen)
    tokens_uit = sum(a[2] for a in aanroepen)
    model = aanroepen[-1][0] if aanroepen else "?"
    duur = (f"{bp.estimated_duration:.0f} seconden" if bp.shorts
            else f"{bp.estimated_duration / 60:.1f} minuten")
    herkansing = " (met herkansing)" if len(aanroepen) > 1 else ""
    controle = "doorstaan" if rapport.ok else rapport.summary().replace("\n", "; ")
    regels = [
        f"## {nummer}. {'Short' if bp.shorts else 'Lange video'}: {bp.title}",
        "",
        f"- Gevraagd: `{deel.naam()}`",
        f"- Verhaal: {bp.idea}",
        f"- Soort: {genre}, effort: {effort or 'standaard'}, model: {model}",
        f"- Lengte: {bp.word_count} woorden, ongeveer {duur}",
        f"- Kosten: {tokens_in:,} tokens in, {tokens_uit:,} uit"
        + (f", ongeveer ${prijs:.2f}" if prijs is not None else "") + herkansing,
        f"- Veiligheidscontrole: {controle}",
        "",
        "**Beschrijving**",
        "",
        bp.description,
        "",
        "**Tekst**",
        "",
        leesbaar(bp),
        "",
    ]
    return "\n".join(regels)


def scriptproef(cfg: Config, onderdelen: list[Onderdeel], uitmap: Path | None = None,
                store=None) -> int:
    """Schrijft de scripts en zet ze in out/scriptproef/. Geeft een exitcode."""
    from .db import Store
    from .pipeline import OUT_DIR, already_made, resolve_script_provider
    from .safety import check_blueprint
    from .scripting import claude_writer

    if resolve_script_provider(cfg) != "claude":
        print("  Geen ANTHROPIC_API_KEY (of de package anthropic ontbreekt): "
              "de scriptproef is er om Claude te testen.")
        return 1

    uitmap = uitmap or OUT_DIR / "scriptproef"
    uitmap.mkdir(parents=True, exist_ok=True)
    store = store or Store()
    gemaakt = already_made(store)

    delen, totaal, mislukt = [], 0.0, 0
    for nummer, deel in enumerate(onderdelen, 1):
        print(f"\n  {nummer}/{len(onderdelen)}: {deel.naam()}")
        begin = len(claude_writer.VERBRUIK)
        try:
            bp, controle_cfg, genre = schrijf_onderdeel(cfg, deel, store, gemaakt)
        except Exception as exc:                                    # noqa: BLE001
            mislukt += 1
            print(f"  Mislukt: {exc}")
            delen.append(f"## {nummer}. `{deel.naam()}`: mislukt\n\n{exc}\n")
            continue
        aanroepen = claude_writer.VERBRUIK[begin:]
        tekst = verslag(nummer, deel, bp, check_blueprint(controle_cfg, bp), genre,
                        deel.effort or claude_writer.effort_van(cfg), aanroepen)
        (uitmap / f"{nummer:02d}-{deel.soort}-{bp.key}.md").write_text(tekst, encoding="utf-8")
        delen.append(tekst)
        # Zoals in het echt: het volgende onderdeel ziet wat er net geschreven
        # is. Op 14-12-2026 kozen twee korte feitjes allebei de vork.
        gemaakt = [f"{bp.title} ({bp.idea})" if bp.idea else bp.title, *gemaakt]
        totaal += kosten(aanroepen) or 0.0
        print(tekst)

    kop = (f"# Scriptproef\n\n{len(onderdelen) - mislukt} van de {len(onderdelen)} "
           f"scripts geschreven, samen ongeveer ${totaal:.2f}.\n")
    (uitmap / "scriptproef.md").write_text(kop + "\n" + "\n".join(delen), encoding="utf-8")
    print(f"\n  Samen ongeveer ${totaal:.2f}. Alles staat in {uitmap}")
    return 1 if mislukt else 0
