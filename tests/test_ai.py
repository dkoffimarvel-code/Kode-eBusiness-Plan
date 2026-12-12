"""Assistant IA : appels à Claude simulés (aucune requête réseau)."""
from types import SimpleNamespace

import pytest

from kode_ebpx import ai
from kode_ebpx.document import markup
from kode_ebpx.extensions import db
from kode_ebpx.models import AIMessage, BusinessPlan, Company, Role, User

from .conftest import login
from .test_app import _create_client


class FakeClient:
    """Imite ``anthropic.Anthropic`` : ``client.beta.messages.stream(**kw)`` puis ``get_final_message()``."""

    def __init__(self, text="Réponse.", stop_reason="end_turn"):
        self.text, self.stop_reason, self.calls = text, stop_reason, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.calls.append(kw)
        fake = self

        class _S:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return SimpleNamespace(stop_reason=fake.stop_reason,
                                       content=[SimpleNamespace(type="thinking", thinking=""),
                                                SimpleNamespace(type="text", text=fake.text)])

        return _S()


@pytest.fixture
def fake(app, monkeypatch):
    monkeypatch.delenv("KODE_IA", raising=False)
    client = FakeClient()
    app.config["AI_CLIENT_FACTORY"] = lambda: client
    return client


@pytest.fixture
def bp(admin):
    _create_client(admin)
    return BusinessPlan.query.one()


def test_question_is_answered_and_stored(admin, bp, fake):
    fake.text = "Le chiffre d'affaires de l'an 1 est de **{{=Résultat!C5}}**."
    r = admin.get(f"/bp/{bp.id}/assistant")
    assert r.status_code == 200 and "Analyser les chiffres" in r.get_data(as_text=True)
    r = admin.post(f"/bp/{bp.id}/assistant", data={"question": "Quel est le CA ?"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Quel est le CA ?" in html and "<strong>" in html and "{{=" not in html  # valeur liée résolue
    msgs = AIMessage.query.filter_by(bp_id=bp.id).order_by(AIMessage.id).all()
    assert [(m.role, m.kind) for m in msgs] == [("user", "question"), ("assistant", "question")]

    kw = fake.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in kw["betas"] and "temperature" not in kw
    context = kw["system"][1]
    assert context["cache_control"] == {"type": "ephemeral"} and "Résultat!" in context["text"]
    assert kw["messages"][-1] == {"role": "user", "content": "Quel est le CA ?"}

    # la question suivante emporte l'historique
    admin.post(f"/bp/{bp.id}/assistant", data={"question": "Et en an 2 ?"})
    assert [m["role"] for m in fake.calls[1]["messages"]] == ["user", "assistant", "user"]


def test_analysis_and_add_to_document(admin, bp, fake):
    fake.text = "## Rentabilité\n\nLa marge reste positive.\n\n# Risques\n\n- Cours du marché"
    admin.post(f"/bp/{bp.id}/assistant", data={"action": "analyse"})
    assert fake.calls[0]["output_config"] == {"effort": "high"}
    answer = AIMessage.query.filter_by(bp_id=bp.id, role="assistant").one()
    assert answer.kind == "analyse"

    r = admin.post(f"/bp/{bp.id}/assistant/{answer.id}/document", data={"titre": "8. Avis de l'analyste"},
                   follow_redirects=True)
    assert "ajouté au document" in r.get_data(as_text=True)
    db.session.refresh(bp)
    titles = markup.parse(bp.document_md).headings()
    assert "8. Avis de l'analyste" in titles and "Risques" not in titles  # « # » rétrogradé en « ## »
    annex = [t for t in titles if t.lower().startswith("annexe")]
    if annex:
        assert titles.index("8. Avis de l'analyste") == titles.index(annex[0]) - 1

    admin.post(f"/bp/{bp.id}/assistant", data={"action": "effacer"})
    assert AIMessage.query.filter_by(bp_id=bp.id).count() == 0


def test_rewrite_proposal_is_not_saved(admin, bp, fake):
    fake.text = "```\nNouveau texte du chapitre, {{=Résultat!C5}}.\n```"
    r = admin.get(f"/bp/{bp.id}/document/rediger?partie=1")
    assert "Rédiger avec l'IA" in r.get_data(as_text=True)
    r = admin.post(f"/bp/{bp.id}/document/ia", data={"partie": "1", "titre": "2. Le projet",
                                                      "contenu": "Ancien texte", "consigne": "plus concis"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Nouveau texte du chapitre" in html and "pas encore enregistré" in html
    assert "```" not in html
    sent = fake.calls[0]["messages"][0]["content"]
    assert "Ancien texte" in sent and "plus concis" in sent
    db.session.refresh(bp)
    assert bp.document_md is None


def test_refusal_and_errors_are_reported(admin, bp, fake):
    fake.stop_reason = "refusal"
    r = admin.post(f"/bp/{bp.id}/assistant", data={"question": "?"}, follow_redirects=True)
    assert "a refusé" in r.get_data(as_text=True)
    assert AIMessage.query.count() == 0

    fake.stop_reason = "max_tokens"
    admin.post(f"/bp/{bp.id}/assistant", data={"question": "Longue réponse"})
    assert "tronquée" in AIMessage.query.filter_by(role="assistant").one().content


def test_assistant_disabled_without_key(admin, bp, app, monkeypatch):
    app.config.pop("AI_CLIENT_FACTORY", None)
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    assert not ai.is_enabled()
    r = admin.get(f"/bp/{bp.id}/assistant")
    assert "ANTHROPIC_API_KEY" in r.get_data(as_text=True)
    r = admin.post(f"/bp/{bp.id}/assistant", data={"question": "?"}, follow_redirects=True)
    assert "non configuré" in r.get_data(as_text=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("KODE_IA", "0")
    assert not ai.is_enabled()


def test_reader_cannot_use_assistant(admin, bp, fake):
    kode = Company.query.filter_by(code="KODE").one()
    lecteur = Role.query.filter_by(name="Lecteur").one()
    admin.post("/utilisateurs/nouveau", data={"username": "jean", "password": "secret12",
                                              f"role_{kode.id}": lecteur.id})
    assert "ai.use" not in User.query.filter_by(username="jean").one().permissions_for(kode.id)
    admin.get("/deconnexion")
    login(admin, "jean", "secret12")
    assert "Assistant IA" not in admin.get(f"/bp/{bp.id}").get_data(as_text=True)
    assert admin.get(f"/bp/{bp.id}/assistant").status_code == 403
    assert admin.post(f"/bp/{bp.id}/document/ia", data={"partie": "1"}).status_code == 403
    assert fake.calls == []
