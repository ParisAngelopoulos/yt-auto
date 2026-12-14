"""ElevenLabs: de betaalde stem, en wat er gebeurt als die niet lukt."""

import base64
import shutil
from pathlib import Path

import pytest
import requests
import yaml

from ytauto import cli, tts
from ytauto.config import load_config
from ytauto.pipeline import shorts_config
from ytauto.tts import elevenlabs, narrate, synthesize, timing

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish.yml"
AUDIO = b"\xff\xfb\x90\x00" + b"\x00" * 1200


def _cfg(model="eleven_v4", sleutel="sk_test"):
    cfg = load_config()
    cfg.raw["tts"] = {**cfg.tts, "provider": "elevenlabs", "voice_id": "stem123",
                      "model_id": model, "stability": 0.6, "similarity_boost": 0.8,
                      "style": 0.2, "speed": 0.94}
    cfg.secrets.elevenlabs_api_key = sleutel
    return cfg


def _letters(tekst: str, stap: float = 0.05) -> dict:
    return {"characters": list(tekst),
            "character_start_times_seconds": [round(i * stap, 3) for i in range(len(tekst))],
            "character_end_times_seconds": [round((i + 1) * stap, 3) for i in range(len(tekst))]}


class Antwoord:
    def __init__(self, status=200, data=None, headers=None, tekst=""):
        self.status_code = status
        self._data = data
        self.headers = headers or {}
        self.text = tekst

    def json(self):
        if self._data is None:
            raise ValueError("geen json")
        return self._data


def _goed(tekst, kosten=None):
    headers = {"character-cost": str(kosten)} if kosten is not None else {}
    return Antwoord(200, {"audio_base64": base64.b64encode(AUDIO).decode(),
                          "alignment": _letters(tekst)}, headers)


@pytest.fixture(autouse=True)
def _geen_wachten(monkeypatch):
    monkeypatch.setattr(elevenlabs.time, "sleep", lambda s: None)
    monkeypatch.setitem(elevenlabs.USAGE, "credits", 0)
    monkeypatch.setitem(elevenlabs.USAGE, "requests", 0)
    monkeypatch.setattr(elevenlabs, "PLAIN_ONLY", set())


# ---------------------------------------------------------------------------
#  Wat er naar ElevenLabs gaat
# ---------------------------------------------------------------------------


def test_multilingual_v2_krijgt_stijl_en_tempo():
    instellingen = elevenlabs.voice_settings(_cfg("eleven_multilingual_v2"))
    assert instellingen == {"stability": 0.6, "similarity_boost": 0.8, "style": 0.2,
                            "use_speaker_boost": True, "speed": 0.94}


def test_v4_kent_alleen_stabiliteit_en_gelijkenis():
    assert elevenlabs.voice_settings(_cfg("eleven_v4")) == {"stability": 0.6,
                                                             "similarity_boost": 0.8}


@pytest.mark.parametrize("gevraagd, verstuurd", [(0.5, 0.7), (1.5, 1.2), (0.9, 0.9)])
def test_tempo_blijft_binnen_wat_elevenlabs_toestaat(gevraagd, verstuurd):
    cfg = _cfg("eleven_multilingual_v2")
    cfg.raw["tts"]["speed"] = gevraagd
    assert elevenlabs.voice_settings(cfg)["speed"] == verstuurd


def test_v4_krijgt_de_taal_en_de_zinnen_eromheen():
    payload = elevenlabs.build_payload(_cfg("eleven_v4"), "Midden.", "Ervoor.", "Erna.")
    assert payload["language_code"] == "en"
    assert payload["previous_text"] == "Ervoor." and payload["next_text"] == "Erna."


def test_multilingual_v2_kent_geen_taalcode():
    payload = elevenlabs.build_payload(_cfg("eleven_multilingual_v2"), "Midden.", "Ervoor.", "")
    assert "language_code" not in payload
    assert payload["previous_text"] == "Ervoor." and "next_text" not in payload


def test_v3_krijgt_geen_context():
    payload = elevenlabs.build_payload(_cfg("eleven_v3"), "Midden.", "Ervoor.", "Erna.")
    assert "previous_text" not in payload and "next_text" not in payload


def test_snelle_modellen_kosten_de_helft():
    assert elevenlabs.credits_per_character("eleven_flash_v2_5") == 0.5
    assert elevenlabs.credits_per_character("eleven_v4") == 1.0
    assert elevenlabs.credits_per_character("eleven_multilingual_v2") == 1.0


# ---------------------------------------------------------------------------
#  Inspreken
# ---------------------------------------------------------------------------


def test_inspreken_schrijft_audio_en_woordtijden(tmp_path, monkeypatch):
    gevraagd = {}

    def post(url, json, headers, params, timeout):
        gevraagd.update(url=url, json=json, headers=headers, params=params)
        return _goed(json["text"], kosten=31)

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    doel = tmp_path / "a.mp3"
    kosten = elevenlabs.speak(_cfg(), "Take me across, he said.", doel, "Ervoor.", "Erna.")

    assert gevraagd["url"] == "https://api.elevenlabs.io/v1/text-to-speech/stem123/with-timestamps"
    assert gevraagd["params"] == {"output_format": "mp3_44100_128"}
    assert gevraagd["headers"]["xi-api-key"] == "sk_test"
    assert gevraagd["json"]["model_id"] == "eleven_v4"
    assert doel.read_bytes() == AUDIO
    assert kosten == 31 and elevenlabs.USAGE == {"credits": 31, "requests": 1}

    gesproken, woorden = timing.load(timing.sidecar(doel))
    assert gesproken == "Take me across, he said."
    assert [w for w, _, _ in woorden] == ["take", "me", "across", "he", "said"]


def test_zonder_kostenkop_wordt_het_verbruik_geschat(tmp_path, monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: _goed(k["json"]["text"]))
    assert elevenlabs.speak(_cfg("eleven_flash_v2_5"), "Tien tekens", tmp_path / "a.mp3") == 6


def test_woordtijden_lopen_van_eerste_tot_laatste_letter():
    woorden = elevenlabs.word_times(_letters('"Take me," he said — 1847.'))
    namen = [w for w, _, _ in woorden]
    assert namen == ["take", "me", "he", "said", "1847"]
    take = woorden[0]
    # Het aanhalingsteken hoort niet bij het woord: 'T' is het tweede teken.
    assert take[1] == pytest.approx(0.05) and take[2] == pytest.approx(0.25)


def test_rare_tijden_geven_geen_woordtijden():
    assert elevenlabs.word_times(None) is None
    assert elevenlabs.word_times({"characters": ["a"], "character_start_times_seconds": [],
                                  "character_end_times_seconds": []}) is None


def test_de_ondertiteling_leest_de_woordtijden_terug(tmp_path, monkeypatch):
    """Het jaartal wordt uitgesproken als woorden, maar de ondertitel houdt
    het getal; de tijden horen toch bij de geschreven woorden."""
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: _goed(k["json"]["text"]))
    monkeypatch.setattr(tts, "audio_duration", lambda pad: 2.0)
    doel = tmp_path / "s" / "a.mp3"
    synthesize(_cfg(), "In 1847, he left.", doel, cache_dir=tmp_path / "c")
    tijden = timing.word_times_for("In 1847, he left.", doel)
    assert [w for w, _, _ in tijden] == ["In", "1847,", "he", "left."]
    assert all(b <= e for _, b, e in tijden)


def test_tegoed_op_zegt_dat_in_gewone_woorden(tmp_path, monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: Antwoord(
        401, {"detail": {"status": "quota_exceeded", "message": "This request exceeds..."}}))
    with pytest.raises(elevenlabs.ElevenLabsError, match="tegoed van deze maand is op"):
        elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")


def test_een_geweigerde_sleutel_stopt_meteen(tmp_path, monkeypatch):
    pogingen = []

    def post(*a, **k):
        pogingen.append(1)
        return Antwoord(401, {"detail": {"status": "invalid_api_key", "message": "nee"}})

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    with pytest.raises(elevenlabs.ElevenLabsError, match="weigert de sleutel"):
        elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")
    assert len(pogingen) == 1


def test_onbekende_instelling_probeert_het_een_keer_eenvoudiger(tmp_path, monkeypatch):
    verstuurd = []

    def post(url, json, headers, params, timeout):
        verstuurd.append(json)
        if len(verstuurd) == 1:
            return Antwoord(422, {"detail": [{"msg": "speed is not allowed"}]})
        return _goed(json["text"])

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    elevenlabs.speak(_cfg("eleven_multilingual_v2"), "Zin.", tmp_path / "a.mp3", "Ervoor.", "")
    assert "speed" in verstuurd[0]["voice_settings"]
    assert verstuurd[1] == {"text": "Zin.", "model_id": "eleven_multilingual_v2",
                            "voice_settings": {"stability": 0.6, "similarity_boost": 0.8}}


def test_een_geweigerde_instelling_staat_een_keer_in_het_logboek(tmp_path, monkeypatch, capsys):
    """Weigert het model de volledige opdracht, dan krijgen de volgende zinnen
    meteen de kale: geen geweigerde poging per zin, en één regel uitleg."""
    verstuurd = []

    def post(url, json, headers, params, timeout):
        verstuurd.append(json)
        if "previous_text" in json:
            return Antwoord(422, {"detail": [{"msg": "previous_text is not allowed"}]})
        return _goed(json["text"])

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    elevenlabs.speak(_cfg(), "Een.", tmp_path / "a.mp3", "Ervoor.", "Twee.")
    elevenlabs.speak(_cfg(), "Twee.", tmp_path / "b.mp3", "Een.", "Drie.")

    assert len(verstuurd) == 3
    assert "previous_text" not in verstuurd[2] and "language_code" not in verstuurd[2]
    uitvoer = capsys.readouterr().out
    assert uitvoer.count("ElevenLabs weigerde een instelling voor eleven_v4") == 1
    assert "previous_text is not allowed" in uitvoer


def test_mislukt_ook_het_kale_verzoek_dan_wordt_niets_onthouden(tmp_path, monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: Antwoord(
        400, {"detail": {"status": "text_too_long", "message": "te lang"}}))
    with pytest.raises(elevenlabs.ElevenLabsError, match="te lang"):
        elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")
    assert elevenlabs.PLAIN_ONLY == set()


def test_drukte_wacht_en_probeert_opnieuw(tmp_path, monkeypatch):
    gewacht = []
    antwoorden = iter([Antwoord(429, {"detail": {"status": "too_many_concurrent_requests"}},
                                headers={"retry-after": "3"}),
                       Antwoord(503, None, tekst="even weg"),
                       _goed("Zin.")])
    monkeypatch.setattr(elevenlabs.time, "sleep", gewacht.append)
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: next(antwoorden))
    elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")
    assert gewacht == [3.0, 2.0]


def test_onbereikbaar_geeft_na_vier_pogingen_op(tmp_path, monkeypatch):
    def post(*a, **k):
        raise requests.ConnectionError("weg")

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    with pytest.raises(elevenlabs.ElevenLabsError, match="4 pogingen"):
        elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")


def test_een_leeg_bestand_telt_niet(tmp_path, monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "post", lambda *a, **k: Antwoord(
        200, {"audio_base64": base64.b64encode(b"kort").decode()}))
    with pytest.raises(elevenlabs.ElevenLabsError, match="leeg"):
        elevenlabs.speak(_cfg(), "Zin.", tmp_path / "a.mp3")


def test_andere_buren_geven_een_andere_cache(tmp_path, monkeypatch):
    verstuurd = []

    def post(url, json, headers, params, timeout):
        verstuurd.append(json)
        return _goed(json["text"])

    monkeypatch.setattr(elevenlabs.requests, "post", post)
    monkeypatch.setattr(tts, "audio_duration", lambda pad: 1.0)
    cfg = _cfg()
    synthesize(cfg, "Zin.", tmp_path / "s" / "a.mp3", cache_dir=tmp_path / "c", context=("Een.", ""))
    synthesize(cfg, "Zin.", tmp_path / "s" / "b.mp3", cache_dir=tmp_path / "c", context=("Een.", ""))
    synthesize(cfg, "Zin.", tmp_path / "s" / "c.mp3", cache_dir=tmp_path / "c", context=("Twee.", ""))
    assert [j.get("previous_text") for j in verstuurd] == ["Een.", "Twee."]


# ---------------------------------------------------------------------------
#  Tegoed
# ---------------------------------------------------------------------------


def test_tegoed_en_vernieuwdatum(monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "get", lambda *a, **k: Antwoord(200, {
        "tier": "creator", "character_count": 21000, "character_limit": 121000,
        "next_character_count_reset_unix": 1798761600}))
    info = elevenlabs.check_credentials(_cfg())
    assert info["ok"] and info["remaining"] == 100000 and info["tier"] == "creator"
    assert info["reset"] == "01-01-2027"


def test_sleutel_zonder_leesrecht_mag_wel_inspreken(monkeypatch):
    monkeypatch.setattr(elevenlabs.requests, "get", lambda *a, **k: Antwoord(
        401, {"detail": {"status": "missing_permissions", "message": "user_read"}}))
    info = elevenlabs.check_credentials(_cfg())
    assert not info["ok"] and info["unknown"]
    assert elevenlabs.preflight(_cfg(), 5000) == (None, None)


def test_te_weinig_tegoed_voor_deze_aflevering(monkeypatch):
    monkeypatch.setattr(elevenlabs, "check_credentials",
                        lambda cfg: {"ok": True, "remaining": 3000, "limit": 30000, "tier": "starter"})
    reden, over = elevenlabs.preflight(_cfg(), 7300)
    assert reden == "nog 3.000 tegoed, deze aflevering vraagt er ongeveer 7.300"
    assert over == 3000
    assert elevenlabs.preflight(_cfg(), 2000) == (None, 3000)


def test_geweigerde_sleutel_houdt_elevenlabs_tegen(monkeypatch):
    monkeypatch.setattr(elevenlabs, "check_credentials",
                        lambda cfg: {"ok": False, "reason": "De sleutel wordt geweigerd."})
    assert elevenlabs.preflight(_cfg(), 100)[0] == "De sleutel wordt geweigerd."


# ---------------------------------------------------------------------------
#  Een hele aflevering: één stem van begin tot eind
# ---------------------------------------------------------------------------


@pytest.fixture
def nepstemmen(monkeypatch):
    """ElevenLabs en Kokoro zonder netwerk of model; houdt bij wie wat zei."""
    gezegd = []

    def eleven(cfg, tekst, pad, previous_text="", next_text=""):
        gezegd.append(("elevenlabs", tekst, previous_text, next_text))
        pad.write_bytes(b"E" * 600)
        elevenlabs.USAGE["credits"] += len(tekst)
        elevenlabs.USAGE["requests"] += 1
        return len(tekst)

    def kokoro(cfg, tekst, pad):
        gezegd.append(("kokoro", tekst))
        pad.write_bytes(b"K" * 600)

    monkeypatch.setattr(elevenlabs, "speak", eleven)
    monkeypatch.setattr(tts.kokoro, "speak", kokoro)
    monkeypatch.setattr(tts.kokoro, "is_installed", lambda: True)
    monkeypatch.setattr(tts, "audio_duration", lambda pad: 1.5)
    monkeypatch.setattr(elevenlabs, "preflight", lambda cfg, nodig: (None, 100000))
    return gezegd


def _regels(tmp_path, n=3):
    return [(f"Sentence number {i}.", tmp_path / "v" / f"{i}.mp3", 1.0) for i in range(n)]


def test_elevenlabs_hoort_de_zinnen_eromheen(tmp_path, nepstemmen):
    log = []
    duren = narrate(_cfg(), _regels(tmp_path), tmp_path / "c", log=log.append)
    assert duren == [1.5, 1.5, 1.5]
    assert [(v, n) for _, _, v, n in nepstemmen] == [
        ("", "Sentence number 1."),
        ("Sentence number 0.", "Sentence number 2."),
        ("Sentence number 1.", "")]
    assert log == ["  stem: ElevenLabs stem123 (eleven_v4), 3 zinnen, 54 tegoed; nog 99.946 over"]


def test_valt_elevenlabs_halverwege_uit_dan_doet_kokoro_alles(tmp_path, nepstemmen, monkeypatch):
    echte = elevenlabs.speak

    def soms(cfg, tekst, pad, previous_text="", next_text=""):
        if "1" in tekst:
            raise elevenlabs.ElevenLabsError("het ElevenLabs-tegoed van deze maand is op")
        return echte(cfg, tekst, pad, previous_text, next_text)

    monkeypatch.setattr(elevenlabs, "speak", soms)
    log = []
    regels = _regels(tmp_path)
    narrate(_cfg(), regels, tmp_path / "c", log=log.append)

    # Alle drie de zinnen opnieuw met Kokoro: geen twee stemmen in één video.
    assert [s for s in nepstemmen if s[0] == "kokoro"] == [("kokoro", t) for t, _, _ in regels]
    assert all(pad.read_bytes() == b"K" * 600 for _, pad, _ in regels)
    assert log == ["  stem: Kokoro (gratis, lokaal) voor de hele aflevering; ElevenLabs niet "
                   "gebruikt: het ElevenLabs-tegoed van deze maand is op"]


def test_te_weinig_tegoed_gaat_meteen_met_kokoro(tmp_path, nepstemmen, monkeypatch):
    monkeypatch.setattr(elevenlabs, "preflight", lambda cfg, nodig: ("nog 10 tegoed", 10))
    narrate(_cfg(), _regels(tmp_path), tmp_path / "c", log=lambda regel: None)
    assert {s[0] for s in nepstemmen} == {"kokoro"}


def test_het_tegoed_wordt_geschat_op_de_uitgesproken_tekst(tmp_path, nepstemmen, monkeypatch):
    gevraagd = []
    monkeypatch.setattr(elevenlabs, "preflight",
                        lambda cfg, nodig: gevraagd.append(nodig) or (None, None))
    narrate(_cfg(), [("In 1847.", tmp_path / "a.mp3", 1.0)], tmp_path / "c", log=lambda r: None)
    # "In eighteen forty-seven." telt, niet "In 1847.".
    assert gevraagd == [len("In eighteen forty-seven.")]


def test_zonder_sleutel_gewoon_de_gratis_stem(tmp_path, nepstemmen):
    log = []
    narrate(_cfg(sleutel=""), _regels(tmp_path, 2), tmp_path / "c", log=log.append)
    assert {s[0] for s in nepstemmen} == {"kokoro"} and log == []


def test_tweede_keer_komt_alles_uit_de_cache(tmp_path, nepstemmen):
    narrate(_cfg(), _regels(tmp_path), tmp_path / "c", log=lambda r: None)
    log = []
    narrate(_cfg(), _regels(tmp_path), tmp_path / "c", log=log.append)
    assert len(nepstemmen) == 3
    assert log == ["  stem: ElevenLabs stem123 (eleven_v4), 3 zinnen, 0 tegoed (3 uit de cache); "
                   "nog 100.000 over"]


# ---------------------------------------------------------------------------
#  Alleen de Shorts, de controle en de stemproef
# ---------------------------------------------------------------------------


def test_shorts_kunnen_een_eigen_stem_hebben():
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "kokoro"
    cfg.raw.setdefault("shorts", {})["tts"] = {"provider": "elevenlabs"}
    kort = shorts_config(cfg)
    assert kort.tts["provider"] == "elevenlabs"
    assert kort.tts["kokoro_voice"] == cfg.tts["kokoro_voice"]
    assert cfg.tts["provider"] == "kokoro"
    assert shorts_config(kort).tts == kort.tts


def test_check_laat_de_stem_van_de_shorts_zien(monkeypatch, capsys):
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "kokoro"
    cfg.raw.setdefault("shorts", {})["tts"] = {"provider": "elevenlabs",
                                               "voice_id": "JBFqnCBsd6RMkjVDRZzb",
                                               "model_id": "eleven_v4"}
    cfg.secrets.elevenlabs_api_key = "sk_test"
    cfg.secrets.anthropic_api_key = ""
    cfg.secrets.youtube_refresh_token = ""
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    monkeypatch.setattr(elevenlabs, "check_credentials", lambda c: {
        "ok": True, "remaining": 100000, "limit": 121000, "tier": "creator", "reset": "01-01-2027"})

    class Args:
        pass

    cli.cmd_check(Args())
    uit = capsys.readouterr().out
    assert "Stem Shorts : ElevenLabs (betaald) — George met eleven_v4" in uit
    assert "er wordt een betaalde dienst gebruikt" in uit
    assert "ElevenLabs tegoed: 100,000 van 121,000 tekens (creator, vernieuwt op 01-01-2027)" in uit


def test_zonder_sleutel_zegt_check_waarom_het_kokoro_blijft():
    cfg = _cfg(sleutel="")
    status = tts.voice_status(cfg)
    assert "ELEVENLABS_API_KEY ontbreekt" in status["reason"]


def test_stemproef_spreekt_elke_stem_in_per_model(tmp_path, monkeypatch, capsys):
    from ytauto import pipeline

    gemaakt = []

    def sample(cfg, zinnen, doel, cache_dir):
        gemaakt.append((cfg.tts["voice_id"], cfg.tts["model_id"], doel.name))
        elevenlabs.USAGE["credits"] += 300
        elevenlabs.USAGE["requests"] += len(zinnen)
        return 12.5

    monkeypatch.setattr(pipeline, "OUT_DIR", tmp_path)
    monkeypatch.setattr(tts, "sample", sample)
    monkeypatch.setattr(elevenlabs, "check_credentials", lambda cfg: {
        "ok": True, "remaining": 118000, "limit": 121000, "tier": "creator"})
    cfg = _cfg()
    assert cli._compare_elevenlabs(cfg, None, ["eleven_v4", "eleven_multilingual_v2"]) == 0

    assert len(gemaakt) == 2 * len(elevenlabs.SUGGESTED)
    assert gemaakt[0] == ("JBFqnCBsd6RMkjVDRZzb", "eleven_v4", "01-george-eleven_v4.mp3")
    assert gemaakt[-1][1] == "eleven_multilingual_v2"
    assert cfg.tts["voice_id"] == "stem123"           # de instellingen zijn teruggezet
    assert "Samen 2.400 tegoed afgeschreven" in capsys.readouterr().out


def test_stemproef_zonder_sleutel_doet_niets(capsys):
    assert cli._compare_elevenlabs(_cfg(sleutel=""), None, []) == 1
    assert "ELEVENLABS_API_KEY ontbreekt" in capsys.readouterr().out


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="geen ffmpeg")
def test_zinnen_achter_elkaar_met_een_adempauze(tmp_path):
    from ytauto.media import duration, run

    delen = []
    for i, lengte in enumerate((1.0, 0.5)):
        pad = tmp_path / f"{i}.mp3"
        run(["-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={lengte}",
             "-c:a", "libmp3lame", str(pad)])
        delen.append(pad)
    tts.join_audio(delen, tmp_path / "samen.mp3", pause=0.35)
    assert duration(tmp_path / "samen.mp3") == pytest.approx(1.0 + 0.5 + 2 * 0.35, abs=0.12)


def test_de_workflow_heeft_een_stemproef_die_alleen_inspreekt():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    invoer = (workflow.get(True) or workflow["on"])["workflow_dispatch"]["inputs"]
    assert "stemproef" in invoer["soort"]["options"]

    proef = workflow["jobs"]["stemproef"]
    assert proef["if"] == "needs.plan.outputs.soort == 'stemproef'"
    assert proef["permissions"] == {"contents": "read"}
    stappen = "\n".join(str(stap.get("run", "")) for stap in proef["steps"])
    assert "ytauto voice --compare --provider elevenlabs" in stappen
    assert "git push" not in stappen and "--publish" not in stappen
    upload = next(s for s in proef["steps"] if "upload-artifact" in str(s.get("uses", "")))
    assert upload["with"]["path"] == "out/stemmen/*.mp3"
    assert "stemproef" not in workflow["jobs"]["produce"]["if"]

    controle = workflow["jobs"]["controle"]
    sleutels = {k for stap in controle["steps"] for k in (stap.get("env") or {})}
    assert "ELEVENLABS_API_KEY" in sleutels
