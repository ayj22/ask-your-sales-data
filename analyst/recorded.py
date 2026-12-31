"""Questions the app can answer without a language model: the replies recorded in the last evaluation.

Only the model's SQL is recorded. It passes the same checks and runs on the data now, like a fresh one."""
from __future__ import annotations

import difflib
import json
import re

import yaml

from analyst.config import ROOT
from analyst.llm import ReplayModel

EVALS = ROOT / "evals"


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class Recorded(ReplayModel):
    def __init__(self):
        super().__init__(EVALS / "recordings" / "replies.json", json.loads((EVALS / "results" / "latest.json").read_text())["model"])
        read = lambda name: yaml.safe_load((EVALS / name).read_text())
        self.talks = [[t["question"] for t in talk["turns"]] for talk in read("conversations.yaml")]
        self.questions = list(dict.fromkeys([*(c["question"] for c in read("golden.yaml")), *(t[0] for t in self.talks), *(c["question"] for c in read("adversarial.yaml"))]))
        self._known = {_plain(q): q for q in self.questions}

    def match(self, text: str) -> str | None:
        """The recorded wording of this question."""
        return self._known.get(_plain(text))

    def near(self, text: str) -> list[str]:
        """Recorded questions that share the most with this one."""
        words = set(_plain(text).split())
        score = lambda q: len(words & set(q.split())) / (1 + len(set(q.split()))) + difflib.SequenceMatcher(None, _plain(text), q).ratio() / 2
        return [self._known[q] for q in sorted(self._known, key=score, reverse=True)[:3]]

    def following(self, asked: list[str]) -> str | None:
        """The recorded question that comes after these."""
        return next((t[len(asked)] for t in self.talks if asked and t[:len(asked)] == asked and len(t) > len(asked)), None)
