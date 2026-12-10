"""Motion graphics: de bewegende versie van de montage.

Wat hier bewaakt wordt:
  * dat de tijdlijn precies die van de stilstaande montage is, zodat de
    stem niet uit de pas loopt met het beeld;
  * dat de camera nooit voorbij de rand van een laag kijkt (anders komt er
    een kale strook in beeld);
  * dat hetzelfde moment altijd hetzelfde beeld oplevert, want de video
    wordt in stukken door verschillende processen getekend;
  * dat de ondertiteling woord voor woord precies de spreektijd vult.
"""

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ytauto.audio.music import SAMPLE_RATE, write_wav
from ytauto.config import load_config
from ytauto.pipeline import shorts_config
from ytauto.render.story_scene import load_font, render_story_scene, story_layers
from ytauto.script_builder import Scene
from ytauto.video import motion
from ytauto.video.assemble import Timeline, plan_segments, probe_duration


def _story(setting="forest", time="night", weather=None, **extra):
    visual = {"kind": "story", "setting": setting, "time": time,
              "subjects": [{"draw": "traveller", "depth": 0.7, "x": 0.4}]}
    if weather:
        visual["weather"] = weather
    visual.update(extra)
    return visual


def _timeline(holds, visuals=None):
    visuals = visuals or [_story() for _ in holds]
    scenes = [Scene(id=f"{i:03d}-tell", narration="The road went on into the dark.",
                    visual=visual, duration=max(0.5, hold - 0.8))
              for i, (hold, visual) in enumerate(zip(holds, visuals))]
    starts, loopt = [], 0.0
    for hold in holds:
        starts.append(loopt)
        loopt += hold
    return Timeline(scenes=scenes, starts=starts, holds=list(holds), total=loopt)


def _small(cfg, width=180, height=320):
    cfg.raw["video"].update({"width": width, "height": height, "fps": 12,
                             "encoder_preset": "ultrafast", "crf": 32,
                             "crossfade_seconds": 0.4})
    return cfg


# ---------------------------------------------------------------------------
#  De tijdlijn
# ---------------------------------------------------------------------------


def test_de_vensters_volgen_de_stilstaande_montage():
    holds = [3.0, 2.5, 4.0, 1.8]
    vensters = motion.windows_for(holds, 0.5)
    stukken = plan_segments(holds, 0.5)
    assert [(v.kind, v.scene) for v in vensters] == [(k, i) for k, i, _ in stukken]
    assert vensters[-1].end == pytest.approx(sum(s for _, _, s in stukken))
    for voor, na in zip(vensters, vensters[1:]):
        assert voor.end == pytest.approx(na.start), "er zit een gat in de tijdlijn"


def test_hetzelfde_beeld_is_één_camerabeweging():
    """Drie zinnen op dezelfde plek: de camera loopt door, begint niet opnieuw."""
    a, b = _story("forest"), _story("lake", "dusk")
    vensters = motion.windows_for([3, 3, 3, 3], 0.4)
    groepen = motion.group_scenes([a, a, a, b], vensters)
    assert len(groepen) == 2
    assert (groepen[0].first, groepen[0].last) == (0, 2)
    assert groepen[0].end == pytest.approx(groepen[1].start + 0.4)


def test_opeenvolgende_beelden_bewegen_nooit_hetzelfde():
    visuals = [_story(time=t) for t in ("night", "dusk", "day", "dawn", "storm", "winter",
                                         "moonlit", "overcast")]
    vensters = motion.windows_for([2.0] * len(visuals), 0.3)
    for seed in range(20):
        groepen = motion.group_scenes(visuals, vensters, seed=seed)
        for voor, na in zip(groepen, groepen[1:]):
            assert voor.move != na.move


def test_een_titel_zoomt_rustig_in():
    vensters = motion.windows_for([3.0, 3.0], 0.4)
    groepen = motion.group_scenes([_story(title={"text": "The Grey Ferry"}), _story()], vensters)
    assert groepen[0].move == "push"


# ---------------------------------------------------------------------------
#  De camera
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("move", motion.MOVES)
def test_de_camera_kijkt_nooit_over_de_rand(move):
    """Een kale strook langs de rand is het eerste dat iemand ziet."""
    look = motion.Look(motion.Group(0, 0, 0, 0.0, 10.0, _story(), move), (90, 160), seed=1)
    for u in np.linspace(0, 1, 21):
        zoom, px, py = motion.camera(move, float(u))
        assert zoom >= 1.0 and abs(px) <= 1.0 and abs(py) <= 1.0
        for laag in ("back", "mid", "front"):
            lw, lh = look.layers[laag].size
            x, y, vw, vh = look._view(laag, zoom, px, py)
            assert x >= -1e-6 and y >= -1e-6, f"{move}/{laag} kijkt links of boven over de rand"
            assert x + vw <= lw + 1e-6 and y + vh <= lh + 1e-6, f"{move}/{laag} kijkt rechts of onder over de rand"


def test_de_camera_beweegt_echt():
    for move in motion.MOVES:
        begin, eind = motion.camera(move, 0.0), motion.camera(move, 1.0)
        assert max(abs(a - b) for a, b in zip(begin, eind)) > 0.05, f"{move} staat stil"


def test_ver_weg_beweegt_minder_dan_dichtbij():
    """Het verschil in snelheid tussen de lagen is de hele diepte."""
    look = motion.Look(motion.Group(0, 0, 0, 0.0, 10.0, _story(), "drift_left"), (90, 160), seed=1)
    verschuiving = {}
    for laag in ("back", "mid", "front"):
        lw = look.layers[laag].size[0]
        x0 = look._view(laag, *motion.camera("drift_left", 0.0))[0]
        x1 = look._view(laag, *motion.camera("drift_left", 1.0))[0]
        verschuiving[laag] = abs(x1 - x0) / lw
    assert verschuiving["back"] < verschuiving["mid"] < verschuiving["front"]


# ---------------------------------------------------------------------------
#  Lagen
# ---------------------------------------------------------------------------


def test_de_lagen_samen_zijn_het_stilstaande_beeld():
    """Zonder weer, vignet en tekst moet de gelaagde versie hetzelfde opleveren."""
    spec = _story("valley", "dusk", vignette=0.0)
    lagen = story_layers(spec, (160, 90), seed=3)
    samen = lagen["back"].copy()
    samen.alpha_composite(lagen["mid"])
    samen.alpha_composite(lagen["front"])
    plat = render_story_scene(spec, (160, 90), seed=3)
    verschil = np.abs(np.asarray(samen.convert("RGB"), dtype=int) - np.asarray(plat, dtype=int))
    assert verschil.mean() < 1.0


def test_de_voorgrond_is_doorzichtig_waar_de_lucht_is():
    lagen = story_layers(_story("hills"), (160, 90))
    assert lagen["front"].getpixel((80, 2))[3] == 0
    assert lagen["mid"].getpixel((80, 2))[3] == 0
    assert lagen["back"].getpixel((80, 2))[3] == 255


# ---------------------------------------------------------------------------
#  Ondertiteling
# ---------------------------------------------------------------------------


def test_de_woorden_vullen_precies_de_spreektijd():
    tijden = motion.word_times("over the hill and far away", 2.0, 4.5)
    assert [w for w, _, _ in tijden] == ["over", "the", "hill", "and", "far", "away"]
    assert tijden[0][1] == pytest.approx(2.0)
    assert tijden[-1][2] == pytest.approx(4.5)
    for (_, _, eind), (_, begin, _) in zip(tijden, tijden[1:]):
        assert eind == pytest.approx(begin)


def test_een_lang_woord_duurt_langer():
    tijden = {w: e - b for w, b, e in motion.word_times("a remarkable fox", 0.0, 3.0)}
    assert tijden["remarkable"] > tijden["fox"] > tijden["a"]


def test_twee_regels_zijn_ongeveer_even_lang():
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = load_font(80, "IBMPlexSans", 700)
    woorden = "She played one night under the".split()
    regels = motion.balance_lines(d, woorden, [[0, 1, 2, 3], [4, 5]], font)
    breedtes = [d.textlength(" ".join(woorden[i] for i in r), font=font) for r in regels]
    assert len(regels) == 2 and sum(len(r) for r in regels) == len(woorden)
    assert max(breedtes) / min(breedtes) < 1.6


def test_de_ondertitel_verschijnt_pas_als_hij_begint():
    leeg = Image.new("RGBA", (180, 320), (20, 30, 40, 255))
    voor = leeg.copy()
    motion.draw_kinetic_caption(voor, "into the dark", 1.0, 2.0, 0.9)
    assert voor.tobytes() == leeg.tobytes()
    tijdens = leeg.copy()
    motion.draw_kinetic_caption(tijdens, "into the dark", 1.0, 2.0, 1.5)
    assert tijdens.tobytes() != leeg.tobytes()


# ---------------------------------------------------------------------------
#  Het geheel
# ---------------------------------------------------------------------------


def test_hetzelfde_moment_levert_hetzelfde_beeld():
    """De video wordt in stukken door verschillende processen getekend: een
    beeldje mag niet afhangen van wat er daarvoor getekend is."""
    cfg = _small(shorts_config(load_config()))
    visuals = [_story("forest", "night", "rain"), _story("lake", "dusk", "mist"),
               _story("hills", "winter", "snow")]
    timeline = _timeline([2.0, 2.0, 2.0], visuals)
    plan = motion.build_plan(cfg, timeline, seed=4)

    vooruit = motion.Renderer(plan)
    eerst = [vooruit.frame(i).tobytes() for i in (5, 20, 40, 60)]
    los = motion.Renderer(plan)
    achteraf = [los.frame(i).tobytes() for i in (60, 40, 20, 5)][::-1]
    assert eerst == achteraf


def test_een_overgang_mengt_twee_beelden():
    cfg = _small(shorts_config(load_config()))
    cfg.raw["video"]["grain"] = False
    cfg.raw["video"]["captions"] = False
    timeline = _timeline([2.0, 2.0], [_story("forest", "night"), _story("coast", "day")])
    renderer = motion.Renderer(motion.build_plan(cfg, timeline))
    fps = 12
    voor = np.asarray(renderer.frame(int(1.0 * fps)), dtype=float).mean()
    midden = np.asarray(renderer.frame(int(2.2 * fps)), dtype=float).mean()
    na = np.asarray(renderer.frame(int(3.5 * fps)), dtype=float).mean()
    assert min(voor, na) < midden < max(voor, na)


@pytest.mark.parametrize("workers", [1, 2])
def test_een_echte_bewegende_montage_heeft_de_beloofde_lengte(tmp_path, workers):
    cfg = _small(shorts_config(load_config()))
    holds = [1.5, 2.0, 1.5]
    timeline = _timeline(holds, [_story("forest", "night"), _story("forest", "night"),
                                 _story("lake", "dusk", title={"text": "The Ferry"})])
    geluid = tmp_path / "geluid.wav"
    write_wav(geluid, np.zeros(int(sum(holds) * SAMPLE_RATE), dtype=np.float32))

    video = motion.build_motion_video(cfg, timeline, geluid, tmp_path / "video.mp4", tmp_path,
                                      workers=workers)
    assert video.exists() and video.stat().st_size > 1000
    assert probe_duration(video) == pytest.approx(sum(holds) + 0.4, abs=0.15)
    assert not (tmp_path / "segments").exists(), "tussenbestanden zijn blijven staan"


def test_leervideos_bewegen_ook():
    """Zonder lagen is er nog steeds een camera."""
    cfg = _small(load_config(), 320, 180)
    kids = {"bg": {"style": "gradient", "top": "#101830", "bottom": "#303050"},
            "layout": "row", "objects": []}
    renderer = motion.Renderer(motion.build_plan(cfg, _timeline([3.0], [kids])))
    assert renderer.frame(0).size == (320, 180)


def test_beweging_staat_standaard_aan_en_is_uit_te_zetten(story_cfg):
    staand = shorts_config(story_cfg)
    assert staand.video.get("motion", True) is True
    story_cfg.raw["video"]["motion"] = False
    assert shorts_config(story_cfg).video["motion"] is False
    story_cfg.raw.setdefault("shorts", {})["motion"] = True
    assert shorts_config(story_cfg).video["motion"] is True


def test_shorts_config_twee_keer_is_hetzelfde(story_cfg):
    """make_video zet een Short altijd staand, ook als hij al staand was."""
    een = shorts_config(story_cfg)
    twee = shorts_config(een)
    assert een.raw == twee.raw
