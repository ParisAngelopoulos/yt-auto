"""Het bewegende openingsbeeld van een Short (Kling via fal.ai).

Wat hier bewaakt wordt:
  * dat er precies zo lang gevraagd wordt als het eerste beeld in beeld is,
    binnen de grenzen van het budget;
  * dat de wachtrij van fal goed gevolgd wordt, ook als het te lang duurt;
  * dat een filmpje dat flitst of flikkert nooit in de video komt;
  * dat de renderer het filmpje afspeelt en daarna rustig doorloopt;
  * dat er bij elke fout gewoon het stilstaande schilderij blijft.
"""

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from ytauto.config import load_config
from ytauto.media import ffmpeg_bin
from ytauto.pipeline import shorts_config
from ytauto.render import animate, illustrate
from ytauto.script_builder import Scene
from ytauto.video import motion
from ytauto.video.assemble import Timeline


def _filmpje(pad: Path, kleur: str = "red", seconden: float = 1.0, maat: str = "72x128") -> Path:
    """Een echt mp4'tje van één kleur, zoals fal er een teruggeeft."""
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"color=c={kleur}:s={maat}:r=24:d={seconden}",
                    "-pix_fmt", "yuv420p", str(pad)], check=True)
    return pad


def _schilderij(pad: Path, kleur=(40, 90, 160)) -> Path:
    Image.new("RGB", (72, 128), kleur).save(pad, quality=92)
    return pad


def _cfg(tmp_path=None, **video):
    cfg = shorts_config(load_config())
    cfg.raw["video"].update({"width": 90, "height": 160, "fps": 12, "grain": False,
                             "captions": False, "crossfade_seconds": 0.3, **video})
    cfg.secrets.fal_api_key = "test"
    return cfg


def _tijdlijn(holds, visuals) -> Timeline:
    scenes = [Scene(id=f"{i:03d}-tell", narration="The sea gave it back.", visual=v,
                    duration=max(0.5, h - 0.6)) for i, (h, v) in enumerate(zip(holds, visuals))]
    starts, loopt = [], 0.0
    for h in holds:
        starts.append(loopt)
        loopt += h
    return Timeline(scenes=scenes, starts=starts, holds=list(holds), total=loopt)


def _geschilderd(pad: Path) -> dict:
    return {"kind": "story", "setting": "coast", "time": "dusk", "subjects": [],
            "image": str(pad)}


# ---------------------------------------------------------------------------
#  Instellingen en lengte
# ---------------------------------------------------------------------------


def test_alleen_shorts_krijgen_een_bewegend_openingsbeeld():
    lang = load_config()
    assert not lang.video.get("opening_clip")
    assert shorts_config(lang).video["opening_clip"] is True
    lang.raw["shorts"]["opening_clip"] = False
    assert shorts_config(lang).video["opening_clip"] is False


def test_zonder_sleutel_of_zonder_beweging_geen_filmpje():
    cfg = _cfg()
    assert animate.wanted(cfg)
    cfg.secrets.fal_api_key = ""
    assert not animate.wanted(cfg)
    cfg = _cfg(motion=False)
    assert not animate.wanted(cfg)


@pytest.mark.parametrize("in_beeld, verwacht", [(1.2, 3), (3.0, 3), (3.4, 4), (4.95, 5), (9.0, 5)])
def test_het_filmpje_duurt_zo_lang_als_het_beeld_binnen_de_grenzen(in_beeld, verwacht):
    assert animate.clip_seconds(in_beeld, animate.DEFAULTS) == verwacht


def test_de_grens_staat_in_de_config():
    cfg = load_config()
    assert animate.settings(cfg)["max_seconds"] == 5
    assert animate.settings(cfg)["model"] == "kling/v4/flash/image-to-video"
    assert animate.clip_seconds(9.0, {**animate.DEFAULTS, "max_seconds": 4}) == 4


def test_de_opdracht_stuurt_het_beeld_mee(tmp_path):
    body = animate.request_body(_schilderij(tmp_path / "a.jpg"), "slow motion", 4)
    assert body["start_image_url"].startswith("data:image/jpeg;base64,")
    assert body["duration"] == 4 and body["resolution"] == "720p"
    assert body["prompt"] == "slow motion"


# ---------------------------------------------------------------------------
#  De wachtrij van fal
# ---------------------------------------------------------------------------


class _Antwoord:
    def __init__(self, status=200, data=None, inhoud=b""):
        self.status_code, self._data, self.content = status, data, inhoud
        self.text = str(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _nep_fal(monkeypatch, standen, video: bytes):
    import requests

    log = {"post": [], "get": [], "put": []}

    def post(url, headers=None, json=None, timeout=None):
        log["post"].append((url, json))
        return _Antwoord(200, {"request_id": "r1", "status_url": "https://q/status",
                               "response_url": "https://q/result", "cancel_url": "https://q/cancel"})

    def get(url, headers=None, timeout=None):
        log["get"].append(url)
        if url == "https://q/status":
            return _Antwoord(200, {"status": standen.pop(0) if len(standen) > 1 else standen[0]})
        if url == "https://q/result":
            return _Antwoord(200, {"video": {"url": "https://cdn/v.mp4"}})
        return _Antwoord(200, inhoud=video)

    def put(url, headers=None, timeout=None):
        log["put"].append(url)
        return _Antwoord(202, {"status": "CANCELLATION_REQUESTED"})

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "put", put)
    return log


def test_de_wachtrij_wordt_gevolgd_en_het_filmpje_bewaard(monkeypatch, tmp_path):
    video = b"mp4-bytes " * 3000      # wat fal stuurt hoeft hier geen echt filmpje te zijn
    log = _nep_fal(monkeypatch, ["IN_QUEUE", "IN_PROGRESS", "COMPLETED"], video)
    beeld = _schilderij(tmp_path / "a.jpg")
    cfg = _cfg()

    pad = animate.generate_clip(cfg, beeld, 4, tmp_path / "cache", sleep=lambda s: None)
    assert pad.read_bytes() == video
    url, body = log["post"][0]
    assert url == "https://queue.fal.run/kling/v4/flash/image-to-video"
    assert body["duration"] == 4
    assert log["get"].count("https://q/status") == 3

    # Nog een keer: uit de cache, dus niet nog eens betalen.
    animate.generate_clip(cfg, beeld, 4, tmp_path / "cache", sleep=lambda s: None)
    assert len(log["post"]) == 1


def test_wie_te_lang_wacht_breekt_af_en_zegt_het_filmpje_af(monkeypatch, tmp_path):
    log = _nep_fal(monkeypatch, ["IN_PROGRESS"], b"")
    tijd = iter(range(0, 10_000, 100))
    with pytest.raises(animate.ClipError, match="te lang"):
        animate.generate_clip(_cfg(), _schilderij(tmp_path / "a.jpg"), 3, tmp_path / "cache",
                              sleep=lambda s: None, clock=lambda: next(tijd))
    assert log["put"] == ["https://q/cancel"]


def test_een_fout_van_fal_wordt_een_nette_fout(monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: _Antwoord(422, {"detail": "nope"}))
    with pytest.raises(animate.ClipError, match="422"):
        animate.generate_clip(_cfg(), _schilderij(tmp_path / "a.jpg"), 3, tmp_path / "cache")


# ---------------------------------------------------------------------------
#  Flitsen
# ---------------------------------------------------------------------------


def test_rustige_beweging_en_langzaam_licht_mogen():
    fps = 30
    rustig = [0.40 + 0.01 * np.sin(i / 3) for i in range(150)]
    assert animate.flash_problem(rustig, fps) is None
    langzaam = [0.30 + 0.15 * i / 149 for i in range(150)]
    assert animate.flash_problem(langzaam, fps) is None


def test_flikkeren_springen_en_wegdrijven_worden_afgekeurd():
    fps = 30
    flikker = [0.30 if (i // 5) % 2 else 0.45 for i in range(90)]
    assert "flikkert" in animate.flash_problem(flikker, fps)
    sprong = [0.3] * 20 + [0.6] * 20
    assert "sprong" in animate.flash_problem(sprong, fps)
    weg = [0.30 + 0.004 * i for i in range(100)]
    assert "lichter of donkerder" in animate.flash_problem(weg, fps)


def test_wisselingen_tellen_vanaf_het_vorige_uiterste():
    assert animate.turns([0.3, 0.36, 0.42, 0.35, 0.30], 0.10) == [2, 4]
    assert animate.turns([0.3, 0.35, 0.3, 0.35, 0.3], 0.10) == []


# ---------------------------------------------------------------------------
#  Uitpakken en afspelen
# ---------------------------------------------------------------------------


def test_het_filmpje_wordt_beeldjes_op_maat_en_tempo(tmp_path):
    klip = _filmpje(tmp_path / "k.mp4", seconden=1.0)
    beeldjes = animate.decode_frames(klip, (90, 160), 12, tmp_path / "frames", seconds=1.0)
    assert len(beeldjes) == 12
    with Image.open(beeldjes[0]) as eerste:
        assert eerste.size == (90, 160)
        r, g, b = eerste.convert("RGB").getpixel((45, 80))
        assert r > 200 and g < 60 and b < 60


def test_na_het_filmpje_blijft_het_laatste_beeldje_en_duwt_de_camera(tmp_path):
    map_ = tmp_path / "frames"
    map_.mkdir()
    for i, kleur in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255)]):
        beeld = Image.new("RGB", (90, 160), kleur)
        beeld.paste((255, 255, 255), (0, 0, 10, 10))     # een hoekje om de duw te zien
        beeld.save(map_ / f"{i + 1:04d}.jpg", quality=95)
    klip = motion.ClipFrames(map_, (90, 160), 12)
    assert klip.seconds == pytest.approx(0.25)
    assert klip.at(0.0).getpixel((45, 80))[0] > 200
    assert klip.at(1 / 12).getpixel((45, 80))[1] > 200
    assert klip.at(2 / 12).getpixel((45, 80))[2] > 200
    later = klip.at(3.0)
    assert later.getpixel((45, 80))[2] > 200
    # Ingezoomd: het witte hoekje is kleiner geworden of uit beeld.
    assert later.getpixel((9, 9))[0] < 200


def test_de_renderer_speelt_het_filmpje_af_in_de_eerste_groep(tmp_path):
    cfg = _cfg()
    eerste = _schilderij(tmp_path / "a.jpg", (40, 90, 160))
    tweede = _schilderij(tmp_path / "b.jpg", (200, 180, 60))
    tijdlijn = _tijdlijn([2.0, 1.5, 2.0], [_geschilderd(eerste), _geschilderd(eerste),
                                         _geschilderd(tweede)])
    beeldjes = animate.decode_frames(_filmpje(tmp_path / "k.mp4", "red", 2.0), (90, 160), 12,
                                     tmp_path / "frames", seconds=2.0)
    assert len(beeldjes) == 24
    for scene in tijdlijn.scenes[:2]:
        scene.visual = {**scene.visual, "clip": {"frames": str(tmp_path / "frames"), "fps": 12}}

    plan = motion.build_plan(cfg, tijdlijn)
    assert len(plan.groups) == 2, "het filmpje mag de eerste groep niet opbreken"
    renderer = motion.Renderer(plan)
    for t in (0.2, 1.5, 3.0):       # in het filmpje, en daarna nog in dezelfde groep
        r, g, b = renderer.frame(int(t * 12)).getpixel((45, 80))
        assert r > 150 and g < 80 and b < 80, t
    r, g, b = renderer.frame(int(4.8 * 12)).getpixel((45, 80))
    assert r > 120 and g > 100 and b < 120, "de tweede groep is het gewone schilderij"


# ---------------------------------------------------------------------------
#  Alles bij elkaar, en terugvallen
# ---------------------------------------------------------------------------


def test_de_scenes_met_het_eerste_beeld_krijgen_het_filmpje(monkeypatch, tmp_path):
    cfg = _cfg()
    eerste = _schilderij(tmp_path / "a.jpg")
    tweede = _schilderij(tmp_path / "b.jpg", (200, 180, 60))
    tijdlijn = _tijdlijn([2.0, 1.5, 2.0], [_geschilderd(eerste), _geschilderd(eerste),
                                         _geschilderd(tweede)])
    gevraagd = []

    def nep(cfg, image, seconds, cache_dir, **_):
        gevraagd.append((Path(image), seconds))
        return _filmpje(tmp_path / "k.mp4", seconden=seconds)

    monkeypatch.setattr(animate, "generate_clip", nep)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert animate.attach_opening_clip(cfg, tijdlijn, werk)
    # Het beeld staat 2,0 + 1,5 s plus de overgang (0,3 s) in beeld: 3,8 s,
    # dus een filmpje van vier seconden, waarvan alleen 3,8 s nodig is.
    assert gevraagd == [(eerste, 4)]
    assert all("clip" in s.visual for s in tijdlijn.scenes[:2])
    assert "clip" not in tijdlijn.scenes[2].visual
    assert len(list((werk / "clip-frames").glob("*.jpg"))) == round(3.8 * 12)


def test_bij_elke_fout_blijft_het_schilderij(monkeypatch, tmp_path, capsys):
    cfg = _cfg()
    tijdlijn = _tijdlijn([3.0, 3.0], [_geschilderd(_schilderij(tmp_path / "a.jpg")),
                                      _geschilderd(_schilderij(tmp_path / "b.jpg", (9, 9, 9)))])

    def kapot(*a, **k):
        raise animate.ClipError("fal gaf 500")

    monkeypatch.setattr(animate, "generate_clip", kapot)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert not animate.attach_opening_clip(cfg, tijdlijn, werk)
    assert all("clip" not in s.visual for s in tijdlijn.scenes)
    assert "blijft stilstaand" in capsys.readouterr().out


def test_een_flitsend_filmpje_komt_er_niet_in(monkeypatch, tmp_path):
    cfg = _cfg()
    tijdlijn = _tijdlijn([3.0, 3.0], [_geschilderd(_schilderij(tmp_path / "a.jpg")),
                                      _geschilderd(_schilderij(tmp_path / "b.jpg", (9, 9, 9)))])
    # Wit en zwart om en om: dat mag nooit.
    flits = tmp_path / "flits.mp4"
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=white:s=72x128:r=24:d=0.25", "-f", "lavfi", "-i",
                    "color=c=black:s=72x128:r=24:d=0.25", "-filter_complex",
                    "[0][1][0][1][0][1]concat=n=6:v=1:a=0", "-pix_fmt", "yuv420p", str(flits)],
                   check=True)
    monkeypatch.setattr(animate, "generate_clip", lambda *a, **k: flits)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert not animate.attach_opening_clip(cfg, tijdlijn, werk)
    assert all("clip" not in s.visual for s in tijdlijn.scenes)


def test_zonder_geschilderd_beeld_wordt_er_niets_gevraagd(monkeypatch, tmp_path):
    cfg = _cfg()
    tijdlijn = _tijdlijn([3.0], [{"kind": "story", "setting": "coast", "time": "dusk",
                                  "subjects": []}])
    monkeypatch.setattr(animate, "generate_clip",
                        lambda *a, **k: pytest.fail("zonder schilderij geen filmpje"))
    assert not animate.attach_opening_clip(cfg, tijdlijn, tmp_path)


def test_de_lange_video_vraagt_nooit_een_filmpje(monkeypatch, tmp_path):
    cfg = load_config()
    cfg.secrets.fal_api_key = "test"
    monkeypatch.setattr(illustrate, "available", lambda cfg: True)
    tijdlijn = _tijdlijn([3.0], [_geschilderd(_schilderij(tmp_path / "a.jpg"))])
    monkeypatch.setattr(animate, "generate_clip",
                        lambda *a, **k: pytest.fail("een lange video krijgt geen filmpje"))
    assert not animate.attach_opening_clip(cfg, tijdlijn, tmp_path)


# ---------------------------------------------------------------------------
#  Stijlproef: bij een cartoon-Short beweegt elk beeld
# ---------------------------------------------------------------------------


def _drie_beelden(tmp_path):
    kleuren = [(40, 90, 160), (60, 110, 150), (50, 100, 170)]
    beelden = [_schilderij(tmp_path / f"{n}.jpg", k) for n, k in enumerate(kleuren)]
    return _tijdlijn([3.0, 3.0, 3.0], [_geschilderd(b) for b in beelden]), beelden


def test_bij_een_cartoon_beweegt_elk_beeld(monkeypatch, tmp_path):
    cfg = _cfg(all_clips=True)
    tijdlijn, beelden = _drie_beelden(tmp_path)
    gevraagd = []

    def nep(cfg, image, seconds, cache_dir, **_):
        gevraagd.append(Path(image))
        return _filmpje(tmp_path / f"k-{Path(image).stem}.mp4", seconden=seconds)

    monkeypatch.setattr(animate, "generate_clip", nep)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert animate.attach_clips(cfg, tijdlijn, werk) == 3
    assert sorted(gevraagd) == sorted(beelden)
    mappen = [s.visual["clip"]["frames"] for s in tijdlijn.scenes]
    # Elk beeld zijn eigen beeldjes, in de volgorde van de video.
    assert mappen == [str(werk / f"clip-frames-{n:02d}") for n in range(3)]
    assert all(list(Path(m).glob("*.jpg")) for m in mappen)


def test_is_het_budget_op_dan_blijft_de_rest_stilstaan(monkeypatch, tmp_path):
    cfg = _cfg(all_clips=True)
    # Elk beeld staat ruim drie seconden in beeld: vier seconden filmpje elk.
    cfg.raw["clips"] = {**cfg.raw.get("clips", {}), "max_seconds_per_short": 9}
    tijdlijn, beelden = _drie_beelden(tmp_path)
    gevraagd = []

    def nep(cfg, image, seconds, cache_dir, **_):
        gevraagd.append(Path(image))
        return _filmpje(tmp_path / f"k-{Path(image).stem}.mp4", seconden=seconds)

    monkeypatch.setattr(animate, "generate_clip", nep)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert animate.attach_clips(cfg, tijdlijn, werk) == 2
    # Van voor naar achter: het begin telt het zwaarst voor wie blijft kijken.
    assert sorted(gevraagd) == sorted(beelden[:2])
    assert "clip" not in tijdlijn.scenes[2].visual


def test_een_mislukt_filmpje_laat_alleen_dat_beeld_stilstaan(monkeypatch, tmp_path, capsys):
    cfg = _cfg(all_clips=True)
    tijdlijn, beelden = _drie_beelden(tmp_path)

    def nep(cfg, image, seconds, cache_dir, **_):
        if Path(image) == beelden[1]:
            raise animate.ClipError("fal gaf 500")
        return _filmpje(tmp_path / f"k-{Path(image).stem}.mp4", seconden=seconds)

    monkeypatch.setattr(animate, "generate_clip", nep)
    werk = tmp_path / "ep"
    werk.mkdir()
    assert animate.attach_clips(cfg, tijdlijn, werk) == 2
    assert ["clip" in s.visual for s in tijdlijn.scenes] == [True, False, True]
    assert "beeld 2: blijft stilstaand" in capsys.readouterr().out


def test_zonder_cartoon_alleen_het_openingsbeeld(monkeypatch, tmp_path):
    from ytauto.video import assemble

    cfg = _cfg()
    tijdlijn, _ = _drie_beelden(tmp_path)
    monkeypatch.setattr(animate, "generate_clip",
                        lambda cfg, image, seconds, cache_dir, **_: _filmpje(
                            tmp_path / "k.mp4", seconden=seconds))
    werk = tmp_path / "ep"
    werk.mkdir()
    assert animate.attach_opening_clip(cfg, tijdlijn, werk)
    assert ["clip" in s.visual for s in tijdlijn.scenes] == [True, False, False]
    # De opruimregel van assemble ruimt ook de mappen van een cartoon op.
    assert "clip-frames*" in Path(assemble.__file__).read_text(encoding="utf-8")
