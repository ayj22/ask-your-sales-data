"""What each figure and section on the screen is, why it matters and how it helps, and the answers to questions about the app itself."""
from __future__ import annotations

import re

from analyst import present, semantic, shell
from analyst.explain import md

PROBLEM = "Business teams wait on analysts for routine answers, and unchecked AI-written SQL is a risk."

NOTES = {
    "Net revenue": ("Sales in the month after discounts and returns.", "It is the size of the business, before any cost.", "Compare it with last year, because last month may only be the season."),
    "Gross margin %": ("Share of revenue left after the cost of the goods.", "Sales can grow while profit falls.", "A drop usually points to discounts or product cost."),
    "Retail orders": ("Orders placed in stores and online in the month.", "It shows whether revenue moved because of traffic or price.", "Read it together with net revenue."),
    "Wholesale fill rate %": ("Share of ordered wholesale units that were shipped.", "Unfilled orders are lost sales and unhappy accounts.", "If it falls, ask about inventory by size."),
    "Ask a question": ("Your question in plain words. The app writes a query, checks it, runs it and shows its work.", "You get an answer in seconds instead of waiting for an analyst.", "Open the SQL under an answer before you rely on it."),
    "Pick a question": ("Questions to start with, from every part of the business.", "They show what the data can answer.", "Pick one, then ask a follow-up."),
    "Decide about": ("Products whose returns are above usual for their category, the ones that are more than chance first.", "Every return costs shipping, handling and often a customer.", "Pick a product to see the choices side by side."),
    "Questions": ("Questions asked in the period.", "It is the simplest sign that people come back.", "Watch the trend more than the number."),
    "Answer rate": ("Share of questions that got an answer.", "People stop asking when it often says no.", "If it is low, add the missing data or definitions."),
    "Helpful rate": ("Share of rated answers marked helpful.", "An answer can be correct and still not help.", "Read the reasons below when it falls."),
    "Typical time": ("Middle value of the time to answer a question.", "Slow answers send people back to asking an analyst.", "If it rises, look for heavy queries."),
    "Questions per week": ("Questions asked in each week.", "Use often jumps at launch and then fades.", "If it fades, ask the people who stopped."),
    "Outcomes": ("How questions ended: answered, declined, blocked or without a working query.", "Each ending needs a different repair.", "Declined means missing data. No working query means a missing definition."),
    "Why answers were not helpful": ("The reasons people gave with a thumbs down.", "They tell you what to fix, not only that something is wrong.", "Start with the longest bar."),
    "Needs attention": ("The newest questions that failed or were rated not helpful.", "It is a ready list of improvements from real users.", "Work from the top, then ask the same question again."),
    "How well it was tested": ("Results of a recorded test with known answers and hostile requests.", "You should know how often it is right before you trust it.", "Check important answers against the SQL shown."),
    "Rules every query must pass": ("Checks between the model and the data.", "The model is treated as someone you do not know: nothing it writes runs unchecked.", "Read them to see what the analyst can never do."),
    "What it can read": ("The published tables and what one row of each holds.", "Everything else, and all personal data, was never copied into this database.", "Look here when a question is declined."),
    "How metrics are defined": ("One formula for each metric, given to the model and to you.", "Two people asking the same question get the same number.", "Agree the formula here before you argue about a figure."),
}
ABOUT = {
    "data": "It uses a warehouse of a made-up shoe company, Northgate Shoes, from January 2025 to September 2026: retail, wholesale, stock, customers and marketing. To use your own, describe your tables and metrics in semantic/metrics.yaml and publish them with the same scripts.",
    "method": "A language model writes one SQL query from your question and the metric definitions. The query is parsed and checked: one read-only SELECT, approved tables, allowed functions, no personal data. It runs in a process of its own with a limit on time and memory. The sentence under the question is written from the result, not by the model.",
    "accuracy": shell.accuracy("In the recorded test, the scores are:"),
    "limits": "It answers only from the published tables. A question can be understood wrongly even when the query is safe, so the SQL is always shown. It does not forecast. Without an OpenAI key it answers the recorded questions only.",
    "tools": "Python, dbt and DuckDB for the data, sqlglot for the checks, the OpenAI API for the SQL, FastAPI for the API, Altair for the charts and Streamlit for the page.",
    "start": "Pick a question on the tab Ask, then ask a follow-up. Open “See the SQL” to check the work.",
}


def tip(name: str) -> str:
    """For the `help` of a Streamlit element."""
    return md(NOTES[name])


def own(products: list[dict]) -> list[tuple]:
    """Answers to questions only this app gets."""
    d = semantic.layer()
    real = [x for x in products if x["real"]]
    line = lambda x: f"{x['returned'] / x['pairs']:.0%} of {x['name']} pairs came back in the last 13 weeks, and {x['usual']:.0%} is usual for {x['category']}."
    returns = " ".join(line(x) for x in real[:3]) or "No product is returned more often than chance explains."

    def metric(q: str) -> str | None:
        words = re.sub(r"[^a-z0-9]+", " ", q)
        found = [n for n in sorted(d["metrics"], key=len, reverse=True) if re.sub(r"\bpct\b", "", n.replace("_", " ")).strip() in words]
        return f"{present.label(found[0])} is defined as {d['metrics'][found[0]]}." if found and re.search(r"defin|calculat|formula|computed|worked out", q) else None
    return [
        (r".", metric),
        (r"return(s|ed)?\b.*\b(product|most|high|worst|which|above)|\b(product|which|worst)\b.*\breturn", returns + f" {products[0]['among']} products were compared." if products else returns),
        (r"\btables?\b|what can (i|you|it) (ask|answer)|what data (is|do you have)", "You can ask about retail sales, wholesale accounts, margin, inventory and sizes, customers and marketing. Type it on the tab Ask."),
        (r"\bsafe|\bsecur|delete|protect|hack|inject|read.only", "Every query must be a single read-only SELECT over approved tables, with allowed functions only. It runs in a process of its own with a limit on time and memory. Personal data was never copied into this database."),
        (r"\bsql\b|\bquery\b|\bqueries\b", "The SQL is shown under every answer, so you can check it or give it to an analyst."),
        (r"revenue|margin|orders|sales|stock|inventory|wholesale", lambda q: "Ask that on the tab Ask. It reads the data and shows the query it used." if re.search(r"how (much|many)|what (is|was|were)|which|show|compare", q) else None),
    ]
