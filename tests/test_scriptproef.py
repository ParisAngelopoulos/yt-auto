"""De scriptproef: alleen scripts, om te lezen voor er iets verandert.

De API wordt niet aangeroepen; de nagebootste Claude uit test_claude_writer
geeft de antwoorden.
"""

import pytest

from test_claude_writer import _nep_claude_reeks, short_van_claude
from ytauto.scripting import claude_writer
from ytauto.scriptproef import Onderdeel, kosten, lees_onderdelen, scriptproef


def test_onderdelen_lezen():
    delen = lees_onderdelen("short: King Labraid's horse's ears | video folklore high: "
                            "Godfather Death: the Grimm version | short mystery |")
    assert delen == [
        Onderdeel("short", "King Labraid's horse's ears"),
        Onderdeel("video", "Godfather Death: the Grimm version", genre="folklore", effort="high"),
        Onderdeel("short", None, genre="mystery"),
    ]
    assert delen[1].naam() == "video folklore high: Godfather Death: the Grimm version"
    assert delen[2].naam() == "short mystery"


def test_de_korte_versie_proeven():
    deel, = lees_onderdelen("short facts kort")
    assert deel == Onderdeel("short", None, genre="facts", variant="kort")
    assert deel.naam() == "short facts kort"


@pytest.mark.parametrize("tekst, fout", [
    ("", "geen onderdelen"),
    ("King Labraid", "begint niet met short of video"),
    ("short hoog: King Labraid", "'hoog'"),
    ("video facts", "alleen als Short"),
    ("video kort", "proef met Shorts"),
    (" | ".join(["short"] * 7), "hooguit 6"),
])
def test_onduidelijke_onderdelen_worden_geweigerd(tekst, fout):
    with pytest.raises(ValueError, match=fout):
        lees_onderdelen(tekst)


def test_kosten_tellen_herkansingen_mee():
    # Opus 5.5: $4 per miljoen tokens in, $20 uit.
    assert kosten([("claude-opus-5-5", 12_000, 3_000)]) == pytest.approx(0.108)
    assert kosten([("claude-opus-5-5", 1_000_000, 0)] * 2) == pytest.approx(8.0)
    assert kosten([("een-onbekend-model", 1, 1)]) is None


def test_een_tikfout_in_effort_kost_geen_script(story_cfg, capsys):
    story_cfg.raw["script"]["effort"] = "hoog"
    assert claude_writer.effort_van(story_cfg) is None
    assert "bestaat niet" in capsys.readouterr().out
    story_cfg.raw["script"]["effort"] = " High "
    assert claude_writer.effort_van(story_cfg) == "high"


def test_de_proef_schrijft_alleen_scripts(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline
    from ytauto.db import Store

    aanroepen = _nep_claude_reeks(monkeypatch, [short_van_claude()])
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    monkeypatch.setattr(pipeline, "already_made", lambda store: ["The Snow Maiden"])
    story_cfg.raw["script"].pop("effort", None)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    store = Store(tmp_path / "db.sqlite")
    uit = tmp_path / "scriptproef"

    code = scriptproef(story_cfg, lees_onderdelen("short: the drowned bell | short folklore high"),
                       uitmap=uit, store=store)

    assert code == 0
    assert len(aanroepen) == 2
    # Met een wens krijgt Claude de lijst van wat al bestaat niet te zien.
    assert "The Snow Maiden" not in aanroepen[0]["messages"][0]["content"]
    assert "The Snow Maiden" in aanroepen[1]["messages"][0]["content"]
    # Alleen het tweede onderdeel vraagt om meer denkwerk.
    assert "effort" not in aanroepen[0]["output_config"]
    assert aanroepen[1]["output_config"]["effort"] == "high"

    bestanden = sorted(p.name for p in uit.iterdir())
    assert bestanden == ["01-short-the-bell-under-aurland-fjord-short.md",
                         "02-short-the-bell-under-aurland-fjord-short.md", "scriptproef.md"]
    samen = (uit / "scriptproef.md").read_text(encoding="utf-8")
    assert "2 van de 2 scripts geschreven" in samen
    assert "Under the boat, the bell began to ring." in samen
    assert "Veiligheidscontrole: doorstaan" in samen
    assert "effort: high" in samen
    # 2000 tokens in en 900 uit per aanroep: $0,026 per script.
    assert "ongeveer $0.03" in samen and "ongeveer $0.05" in samen
    # Er is niets opgeslagen.
    assert store.all_episodes() == []


def test_een_volgend_onderdeel_ziet_wat_de_proef_al_schreef(monkeypatch, story_cfg, tmp_path):
    """Op 14-12-2026 kozen twee korte feitjes in één proef allebei de vork."""
    from ytauto import pipeline
    from ytauto.db import Store

    aanroepen = _nep_claude_reeks(monkeypatch, [short_van_claude()])
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    monkeypatch.setattr(pipeline, "already_made", lambda store: ["The Snow Maiden"])
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    code = scriptproef(story_cfg, lees_onderdelen("short | short: de klok | short"),
                       uitmap=tmp_path / "uit", store=Store(tmp_path / "db.sqlite"))

    assert code == 0 and len(aanroepen) == 3
    eerste, tweede, derde = (a["messages"][0]["content"] for a in aanroepen)
    net = "The Bell Under Aurland Fjord (The drowned bell of Aurland)"
    assert net not in eerste and "The Snow Maiden" in eerste
    assert "The Snow Maiden" not in tweede          # met een wens: geen lijst
    assert derde.count(net) == 2 and "The Snow Maiden" in derde
    assert derde.index(net) < derde.index("The Snow Maiden")    # nieuwste eerst


def test_een_mislukt_onderdeel_stopt_de_rest_niet(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline
    from ytauto.db import Store
    from ytauto import scriptproef as proef

    echte = proef.schrijf_onderdeel
    gezien = []

    def soms_kapot(cfg, deel, store, gemaakt):
        gezien.append(deel.wens)
        if deel.wens == "kapot":
            raise claude_writer.WriterUnavailable("geen tegoed")
        return echte(cfg, deel, store, gemaakt)

    _nep_claude_reeks(monkeypatch, [short_van_claude()])
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    monkeypatch.setattr(proef, "schrijf_onderdeel", soms_kapot)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    uit = tmp_path / "scriptproef"

    code = scriptproef(story_cfg, lees_onderdelen("short: kapot | short: de klok"),
                       uitmap=uit, store=Store(tmp_path / "db.sqlite"))

    assert code == 1 and gezien == ["kapot", "de klok"]
    samen = (uit / "scriptproef.md").read_text(encoding="utf-8")
    assert "1 van de 2 scripts geschreven" in samen and "geen tegoed" in samen


def test_zonder_sleutel_geen_proef(monkeypatch, story_cfg, tmp_path, capsys):
    from ytauto import pipeline

    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "local")
    assert scriptproef(story_cfg, [Onderdeel("short")], uitmap=tmp_path / "x") == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out
    assert not (tmp_path / "x").exists()


def test_een_cartoon_kan_ook_als_scriptproef():
    deel = lees_onderdelen("short cartoon: the gambler who bet on every number")[0]
    assert deel.variant == "cartoon" and deel.wens == "the gambler who bet on every number"
    with pytest.raises(ValueError, match="proef met Shorts"):
        lees_onderdelen("video cartoon")
