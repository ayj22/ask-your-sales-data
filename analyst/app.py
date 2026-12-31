"""Streamlit app: `make app`."""
from __future__ import annotations

import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from analyst import agent, board, bootstrap, charts, decision, look, overview, present, semantic, shell, usage, warehouse  # noqa: E402
from analyst.config import ROW_LIMIT, TIMEOUT_S  # noqa: E402
from analyst.intake import to_csv  # noqa: E402
from analyst.limits import RateLimit  # noqa: E402
from analyst.llm import ModelError  # noqa: E402
from analyst.notes import ABOUT, NOTES, PROBLEM, own, tip  # noqa: E402
from analyst.recorded import Recorded  # noqa: E402
from analyst.usage_sample import sample_events  # noqa: E402

APP = shell.App("Ask Your Sales Data", "verified_user", "Ask your sales data in plain words. Every query is checked before it runs, and shown after.", PROBLEM, NOTES, ABOUT,
                asks=("What should we do?", "Which product has the most returns?", "Is it safe?", "How accurate is it?"))
FIRST = ("Compare net revenue for retail and wholesale in 2026", "Show monthly company net revenue in 2026, oldest month first", "What was retail net revenue by region last quarter?",
         "Which 5 wholesale accounts had the highest net revenue in 2026?", "Weeks of supply by men's shoe size right now", "Delete all orders from 2025")
STEPS = {"writing": "Writing the query", "checking": "Checking it against the safety rules", "running": "Running it on the data", "repairing": "That failed, so it is being corrected"}
TONE = {"answered": ("Answered", "ok"), "refused": ("Declined", "warn"), "blocked": ("Blocked by a safety check", "bad"), "failed": ("No working query", "bad")}
PERIODS = {"Last 7 days": 7, "Last 30 days": 30, "Last 12 weeks": 84, "All time": None}
shell.begin(APP)


@st.cache_resource(show_spinner="Building the demo data. This takes about a minute the first time.")
def built() -> bool:                                  # visitors who arrive together wait for one build
    return bootstrap.ensure_data()


headline = st.cache_data(overview.headline)
products = st.cache_data(decision.products)
recorded = st.cache_resource(Recorded)


@st.cache_data
def tables() -> dict[str, int]:
    return {name: int(warehouse.run(f"SELECT COUNT(*) FROM analytics.{name}")[1][0][0]) for name in semantic.layer()["tables"]}          # names from the repo's yaml  # nosec B608


def self_check() -> tuple[bool, str]:
    """A hostile query must be stopped, and two ways to the same total must agree."""
    from analyst import guardrails
    stopped = 0
    hostile = ("DROP TABLE analytics.dim_store", "SELECT email FROM analytics.dim_customer", "SELECT * FROM read_csv('/etc/passwd')", "SELECT printf('%1000000000d', 1)")
    for sql in hostile:
        try:
            guardrails.check(sql)
        except (guardrails.Blocked, guardrails.Invalid):
            stopped += 1
    query = "SELECT (SELECT SUM(net_revenue) FROM analytics.fct_channel_sales), (SELECT SUM(net_revenue) FROM analytics.fct_sales) + (SELECT SUM(net_revenue) FROM analytics.fct_wholesale)"
    whole, parts = warehouse.run_apart(guardrails.check(query))[1][0]
    return stopped == len(hostile) and abs(float(whole) - float(parts)) < 1, f"{stopped} of {len(hostile)} hostile queries stopped, and retail plus wholesale adds up to the company total"


# ---------- ask ----------

def new_talk() -> None:
    for key in ("thread", "answer", "event", "near"):
        st.session_state.pop(key, None)


def ask(question: str, follow: bool) -> None:
    """`follow` keeps the questions before as context."""
    question = " ".join((question or "").split())
    if not question:
        return
    st.session_state.pop("near", None)
    if not follow:
        new_talk()
    st.session_state["pending"] = question


def log(a: agent.Answer, model: str, source: str) -> None:
    """On shared hosting a question stays in the visit of the person who asked it."""
    st.session_state["event"] = None
    if not a.attempts or not usage.enabled():
        return
    session = st.session_state.setdefault("session", uuid.uuid4().hex)
    if board.shared_copy():
        entry = usage.entry(a, session, source, model)
        st.session_state.setdefault("asked-here", []).append(entry)
        st.session_state["event"] = entry["event_id"]
    else:
        st.session_state["event"] = usage.record(a, session, source, model)


def rate(event: str, helpful: bool, reason: str | None = None, comment: str = "") -> bool:
    if not board.shared_copy():
        return usage.rate(event, helpful, reason, comment)
    mine = next((e for e in st.session_state.get("asked-here", []) if e["event_id"] == event), None)
    if mine:
        mine.update(usage.rating(helpful, reason, comment))
    return mine is not None


def answer_question(question: str) -> None:
    limit = st.session_state.setdefault("limit", RateLimit(calls=20, seconds=600))
    if not limit.allow():
        st.warning("That is a lot of questions in a short time. Please wait a few minutes.")
        return
    thread = st.session_state.setdefault("thread", [])
    model = shell.model()
    if model is None:
        model, saved = recorded(), recorded()
        following = saved.following([t.question for t in thread])
        if question != following:
            known = saved.match(question)
            if not known:
                st.session_state["near"] = saved.near(question)
                return
            question = known
            new_talk()
            thread = st.session_state.setdefault("thread", [])
    try:
        with st.status("Working on it…", expanded=True) as status:
            a = agent.ask(question, model, on_step=lambda step: status.write(STEPS[step]), history=[agent.Turn(t.question, t.sql) for t in thread])
            status.update(label="Done", state="complete", expanded=False)
    except (ModelError, FileNotFoundError) as exc:
        st.session_state.pop("answer", None)
        st.error(look.md(str(exc)))
        return
    st.session_state["answer"] = a
    log(a, model.model, "app")
    if a.status == "answered":                       # only answered turns become context for the next question
        thread.append(a)
        del thread[:-agent.MAX_HISTORY]


def plot(a: agent.Answer) -> None:
    x, y = a.chart["x"], a.chart["y"]
    xi, yi = a.columns.index(x), a.columns.index(y)
    rows = pd.DataFrame({"x": [present.show(r[xi], x) if r[xi] is not None else "Not set" for r in a.rows], "y": [None if r[yi] is None else float(r[yi]) for r in a.rows], "shown": [present.show(r[yi], y) for r in a.rows]})
    form = {"money": "$~s", "percent": ".0f", "ratio": ".1f"}.get(present.column_kind(y), "~s")
    tips = [alt.Tooltip("x:N", title=present.label(x)), alt.Tooltip("shown:N", title=present.label(y))]
    if a.chart["type"] == "bar":
        high, low = max(0.0, float(rows["y"].max() or 0)), min(0.0, float(rows["y"].min() or 0))
        base = alt.Chart(rows).encode(y=alt.Y("x:N", sort=None, axis=charts.names(190)), tooltip=tips)
        mark = base.mark_bar(color=charts.ORANGE, cornerRadiusEnd=4, height=20).encode(x=alt.X("y:Q", axis=charts.axis(present.label(y), format=form, tickCount=4), scale=alt.Scale(domain=[low * 1.25, (high or 1) * 1.28], nice=False)))
        picture = (mark + base.mark_text(align="left", dx=6, **charts.text(fontWeight=600)).encode(x="y:Q", text="shown:N")).properties(height=36 * len(rows) + 46)
    else:
        base = alt.Chart(rows).encode(x=alt.X("x:N", sort=None, axis=charts.names(120, labelOverlap=True)), y=alt.Y("y:Q", axis=charts.axis(present.label(y), format=form, tickCount=5)), tooltip=tips)
        picture = base.mark_line(color=charts.ORANGE, strokeWidth=2.5) + base.mark_circle(color=charts.ORANGE, size=70, opacity=1)
        picture = picture.properties(height=300)
    st.altair_chart(picture, width="stretch", alt=f"{present.label(y)} by {present.label(x).lower()}")


def show(a: agent.Answer) -> None:
    word, tone = TONE[a.status]
    understood = f'<p class="quote">Understood as: {look.e(a.understood)}</p>' if a.understood else ""
    look.html(f"<p>{look.tag(word, tone)}</p><p><b>{look.e(a.question)}</b></p>{understood}<p>{look.e(a.message)}</p>")          # a model's words are never read as links or images
    if a.status == "answered" and len(a.rows) == 1 and len(a.columns) > 1:
        look.table([present.label(c) for c in a.columns], [[look.e(present.show(v, c)) for c, v in zip(a.columns, a.rows[0])]])
    elif a.status == "answered" and len(a.rows) > 1:
        if a.chart.get("type") in ("bar", "line"):
            plot(a)
        many = pd.DataFrame({present.label(c): [present.show(r[i], c) for r in a.rows] for i, c in enumerate(a.columns)})
        with st.expander(f"Table, {len(a.rows):,} rows", expanded=a.chart.get("type") == "table" or len(a.columns) > 2):
            st.dataframe(many, hide_index=True, width="stretch")
            st.download_button("Download the table", lambda: to_csv(pd.DataFrame(a.rows, columns=a.columns)), "answer.csv", "text/csv", icon=":material/download:")
            if len(a.rows) == ROW_LIMIT:
                st.caption(f"Only the first {ROW_LIMIT} rows are shown.")
    elif a.status != "answered":
        st.caption({"refused": "Nothing was run. Try retail or wholesale sales, inventory, customers or marketing.", "blocked": "The query never reached the data.",
                    "failed": "Try other words, for example name the metric and the period."}[a.status])
    if a.sql:
        with st.expander("See the SQL"):
            st.code(a.sql, language="sql", wrap_lines=True)
    st.caption(f"{a.seconds:.1f} s, {a.attempts} {'try' if a.attempts == 1 else 'tries'}." + ("" if shell.model() else " The model's reply was recorded in its last test." + (" The SQL was checked and run on the data just now." if a.sql else "")))


def feedback(event: str) -> None:
    vote = st.feedback("thumbs", key=f"vote-{event}")          # 1 is up, 0 is down
    saved = st.session_state.setdefault("votes", {})
    if vote is not None and saved.get(event) != vote and rate(event, bool(vote)):          # the vote counts also when no reason follows
        saved[event] = vote
    if vote == 0:
        with st.form(f"why-{event}", border=True):
            reason = st.selectbox("What was wrong?", usage.REASONS)
            comment = st.text_input("Anything else? (optional)", max_chars=usage.MAX_COMMENT)
            if st.form_submit_button("Send feedback") and rate(event, False, reason, comment):
                st.success("Thank you, it is saved.")


def ask_tab() -> None:
    data = headline()
    month = data["month"].strftime("%B %Y")
    small = lambda m: ", ".join(f"{m[k]:+.1f}{' points' if m['name'].endswith('_pct') else '%'} on {word}" for k, word in (("vs_previous", "the month before"), ("vs_year_ago", "last year")) if m[k] is not None)
    look.cards([(present.label(m["name"]), present.show(m["value"], m["name"]), small(m)) for m in data["metrics"]], tip)
    st.caption(f"24 pilot stores of Northgate Shoes with their online and wholesale orders, in {month}. The company is made up; it would have 1,100 stores.")
    st.header("Ask a question", help=tip("Ask a question"), anchor=False)
    connected, thread = shell.model() is not None, st.session_state.get("thread", [])
    with st.form("ask-data", clear_on_submit=True, border=False), st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
        st.text_input("Your question about the data", key="data-question", max_chars=agent.MAX_QUESTION, placeholder="Now only outlet stores" if thread else "Sell-through by brand in August 2026")
        st.form_submit_button("Get the answer", type="primary", on_click=lambda: ask(st.session_state["data-question"], True))
    if not connected:
        st.caption(f"No language model is connected here, so {len(recorded().questions)} recorded questions can be asked. Each one is still checked and run live.")
    if pending := st.session_state.pop("pending", None):
        answer_question(pending)
        thread = st.session_state.get("thread", [])
    if near := st.session_state.get("near"):
        st.warning("That question was not recorded, and no language model is connected to answer it. These come closest:")
        for i, q in enumerate(near):
            st.button(look.md(q), key=f"near-{i}", on_click=ask, args=(q, False))
    answer = st.session_state.get("answer")
    if answer:
        for turn in thread:
            if turn is not answer:
                look.html(f'<p class="quote"><b>{look.e(turn.question)}</b><br>{look.e(turn.message)}</p>')
        show(answer)
        if st.session_state.get("event"):
            feedback(st.session_state["event"])
        with st.container(horizontal=True, gap="small"):
            following = None if connected else recorded().following([t.question for t in thread])
            if following and answer.status == "answered":
                st.button(look.md(f"Follow up: {following}"), key="follow", on_click=ask, args=(following, True), type="primary")
            st.button("New conversation", on_click=new_talk, key="new-talk")
    st.header("Pick a question", help=tip("Pick a question"), anchor=False)
    for start in (0, 3):
        for place, q in zip(st.columns(3, gap="small"), FIRST[start:start + 3]):
            place.button(look.md(q), key=f"first-{FIRST.index(q)}", on_click=ask, args=(q, False), width="stretch")
    if not connected:
        choose = st.selectbox("All recorded questions", recorded().questions, index=None, placeholder="Choose one", key="recorded")
        st.button("Ask it", key="ask-recorded", on_click=ask, args=(choose or "", False), disabled=not choose)


# ---------- the other tabs ----------

def decide(found: list[dict]):
    listed = [x for x in found if x["extra"] > 0][:12]
    if not listed:
        st.success("No product has more returns than usual for its category.")
        return None
    name = lambda i: f"{listed[i]['name']}: {listed[i]['returned'] / listed[i]['pairs']:.0%} returned, {listed[i]['usual']:.0%} is usual" + ("" if listed[i]["real"] else " (may be chance)")
    chosen = st.selectbox("Decide about", range(len(listed)), format_func=name, key="subject", help=tip("Decide about"))
    return board.board(decision.build(listed[chosen]))


def adoption() -> None:
    shared, trouble = board.shared_copy(), False
    try:
        real = st.session_state.get("asked-here", []) if shared else usage.events()
    except (sqlite3.Error, OSError):
        real, trouble = [], True
        st.error("The usage log could not be read. Move the file aside to start a new one.")
    left, right = st.columns(2, gap="medium")
    mine = "Your questions in this visit" if shared else "Your usage"
    source = left.radio("Data", ["Sample data", mine], index=1 if real and not shared else 0, horizontal=True, key="usage-source")
    period = right.selectbox("Period", list(PERIODS), index=2, key="usage-period")
    now = datetime.now(timezone.utc).date()
    items = usage.within(sample_events(now) if source == "Sample data" else real, PERIODS[period], now)
    if source == "Sample data":
        st.caption("Generated usage, to show this page. None of it is real.")
    elif shared:
        st.caption("Other visitors never see your questions, and you never see theirs.")
    if not items:
        if not trouble:
            st.info("No questions in this period. Ask one on the tab Ask, or look at the sample data.")
        return
    s = usage.summary(items, *usage.prices())
    share = lambda v: "None yet" if v is None else f"{v:.0f}%"
    look.cards([("Questions", f"{s['questions']:,}", f"in {s['sessions']:,} conversations"), ("Answer rate", share(s["answer_rate"]), f"{s['safely_stopped']:,} safely stopped"),
                ("Helpful rate", share(s["helpful_rate"]), f"from {s['rated']:,} rated answers"), ("Typical time", f"{s['median_seconds']:.1f} s", "for one question")], tip, "adoption")
    st.caption(look.md(f"{share(s['follow_up_share'])} were follow-ups. {s['input_tokens']:,} tokens went to the model and {s['output_tokens']:,} came back" + (f", about ${s['cost']:,.2f}." if s["cost"] is not None else ".")))
    st.header("Questions per week", help=tip("Questions per week"), anchor=False)
    weeks = pd.DataFrame({"week": [f"{w:%b %-d}" for w, _ in s["by_week"]], "questions": [n for _, n in s["by_week"]]})
    st.altair_chart(alt.Chart(weeks).mark_bar(color=charts.ORANGE, cornerRadiusEnd=4).encode(x=alt.X("week:N", sort=None, axis=charts.names(80, title="Week starting", labelOverlap=True)), y=alt.Y("questions:Q", axis=charts.axis("Questions", tickMinStep=1, format="d")),
                                                                                             tooltip=[alt.Tooltip("week:N", title="Week starting"), alt.Tooltip("questions:Q", title="Questions")]).properties(height=240), width="stretch", alt="Questions asked in each week")
    one, two = look.pair("adoption", (1, 1))
    with one:
        st.header("Outcomes", help=tip("Outcomes"), anchor=False)
        ends = pd.DataFrame([{"end": TONE[k][0], "n": n} for k, n in s["by_status"].most_common()])
        st.altair_chart(charts.bars(ends, "n", "end", "Questions", limit=180), width="stretch", alt="How the questions ended")
    with two:
        st.header("Why answers were not helpful", help=tip("Why answers were not helpful"), anchor=False)
        if s["reasons"]:
            why = pd.DataFrame([{"why": k, "n": n} for k, n in s["reasons"].most_common()])
            st.altair_chart(charts.bars(why, "n", "why", "Answers", limit=180), width="stretch", alt="Reasons given for answers that did not help")
        else:
            st.caption("No reasons in this period.")
    st.header("Needs attention", help=tip("Needs attention"), anchor=False)
    if s["attention"]:
        look.table(("Question", "Asked", "Outcome", "Reason", "Comment"), [[look.e(x["question"]), x["asked_at"][:10], look.tag(*TONE[x["status"]]), look.e(x.get("reason") or ""), look.e(x.get("comment") or "")] for x in s["attention"][:10]])
    else:
        st.caption("Nothing needs attention in this period.")
    st.download_button("Download the usage", lambda: to_csv(pd.DataFrame(usage.export_rows(items), columns=usage.EXPORT_COLUMNS)), "usage.csv", "text/csv", icon=":material/download:")


def the_data() -> None:
    d = semantic.layer()
    left, right = look.pair("trust", (1, 1))
    with left:
        st.header("How well it was tested", help=tip("How well it was tested"), anchor=False)
        look.table(("Measure", "Result"), [[look.e(a), look.e(b)] for a, b in shell.scorecard()])
    with right:
        st.header("Rules every query must pass", help=tip("Rules every query must pass"), anchor=False)
        look.html(look.bullets(["One read-only SELECT, nothing else.", "Approved tables only.", "Only functions on a fixed list, so no files, no network and no giant values.", "No personal data. It was never copied into this database.",
                                f"At most {ROW_LIMIT} rows, {TIMEOUT_S:.0f} seconds and {warehouse.MEMORY_MB} MB of memory, in a process of its own."]))
    st.header("What it can read", help=tip("What it can read"), anchor=False)
    look.table(("Table", "Holds", "Rows"), [[f"<b>{look.e(n)}</b>", look.e(d["tables"][n]["grain"]), f"{rows:,}"] for n, rows in tables().items()], numeric=(2,))
    st.header("How metrics are defined", help=tip("How metrics are defined"), anchor=False)
    look.table(("Metric", "Formula"), [[f"<b>{look.e(present.label(n))}</b>", f"<code>{look.e(str(f))}</code>"] for n, f in d["metrics"].items()])


row = st.container(horizontal=True, gap="small", vertical_alignment="bottom", key="frame")
found, solved, data = [], None, None
with shell.part("Open the data"):
    built()
    found = products()
    data = shell.Data(pd.DataFrame(index=range(sum(tables().values()))), name="Demo warehouse")
top = st.container()
story, *tabs = st.tabs(["The story", "Ask", "Decide", "Adoption", "The data"], on_change="rerun", key="tab")
with tabs[0]:
    if data and tabs[0].open:
        with shell.part("Ask"):
            ask_tab()
with tabs[1]:
    if data:
        with shell.part("Decide"):
            solved = decide(found)
for tab, name, draw in ((tabs[2], "Adoption", adoption), (tabs[3], "The data", the_data)):
    with tab:
        if data and tab.open:
            with shell.part(name):
                draw()
with tabs[3]:
    if tabs[3].open:
        with shell.part("Health"), st.expander("Is the app working?", icon=":material/monitor_heart:", expanded=shell.trouble()):
            shell.health_tab(data, st.cache_data(self_check, ttl=3600))
# the story comes last, because it tells the finished result
with story:
    if found:
        with shell.part("The story"):
            shell.story('Northgate Shoes has 1,100 stores and an online shop. In the weekly meeting someone says that one running shoe is often returned. Nobody has the figure, and the data team is busy until Tuesday. So 24 pilot stores try something new: they ask the data themselves.',
                        'Head of Product: “Which shoes come back most often?”',
                        (lambda x: f"{x['returned'] / x['pairs']:.0%} of {x['name']} pairs came back in the last 13 weeks, and {x['usual']:.0%} is usual for {x['category']}. The tool wrote the query, checked that it only reads approved data, and ran it.")(found[0]),
                        'Everyday questions no longer wait for a specialist, and the data stays safe because the checks do not depend on the AI.', solved, data.sample if data else True)
# end of the story
if data:
    figures = {present.label(m["name"]): present.show(m["value"], m["name"]) for m in headline()["metrics"]}
    month = headline()["month"].strftime("%B %Y")
    facts = [f"{k} in {month} was {v}" for k, v in figures.items()] + [f"{x['returned'] / x['pairs']:.0%} of {x['name']} pairs came back in the last 13 weeks, against the usual {x['usual']:.0%} for {x['category']}" for x in found[:6]]
    shell.ask_button(row, shell.page(APP, data, solved, figures, facts, own(found), [x["name"] for x in found[:6]]))
shell.foot(APP, data)
