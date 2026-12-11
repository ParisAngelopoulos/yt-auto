"""Vaste personages en tijd in de beeldopdrachten, en de beeldproef."""

import io
import json

from PIL import Image

from ytauto.config import load_config
from ytauto.render import compare, illustrate
from ytauto.safety import check_blueprint
from ytauto.scripting import claude_writer, genres
from ytauto.scripting.blueprint import (MAX_PICTURE_WORDS, Beat, Blueprint, StoryScene,
                                        picture_prompt, to_scenes, validate)


def _samos(**extra) -> Blueprint:
    return Blueprint(
        idea="Polycrates' ring", title="The King Who Couldn't Lose His Ring",
        description="d", tags=[], lesson_kind="greek", backdrop_top="#000000",
        backdrop_bottom="#000000", items=[], format="folklore", shorts=True,
        period="the Greek island of Samos, 6th century BC: linen chitons, sandals, clay lamps",
        cast=[{"name": "Polycrates", "look": "a heavyset man of fifty with a short black beard"},
              {"name": "the fisherman", "look": "a wiry old man in a patched brown tunic"}],
        scenes=[StoryScene(setting="coast", time="dusk",
                           illustration="Polycrates on a palace terrace above the sea")],
        beats=[Beat(mode="hook", narration="He threw away his ring.", scene=0),
               Beat(mode="tell", narration="A fisherman came.", scene=0,
                    picture="The fisherman carries a huge fish to Polycrates"),
               Beat(mode="close", narration="The ring was inside.", scene=0,
                    picture="Polycrates' ring glinting in the belly of the fish")],
        **extra)


def test_een_naam_krijgt_één_keer_het_vaste_uiterlijk_en_de_tijd():
    bp = _samos()
    tekst = picture_prompt(bp, "The fisherman carries a huge fish to Polycrates")
    assert tekst.startswith("The fisherman (a wiry old man in a patched brown tunic) carries")
    assert "Polycrates (a heavyset man of fifty with a short black beard)" in tekst
    assert tekst.endswith("Period: the Greek island of Samos, 6th century BC: "
                          "linen chitons, sandals, clay lamps")
    assert tekst.count("short black beard") == 1


def test_bij_een_bezitsvorm_komt_de_persoon_niet_in_beeld():
    tekst = picture_prompt(_samos(), "Polycrates' ring glinting in the belly of the fish")
    assert "black beard" not in tekst and "Period:" in tekst


def test_een_uiterlijk_dat_er_al_staat_komt_er_niet_dubbel_bij():
    bp = _samos()
    tekst = picture_prompt(bp, "Polycrates, a heavyset man of fifty with a short black beard, waves")
    assert tekst.count("short black beard") == 1


def test_een_te_lange_opdracht_houdt_ruimte_voor_de_stijl():
    bp = _samos()
    lang = "Polycrates " + "and a crowd " * 40
    tekst = picture_prompt(bp, lang)
    assert len(tekst.split()) <= MAX_PICTURE_WORDS or tekst == lang.strip()


def test_zonder_personages_en_tijd_blijft_alles_zoals_het_was():
    bp = _samos(); bp.cast, bp.period = [], ""
    assert picture_prompt(bp, "  a boat at dusk ") == "a boat at dusk"
    assert picture_prompt(bp, None) is None


def test_de_scenes_gebruiken_de_aangevulde_opdrachten():
    bp = validate(_samos())
    beelden = [s.visual.get("picture") for s in to_scenes(bp)]
    assert beelden[0].startswith("Polycrates (a heavyset man")
    assert beelden[1].startswith("The fisherman (a wiry old man")
    assert all("Period: the Greek island of Samos" in b for b in beelden)


def test_oude_scripts_zonder_personages_laden_nog():
    data = json.loads(_samos().to_json())
    for veld in ("period", "cast"):
        data.pop(veld)
    for beat in data["beats"]:
        beat.pop("chapter")
    bp = Blueprint.from_dict(data)
    assert bp.period == "" and bp.cast == [] and bp.beats[0].chapter is None


def test_het_schema_vraagt_tijd_personages_en_alleen_lang_hoofdstukken():
    lang = claude_writer.story_schema()
    kort = claude_writer.story_schema(short=True)
    for schema in (lang, kort):
        assert {"period", "cast"} <= set(schema["required"])
        lid = schema["properties"]["cast"]["items"]
        assert set(lid["required"]) == set(lid["properties"]) == {"name", "look"}
        assert lid["additionalProperties"] is False
    assert "chapter" in lang["properties"]["beats"]["items"]["required"]
    assert "chapter" not in kort["properties"]["beats"]["items"]["properties"]


def test_de_prompts_leggen_personages_en_hoofdstukken_uit(story_cfg):
    lang = claude_writer.build_story_prompt(story_cfg)
    kort = claude_writer.build_short_prompt(story_cfg)
    for prompt in (lang, kort):
        assert "`cast`" in prompt and "`period`" in prompt and "koksmuts" in prompt
        # Geen voorwerpenlijst in de tijd, en geen spullen die verdwijnen in het uiterlijk.
        assert "losse voorwerpen" in prompt
        assert "hetzelfde blijft" in prompt
    assert "`thumbnail_picture`" in lang.split("# Thumbnail")[0]
    assert "# Hoofdstukken" in lang and "# Hoofdstukken" not in kort


def test_de_controle_leest_ook_uiterlijk_tijd_en_hoofdstukken(story_cfg):
    voor = len(check_blueprint(story_cfg, _samos()).issues)    # de proef-Short is te kort
    bp = _samos()
    bp.cast[0]["look"] = "dressed as Elsa from Disney"
    assert len(check_blueprint(story_cfg, bp).issues) > voor
    bp = _samos()
    bp.period = "the Disney castle"
    assert len(check_blueprint(story_cfg, bp).issues) > voor
    bp = _samos()
    bp.beats[0].chapter = "Elsa from Disney"
    assert len(check_blueprint(story_cfg, bp).issues) > voor


def test_elk_model_krijgt_de_velden_die_het_kent():
    schnell = illustrate.request_body("fal-ai/flux/schnell", "p", (1280, 720), 7, 4)
    klein = illustrate.request_body(compare.KLEIN, "p", (1280, 720), 7, 4)
    assert schnell["num_inference_steps"] == 4 and "enable_prompt_expansion" not in schnell
    assert klein["enable_prompt_expansion"] is False and "num_inference_steps" not in klein
    assert klein["image_size"] == {"width": 1280, "height": 720}


def _jpeg(kleur) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (72, 128), kleur).save(buf, "JPEG")
    return buf.getvalue() + b"\0" * 2048


def test_de_beeldproef_zet_dezelfde_opdrachten_naast_elkaar(tmp_path, monkeypatch):
    cfg = load_config()
    cfg.raw["video"].update({"width": 1080, "height": 1920})
    gevraagd = []

    def nep(cfg_, prompt, size, seed, cache_dir, model=None):
        gevraagd.append((model, seed, prompt))
        pad = tmp_path / f"{len(gevraagd)}.jpg"
        pad.write_bytes(_jpeg((40 * len(gevraagd) % 255, 90, 120)))
        return pad

    monkeypatch.setattr(illustrate, "generate", nep)
    bp = validate(_samos())
    uit = compare.compare_models(cfg, bp, ["fal-ai/flux/schnell", compare.KLEIN], seed=5,
                                 cache_dir=tmp_path, out_path=tmp_path / "proef.jpg")
    with Image.open(uit) as vel:
        assert vel.size == (12 + 2 * (360 + 12), 56 + 3 * (640 + 30 + 12))
    # Elk model krijgt dezelfde opdrachten met dezelfde seeds als de video.
    per_model = {m: [(s, p) for mm, s, p in gevraagd if mm == m] for m, _, _ in gevraagd}
    assert per_model["fal-ai/flux/schnell"] == per_model[compare.KLEIN]
    assert [s for s, _ in per_model[compare.KLEIN]] == [5 * 101, 5 * 101 + 1, 5 * 101 + 2]
    assert "beeld 1: Polycrates (a heavyset" in (tmp_path / "proef.txt").read_text()


def test_claude_ziet_ook_de_eerste_zin_van_wat_goed_liep():
    from datetime import datetime, timedelta, timezone

    nu = datetime(2026, 12, 20, tzinfo=timezone.utc)
    rijen = []
    for i, views in enumerate((50, 4000, 900, 12000)):
        rijen.append({"genre": "folklore", "shorts": 1, "views": views,
                      "published_at": (nu - timedelta(days=3)).isoformat(),
                      "title": f"Titel {views}",
                      "raw_json": json.dumps({"beats": [{"narration": f"Eerste zin {views}."}]})})
    tekst = genres.feedback_lines(rijen, "short", now=nu)
    assert 'Titel 12000" (12000 weergaven), begint met: "Eerste zin 12000."' in tekst
    rijen[0]["raw_json"] = "kapot"                      # een kapot script breekt niets
    tekst = genres.feedback_lines(rijen, "short", now=nu)
    assert '"Titel 50" (50 weergaven)' in tekst and "Eerste zin 50" not in tekst


def test_de_beeldproef_zet_het_huidige_model_naast_het_andere():
    assert compare.default_models(compare.KLEIN) == [compare.KLEIN, compare.SCHNELL]
    assert compare.default_models(compare.SCHNELL) == [compare.SCHNELL, compare.KLEIN]


def test_het_kanaal_tekent_met_flux_3_klein():
    cfg = load_config()
    assert illustrate.settings(cfg)["model"] == compare.KLEIN
    # Klein kent geen stappen en herschrijft de opdracht niet zelf.
    body = illustrate.request_body(compare.KLEIN, "p", (720, 1280), 3, 4)
    assert "num_inference_steps" not in body and body["enable_prompt_expansion"] is False
