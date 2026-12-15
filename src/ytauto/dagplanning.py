"""Wat moet er nu gemaakt worden? De workflow vraagt het elk uur.

Elke upload heeft een vaste plek in de dagplanning (publish.daily). Die plek
wordt ruim van tevoren gemaakt, vanaf lead_hours voor zijn tijd, en als
ingeplande video geüpload: YouTube zet hem zelf op de vaste tijd online.
Mislukt het maken, dan probeert het volgende uur het opnieuw, tot
max_failed_per_slot keer. Zo valt er geen upload weg als GitHub een
geplande run laat start of overslaat, of als een stap een keer hapert.

Is een plek toch voorbij zonder upload, dan wordt hij tot late_hours later
nog ingehaald en meteen gepubliceerd.

Leest alleen channel.yaml en de database, met niets dan PyYAML erbij: de
planningsstap in de workflow is zo binnen een halve minuut klaar.

    python -m ytauto.dagplanning      # print "short 2026-12-11T07:00:00+00:00" of "niets"
    python -m ytauto.dagplanning --nu 2026-12-10T19:17:00+00:00
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
NIETS = "niets"
SOORTEN = ("short", "video")
STANDAARD = [{"at": "07:00", "soort": "short"},
             {"at": "12:00", "soort": "video"},
             {"at": "18:00", "soort": "short"}]

Plek = tuple[datetime, str]           # (tijdstip in UTC, soort)


@dataclass(frozen=True)
class Slot:
    at: time
    soort: str


def parse_slots(raw) -> list[Slot]:
    slots = []
    for item in raw or STANDAARD:
        uur, minuut = (int(x) for x in str(item["at"]).split(":"))
        soort = str(item["soort"]).lower()
        if soort not in SOORTEN:
            raise ValueError(f"Onbekende soort in de dagplanning: {soort!r}")
        slots.append(Slot(time(uur, minuut), soort))
    return sorted(slots, key=lambda s: s.at)


def _plekken(slots: list[Slot], rond: datetime) -> list[Plek]:
    """Alle plekken van de dag ervoor, die dag en de dag erna."""
    return sorted((datetime.combine(rond.date() + timedelta(days=d), s.at, tzinfo=timezone.utc),
                   s.soort) for d in (-1, 0, 1) for s in slots)


def decide(slots: list[Slot], nu: datetime, gevuld: set[Plek], pogingen: dict[Plek, int], *,
           lead_hours: float, late_hours: float, max_failed: int) -> tuple[str, datetime | None, str]:
    """Kiest de vroegste open plek die nu gemaakt mag worden: (soort, tijd, waarom)."""
    van, tot = nu - timedelta(hours=late_hours), nu + timedelta(hours=lead_hours)
    redenen = []
    for moment, soort in _plekken(slots, nu):
        if not van <= moment <= tot:
            continue
        naam = f"{soort} van {moment:%d-%m %H:%M} UTC"
        if (moment, soort) in gevuld:
            redenen.append(f"{naam} staat klaar")
        elif pogingen.get((moment, soort), 0) >= max_failed:
            redenen.append(f"{naam}: {max_failed} pogingen mislukt, overgeslagen")
        else:
            return soort, moment, "; ".join(redenen + [f"{naam} wordt nu gemaakt"])
    return NIETS, None, "; ".join(redenen) or "nog niets binnen bereik"


def _tijd(waarde: str) -> datetime:
    t = datetime.fromisoformat(waarde)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _plek_van(slots: list[Slot], soort: str, moment: datetime) -> Plek | None:
    """Een upload zonder plek (van vóór de vaste tijden, of met de hand gestart)
    vult de laatste plek van zijn soort die er op dat moment al was."""
    eerder = [p for p in _plekken(slots, moment) if p[1] == soort and p[0] <= moment]
    return eerder[-1] if eerder else None


def read_state(db_path: Path, slots: list[Slot]) -> tuple[set[Plek], dict[Plek, int]]:
    """Welke plekken een upload hebben, en hoe vaak elke plek geprobeerd is."""
    gevuld: set[Plek] = set()
    pogingen: dict[Plek, int] = {}
    if not db_path.exists():
        return gevuld, pogingen
    uploads = ("SELECT shorts, published_at, {} FROM episodes "
               "WHERE video_id IS NOT NULL AND published_at IS NOT NULL")
    conn = sqlite3.connect(db_path)
    try:
        try:
            rijen = conn.execute(uploads.format("slot")).fetchall()
            geprobeerd = conn.execute(
                "SELECT shorts, slot FROM publish_attempts WHERE slot IS NOT NULL").fetchall()
        except sqlite3.OperationalError:     # database van vóór de vaste tijden
            rijen, geprobeerd = conn.execute(uploads.format("NULL")).fetchall(), []
    finally:
        conn.close()

    for shorts, published_at, slot in rijen:
        soort = "short" if shorts else "video"
        plek = (_tijd(slot), soort) if slot else _plek_van(slots, soort, _tijd(published_at))
        if plek:
            gevuld.add(plek)
    for shorts, slot in geprobeerd:
        plek = (_tijd(slot), "short" if shorts else "video")
        pogingen[plek] = pogingen.get(plek, 0) + 1
    return gevuld, pogingen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--nu", help="doen alsof het nu dit tijdstip is (ISO, UTC)")
    args = parser.parse_args(argv)
    nu = _tijd(args.nu) if args.nu else datetime.now(timezone.utc)

    cfg = yaml.safe_load((ROOT / "config" / "channel.yaml").read_text(encoding="utf-8")) or {}
    publish = cfg.get("publish") or {}
    if publish.get("automatisch", True) is False:
        print(f"{nu:%Y-%m-%d %H:%M} UTC: de automatische productie staat uit "
              "(publish.automatisch: false)", file=sys.stderr)
        print(NIETS)
        return 0
    slots = parse_slots(publish.get("daily"))
    gevuld, pogingen = read_state(ROOT / "state" / "episodes.db", slots)
    soort, moment, waarom = decide(
        slots, nu, gevuld, pogingen,
        lead_hours=float(publish.get("lead_hours", 12)),
        late_hours=float(publish.get("late_hours", 6)),
        max_failed=int(publish.get("max_failed_per_slot", 3)),
    )
    print(f"{nu:%Y-%m-%d %H:%M} UTC: {waarom}", file=sys.stderr)
    print(f"{soort} {moment.isoformat()}" if moment else NIETS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
