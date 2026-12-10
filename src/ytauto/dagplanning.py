"""Wat moet er nu online? De workflow kijkt elk uur.

GitHub start een geplande run op het hele uur vaak laat en slaat er soms
een over. Daarom is er geen vaste run per upload, maar elk uur een korte
blik: welke uploads van vandaag zijn er al, welke hadden er volgens de
dagplanning al moeten zijn, en is er een gemist? Dan wordt die nu gemaakt.

Na een paar mislukte pogingen voor een soort stopt het voor die dag, zodat
een kapotte stap niet elk uur geld kost. Morgen begint de telling opnieuw.

Leest alleen channel.yaml en de database, met niets dan PyYAML erbij: de
planningsstap in de workflow is zo binnen een halve minuut klaar.

    python -m ytauto.dagplanning            # print short, video of niets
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


@dataclass(frozen=True)
class Slot:
    at: time
    soort: str


@dataclass
class Stand:
    """Wat er vandaag (UTC) al gebeurd is, per soort."""
    gepubliceerd: dict[str, int]
    pogingen: dict[str, int]
    laatste: dict[str, datetime]
    deze_week: int


def parse_slots(raw) -> list[Slot]:
    slots = []
    for item in raw or STANDAARD:
        uur, minuut = (int(x) for x in str(item["at"]).split(":"))
        soort = str(item["soort"]).lower()
        if soort not in SOORTEN:
            raise ValueError(f"Onbekende soort in de dagplanning: {soort!r}")
        slots.append(Slot(time(uur, minuut), soort))
    return sorted(slots, key=lambda s: s.at)


def decide(slots: list[Slot], nu: datetime, stand: Stand, *, min_hours: float,
           max_failed: int, max_per_week: int) -> tuple[str, str]:
    """Kiest wat er nu gemaakt wordt: (soort of niets, en waarom)."""
    if stand.deze_week >= max_per_week:
        return NIETS, f"weeklimiet bereikt ({stand.deze_week}/{max_per_week})"

    vandaag = nu.date()
    beste: tuple[datetime, str] | None = None
    redenen = []
    for soort in SOORTEN:
        verstreken = [datetime.combine(vandaag, s.at, tzinfo=timezone.utc)
                      for s in slots if s.soort == soort]
        verstreken = [t for t in verstreken if t <= nu]
        gedaan = stand.gepubliceerd.get(soort, 0)
        if gedaan >= len(verstreken):
            redenen.append(f"{soort}: {gedaan} van {len(verstreken)} gepland tot nu, klaar")
            continue
        mislukt = max(0, stand.pogingen.get(soort, 0) - gedaan)
        if mislukt >= max_failed:
            redenen.append(f"{soort}: {mislukt} mislukte pogingen vandaag, morgen weer")
            continue
        laatst = stand.laatste.get(soort)
        if laatst is not None and nu - laatst < timedelta(hours=min_hours):
            redenen.append(f"{soort}: vorige pas {(nu - laatst).total_seconds() / 3600:.1f} uur "
                           f"geleden, wacht tot {min_hours:g} uur")
            continue
        gemist = verstreken[gedaan]
        redenen.append(f"{soort}: die van {gemist:%H:%M} UTC moet nog")
        if beste is None or gemist < beste[0]:
            beste = (gemist, soort)
    return (beste[1] if beste else NIETS), "; ".join(redenen)


def _tijd(waarde: str) -> datetime:
    t = datetime.fromisoformat(waarde)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def read_state(db_path: Path, nu: datetime) -> Stand:
    begin = datetime.combine(nu.date(), time(0), tzinfo=timezone.utc)
    week = nu - timedelta(days=7)
    stand = Stand({s: 0 for s in SOORTEN}, {s: 0 for s in SOORTEN}, {}, 0)
    if not db_path.exists():
        return stand
    conn = sqlite3.connect(db_path)
    try:
        for shorts, published_at in conn.execute(
                "SELECT shorts, published_at FROM episodes WHERE published_at IS NOT NULL"):
            soort = "short" if shorts else "video"
            t = _tijd(published_at)
            if t >= begin:
                stand.gepubliceerd[soort] += 1
            if t >= week:
                stand.deze_week += 1
            if soort not in stand.laatste or t > stand.laatste[soort]:
                stand.laatste[soort] = t
        try:
            for shorts, started_at in conn.execute(
                    "SELECT shorts, started_at FROM publish_attempts"):
                if _tijd(started_at) >= begin:
                    stand.pogingen["short" if shorts else "video"] += 1
        except sqlite3.OperationalError:
            pass                       # database van vóór de pogingen-tabel
    finally:
        conn.close()
    return stand


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--nu", help="doen alsof het nu dit tijdstip is (ISO, UTC)")
    args = parser.parse_args(argv)
    nu = _tijd(args.nu) if args.nu else datetime.now(timezone.utc)

    cfg = yaml.safe_load((ROOT / "config" / "channel.yaml").read_text(encoding="utf-8")) or {}
    publish = cfg.get("publish") or {}
    stand = read_state(ROOT / "state" / "episodes.db", nu)
    keuze, waarom = decide(
        parse_slots(publish.get("daily")), nu, stand,
        min_hours=float(publish.get("min_hours_between", 3)),
        max_failed=int(publish.get("max_failed_per_day", 2)),
        max_per_week=int(publish.get("max_per_week", 21)),
    )
    print(f"{nu:%Y-%m-%d %H:%M} UTC: {keuze} ({waarom})", file=sys.stderr)
    print(keuze)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
