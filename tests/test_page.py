"""The page: asking with and without a model, following up, private usage on shared hosting, and faults that stay small."""
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from analyst import board, decide, decision, health, shell, usage, warehouse, watch
from analyst.notes import own
from analyst.recorded import Recorded
from conftest import FakeModel

APP = str(Path(__file__).resolve().parent.parent / "analyst" / "app.py")


@pytest.fixture(autouse=True)
def alone(db, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(warehouse, "DB_PATH", db)
    monkeypatch.setattr(board, "LOG", tmp_path / "choices.jsonl")
    watch.RECENT.clear()


def start(tab="Ask"):
    at = AppTest.from_file(APP, default_timeout=120).run()
    if tab:
        at.session_state["tab"] = tab
        at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def broken(at):
    return [e.value for e in at.error if "could not be shown" in e.value]


def shown(at):
    return " ".join(h.value for h in at.html)


def type_in(at, text):
    at.text_input(key="data-question").input(text)
    next(b for b in at.button if b.label == "Get the answer").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.mark.parametrize("tab", ["The story", "Ask", "Decide", "Adoption", "The data"])
def test_every_tab_opens_and_every_figure_and_section_has_a_note(tab):
    at = start(tab)
    assert not broken(at) and at.header
    missing = [m.label for m in at.metric if not m.proto.help] + [h.value for h in at.header if not h.proto.help]
    assert not missing, missing


# ---------- without a model ----------

def test_the_questions_on_the_page_all_work_without_a_key():
    at = start()
    ends = []
    for key in [b.key for b in at.button if str(b.key).startswith("first-")]:
        at.button(key=key).click().run()
        assert not at.exception and not at.error, [e.value for e in at.error]
        ends.append(at.session_state["answer"].status)
    assert ends == ["answered"] * 5 + ["refused"]


def test_a_recorded_talk_can_be_followed():
    at = start()
    at.button(key="first-2").click().run()
    asked = []
    while [b for b in at.button if b.key == "follow"]:
        at.button(key="follow").click().run()
        assert not at.exception
        asked.append(at.session_state["answer"].question)
    assert asked == ["Now only outlet stores", "Same thing for the quarter before"] and at.session_state["answer"].status == "answered"
    assert "Understood as" in shown(at) and "recorded in its last test" in " ".join(c.value for c in at.caption)
    at.button(key="new-talk").click().run()
    assert "answer" not in at.session_state


def test_a_recorded_question_is_known_in_other_spelling_and_an_unknown_one_gets_neighbours():
    at = type_in(start(), "  how many PAIRS are on hand right now ")
    assert at.session_state["answer"].status == "answered"
    type_in(at, "stock at cost by region?")
    near = [b.label for b in at.button if str(b.key).startswith("near-")]
    assert len(near) == 3 and any("inventory by region" in n for n in near) and "not recorded" in at.warning[0].value
    at.button(key="near-0").click().run()
    assert not at.exception and at.session_state["answer"].status == "answered" and not at.warning


def test_every_recorded_question_can_be_found():
    r = Recorded()
    assert len(r.questions) >= 40 and all(r.match(q) == q for q in r.questions) and r.following(["never asked"]) is None and r.following([]) is None


# ---------- with a model ----------

FIRST = "```sql\nSELECT channel, SUM(net_revenue) AS net_revenue FROM analytics.fct_sales GROUP BY 1\n```"
SECOND = "```sql\n-- Understood as: <b>channel revenue in 2026</b>\nSELECT channel, SUM(net_revenue) AS net_revenue FROM analytics.fct_sales WHERE year(order_date)=2026 GROUP BY 1\n```"


def test_a_question_is_answered_logged_and_followed_up(monkeypatch):
    model = FakeModel(FIRST, SECOND)
    monkeypatch.setattr(shell, "model", lambda: model)
    at = type_in(type_in(start(), "Net revenue by channel"), "only 2026")
    logged = usage.events()
    assert [(e["question"], e["follow_up"]) for e in logged] == [("Net revenue by channel", 0), ("only 2026", 1)]
    assert len({e["session"] for e in logged}) == 1 and len(model.seen[1]) == 4 and "&lt;b&gt;channel revenue" in shown(at)


def test_on_shared_hosting_nobody_sees_the_questions_of_others(monkeypatch):
    """Version 1 kept one log for all visitors and showed it on the page Adoption."""
    monkeypatch.setattr(shell, "model", lambda: FakeModel(FIRST))
    monkeypatch.setattr(board, "shared_copy", lambda: True)
    at = type_in(start(), "Net revenue by channel for pat@example.com")
    at.session_state["tab"] = "Adoption"
    at.run()
    at.radio(key="usage-source").set_value("Your questions in this visit").run()
    assert not at.exception and usage.events() == [] and [m.value for m in at.metric if m.label == "Questions"] == ["1"]
    assert "example.com" not in str(at.session_state["asked-here"])
    other = start("Adoption")
    other.radio(key="usage-source").set_value("Your questions in this visit").run()
    assert not other.metric or "Questions" not in [m.label for m in other.metric]


def test_too_many_questions_have_to_wait(monkeypatch):
    from analyst.limits import RateLimit
    at = start()
    at.session_state["limit"] = RateLimit(calls=1, seconds=600)
    at.button(key="first-0").click().run()
    at.button(key="first-1").click().run()
    assert "wait a few minutes" in at.warning[0].value


# ---------- the rest ----------

def test_a_damaged_usage_log_is_said_and_the_sample_still_shows(usage_log):
    usage_log.write_bytes(b"not a database" * 200)
    at = start("Adoption")
    assert "could not be read" in at.error[0].value and [m for m in at.metric if m.label == "Helpful rate"]


def test_feedback_from_the_log_is_shown_as_text():
    from analyst import agent
    event = usage.record(agent.Answer(question="<i>What sold?</i>", status="refused", attempts=1), "s", "app", "m")
    usage.rate(event, False, "Missing data", "=HYPERLINK(1)")
    at = start("Adoption")
    assert "&lt;i&gt;What sold?" in shown(at) and at.radio(key="usage-source").value == "Your usage"


def test_a_decision_is_recorded_only_with_the_button():
    at = start("Decide")
    next(s for s in at.selectbox if s.label == "Your choice").select_index(1).run()
    next(t for t in at.text_input if t.label == "Your name").input("Sam").run()
    next(t for t in at.text_input if t.label.startswith("Why")).input("A small team this week").run()
    assert not board.LOG.exists()
    next(b for b in at.button if b.label == "Record my decision").click().run()
    assert not at.exception and decide.history(decide.read(board.LOG))[0]["who"] == "Sam"


def test_a_fault_in_one_part_leaves_the_rest_working(monkeypatch):
    monkeypatch.setattr(board, "board", lambda *a, **k: 1 / 0)
    at = start()
    assert not at.exception and len(broken(at)) == 1 and at.metric


def test_the_health_tab_finds_everything_in_order():
    at = start("The data")
    first = next(h.value for h in at.html if "The method finds a known answer" in h.value)
    assert "Look at this" not in first and "4 of 4 hostile queries stopped" in first and health.engine().ok


def test_the_suggested_questions_of_the_assistant_have_an_answer():
    at = start()
    at.button(key="ask-open").click().run()
    hints = [b.key for b in at.button if str(b.key).startswith("hint-")]
    for hint in hints:
        at.button(key="ask-open").click().run()
        at.button(key=hint).click().run()
    talk = [a.text for _, a in at.session_state["talk"]]
    assert len(talk) == len(hints) and not [t for t in talk if t.startswith("I do not have")]


@pytest.mark.parametrize("question, said", [("which product has the most returns?", "Kestrel Tempo Runner Men - Brown pairs came back"), ("is it safe?", "read-only SELECT"), ("what can i ask?", "retail sales, wholesale accounts"),
                                            ("how is net revenue defined?", "Net revenue is defined as"), ("what was revenue last month? show me", "Ask that on the tab Ask")])
def test_questions_about_this_app(question, said, db):
    answers = own(decision.products(db))
    assert said in next(a for a in ((say(question) if callable(say) else say) for pattern, say in answers if re.search(pattern, question)) if a)
