"""Geschilderde beelden: balken eraf, belichting gelijk, en een echte thumbnail."""

import json

import numpy as np
import pytest
from PIL import Image

from ytauto.config import load_config
from ytauto.render import grading
from ytauto.render.story_scene import load_illustration
from ytauto.render.thumbnail import build_thumbnail, headline_words
from ytauto.script_builder import Scene
from ytauto.scripting import claude_writer
from ytauto.scripting.blueprint import Blueprint


def _schilderij(pad, helderheid=0.45, balk=0, size=(640, 360), seed=1):
    """Een 'schilderij' met structuur en eventueel zwarte filmbalken."""
    rng = np.random.default_rng(seed)
    w, h = size
    basis = np.clip(rng.normal(helderheid * 255, 40, (h, w, 3)), 0, 255).astype(np.uint8)
    if balk:
        basis[:balk] = rng.integers(0, 6, (balk, w, 3))
        basis[-balk:] = rng.integers(0, 6, (balk, w, 3))
    Image.fromarray(basis, "RGB").save(pad, quality=92)
    return pad


def test_filmbalken_gaan_eraf(tmp_path):
    pad = _schilderij(tmp_path / "balk.jpg", balk=30)
    with Image.open(pad) as beeld:
        bijgesneden = grading.trim_borders(beeld.convert("RGB"))
    assert bijgesneden.width == 640 and 360 - 60 - 6 <= bijgesneden.height <= 360 - 60
    rijen = np.asarray(bijgesneden.convert("L"), dtype=float).mean(axis=1)
    assert rijen[0] > 40 and rijen[-1] > 40

    # Ingeladen voor de video: ook daar geen zwarte rand meer.
    beeld = load_illustration(str(pad), (320, 180))
    assert np.asarray(beeld.convert("L"), dtype=float)[:3].mean() > 40


def test_een_donkere_nachtlucht_blijft_heel(tmp_path):
    # Bovenin bijna zwart, maar geleidelijk lichter: dat is lucht, geen balk.
    hoogte = np.linspace(4, 120, 360)[:, None, None] * np.ones((360, 640, 3))
    pad = tmp_path / "nacht.jpg"
    Image.fromarray(hoogte.astype(np.uint8), "RGB").save(pad, quality=92)
    with Image.open(pad) as beeld:
        assert grading.border_box(beeld.convert("RGB")) is None


def test_doelen_blijven_binnen_band_en_stap():
    doelen = grading.targets([0.74, 0.24, 0.05, 0.40], stap=0.27)
    assert doelen[0] == pytest.approx(grading.HIGH)
    assert all(abs(b - a) <= 0.27 + 1e-9 for a, b in zip(doelen, doelen[1:]))
    assert all(grading.LOW - 1e-9 <= d <= grading.HIGH + 1e-9 for d in doelen)


def test_belichten_haalt_het_doel(tmp_path):
    with Image.open(_schilderij(tmp_path / "licht.jpg", helderheid=0.78)) as beeld:
        nieuw = grading.grade(beeld, 0.50)
    assert grading.luminance(nieuw) == pytest.approx(0.50, abs=0.02)


def _scene(i, pad):
    return Scene(id=f"{i:03d}-tell", narration="x",
                 visual={"kind": "story", "setting": "coast", "time": "day",
                         "subjects": [], "image": str(pad)})


def test_een_sprong_van_licht_naar_donker_haalt_de_flitscontrole(tmp_path):
    """De Baychimo-test: 0.74 naar 0.24 keurde de hele video af."""
    from ytauto.safety import check_frames
    from ytauto.render.frame import render_frame

    licht = _schilderij(tmp_path / "sneeuw.jpg", helderheid=0.80, seed=2)
    donker = _schilderij(tmp_path / "hut.jpg", helderheid=0.18, seed=3)
    scenes = [_scene(0, licht), _scene(1, licht), _scene(2, donker)]

    cfg = load_config()
    grens = float(cfg.safety["max_luminance_delta"])
    frames = tmp_path / "frames"
    frames.mkdir()
    for scene in scenes:
        render_frame(scene.visual, (320, 180)).save(frames / f"{scene.id}.png")
    assert not check_frames(cfg, frames).ok          # zonder bijwerken: afgekeurd

    veranderd = grading.balance_paintings(scenes, tmp_path / "cache", grens)
    assert veranderd >= 1
    assert scenes[0].visual["image"] == scenes[1].visual["image"] != str(licht)
    for scene in scenes:
        render_frame(scene.visual, (320, 180)).save(frames / f"{scene.id}.png")
    assert check_frames(cfg, frames).ok


def test_de_omslag_is_het_beeld_met_het_meeste_contrast(tmp_path):
    vlak = tmp_path / "vlak.jpg"
    Image.new("RGB", (320, 180), (120, 120, 120)).save(vlak)
    contrast = _schilderij(tmp_path / "contrast.jpg", helderheid=0.4)
    scenes = [_scene(0, vlak), _scene(1, contrast), _scene(2, vlak), _scene(3, vlak)]
    assert grading.pick_cover(scenes) == contrast


def _verhaal(**extra):
    data = {"idea": "x", "title": "The Ghost Ship Baychimo — a true Arctic mystery",
            "description": "", "tags": [], "lesson_kind": "mystery",
            "backdrop_top": "#0B1026", "backdrop_bottom": "#2A2B52", "items": [],
            "beats": [{"mode": "tell", "narration": "She was late."}],
            "format": "folklore", "scenes": [{"setting": "coast", "time": "night"}], **extra}
    return Blueprint.from_dict(data)


def test_thumbnailtekst_komt_van_claude_of_uit_de_titel():
    assert headline_words(_verhaal()) == ["THE", "GHOST", "SHIP", "BAYCHIMO"]
    assert headline_words(_verhaal(thumbnail_text="Seen for 38 years")) == \
        ["SEEN", "FOR", "38", "YEARS"]


def test_verhaal_krijgt_een_geschilderde_thumbnail(tmp_path):
    achtergrond = _schilderij(tmp_path / "omslag.jpg", helderheid=0.5)
    uit = build_thumbnail(_verhaal(thumbnail_text="She never came back"),
                          tmp_path / "thumb.jpg", background=achtergrond)
    with Image.open(uit) as beeld:
        assert beeld.size == (1280, 720)
        grijs = np.asarray(beeld.convert("L"), dtype=float)
    # Links de donkere kant met tekst, rechts het beeld zelf.
    assert grijs[:, :200].mean() < grijs[:, -300:].mean()

    # Zonder geschilderd beeld: de getekende openingsscene, nooit "LEARN".
    zonder = build_thumbnail(_verhaal(), tmp_path / "thumb2.jpg")
    assert zonder.exists()


def test_alleen_een_lange_video_vraagt_om_een_thumbnail(story_cfg):
    lang = claude_writer.story_schema()
    kort = claude_writer.story_schema(short=True)
    assert {"thumbnail_text", "thumbnail_picture"} <= set(lang["required"])
    assert "thumbnail_text" not in kort["properties"]
    prompt = claude_writer.build_story_prompt(story_cfg)
    assert "1380 woorden" in prompt and "thumbnail_picture" in prompt


def test_het_thumbnailbeeld_gaat_mee_in_de_ronde(monkeypatch, tmp_path):
    from ytauto.render import illustrate
    from ytauto.video.assemble import THUMBNAIL_SOURCE, attach_illustrations

    cfg = load_config()
    gevraagd = []

    def alle(cfg, prompts, size, seed, cache_dir, limit):
        gevraagd.extend(prompts)
        return {p: _schilderij(tmp_path / f"{i}.jpg", seed=i) for i, p in enumerate(prompts)}

    monkeypatch.setattr(illustrate, "available", lambda cfg: True)
    monkeypatch.setattr(illustrate, "illustrate_all", alle)
    scenes = [Scene(id="000-tell", narration="x",
                    visual={"kind": "story", "setting": "coast", "time": "day",
                            "subjects": [], "picture": "a ship"})]
    bp = _verhaal(thumbnail_picture="an empty steamer in moonlit ice")
    werk = tmp_path / "ep"
    werk.mkdir()
    attach_illustrations(cfg, bp, scenes, werk, seed=1)
    assert gevraagd == ["a ship", "an empty steamer in moonlit ice"]
    assert (werk / THUMBNAIL_SOURCE).exists()

    # Een Short vraagt er geen.
    gevraagd.clear()
    bp.shorts = True
    scenes[0].visual["picture"] = "a ship"
    attach_illustrations(cfg, bp, scenes, werk, seed=1)
    assert gevraagd == ["a ship"] and not (werk / THUMBNAIL_SOURCE).exists()


def _toren(pad, links: bool):
    """Een donkere lucht met één lichte toren, links of rechts."""
    w, h = 640, 360
    rng = np.random.default_rng(3)
    basis = np.clip(rng.normal(60, 12, (h, w, 3)), 0, 255).astype(np.uint8)
    x0 = int(w * (0.15 if links else 0.70))
    basis[int(h * 0.2):, x0:x0 + int(w * 0.12)] = (235, 230, 220)
    Image.fromarray(basis, "RGB").save(pad, quality=92)
    return pad


def test_een_onderwerp_links_gaat_naar_rechts_naast_de_tekst(tmp_path):
    from ytauto.render.thumbnail import subject_on_left

    links = _toren(tmp_path / "links.jpg", links=True)
    rechts = _toren(tmp_path / "rechts.jpg", links=False)
    with Image.open(links) as a, Image.open(rechts) as b:
        assert subject_on_left(a)
        assert not subject_on_left(b)
    # Een beeld zonder duidelijke kant blijft zoals het is.
    with Image.open(_schilderij(tmp_path / "vlak.jpg")) as c:
        assert not subject_on_left(c)

    uit = build_thumbnail(_verhaal(thumbnail_text="The lamp was ready"),
                          tmp_path / "thumb.jpg", background=links)
    with Image.open(uit) as beeld:
        grijs = np.asarray(beeld.convert("L"), dtype=float)
    # De toren staat nu rechts in het licht, niet achter de tekst.
    assert grijs[250:600, 950:1070].mean() > 150


def test_geen_open_boeken_of_brieven_in_beeld(story_cfg):
    for prompt in (claude_writer.build_story_prompt(story_cfg),
                   claude_writer.build_short_prompt(story_cfg)):
        assert "nepletters" in prompt and "gesloten logboek" in prompt


def test_een_cartoon_mag_lichter_blijven_dan_een_schilderij(tmp_path):
    licht = _schilderij(tmp_path / "cartoon.jpg", helderheid=0.66, seed=4)
    gewoon = [_scene(0, licht)]
    assert grading.balance_paintings(gewoon, tmp_path / "cache", 0.45) == 1
    assert gewoon[0].visual["image"] != str(licht)

    cartoon = [_scene(0, licht)]
    assert grading.balance_paintings(cartoon, tmp_path / "cache", 0.45, hoog=0.70) == 0
