"""The returns decision reads the published tables and compares each product with its own category."""
from types import SimpleNamespace

import pytest

from analyst import decide, decision, seed


def test_only_the_planted_product_is_more_than_chance(db):
    """Version 1 ranked 78 healthy products and suggested acting on the luckiest gap."""
    found = decision.products(db)
    assert [x["name"] for x in found if x["real"]] == [seed.FAULTY]
    rest = [x["extra"] for x in found[1:]]
    assert rest == sorted(rest, reverse=True) and all(0 <= x["returned"] <= x["pairs"] and 0 <= x["usual"] < 1 for x in found)


def test_a_gap_that_may_be_chance_never_gets_a_firm_answer(db):
    for x in decision.products(db)[1:12]:
        s = decide.solve(decision.build(x))
        assert s.verdict not in ("Act now", "Lean this way") and "turns up by chance" in s.decision.caution[0]


def test_a_prevented_return_saves_the_handling_and_the_margin():
    x = {"name": "A", "category": "Boots", "pairs": 1_000, "returned": 200, "margin": 40.0, "usual": 0.1, "extra": 100.0, "real": True, "among": 5}
    choices = {c.key: c for c in decision.build(x).choices}
    at = SimpleNamespace(rate=0.2, each=10.0, words=1.0, batch=0.0)
    assert choices["words"].value(at) == pytest.approx(0.9 * 200 * 50 - decision.REWRITE)
    assert choices["stop"].value(at) == pytest.approx(200 * 10 - 800 * 40)


def test_every_listed_product_can_be_decided(db):
    for x in decision.products(db)[:12]:
        assert decide.solve(decision.build(x)).verdict
