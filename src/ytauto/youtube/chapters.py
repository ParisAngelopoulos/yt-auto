"""Hoofdstukken voor een lange video.

Claude markeert in het script waar een nieuw deel van het verhaal begint
(`chapter` op een beat). Na het monteren staat vast wanneer elke zin in beeld
komt. Hier worden die twee samengevoegd tot tijdstempels onderaan de
beschrijving; YouTube maakt daar zelf hoofdstukken in de tijdbalk van, mits:

  - het eerste tijdstempel 0:00 is;
  - er minstens drie zijn;
  - elk hoofdstuk minstens tien seconden duurt.

Lukt dat niet, dan komen er geen tijdstempels: een lijst die niet aan de
regels voldoet negeert YouTube toch, en dan staan er alleen rare tijden in de
beschrijving.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from ..scripting.blueprint import Blueprint

MIN_SECONDS = 10
MIN_CHAPTERS = 3
MAX_TITLE = 60
HEADING = "Chapters:"
TIMELINE_FILE = "tijdlijn.json"     # zelfde naam als in video/assemble.py


def chapter_list(bp: Blueprint, starts: list[float], total: float) -> list[tuple[int, str]]:
    """De hoofdstukken als (seconde, titel), of leeg als het niet kan."""
    if bp.shorts or not starts or len(starts) != len(bp.beats):
        return []
    lijst: list[tuple[int, str]] = []
    for beat, start in zip(bp.beats, starts):
        titel = clean_title(beat.chapter)
        if not titel:
            continue
        # Het eerste hoofdstuk begint altijd bij 0:00, ook als Claude het pas
        # na de koude opening zette. Afronden naar beneden: het tijdstempel
        # mag nooit na het begin van de zin liggen.
        seconde = 0 if not lijst else int(max(0.0, float(start)))
        if lijst and (seconde - lijst[-1][0] < MIN_SECONDS or titel == lijst[-1][1]):
            continue
        lijst.append((seconde, titel))
    while len(lijst) > 1 and int(total) - lijst[-1][0] < MIN_SECONDS:
        lijst.pop()
    return lijst if len(lijst) >= MIN_CHAPTERS else []


def clean_title(tekst: str | None) -> str:
    """Eén regel, kort, zonder tekens die YouTube in een beschrijving weigert."""
    if not tekst:
        return ""
    titel = re.sub(r"\s+", " ", str(tekst)).strip()
    titel = re.sub(r"^\(?\d{1,2}(:\d{2}){1,2}\)?\s*[-–—:]?\s*", "", titel)   # geen eigen tijdstempel
    titel = titel.replace("<", "").replace(">", "").strip(" -–—:")
    if len(titel) > MAX_TITLE:
        titel = titel[:MAX_TITLE].rsplit(" ", 1)[0].rstrip(",;:-–— ")
    return titel


def stamp(seconde: int, total: float) -> str:
    uren, rest = divmod(int(seconde), 3600)
    minuten, seconden = divmod(rest, 60)
    if total >= 3600:
        return f"{uren}:{minuten:02d}:{seconden:02d}"
    return f"{minuten}:{seconden:02d}"


def strip_chapters(beschrijving: str) -> str:
    """De beschrijving zonder een eerder toegevoegde hoofdstukkenlijst."""
    deel = beschrijving.split(f"\n\n{HEADING}\n", 1)[0]
    return deel.rstrip()


def with_chapters(beschrijving: str, lijst: list[tuple[int, str]], total: float) -> str:
    basis = strip_chapters(beschrijving)
    if not lijst:
        return basis
    regels = [f"{stamp(seconde, total)} {titel}" for seconde, titel in lijst]
    return f"{basis}\n\n{HEADING}\n" + "\n".join(regels)


def load_timeline(workdir: Path) -> tuple[list[float], float] | None:
    pad = workdir / TIMELINE_FILE
    if not pad.exists():
        return None
    try:
        data = json.loads(pad.read_text(encoding="utf-8"))
        return [float(t) for t in data["starts"]], float(data["total"])
    except (ValueError, KeyError, TypeError):
        return None


def for_upload(bp: Blueprint, workdir: Path | None) -> Blueprint:
    """Een kopie van de blueprint met de hoofdstukken in de beschrijving.

    Lukt het niet (een Short, geen tijdlijn, te weinig hoofdstukken), dan
    komt de blueprint ongewijzigd terug: zonder hoofdstukken uploaden is
    beter dan niet uploaden.
    """
    if bp.shorts or workdir is None:
        return bp
    tijdlijn = load_timeline(workdir)
    if tijdlijn is None:
        return bp
    starts, total = tijdlijn
    lijst = chapter_list(bp, starts, total)
    if not lijst:
        return bp
    print(f"  hoofdstukken: {len(lijst)}")
    return replace(bp, description=with_chapters(bp.description, lijst, total))
