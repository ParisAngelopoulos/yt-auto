"""Het pad waar Claude het script schrijft.

De API zelf wordt niet aangeroepen; wat hier getest wordt is of een antwoord
in het afgesproken formaat ook echt door de hele keten komt: valideren,
omzetten naar scenes, en renderen. Dat is precies waar het stukloopt als het
schema en de renderer uit elkaar groeien.
"""

import json
from dataclasses import dataclass

import pytest

from ytauto.config import load_config
from ytauto.render.objects import available_shapes
from ytauto.render.scene import render_scene
from ytauto.scripting import claude_writer
from ytauto.scripting.blueprint import LESSON_KINDS, MODES, Blueprint, to_scenes, validate
from ytauto.scripting.claude_writer import WriterUnavailable, output_schema


def antwoord_van_claude() -> dict:
    """Zoals de API het volgens het schema teruggeeft."""
    return {
        "idea": "Kleuren leren met ballonnen",
        "title": "Learn Colors with Balloons | Fun Learning for Toddlers",
        "description": "A gentle video where your little one learns four colors.",
        "tags": ["toddler learning", "colors for kids", "preschool"],
        "lesson_kind": "colors",
        "backdrop_top": "#DCEEFB",
        "backdrop_bottom": "#F6E4C8",
        "items": [
            {"word": "red", "draw": "balloon", "label": "RED",
             "color": "#E8483F", "count": None},
            {"word": "blue", "draw": "balloon", "label": "BLUE",
             "color": "#4A90D9", "count": None},
            {"word": "yellow", "draw": "balloon", "label": "YELLOW",
             "color": "#F4CE47", "count": None},
        ],
        "beats": [
            {"mode": "intro_title", "narration": "Hello friends!",
             "item": None, "title": "LEARN COLORS", "subtitle": "Balloons"},
            {"mode": "reveal", "narration": "Look, a red balloon!",
             "item": 0, "title": None, "subtitle": None},
            {"mode": "teach", "narration": "This is red. Can you say red?",
             "item": 0, "title": None, "subtitle": None},
            {"mode": "question", "narration": "What color is this balloon?",
             "item": 1, "title": None, "subtitle": None},
            {"mode": "answer", "narration": "Yes, it is blue!",
             "item": 1, "title": None, "subtitle": None},
            {"mode": "find_question", "narration": "Can you find the yellow one?",
             "item": 2, "title": None, "subtitle": None},
            {"mode": "find_answer", "narration": "There it is! Well done.",
             "item": 2, "title": None, "subtitle": None},
            {"mode": "outro_title", "narration": "Bye bye!",
             "item": None, "title": "BYE BYE!", "subtitle": "Tiny Sprout"},
        ],
    }


# ---------------------------------------------------------------------------
#  Schema
# ---------------------------------------------------------------------------


def test_schema_staat_alleen_bestaande_figuren_toe():
    schema = output_schema("kids")
    toegestaan = schema["properties"]["items"]["items"]["properties"]["draw"]["enum"]
    assert set(toegestaan) == set(available_shapes())


def test_schema_dwingt_alle_velden_af():
    """Zonder 'required' op alles kan de API velden weglaten die de code verwacht."""
    schema = output_schema("kids")
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["additionalProperties"] is False

    for tak in ("items", "beats"):
        deel = schema["properties"][tak]["items"]
        assert set(deel["required"]) == set(deel["properties"])
        assert deel["additionalProperties"] is False


def test_schema_kent_dezelfde_modes_als_de_renderer():
    schema = output_schema("kids")
    assert set(schema["properties"]["beats"]["items"]["properties"]["mode"]["enum"]) == set(MODES)
    assert set(schema["properties"]["lesson_kind"]["enum"]) == set(LESSON_KINDS)


# ---------------------------------------------------------------------------
#  Antwoord verwerken
# ---------------------------------------------------------------------------


def test_antwoord_wordt_een_geldige_blueprint():
    bp = validate(Blueprint.from_dict(antwoord_van_claude()))
    assert bp.title.startswith("Learn Colors")
    assert len(bp.items) == 3
    assert bp.word_count > 0


def test_elke_scene_uit_een_claude_script_rendert():
    bp = validate(Blueprint.from_dict(antwoord_van_claude()))
    scenes = to_scenes(bp, seed=5)
    assert len(scenes) == len(bp.beats)
    for scene in scenes:
        beeld = render_scene(scene.visual, (320, 180), seed=1)
        assert beeld.size == (320, 180)


def test_vraag_en_antwoord_tonen_hetzelfde_beeld():
    """Als de afleiders tussen vraag en antwoord verspringen, raakt het kind
    de draad kwijt en klopt de gemarkeerde keuze niet meer."""
    bp = validate(Blueprint.from_dict(antwoord_van_claude()))
    scenes = to_scenes(bp, seed=5)
    vraag = next(s for s in scenes if s.id.endswith("find_question"))
    antwoord = next(s for s in scenes if s.id.endswith("find_answer"))

    getekend = lambda scene: [o["draw"] for o in scene.visual["objects"]]
    kleuren = lambda scene: [o["color"] for o in scene.visual["objects"]]
    assert getekend(vraag) == getekend(antwoord)
    assert kleuren(vraag) == kleuren(antwoord)
    assert antwoord.visual["highlight"] is not None


def test_gemarkeerde_keuze_wijst_naar_het_juiste_item():
    bp = validate(Blueprint.from_dict(antwoord_van_claude()))
    scenes = to_scenes(bp, seed=5)
    antwoord = next(s for s in scenes if s.id.endswith("find_answer"))
    doel = bp.items[2]                       # de find-beat verwijst naar item 2
    gekozen = antwoord.visual["objects"][antwoord.visual["highlight"]]
    assert gekozen["color"] == doel.color


def test_gehallucineerd_figuur_wordt_geweigerd():
    """Mocht het schema ooit versoepeld worden, dan vangt de validatie het."""
    data = antwoord_van_claude()
    data["items"][0]["draw"] = "eenhoorn"
    with pytest.raises(Exception, match="bestaat niet"):
        validate(Blueprint.from_dict(data))


# ---------------------------------------------------------------------------
#  API-aanroep
# ---------------------------------------------------------------------------


def test_zonder_sleutel_een_duidelijke_melding(monkeypatch, kids_cfg):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cfg = kids_cfg
    cfg.secrets.anthropic_api_key = ""
    with pytest.raises(WriterUnavailable, match="ANTHROPIC_API_KEY"):
        claude_writer.write_blueprint(cfg)


def test_volledige_aanroep_met_een_nagebootste_api(monkeypatch, kids_cfg):
    """Controleert de aanroep zelf: model, streaming en het uitlezen."""
    gebruikt = {}

    @dataclass
    class Blok:
        type: str
        text: str

    class Antwoord:
        content = [Blok("text", json.dumps(antwoord_van_claude()))]
        stop_reason = "end_turn"
        stop_details = None

        class usage:
            input_tokens = 900
            output_tokens = 2400

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_final_message(self):
            return Antwoord()

    class Messages:
        def stream(self, **kwargs):
            gebruikt.update(kwargs)
            return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_):
            self.messages = Messages()

    monkeypatch.setattr("anthropic.Anthropic", NepClient)

    cfg = kids_cfg
    cfg.secrets.anthropic_api_key = "test-sleutel"
    bp = claude_writer.write_blueprint(cfg, already_made=["Learn Shapes"], hint="iets met kleuren")

    assert bp.source == "claude"
    assert bp.key == "learn-colors-with-balloons-fun-learning-for-toddlers"
    assert gebruikt["model"] == cfg.script["model"]
    assert gebruikt["output_config"]["format"]["type"] == "json_schema"
    assert gebruikt["thinking"] == {"type": "adaptive"}
    # De al gemaakte titels en de wens moeten allebei in de prompt staan.
    prompt = gebruikt["messages"][0]["content"]
    assert "Learn Shapes" in prompt and "iets met kleuren" in prompt


def test_weigering_geeft_een_leesbare_fout(monkeypatch, kids_cfg):
    class Details:
        explanation = "past niet binnen het beleid"

    class Antwoord:
        content = []
        stop_reason = "refusal"
        stop_details = Details()

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get_final_message(self): return Antwoord()

    class Messages:
        def stream(self, **kwargs): return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    monkeypatch.setattr("anthropic.Anthropic", NepClient)
    cfg = kids_cfg
    cfg.secrets.anthropic_api_key = "test-sleutel"
    with pytest.raises(Exception, match="wees het verzoek af"):
        claude_writer.write_blueprint(cfg)


def test_een_afgekapt_antwoord_geeft_een_leesbare_fout(monkeypatch, kids_cfg):
    """Met meer denkwerk kan het antwoord tegen max_tokens aanlopen."""
    @dataclass
    class Blok:
        type: str
        text: str

    class Antwoord:
        content = [Blok("text", '{"idea": "Kleuren leren met ball')]
        stop_reason = "max_tokens"
        stop_details = None

        class usage:
            input_tokens = 12000
            output_tokens = 64000

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get_final_message(self): return Antwoord()

    class Messages:
        def stream(self, **kwargs): return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    monkeypatch.setattr("anthropic.Anthropic", NepClient)
    kids_cfg.secrets.anthropic_api_key = "test-sleutel"
    with pytest.raises(Exception, match="afgekapt bij 64000 tokens"):
        claude_writer.write_blueprint(kids_cfg)


def test_een_weggevallen_verbinding_wordt_opnieuw_geprobeerd(monkeypatch, story_cfg):
    """Een stream die halverwege afbreekt, mag geen Short van de verteller kosten."""
    import anthropic

    @dataclass
    class Blok:
        type: str
        text: str

    class Antwoord:
        content = [Blok("text", json.dumps(short_van_claude()))]
        stop_reason = "end_turn"
        stop_details = None

        class usage:
            input_tokens = 2000
            output_tokens = 900

    pogingen = []

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *args): return False

        def get_final_message(self):
            if len(pogingen) == 1:
                raise anthropic.APIConnectionError(
                    message="Connection to api.anthropic.com failed: incomplete chunked read",
                    request=None)
            return Antwoord()

    class Messages:
        def stream(self, **kwargs):
            pogingen.append(kwargs)
            return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    pauzes = []
    monkeypatch.setattr("anthropic.Anthropic", NepClient)
    monkeypatch.setattr(claude_writer, "_pauze", pauzes.append)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    bp = claude_writer.write_short(story_cfg)
    assert bp.source == "claude" and len(pogingen) == 2 and pauzes == [20]


def test_drie_keer_geen_verbinding_geeft_het_op(monkeypatch, story_cfg):
    import anthropic

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *args): return False

        def get_final_message(self):
            raise anthropic.APIConnectionError(message="Connection error.", request=None)

    class Messages:
        def stream(self, **kwargs): return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    pauzes = []
    monkeypatch.setattr("anthropic.Anthropic", NepClient)
    monkeypatch.setattr(claude_writer, "_pauze", pauzes.append)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    with pytest.raises(anthropic.APIConnectionError):
        claude_writer.write_short(story_cfg)
    assert pauzes == [20, 40]          # drie pogingen, twee pauzes


def test_dit_kanaal_schrijft_met_meer_denkwerk(monkeypatch):
    """Sinds 14-12-2026 schrijft Claude met effort high (Paris koos ervoor)."""
    cfg = load_config()
    assert claude_writer.effort_van(cfg) == "high"

    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    cfg.raw["channel"]["format"] = "folklore"
    cfg.secrets.anthropic_api_key = "test-sleutel"
    claude_writer.write_short(cfg)
    assert gebruikt["output_config"]["effort"] == "high"
    assert gebruikt["max_tokens"] == claude_writer.MAX_TOKENS


# ---------------------------------------------------------------------------
#  Shorts door Claude
# ---------------------------------------------------------------------------


def short_van_claude() -> dict:
    return {
        "idea": "The drowned bell of Aurland",
        "title": "The Bell Under Aurland Fjord",
        "description": ("A Norwegian tale of a church bell that sank in the fjord. "
                        "Would you have rowed out to listen?"),
        "tags": ["norse folklore", "fjord legend"],
        "tradition": "norse",
        "scenes": [
            {"setting": "lake", "time": "dusk", "weather": "none", "caption": "Aurland",
             "subjects": [{"draw": "man", "x": 0.5, "scale": 0.2, "depth": 0.9}]},
            {"setting": "lake", "time": "night", "weather": "mist", "caption": None,
             "subjects": [{"draw": "rowboat", "x": 0.5, "scale": 0.12, "depth": 0.85}]},
        ],
        "beats": [
            {"mode": "hook", "narration": "Tarald rowed out to prove the bell was a lie.",
             "scene": 0, "title": None, "subtitle": None},
            {"mode": "tell", "narration": "Tarald was a boat builder at Aurland, on a Norwegian fjord.",
             "scene": 0, "title": None, "subtitle": None},
            {"mode": "turn", "narration": "Under the boat, the bell began to ring.",
             "scene": 1, "title": None, "subtitle": None},
            {"mode": "tell", "narration": "It rang until his oars shook in his hands.",
             "scene": 1, "title": None, "subtitle": None},
            {"mode": "close", "narration": "He rowed home and never mocked it again.",
             "scene": 1, "title": None, "subtitle": None},
        ],
    }


def _nep_claude(monkeypatch, antwoord: dict, gebruikt: dict):
    @dataclass
    class Blok:
        type: str
        text: str

    class Antwoord:
        content = [Blok("text", json.dumps(antwoord))]
        stop_reason = "end_turn"
        stop_details = None

        class usage:
            input_tokens = 2000
            output_tokens = 900

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get_final_message(self): return Antwoord()

    class Messages:
        def stream(self, **kwargs):
            gebruikt.update(kwargs)
            return Stream()

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    monkeypatch.setattr("anthropic.Anthropic", NepClient)


def test_claude_schrijft_een_short_als_eigen_verhaal(monkeypatch, story_cfg):
    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    bp = claude_writer.write_short(story_cfg, already_made=["The Snow Maiden"])

    assert bp.shorts is True and bp.source == "claude"
    assert bp.key == "the-bell-under-aurland-fjord-short"
    assert bp.beats[0].mode == "hook" and bp.beats[-1].mode == "close"
    assert bp.description.endswith("listen?\n\n#Shorts") and bp.tags[0] == "shorts"
    assert bp.lesson_kind == "norse"
    # Het schema laat alleen de korte beats toe, en de prompt vraagt om een
    # verhaal dat te volgen is, niet om een samenvatting.
    modes = gebruikt["output_config"]["format"]["schema"]["properties"]["beats"]["items"]
    assert "hook" in modes["properties"]["mode"]["enum"]
    assert "title" not in modes["properties"]["mode"]["enum"]
    # Een Short eindigt op de clou: moraal en bronzin kan Claude niet kiezen.
    assert "moral" not in modes["properties"]["mode"]["enum"]
    assert "source" not in modes["properties"]["mode"]["enum"]
    assert "bij naam" in gebruikt["system"]
    assert "The Snow Maiden" in gebruikt["messages"][0]["content"]


def test_make_short_gebruikt_claude_als_er_een_sleutel_is(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline
    from ytauto.db import Store

    _nep_claude(monkeypatch, short_van_claude(), {})
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    _, episode = pipeline.make_short(story_cfg, store=Store(tmp_path / "db.sqlite"))
    assert episode.blueprint.source == "claude"
    assert episode.blueprint.shorts is True


def test_make_short_valt_terug_op_de_verteller(monkeypatch, story_cfg, tmp_path):
    """Geen tegoed of een storing bij Claude mag geen Short kosten."""
    from ytauto import pipeline
    from ytauto.db import Store
    from ytauto.scripting import claude_writer as cw

    def kapot(*args, **kwargs):
        raise cw.WriterUnavailable("geen tegoed")

    monkeypatch.setattr(cw, "write_short", kapot)
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")

    _, episode = pipeline.make_short(story_cfg, store=Store(tmp_path / "db.sqlite"))
    assert episode.blueprint.source == "local"
    assert episode.blueprint.shorts is True


def _nep_claude_reeks(monkeypatch, antwoorden: list[dict]) -> list[dict]:
    """Zoals `_nep_claude`, maar met een ander antwoord bij elke aanroep.

    Geeft de lijst terug waarin elke aanroep wordt bijgehouden.
    """
    aanroepen: list[dict] = []

    @dataclass
    class Blok:
        type: str
        text: str

    def antwoord_voor(data: dict):
        class Antwoord:
            content = [Blok("text", json.dumps(data))]
            stop_reason = "end_turn"
            stop_details = None

            class usage:
                input_tokens = 2000
                output_tokens = 900
        return Antwoord()

    class Stream:
        def __init__(self, data): self.data = data
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get_final_message(self): return antwoord_voor(self.data)

    class Messages:
        def stream(self, **kwargs):
            aanroepen.append(kwargs)
            return Stream(antwoorden[min(len(aanroepen), len(antwoorden)) - 1])

    class NepClient:
        def __init__(self, api_key=None, **_): self.messages = Messages()

    monkeypatch.setattr("anthropic.Anthropic", NepClient)
    return aanroepen


def _short_met_disney() -> dict:
    afgekeurd = short_van_claude()
    afgekeurd["beats"][2]["narration"] = "Elsa from Disney sang under the boat."
    return afgekeurd


def _short_klaarzetten(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline

    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    story_cfg.secrets.anthropic_api_key = "test-sleutel"


def test_een_afgekeurde_claude_short_krijgt_een_herkansing(monkeypatch, story_cfg, tmp_path):
    """Eén woord mag geen Short van de verteller opleveren: Claude krijgt de
    reden te horen en schrijft het opnieuw."""
    from ytauto import pipeline
    from ytauto.db import Store

    aanroepen = _nep_claude_reeks(monkeypatch, [_short_met_disney(), short_van_claude()])
    _short_klaarzetten(monkeypatch, story_cfg, tmp_path)

    _, episode = pipeline.make_short(story_cfg, store=Store(tmp_path / "db.sqlite"))
    assert episode.blueprint.source == "claude"
    assert len(aanroepen) == 2
    eerste = aanroepen[0]["messages"][0]["content"]
    tweede = aanroepen[1]["messages"][0]["content"]
    assert "afgekeurd door de veiligheidscontrole" not in eerste
    assert "afgekeurd door de veiligheidscontrole" in tweede
    assert "disney" in tweede.lower()
    # De rest van de opdracht blijft gelijk: alleen de reden komt erbij.
    assert aanroepen[0]["system"] == aanroepen[1]["system"]


def test_een_twee_keer_afgekeurde_claude_short_gaat_naar_de_verteller(monkeypatch, story_cfg,
                                                                     tmp_path):
    """Eén woord op de merkenlijst mag niet de hele run laten vastlopen."""
    from ytauto import pipeline
    from ytauto.db import Store

    aanroepen = _nep_claude_reeks(monkeypatch, [_short_met_disney()])
    _short_klaarzetten(monkeypatch, story_cfg, tmp_path)

    _, episode = pipeline.make_short(story_cfg, store=Store(tmp_path / "db.sqlite"))
    assert episode.blueprint.source == "local"
    assert len(aanroepen) == 2        # één herkansing, niet meer


def _lang_verhaal(slot: str) -> Blueprint:
    # Lang genoeg om door de controle te komen (minstens anderhalve minuut).
    droom = [{"mode": "tell", "scene": 0,
              "narration": f"In his dream, year {i} passed in a far city, and he grew older."}
             for i in range(2, 32)]
    return validate(Blueprint.from_dict({
        "idea": "The Dream Under the Pagoda Tree", "title": "He Lived Twenty Years in One Afternoon",
        "description": "", "tags": [], "lesson_kind": "chinese", "format": "folklore",
        "backdrop_top": "#0B1026", "backdrop_bottom": "#2A2B52", "items": [],
        "scenes": [{"setting": "coast", "time": "night"}],
        "beats": [
            {"mode": "hook", "narration": "One afternoon, a man fell asleep under an old tree.", "scene": 0},
            {"mode": "title", "narration": "The Dream Under the Pagoda Tree.", "scene": 0,
             "title": "The Dream Under the Pagoda Tree", "subtitle": "A tale from Tang China"},
            *droom,
            {"mode": "tell", "narration": "His friends were still washing their feet.", "scene": 0},
            {"mode": "close", "narration": slot, "scene": 0},
            {"mode": "source", "narration": "Written down by Li Gongzuo.", "scene": 0},
        ],
    }))


def test_een_afgekeurd_lang_verhaal_krijgt_ook_een_herkansing(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline
    from ytauto.db import Store
    from ytauto.scripting import claude_writer as cw

    pogingen = [_lang_verhaal("He woke up and joined Disney."), _lang_verhaal("He never drank again.")]
    opdrachten: list[str] = []

    def nep_schrijver(cfg, already_made=None, hint=None, genre="folklore", feedback=""):
        opdrachten.append(feedback)
        return pogingen[len(opdrachten) - 1]

    monkeypatch.setattr(cw, "write_blueprint", nep_schrijver)
    bp = pipeline._write_with(story_cfg, "claude", Store(tmp_path / "db.sqlite"), None)

    assert bp.beats[-2].narration == "He never drank again."
    assert len(opdrachten) == 2
    assert "afgekeurd door de veiligheidscontrole" not in opdrachten[0]
    assert "afgekeurd door de veiligheidscontrole" in opdrachten[1]
    assert opdrachten[1].startswith(opdrachten[0])     # de lessen blijven staan


def test_een_goedgekeurd_script_kost_maar_een_aanroep(story_cfg):
    from ytauto.pipeline import claude_met_herkansing

    opdrachten: list[str] = []

    def schrijf(extra: str) -> Blueprint:
        opdrachten.append(extra)
        return _lang_verhaal("He never drank again.")

    claude_met_herkansing(schrijf, story_cfg)
    assert opdrachten == [""]


def test_claude_kiest_camera_en_tempo_per_zin():
    from ytauto.scripting.blueprint import Blueprint, to_scenes, validate

    schema = claude_writer.story_schema(short=True)
    beat = schema["properties"]["beats"]["items"]
    assert {"shot", "focus", "pace", "pause"} <= set(beat["required"])

    data = short_van_claude()
    data["beats"][1].update(shot="close", focus=0, pace="slow", pause="long")
    data["beats"][2].update(shot="medium", focus=7, pace="hurry", pause=None)
    bp = Blueprint.from_dict({**data, "lesson_kind": "folklore", "backdrop_top": "#000000",
                              "backdrop_bottom": "#000000", "items": [], "format": "folklore",
                              "shorts": True, "source": "claude"})
    validate(bp)
    assert bp.beats[2].focus is None and bp.beats[2].pace is None   # onzin wordt standaard

    scenes = to_scenes(bp)
    assert scenes[1].visual["shot"] == {"size": "close", "focus": 0}
    assert scenes[1].pace < 1.0
    assert scenes[1].pause_after > scenes[0].pause_after
    assert scenes[2].visual["shot"]["size"] == "medium"   # focus valt terug op het grootste figuur


def test_claude_beschrijft_beelden_en_de_controle_leest_mee(story_cfg):
    from ytauto.safety import check_blueprint
    from ytauto.scripting.blueprint import Blueprint, to_scenes, validate

    schema = claude_writer.story_schema()
    assert "illustration" in schema["properties"]["scenes"]["items"]["required"]
    assert "picture" in schema["properties"]["beats"]["items"]["required"]

    data = short_van_claude()
    data["scenes"][0]["illustration"] = "a boat builder on a jetty at dusk"
    data["beats"][2]["picture"] = "a bronze bell glowing under black water"
    bp = Blueprint.from_dict({**data, "lesson_kind": "norse", "backdrop_top": "#000000",
                              "backdrop_bottom": "#000000", "items": [], "format": "folklore",
                              "shorts": True, "source": "claude"})
    validate(bp)
    beelden = [s.visual.get("picture") for s in to_scenes(bp)]
    assert beelden[:3] == ["a boat builder on a jetty at dusk"] * 2 + ["a bronze bell glowing under black water"]
    assert beelden[3] == beelden[2]          # zelfde plek: het beeld blijft staan

    bp.beats[3].picture = "Elsa from Disney on the ice"
    assert not check_blueprint(story_cfg, bp).ok


def test_een_short_wordt_geupload_zonder_thumbnail(monkeypatch, story_cfg, tmp_path):
    """Shorts gaan ook online; een eigen thumbnail kan daar niet."""
    from ytauto import pipeline
    from ytauto.db import Store
    from ytauto.youtube import upload

    _nep_claude(monkeypatch, short_van_claude(), {})
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    monkeypatch.setattr(pipeline, "Store", lambda: Store(tmp_path / "db.sqlite"))
    monkeypatch.setattr(pipeline, "make_video", lambda cfg, ep, progress=None: ep)
    monkeypatch.setattr(pipeline, "probe_duration", lambda path: 70.0)
    monkeypatch.setattr(pipeline.Episode, "has_video", property(lambda self: True))
    geupload = []
    monkeypatch.setattr(upload, "upload_video",
                        lambda cfg, bp, video, thumb, publish_at=None: geupload.append((bp, thumb)) or "vid123")
    story_cfg.secrets.anthropic_api_key = "test-sleutel"

    uitkomst = pipeline.run_short(story_cfg)
    assert uitkomst["status"] == "published" and uitkomst["video_id"] == "vid123"
    bp, thumb = geupload[0]
    assert bp.shorts and thumb is None
    assert "#shorts" in bp.description.lower()


def test_short_wacht_op_de_weeklimiet(monkeypatch, story_cfg, tmp_path):
    from ytauto import pipeline
    from ytauto.db import Store, connect

    # Net een Short online: de volgende Short wacht, en schrijft dus nog niets.
    store = Store(tmp_path / "db.sqlite")
    store.mark_planned("k", "norse", "t", "T")
    store.mark_uploaded("k", "vid")
    with connect(store.db_path) as conn:
        conn.execute("UPDATE episodes SET shorts = 1 WHERE key = 'k'")
    monkeypatch.setattr(pipeline, "Store", lambda: store)
    monkeypatch.setattr(pipeline, "make_short",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("niet schrijven")))
    story_cfg.raw["publish"]["min_hours_between"] = 4

    assert pipeline.run_short(story_cfg)["status"] == "skipped"


# ---------------------------------------------------------------------------
#  Aandacht: koude opening, titels en wat al gemaakt is
# ---------------------------------------------------------------------------


def test_een_lang_verhaal_mag_met_een_koude_opening_beginnen(story_cfg):
    prompt = claude_writer.build_story_prompt(story_cfg)
    assert "koude opening" in prompt and "twee tot vier `hook`-beats" in prompt
    beats = claude_writer.story_schema()["properties"]["beats"]["items"]
    assert "hook" in beats["properties"]["mode"]["enum"]

    bp = validate(Blueprint.from_dict({
        "idea": "The Dream Under the Pagoda Tree", "title": "He Lived Twenty Years in One Afternoon",
        "description": "", "tags": [], "lesson_kind": "chinese", "format": "folklore",
        "backdrop_top": "#0B1026", "backdrop_bottom": "#2A2B52", "items": [],
        "scenes": [{"setting": "coast", "time": "night"}],
        "beats": [
            {"mode": "hook", "narration": "One afternoon, a man fell asleep under an old tree.", "scene": 0},
            {"mode": "hook", "narration": "When he woke, twenty years had passed in his dream.", "scene": 0},
            {"mode": "title", "narration": "The Dream Under the Pagoda Tree.", "scene": 0,
             "title": "The Dream Under the Pagoda Tree", "subtitle": "A tale from Tang China"},
            {"mode": "tell", "narration": "His friends were still washing their feet.", "scene": 0},
            {"mode": "close", "narration": "He never drank again.", "scene": 0},
            {"mode": "source", "narration": "Written down by Li Gongzuo.", "scene": 0},
        ],
    }))
    scenes = to_scenes(bp, seed=1)
    assert [s.id.split("-")[1] for s in scenes[:3]] == ["hook", "hook", "title"]
    # De titelkaart toont de naam van het verhaal, niet de YouTube-titel.
    assert scenes[2].visual["title"]["text"] == "The Dream Under the Pagoda Tree"


def test_een_short_opent_kort_en_zonder_jaartal(story_cfg):
    prompt = claude_writer.build_short_prompt(story_cfg)
    assert "hooguit twaalf woorden" in prompt and "niet met een jaartal" in prompt
    assert "110 tot 140 woorden" in prompt


def test_de_schrijver_ziet_de_nieuwste_afleveringen_met_hun_verhaal():
    from ytauto.pipeline import already_made

    class NepStore:
        def all_episodes(self):           # nieuwste eerst, zoals de database
            return [{"title": "He Lived Twenty Years in One Afternoon",
                     "idea": "The Dream Under the Pagoda Tree"},
                    {"title": "The Bell of Atri", "idea": None}]

    gemaakt = already_made(NepStore())
    assert gemaakt == ["He Lived Twenty Years in One Afternoon (The Dream Under the Pagoda Tree)",
                       "The Bell of Atri"]

    # Bij een lange lijst vallen de oudste weg, niet de nieuwste.
    prompt = claude_writer.build_user_prompt([f"verhaal {i}" for i in range(100)])
    assert "- verhaal 0\n" in prompt and "verhaal 99" not in prompt


def test_een_short_stopt_op_de_clou_en_noemt_de_herkomst_vooraan(story_cfg):
    prompt = claude_writer.build_short_prompt(story_cfg)
    assert "na de clou komt niets meer" in prompt
    assert "tweede of derde beat" in prompt and "waar het verhaal vandaan komt" in prompt
    assert "precies één `source`" not in prompt
    # Een lang verhaal houdt zijn moraal en bronvermelding.
    lang = claude_writer.story_schema()["properties"]["beats"]["items"]["properties"]["mode"]["enum"]
    assert "moral" in lang and "source" in lang


def test_de_beschrijving_eindigt_met_een_vraag_aan_de_kijker(story_cfg):
    for prompt in (claude_writer.build_story_prompt(story_cfg),
                   claude_writer.build_short_prompt(story_cfg)):
        assert "Sluit de beschrijving af met één korte vraag aan de kijker" in prompt
        assert "like and subscribe" in prompt


def test_de_opdracht_zet_het_verhaal_voorop(story_cfg):
    """Het verhaal gaat boven de techniek: eerst vertellen, dan pas beelden."""
    lang = claude_writer.build_story_prompt(story_cfg)
    kort = claude_writer.build_short_prompt(story_cfg)
    for prompt in (lang, kort):
        assert "# Het verhaal gaat voor" in prompt and "# Werkwijze" in prompt
        assert "Steeds meer op het spel" in prompt and "Een slot dat landt" in prompt
        # Eerst het verhaal, dan pas de onderdelen.
        assert prompt.index("# Het verhaal gaat voor") < prompt.index("# Werkwijze")
    assert lang.index("# Werkwijze") < lang.index("# Wat je oplevert")
    assert kort.index("# Werkwijze") < kort.index("# Wat een goede Short is")
    assert "Vooruitwijzen" in lang

    # Een Short verklapt zijn clou niet in de haak of de titel.
    kort = " ".join(kort.split())
    assert "Verklap de clou dus nergens vooraf" in kort
    assert "verklapt hem niet" in kort


def test_de_keuze_vraagt_om_een_verhaal_met_iets_op_het_spel():
    from ytauto.scripting.genres import ATTENTION, FACTS

    assert "iets riskeert" in ATTENTION
    assert "een reeks momenten" in ATTENTION
    # Ook een feit krijgt mensen, maar geen verzonnen.
    assert "Laat er mensen in voorkomen" in FACTS
    assert "verzin geen personage" in FACTS


def test_een_feit_wordt_anders_gekozen_dan_een_verhaal(monkeypatch, story_cfg):
    """Een feit hoeft niemand iets te laten riskeren: het moet de kijker raken.

    Zo liep "Every Window Is Named After a Viking Wind-Eye" veruit het best.
    """
    feit = claude_writer.build_user_prompt([], story=True, genre="facts")
    verhaal = claude_writer.build_user_prompt([], story=True, genre="folklore")
    assert "uit zijn eigen dag" in feit and "iets riskeert" not in feit
    assert "iets riskeert" in verhaal and "uit zijn eigen dag" not in verhaal

    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    claude_writer.write_short(story_cfg, genre="facts")
    assert "uit zijn eigen dag" in gebruikt["messages"][0]["content"]
    assert "Every Window Is Named After a Viking Wind-Eye" in gebruikt["system"]
    # Wat werkte, maar niet elke keer hetzelfde: in de proef kozen twee
    # feitjes los van elkaar allebei de Vikingen.
    assert "niet steeds de Vikingen" in " ".join(gebruikt["system"].split())


def test_een_short_titel_noemt_een_tegenstelling_niet_alleen_het_onderwerp(story_cfg):
    prompt = " ".join(claude_writer.build_short_prompt(story_cfg).split())
    assert "titels met een tegenstelling of een verrassende bewering" in prompt
    assert "The City That Tried to Cure Dancing With Music" in prompt


# ---------------------------------------------------------------------------
#  Lange video's: gevonden worden via zoeken
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("genre", ["folklore", "mystery"])
def test_een_lange_video_begint_zijn_titel_met_de_naam_waarop_mensen_zoeken(story_cfg, genre):
    """Vijf lange video's met een haak als titel ("He Cheated Death by Turning
    the Bed Around") kregen samen vijf weergaven: niemand zoekt op een haak."""
    lang = " ".join(claude_writer.build_system_prompt(story_cfg, genre).split())
    assert "eerst de naam waaronder mensen dit kennen of zoeken" in lang
    assert "Koschei the Deathless: The Prisoner Who Begged for Water" in lang
    assert "niet de naam van het verhaal" not in lang
    assert "hooguit 70 tekens" in lang
    # Een Short houdt zijn haak: die komt voorbij in de feed, niemand zoekt hem.
    kort = " ".join(claude_writer.build_short_prompt(story_cfg).split())
    assert "liever de kern die nieuwsgierig maakt dan de naam van het verhaal" in kort
    assert "eerst de naam waaronder mensen" not in kort


def test_een_lange_video_kiest_wat_mensen_zoeken_en_kent_de_datum(monkeypatch, story_cfg):
    from datetime import date

    lang = claude_writer.build_user_prompt([], story=True, genre="folklore", lang=True,
                                           vandaag=date(2026, 12, 15))
    assert "waar mensen naar zoeken" in lang and "winter- en midwinterfolklore" in lang
    assert "Vandaag is het 15-12-2026" in lang
    assert "weinig mensen kennen" not in lang
    kort = claude_writer.build_user_prompt([], story=True, genre="folklore")
    assert "weinig mensen kennen" in kort
    assert "waar mensen naar zoeken" not in kort and "Vandaag is het" not in kort

    class Klaar(Exception):
        pass

    gevraagd: list[str] = []

    def vang(cfg, system, user, schema):
        gevraagd.append(user)
        raise Klaar

    monkeypatch.setattr(claude_writer, "_ask", vang)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    with pytest.raises(Klaar):
        claude_writer.write_blueprint(story_cfg, genre="mystery")
    with pytest.raises(Klaar):
        claude_writer.write_short(story_cfg, genre="mystery")
    video, short = gevraagd
    assert "waar mensen naar zoeken" in video and "Vandaag is het" in video
    assert "waar mensen naar zoeken" not in short and "Vandaag is het" not in short


# ---------------------------------------------------------------------------
#  De proef met korte Shorts
# ---------------------------------------------------------------------------


def test_de_korte_short_krijgt_de_korte_opdracht_en_onthoudt_dat(monkeypatch, story_cfg):
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    kort: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), kort)
    bp = claude_writer.write_short(story_cfg, genre="facts", variant="kort")
    assert bp.variant == "kort"
    assert "70 tot 85 woorden" in kort["system"]
    # Als laatste, zodat de korte lengte voorgaat op wat de soort zegt.
    assert kort["system"].index("Soort: wist je dat") < kort["system"].index("korte versie")
    assert kort["system"].index("# Lengte") < kort["system"].index("korte versie")

    gewoon: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gewoon)
    bp = claude_writer.write_short(story_cfg, variant="gewoon")
    assert bp.variant == "gewoon" and "korte versie" not in gewoon["system"]
    # De helft gaat mee in de boekhouding (raw_json).
    assert Blueprint.from_dict(json.loads(bp.to_json())).variant == "gewoon"

    zonder: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), zonder)
    assert claude_writer.write_short(story_cfg).variant == ""


def test_de_proef_gaat_om_en_om_per_plek_en_elke_dag_andersom(story_cfg):
    from datetime import datetime, timezone

    from ytauto.pipeline import short_variant

    story_cfg.raw.setdefault("shorts", {})["proef_kort"] = {"aan": True}
    # Alleen de proef met korte Shorts; de stijlproef staat hier los van.
    story_cfg.raw["shorts"]["proef_stijl"] = {"aan": False}

    def plek(dag, uur):
        return datetime(2026, 12, dag, uur, 0, tzinfo=timezone.utc)

    reeks = [short_variant(story_cfg, plek(dag, uur)) for dag in (15, 16, 17, 18)
             for uur in (7, 18)]
    assert set(reeks) == {"kort", "gewoon"}
    assert reeks.count("kort") == reeks.count("gewoon") == 4
    ochtenden, avonden = reeks[0::2], reeks[1::2]
    assert ochtenden.count("kort") == avonden.count("kort") == 2
    assert all(a != b for a, b in zip(ochtenden, avonden))

    story_cfg.raw["shorts"]["proef_kort"]["aan"] = False
    assert short_variant(story_cfg, plek(15, 7)) == ""


def test_make_short_kiest_de_helft_bij_de_plek(monkeypatch, story_cfg, tmp_path):
    from datetime import datetime, timezone

    from ytauto import pipeline
    from ytauto.db import Store

    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    story_cfg.raw.setdefault("shorts", {})["proef_kort"] = {"aan": True}

    for uur in (7, 18):
        plek = datetime(2026, 12, 15, uur, 0, tzinfo=timezone.utc)
        verwacht = pipeline.short_variant(story_cfg, plek)
        store = Store(tmp_path / f"db-{uur}.sqlite")
        _, episode = pipeline.make_short(story_cfg, store=store, moment=plek)
        assert episode.blueprint.variant == verwacht
        assert ("korte versie" in gebruikt["system"]) == (verwacht == "kort")
        opgeslagen = json.loads(store.all_episodes()[0]["raw_json"])
        assert opgeslagen["variant"] == verwacht


# ---------------------------------------------------------------------------
#  De stijlproef: een raadsel als bewegende cartoon
# ---------------------------------------------------------------------------


def test_de_cartoon_short_krijgt_het_raadsel_en_onthoudt_dat(monkeypatch, story_cfg):
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    bp = claude_writer.write_short(story_cfg, genre="facts", variant="cartoon")
    assert bp.variant == "cartoon"
    opdracht = gebruikt["system"]
    assert "een raadsel, getekend als cartoon" in opdracht
    assert "korte versie" not in opdracht
    # Als laatste, zodat het raadsel voorgaat op de haak, lengte en titel.
    for eerder in ("Soort: wist je dat", "# Lengte", "# Titel en beschrijving"):
        assert opdracht.index(eerder) < opdracht.index("een raadsel, getekend als cartoon")
    assert Blueprint.from_dict(json.loads(bp.to_json())).variant == "cartoon"


def test_het_rooster_van_de_stijlproef(story_cfg):
    from datetime import datetime, timezone

    from ytauto.pipeline import short_variant

    shorts = story_cfg.raw.setdefault("shorts", {})
    shorts["proef_kort"] = {"aan": True}
    shorts["proef_stijl"] = {"aan": True, "max": 8}

    def plek(dag, uur):
        return datetime(2026, 12, dag, uur, 0, tzinfo=timezone.utc)

    dagen = range(16, 24)
    reeks = [short_variant(story_cfg, plek(dag, uur)) for dag in dagen for uur in (7, 18)]
    ochtenden, avonden = reeks[0::2], reeks[1::2]
    # Elke dag precies één cartoon, om en om 's ochtends en 's avonds.
    assert all((a == "cartoon") != (b == "cartoon") for a, b in zip(ochtenden, avonden))
    assert ochtenden.count("cartoon") == avonden.count("cartoon") == 4
    # Kort en gewoon lopen door, allebei even vaak op beide tijden.
    for soort in ("kort", "gewoon"):
        assert ochtenden.count(soort) == avonden.count(soort) == 2

    # Zijn er genoeg cartoons gemaakt, dan weer alleen kort en gewoon.
    na = [short_variant(story_cfg, plek(dag, uur), cartoons=8) for dag in dagen for uur in (7, 18)]
    assert "cartoon" not in na and na.count("kort") == na.count("gewoon")
    # Zonder de proef met korte Shorts is de rest gewoon.
    shorts["proef_kort"]["aan"] = False
    zonder_kort = [short_variant(story_cfg, plek(dag, uur)) for dag in dagen for uur in (7, 18)]
    assert set(zonder_kort) == {"cartoon", "gewoon"}
    shorts["proef_stijl"]["aan"] = False
    assert short_variant(story_cfg, plek(16, 7)) == ""


def test_de_cartoon_config(story_cfg):
    from ytauto.pipeline import CARTOON, cartoon_config, shorts_config

    staand = shorts_config(story_cfg)
    cartoon = cartoon_config(staand)
    assert cartoon.raw["illustrations"]["style"] == CARTOON["style"]
    assert cartoon.raw["illustrations"]["model"] == staand.raw["illustrations"]["model"]
    assert cartoon.video["all_clips"] and cartoon.video["opening_clip"]
    assert not cartoon.video["grain"]
    assert cartoon.video["caption_words"] == 2
    assert cartoon.video["caption_size"] > staand.video.get("caption_size", 0.074)
    assert cartoon.raw["clips"]["prompt"] == CARTOON["clip_prompt"]
    assert cartoon.raw["clips"]["max_seconds_per_short"] * 0.094 < 5
    # De gewone Short-config blijft zoals hij was.
    assert not staand.video.get("all_clips")
    # make_video past shorts_config nog een keer toe: dat verandert niets.
    nog_eens = shorts_config(cartoon)
    for sleutel in ("caption_chars", "caption_words", "caption_size", "caption_y",
                    "grain", "motion", "opening_clip", "all_clips"):
        assert nog_eens.video[sleutel] == cartoon.video[sleutel], sleutel
    assert nog_eens.video["caption_chars"] == CARTOON["caption_chars"]
    # Wat in channel.yaml onder proef_stijl staat, gaat voor.
    staand.raw["shorts"]["proef_stijl"] = {"aan": True, "max_clip_seconds": 20,
                                           "caption_words": 1}
    eigen = cartoon_config(staand)
    assert eigen.raw["clips"]["max_seconds_per_short"] == 20
    assert eigen.video["caption_words"] == 1


def test_de_proef_kan_met_de_hand_een_cartoon_maken(monkeypatch, story_cfg, tmp_path):
    from datetime import datetime, timezone

    from ytauto import pipeline
    from ytauto.db import Store

    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    monkeypatch.setenv("YTAUTO_VARIANT", "cartoon")
    # Los van de echte config: zonder stijlproef geeft het rooster geen cartoon.
    story_cfg.raw.setdefault("shorts", {})["proef_stijl"] = {"aan": False}

    store = Store(tmp_path / "db.sqlite")
    plek = datetime(2026, 12, 16, 7, 0, tzinfo=timezone.utc)
    staand, episode = pipeline.make_short(story_cfg, store=store, moment=plek)
    assert episode.blueprint.variant == "cartoon"
    assert "een raadsel, getekend als cartoon" in gebruikt["system"]
    # De Short wordt als cartoon gerenderd en telt mee voor het maximum.
    assert staand.video["all_clips"]
    assert pipeline.cartoons_made(store) == 1

    # "automatisch" uit het formulier betekent: volgens het rooster.
    monkeypatch.setenv("YTAUTO_VARIANT", "automatisch")
    staand, episode = pipeline.make_short(story_cfg, store=store, moment=plek)
    assert episode.blueprint.variant == pipeline.short_variant(story_cfg, plek, cartoons=1)
    assert not staand.video.get("all_clips")


def test_het_maximum_aan_cartoons_wordt_bewaakt(monkeypatch, story_cfg, tmp_path):
    from datetime import datetime, timezone

    from ytauto import pipeline
    from ytauto.db import Store

    _nep_claude(monkeypatch, short_van_claude(), {})
    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(pipeline, "set_current", lambda key: None)
    monkeypatch.setattr(pipeline, "resolve_script_provider", lambda cfg: "claude")
    monkeypatch.delenv("YTAUTO_VARIANT", raising=False)
    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    shorts = story_cfg.raw.setdefault("shorts", {})
    shorts["proef_kort"] = {"aan": True}
    shorts["proef_stijl"] = {"aan": True, "max": 2}

    store = Store(tmp_path / "db.sqlite")
    gemaakt = []
    for dag in range(16, 20):
        for uur in (7, 18):
            plek = datetime(2026, 12, dag, uur, 0, tzinfo=timezone.utc)
            _, episode = pipeline.make_short(story_cfg, store=store, moment=plek)
            gemaakt.append(episode.blueprint.variant)
    assert gemaakt.count("cartoon") == 2
    assert pipeline.cartoons_made(store) == 2


# ---------------------------------------------------------------------------
#  Proefvormen voor Shorts (vanaf 15-12-2026)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("vorm, kenmerk", [
    ("jij-kiest", "You are"),
    ("quiz", "Pick one."),
    ("top3", "Three."),
    ("mythe", "myth"),
])
def test_elke_proefvorm_komt_als_laatste_in_de_opdracht(monkeypatch, story_cfg, vorm, kenmerk):
    from ytauto.pipeline import VARIANT_NAMEN

    story_cfg.secrets.anthropic_api_key = "test-sleutel"
    gebruikt: dict = {}
    _nep_claude(monkeypatch, short_van_claude(), gebruikt)
    bp = claude_writer.write_short(story_cfg, genre="facts", variant=vorm)
    assert bp.variant == vorm and vorm in claude_writer.VARIANTEN and vorm in VARIANT_NAMEN
    opdracht = gebruikt["system"]
    vormtekst = claude_writer.VORMEN[vorm]
    assert kenmerk in vormtekst and opdracht.endswith(vormtekst)
    assert "een raadsel, getekend als cartoon" not in opdracht
