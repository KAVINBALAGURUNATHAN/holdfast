"""Duplicate-contract detection: same text uploaded twice is refused (409) unless allow_duplicate=true."""
import pytest

from app.agents import document_agent
from app.services.fingerprint import content_hash, normalize_text
from tests.conftest import BACKEND

SAMPLE = (BACKEND / "samples" / "sample_contract.txt").read_text(encoding="utf-8")


def _upload(client, text: str, name: str = "contract.txt", **data):
    return client.post("/api/contracts/upload", files={"file": (name, text.encode("utf-8"), "text/plain")}, data=data)


@pytest.fixture
def agent_calls(monkeypatch):
    calls = []
    real = document_agent.run

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(document_agent, "run", counting)
    return calls


def test_normaliser_ignores_case_whitespace_and_compatibility_forms():
    assert normalize_text("  Hello\r\n\tWORLD  ") == "hello world"
    assert content_hash("Ｆｅｅ：  Rs. 500") == content_hash("fee: rs. 500")
    assert content_hash("Milestone 1") != content_hash("Milestone 2")


def test_same_file_twice_returns_409_without_running_the_agent(client, agent_calls):
    first = _upload(client, SAMPLE)
    assert first.status_code == 200, first.text
    assert len(agent_calls) == 1

    second = _upload(client, SAMPLE, name="again.txt")
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "duplicate_contract"
    assert detail["message"].startswith("This contract was already uploaded on ")
    existing = detail["existing"]
    assert existing["id"] == first.json()["id"]
    assert existing["title"] == first.json()["title"]
    assert existing["status"] == "draft" and existing["created_at"]
    assert len(agent_calls) == 1  # no second extraction (no Gemini call)
    assert len(client.get("/api/contracts").json()) == 1


def test_whitespace_and_case_only_differences_are_still_duplicates(client):
    assert _upload(client, SAMPLE).status_code == 200
    variant = "\n\n  " + SAMPLE.upper().replace("\n", "\r\n   ").replace(" ", "  \t") + "   \n"
    r = _upload(client, variant)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "duplicate_contract"


def test_different_contract_is_created(client):
    assert _upload(client, SAMPLE).status_code == 200
    other = SAMPLE.replace("Milestone 1", "Milestone 1 (revised scope)", 1)
    assert other != SAMPLE
    r = _upload(client, other)
    assert r.status_code == 200, r.text
    assert len(client.get("/api/contracts").json()) == 2


def test_allow_duplicate_creates_and_records_audit_event(client):
    first = _upload(client, SAMPLE).json()
    r = _upload(client, SAMPLE, allow_duplicate="true")
    assert r.status_code == 200, r.text
    dup = r.json()
    assert dup["id"] != first["id"]
    events = client.get(f"/api/contracts/{dup['id']}/audit").json()
    marked = [e for e in events if e["action"] == "contract.uploaded_as_duplicate"]
    assert len(marked) == 1
    assert marked[0]["details"]["duplicate_of"] == first["id"]
    assert any(e["action"] == "contract.extracted" for e in events)
    # The original keeps its own trail; no duplicate marker there.
    assert all(e["action"] != "contract.uploaded_as_duplicate"
               for e in client.get(f"/api/contracts/{first['id']}/audit").json())
    # A later plain upload still points at the original (earliest) contract.
    again = _upload(client, SAMPLE)
    assert again.status_code == 409
    assert again.json()["detail"]["existing"]["id"] == first["id"]


def test_content_hash_is_stored_but_never_exposed(client, ctx):
    c = _upload(client, SAMPLE).json()
    assert ctx.store.get_contract(c["id"]).content_hash == content_hash(SAMPLE)
    assert "content_hash" not in c
    assert all("content_hash" not in x for x in client.get("/api/contracts").json())
    assert "content_hash" not in client.get(f"/api/contracts/{c['id']}").json()
    assert content_hash(SAMPLE) not in client.get("/api/contracts").text


def test_store_without_hash_support_skips_detection(client, ctx, monkeypatch):
    monkeypatch.setattr(type(ctx.store), "find_contract_by_hash", lambda self, h: None)
    assert _upload(client, SAMPLE).status_code == 200
    assert _upload(client, SAMPLE).status_code == 200


class _MissingColumnQuery:
    """Fake PostgREST query builder for a database without contracts.content_hash."""

    def __init__(self, log):
        self.log = log
        self.payload = None
        self.filters_hash = False

    def __getattr__(self, name):
        def chain(*args, **kwargs):
            if name in ("insert", "update"):
                self.payload = args[0]
            if name == "eq" and args and args[0] == "content_hash":
                self.filters_hash = True
            return self
        return chain

    def execute(self):
        from postgrest.exceptions import APIError

        if self.filters_hash:
            raise APIError({"code": "42703", "message": "column contracts.content_hash does not exist"})
        if isinstance(self.payload, dict) and "content_hash" in self.payload:
            raise APIError({"code": "PGRST204", "message": "Could not find the 'content_hash' column of 'contracts'"})
        if self.payload is not None:
            self.log.append(("insert", dict(self.payload)))

        class R:
            data = []
        return R()


def test_supabase_store_degrades_when_hash_column_is_missing(caplog):
    from app.models import Contract
    from app.store.supabase_store import SupabaseStore

    log: list = []
    store = SupabaseStore.__new__(SupabaseStore)
    store._hash_column = True
    store._t = lambda name: _MissingColumnQuery(log)

    assert store.find_contract_by_hash("abc") is None  # lookup error -> warning, no crash
    assert store._hash_column is False
    assert "duplicate-contract detection is off" in caplog.text

    store._hash_column = True  # e.g. lookup never ran; the insert path must also fall back
    store.get_contract = lambda cid: None
    store.create_contract(Contract(title="t", content_hash="abc"))
    inserts = [x for x in log if isinstance(x, tuple)]
    assert inserts and "content_hash" not in inserts[-1][1]
    assert store._hash_column is False
