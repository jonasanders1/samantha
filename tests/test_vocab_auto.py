"""Automatic vocabulary: sound-alike names get fixed, ordinary words never do."""
import pytest

from samantha import vocabulary as V


@pytest.fixture(autouse=True)
def auto(monkeypatch):
    names = ["Håkon Kristoffersen", "Remi Haugland", "Sindre Øvrebø", "Ingrid Johansen", "Petter", "Garmin",
             "Maps", "Kim", "Eirik Borgen"]
    monkeypatch.setattr(V, "auto_terms", lambda: names)
    monkeypatch.setattr(V, "_merged", None)
    monkeypatch.setattr(V, "load", lambda path=None: {"Per Larsen": ["Per Larson"]})
    yield
    V.forget()


def test_sound_alike_names():
    assert V.correct("Send a message to Harkon.") == "Send a message to Håkon."
    assert V.correct("Ask Haukon's brother.") == "Ask Håkon's brother."
    assert V.correct("Call Remmy Hogland now.") == "Call Remi Haugland now."
    assert V.correct("Tell Sinder Ovrebo hi.") == "Tell Sindre Øvrebø hi."
    assert V.correct("Text Ingrid Johansson.") == "Text Ingrid Johansen."
    assert V.correct("Email Eirik Borgan.") == "Email Eirik Borgen."
    assert V.correct("Tell Per Larson.") == "Tell Per Larsen."


def test_ordinary_words_and_acronyms_stay():
    for t in ["We sell in Germany too.", "Kuwaits are rich.", "We use MCPs here.", "They are Christians.",
              "harkon in lowercase is left alone", "The token is fine.", "Open the garment drawer."]:
        assert V.correct(t) == t, t


def test_skeleton():
    assert {V.skeleton(w) for w in ("Håkon", "Harkon", "Hawken", "Hocken")} == {"hkn"}
    assert V.skeleton("Larsen") == V.skeleton("Larson")


def test_prompt_block_is_capped():
    block = V.prompt_block(max_auto=3)
    assert "Per Larsen" in block and "Håkon Kristoffersen" in block and "Eirik Borgen" not in block
