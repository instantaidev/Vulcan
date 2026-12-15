import pytest
from google import genai

from app import config, live
from app.personas import PERSONAS
from app.sources import SOURCES
from conftest import as_persona

FAKE_KEY = "AIza-test-secret-key"


class _FakeTokens:
    def __init__(self, sink):
        self.sink = sink

    def create(self, *, config):
        self.sink["config"] = config
        return type("Tok", (), {"name": "auth_tokens/abc123"})()


@pytest.fixture
def fake_gemini(monkeypatch):
    sink = {}

    class FakeClient:
        def __init__(self, **kwargs):
            sink["client_kwargs"] = kwargs
            self.auth_tokens = _FakeTokens(sink)

    monkeypatch.setattr(config, "GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(genai, "Client", FakeClient)
    return sink


def test_not_configured_is_503_and_status_says_so(client):
    assert client.get("/api/live/status").json()["configured"] is False
    r = client.post("/api/live/token", headers=as_persona("sales-manager"))
    assert r.status_code == 503 and "not configured" in r.json()["detail"]


def test_token_needs_a_persona(client):
    assert client.post("/api/live/token").status_code == 401


def test_token_response_never_contains_the_api_key(client, fake_gemini):
    r = client.post("/api/live/token", headers=as_persona("sales-manager"))
    assert r.status_code == 200 and FAKE_KEY not in r.text
    body = r.json()
    assert body["token"] == "auth_tokens/abc123" and body["model"] == config.GEMINI_LIVE_MODEL
    assert {"expiresAt", "newSessionExpiresAt", "voice", "tools"} <= set(body)
    assert client.get("/api/live/status").json()["configured"] is True
    assert FAKE_KEY not in client.get("/api/live/status").text


def test_token_locks_model_voice_prompt_and_tools(client, fake_gemini, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_VOICE", "Kore")
    monkeypatch.setattr(config, "GEMINI_LIVE_MODEL", "gemini-test-live")
    client.post("/api/live/token", headers=as_persona("production-manager"))

    cfg = fake_gemini["config"]
    assert fake_gemini["client_kwargs"]["api_key"] == FAKE_KEY
    assert fake_gemini["client_kwargs"]["http_options"] == {"api_version": "v1alpha"}
    assert cfg.uses == 1
    assert 0 < (cfg.new_session_expire_time - cfg.expire_time.__class__.now(cfg.expire_time.tzinfo)).total_seconds() <= 60
    assert cfg.lock_additional_fields == []  # lock only what we set; the client keeps session resumption

    c = cfg.live_connect_constraints
    assert c.model == "gemini-test-live"
    assert [m.value for m in c.config.response_modalities] == ["AUDIO"]
    assert c.config.speech_config.voice_config.prebuilt_voice_config.voice_name == "Kore"
    assert c.config.input_audio_transcription is not None and c.config.output_audio_transcription is not None
    assert "Production Manager" in c.config.system_instruction
    assert c.config.session_resumption is None  # must stay client-controlled
    names = [f.name for f in c.config.tools[0].function_declarations]
    assert names == PERSONAS["production-manager"].tools


def test_each_persona_only_gets_its_own_query_tool():
    query_tools = {"query_orders", "query_billing", "query_production_orders", "query_sales_plan"}
    for persona in PERSONAS.values():
        names = {d["name"] for d in live.tool_declarations(persona)}
        assert names & query_tools == {persona.query_tool}
        assert {"navigate_to", "get_screen_state", "get_kpi", "get_record"} <= names


def test_tool_enums_are_persona_scoped():
    by_name = lambda p, n: next(d for d in live.tool_declarations(PERSONAS[p]) if d["name"] == n)["parameters_json_schema"]
    nav = by_name("production-manager", "navigate_to")["properties"]["view"]["enum"]
    assert nav == ["production-overview", "production-orders"] and "revenue-overview" not in nav
    assert "overdueOrders" in by_name("production-manager", "get_kpi")["properties"]["name"]["enum"]
    assert "overdueOrders" not in by_name("sales-manager", "get_kpi")["properties"]["name"]["enum"]
    assert "plant" in by_name("production-manager", "apply_filter")["properties"]["field"]["enum"]
    assert by_name("finance-controller", "open_record")["properties"]["type"]["enum"] == ["billing-document"]


def test_query_tool_declares_the_100_row_cap():
    q = next(d for d in live.tool_declarations(PERSONAS["sales-manager"]) if d["name"] == "query_orders")
    assert q["parameters_json_schema"]["properties"]["top"]["maximum"] == live.ROW_CAP_FOR_MODEL == 100


def test_system_instruction_contains_no_business_data():
    """On-demand context: data must only ever arrive through tool responses."""
    for persona in PERSONAS.values():
        text = live.system_instruction(persona)
        for source in SOURCES.values():
            for row in source.fetch(50):
                assert str(row[source.KEY_FIELD]) not in text
        assert persona.scope_label in text and persona.query_tool in text
        for view in persona.active_views:
            assert f"- {view.id}:" in text
        assert not any(f"- {v.id}:" in text for v in persona.views if v.status == "coming-soon")
        other_views = {v.id for p in PERSONAS.values() if p is not persona for v in p.views} - {v.id for v in persona.views}
        assert not any(f"- {v}:" in text for v in other_views)  # the UI map lists only this persona's views


def test_gemini_rejection_is_a_readable_502(client, monkeypatch):
    class Rejected(Exception):
        code, status, message = 400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."

    class Client:
        def __init__(self, **_):
            self.auth_tokens = type("T", (), {"create": staticmethod(lambda **_: (_ for _ in ()).throw(Rejected()))})()

    monkeypatch.setattr(config, "GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(genai, "Client", Client)
    r = client.post("/api/live/token", headers=as_persona("sales-manager"))
    assert r.status_code == 502
    assert r.json()["detail"] == "Gemini rejected the token request (400 INVALID_ARGUMENT): API key not valid. Please pass a valid API key."
    assert FAKE_KEY not in r.text


# ------------------------------------------------------------ the phase 1 off switch
def test_flag_parsing_and_default_is_off(monkeypatch):
    for value, expected in [("true", True), ("TRUE", True), ("1", True), ("yes", True), ("on", True),
                            ("false", False), ("0", False), ("no", False), ("", False), ("nonsense", False)]:
        monkeypatch.setenv("FLAG_X", value)
        assert config._flag("FLAG_X") is expected, value
    monkeypatch.delenv("FLAG_X", raising=False)
    assert config._flag("FLAG_X") is False  # unset = off


def test_switched_off_hides_everything(client, monkeypatch):
    monkeypatch.setattr(config, "ASSISTANT_ENABLED", False)
    monkeypatch.setattr(config, "GEMINI_API_KEY", FAKE_KEY)
    r = client.get("/api/live/status")
    assert r.json() == {"enabled": False}  # reveals nothing about Gemini, model or voice
    assert FAKE_KEY not in r.text
    t = client.post("/api/live/token", headers=as_persona("sales-manager"))
    assert t.status_code == 404 and "switched off" in t.json()["detail"]


def test_switched_on_reports_configuration(client, monkeypatch):
    monkeypatch.setattr(config, "ASSISTANT_ENABLED", True)
    assert client.get("/api/live/status").json()["enabled"] is True
