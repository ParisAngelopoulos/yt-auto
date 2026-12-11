"""Geschilderde beelden: de dienst wordt nagebootst, er gaat geen geld uit."""

import io

import pytest
from PIL import Image

from ytauto.config import load_config
from ytauto.render import illustrate
from ytauto.render.story_scene import render_story_scene, story_layers
from ytauto.script_builder import Scene
from ytauto.video.assemble import attach_illustrations


def _jpeg(kleur=(120, 90, 60), size=(256, 144)) -> bytes:
    buf = io.BytesIO()
    beeld = Image.new("RGB", size, kleur)
    for x in range(0, size[0], 8):                 # wat structuur, anders is
        beeld.putpixel((x, x % size[1]), (255, 255, 255))   # de jpeg te klein
    beeld.save(buf, "JPEG", quality=95)
    return buf.getvalue()


class _Antwoord:
    def __init__(self, status=200, data=None, content=b""):
        self.status_code, self._data, self.content = status, data or {}, content
        self.text = str(self._data)

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


@pytest.fixture
def cfg():
    cfg = load_config()
    cfg.secrets.fal_api_key = "test-sleutel"
    return cfg


@pytest.fixture
def nep_fal(monkeypatch):
    """Doet alsof fal werkt; houdt bij wat er gevraagd werd."""
    import requests

    gevraagd = []

    def post(url, headers, json, timeout):
        gevraagd.append({"url": url, "headers": headers, **json})
        return _Antwoord(data={"images": [{"url": "https://cdn.example/beeld.jpg"}]})

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", lambda url, timeout: _Antwoord(content=_jpeg()))
    return gevraagd


def test_zonder_sleutel_geen_illustraties():
    cfg = load_config()
    cfg.secrets.fal_api_key = ""
    assert not illustrate.available(cfg)


def test_een_beeld_wordt_gevraagd_met_stijl_en_daarna_gecachet(cfg, nep_fal, tmp_path):
    pad = illustrate.generate(cfg, "a fisherman on a fjord", (1920, 1080), 7, tmp_path)
    assert pad.exists()
    vraag = nep_fal[0]
    assert vraag["url"] == illustrate.ENDPOINT.format(model=illustrate.settings(cfg)["model"])
    assert vraag["headers"]["Authorization"] == "Key test-sleutel"
    assert "a fisherman on a fjord" in vraag["prompt"] and "gouache" in vraag["prompt"]
    assert (vraag["image_size"]["width"], vraag["image_size"]["height"]) == (1280, 720)

    illustrate.generate(cfg, "a fisherman on a fjord", (1920, 1080), 7, tmp_path)
    assert len(nep_fal) == 1                    # tweede keer uit de cache


def test_staand_beeld_vraagt_staand(cfg, nep_fal, tmp_path):
    illustrate.generate(cfg, "a tower", (1080, 1920), 1, tmp_path)
    assert (nep_fal[0]["image_size"]["width"], nep_fal[0]["image_size"]["height"]) == (720, 1280)


def test_veiligheidsfilter_telt_als_mislukt(cfg, monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: _Antwoord(
        data={"images": [{"url": "x"}], "has_nsfw_concepts": [True]}))
    with pytest.raises(illustrate.IllustrationError):
        illustrate.generate(cfg, "a tower", (1920, 1080), 1, tmp_path)


def _scenes(*prompts):
    return [Scene(id=f"{i:03d}-tell", narration="x",
                  visual={"kind": "story", "setting": "lake", "time": "dusk",
                          "subjects": [], **({"picture": p} if p else {})})
            for i, p in enumerate(prompts)]


class _Bp:
    shorts = False


def test_scenes_krijgen_hun_beeld_en_houden_het_vorige(cfg, nep_fal, tmp_path):
    scenes = _scenes("a boat", "a boat", "a bell under water")
    aantal = attach_illustrations(cfg, _Bp(), scenes, tmp_path / "ep", seed=3)
    assert aantal == 2 and len(nep_fal) == 2
    assert scenes[0].visual["image"] == scenes[1].visual["image"] != scenes[2].visual["image"]
    assert all("picture" not in s.visual for s in scenes)


def test_als_fal_faalt_blijven_het_silhouetten(cfg, monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: _Antwoord(status=500))
    scenes = _scenes("a boat", "a bell")
    assert attach_illustrations(cfg, _Bp(), scenes, tmp_path / "ep", seed=3) == 0
    assert all("image" not in s.visual and "picture" not in s.visual for s in scenes)


def test_een_geschilderd_beeld_wordt_getekend_en_als_laag_geleverd(tmp_path):
    pad = tmp_path / "beeld.jpg"
    pad.write_bytes(_jpeg((200, 40, 40)))
    spec = {"kind": "story", "setting": "lake", "time": "dusk", "image": str(pad),
            "caption": "Aurland"}
    beeld = render_story_scene(spec, (160, 90))
    assert beeld.size == (160, 90)
    r, g, b = beeld.getpixel((80, 30))
    assert r > g + 60                          # het schilderij, niet de lucht

    lagen = story_layers(spec, (182, 103))
    assert lagen["front"].size == (182, 103) and lagen.get("painted")
