"""De banner van de kanaalpagina: tekst die op elk scherm past, en voorstellen
met een geschilderd landschap. fal wordt nagebootst; er gaat geen geld uit."""

from pathlib import Path

from PIL import Image

from ytauto.config import load_config
from ytauto.render import banner, illustrate


def _helder_buiten_het_midden(pad: Path) -> int:
    """Hoeveel lichte pixels er buiten het vak staan dat op elk scherm te zien is."""
    beeld = Image.open(pad).convert("L")
    breed, hoog = beeld.size
    vb, vh = banner.VEILIG
    links, boven = (breed - vb) // 2, (hoog - vh) // 2
    licht = 0
    data = beeld.load()
    for y in range(0, hoog, 4):
        for x in range(0, breed, 4):
            binnen = links <= x < links + vb and boven <= y < boven + vh
            if not binnen and data[x, y] > 170:
                licht += 1
    return licht


def test_de_tekst_staat_waar_elk_scherm_hem_laat_zien(tmp_path):
    pad = banner.maak_banner(tmp_path / "b.jpg", "Lumparty",
                             ["Folk Tales", "True Mysteries", "Strange but True"],
                             "new stories every day")
    beeld = Image.open(pad)
    assert beeld.size == banner.BANNER and beeld.format == "JPEG"
    assert pad.stat().st_size < 6 * 1024 * 1024          # grens van YouTube
    assert _helder_buiten_het_midden(pad) == 0
    # En er staat wel iets lichts in het midden: de naam.
    midden = beeld.convert("L").crop(((2560 - 1235) // 2, (1440 - 338) // 2,
                                      (2560 + 1235) // 2, (1440 + 338) // 2))
    assert midden.getextrema()[1] > 200


def test_een_lange_naam_wordt_kleiner_en_past_nog(tmp_path):
    pad = banner.maak_banner(tmp_path / "b.jpg", "The Lantern and the Thorn Society",
                             ["Folk Tales", "True Mysteries", "Strange but True",
                              "Legends of the North"])
    assert _helder_buiten_het_midden(pad) == 0


def test_zoals_een_computer_en_een_telefoon_hem_zien(tmp_path):
    pad = banner.maak_banner(tmp_path / "b.jpg", "Lumparty", ["Folk Tales"])
    strook = Image.open(banner.zoals_te_zien(pad, tmp_path / "s.jpg"))
    assert strook.size == (2560, 423 * 2 + 40)


def test_voorstellen_met_een_geschilderd_landschap(monkeypatch, tmp_path):
    cfg = load_config()
    cfg.secrets.fal_api_key = "test-sleutel"
    gevraagd = []

    def nep(cfg, prompt, size, seed, cache_dir, model=None, vraag=None):
        gevraagd.append((seed, vraag))
        if vraag is not None and seed == 7102:
            raise illustrate.IllustrationError("fal gaf 422: image too large")
        cache_dir.mkdir(parents=True, exist_ok=True)
        pad = cache_dir / f"{seed}-{vraag}.jpg"
        Image.new("RGB", vraag or (1280, 720), (90, 70, 50)).save(pad, quality=90)
        return pad

    monkeypatch.setattr(illustrate, "generate", nep)
    gemaakt = banner.voorstellen(cfg, "Lumparty", ["Folk Tales"], "", 2,
                                 tmp_path / "kanaal", tmp_path / "cache")
    assert [p.name for p in gemaakt] == ["voorstel-1.jpg", "voorstel-2.jpg"]
    # Eerst groot gevraagd; lukt dat niet, dan op de gewone maat.
    assert gevraagd == [(7101, banner.VRAAG), (7102, banner.VRAAG), (7102, None)]
    namen = sorted(p.name for p in (tmp_path / "kanaal").iterdir())
    assert namen == ["achtergrond-1.jpg", "achtergrond-2.jpg", "strook-1.jpg", "strook-2.jpg",
                     "voorstel-1.jpg", "voorstel-2.jpg"]
    assert Image.open(gemaakt[1]).size == banner.BANNER    # opgeschaald


def test_fal_krijgt_de_gevraagde_maat(monkeypatch, tmp_path):
    import requests

    cfg = load_config()
    cfg.secrets.fal_api_key = "test-sleutel"
    gevraagd = []

    class Antwoord:
        status_code = 200
        text = ""

        def __init__(self, content=b""):
            self.content = content

        def json(self):
            return {"images": [{"url": "https://cdn.example/b.jpg"}]}

        def raise_for_status(self):
            pass

    def post(url, headers, json, timeout):
        gevraagd.append(json["image_size"])
        return Antwoord()

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", lambda url, timeout: Antwoord(b"\xff" * 4096))
    illustrate.generate(cfg, banner.PROMPT, banner.BANNER, 1, tmp_path, vraag=(2048, 1152))
    assert gevraagd == [{"width": 2048, "height": 1152}]


def test_de_bannertekst_van_dit_kanaal():
    tekst = load_config().raw["kanaal"]["banner_text"]
    assert tekst["name"] == "Lumparty"                # zoals het kanaal op YouTube heet
    assert len(tekst["kinds"]) == 3
