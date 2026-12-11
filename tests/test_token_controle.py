"""Het YouTube-token controleren zonder iets te maken: kanaal en rechten."""

from pathlib import Path

import yaml

from ytauto import cli
from ytauto.config import load_config
from ytauto.youtube import upload

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish.yml"
OUD = {"https://www.googleapis.com/auth/youtube.upload",
       "https://www.googleapis.com/auth/youtube.readonly"}


def _cfg():
    cfg = load_config()
    cfg.secrets.youtube_client_id = "id"
    cfg.secrets.youtube_client_secret = "geheim"
    cfg.secrets.youtube_refresh_token = "token"
    return cfg


class NepYouTube:
    def channels(self):
        return self

    def list(self, part, mine):
        return self

    def execute(self):
        return {"items": [{"snippet": {"title": "Lantern & Thorn"}}]}


def test_de_controle_noemt_wat_het_token_mag_en_wat_ontbreekt(monkeypatch):
    monkeypatch.setattr(upload, "build_client", lambda cfg: NepYouTube())
    monkeypatch.setattr(upload, "token_scopes", lambda cfg: OUD)
    info = upload.check_credentials(_cfg())
    assert info["ok"] and info["channel"] == "Lantern & Thorn"
    assert info["rights"] == ["uploaden", "cijfers lezen"]
    assert info["missing"] == ["afspeellijsten beheren", "kijkduur lezen"]


def test_een_nieuw_token_mag_alles(monkeypatch):
    monkeypatch.setattr(upload, "build_client", lambda cfg: NepYouTube())
    monkeypatch.setattr(upload, "token_scopes", lambda cfg: set(upload.RIGHTS))
    info = upload.check_credentials(_cfg())
    assert info["missing"] == [] and len(info["rights"]) == 4


def test_zonder_rechtenoverzicht_werkt_de_controle_gewoon(monkeypatch):
    def kapot(cfg):
        raise RuntimeError("tokeninfo onbereikbaar")

    monkeypatch.setattr(upload, "build_client", lambda cfg: NepYouTube())
    monkeypatch.setattr(upload, "token_scopes", kapot)
    info = upload.check_credentials(_cfg())
    assert info == {"ok": True, "channel": "Lantern & Thorn"}


def test_de_rechten_komen_van_google_zelf(monkeypatch):
    import requests

    class NepLogin:
        token = None

        def refresh(self, request):
            self.token = "vers-toegangstoken"

    gevraagd = {}

    class Antwoord:
        def raise_for_status(self):
            pass

        def json(self):
            return {"scope": " ".join(sorted(OUD))}

    def nep_get(url, params, timeout):
        gevraagd.update(url=url, params=params)
        return Antwoord()

    monkeypatch.setattr(upload, "_credentials", lambda cfg: NepLogin())
    monkeypatch.setattr(requests, "get", nep_get)
    assert upload.token_scopes(_cfg()) == OUD
    assert gevraagd == {"url": "https://oauth2.googleapis.com/tokeninfo",
                        "params": {"access_token": "vers-toegangstoken"}}


def test_check_zegt_wat_er_ontbreekt(monkeypatch, capsys):
    for naam in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.setenv(naam, "x")
    monkeypatch.setattr(upload, "check_credentials", lambda cfg: {
        "ok": True, "channel": "Lantern & Thorn", "rights": ["uploaden", "cijfers lezen"],
        "missing": ["afspeellijsten beheren", "kijkduur lezen"]})

    class Args:
        pass

    assert cli.cmd_check(Args()) == 0
    uit = capsys.readouterr().out
    assert "YouTube-rechten: uploaden, cijfers lezen" in uit
    assert "Ontbreekt     : afspeellijsten beheren, kijkduur lezen" in uit
    assert "get_youtube_token.py" in uit


def test_de_workflow_kan_alleen_controleren():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    invoer = (workflow.get(True) or workflow["on"])["workflow_dispatch"]["inputs"]
    assert "controle" in invoer["soort"]["options"]

    controle = workflow["jobs"]["controle"]
    assert controle["if"] == "needs.plan.outputs.soort == 'controle'"
    assert controle["permissions"] == {"contents": "read"}
    stappen = "\n".join(str(stap.get("run", "")) for stap in controle["steps"])
    assert "ytauto check" in stappen and "ytauto stats" in stappen
    assert "git push" not in stappen and "--publish" not in stappen
    assert "controle" not in workflow["jobs"]["produce"]["if"]
