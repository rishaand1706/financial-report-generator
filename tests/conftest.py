"""Shared pytest fixtures.

The live LLM (Groq) is intentionally never called from the test suite: it needs
a network-reachable API key and is non-deterministic. Instead we exercise the
whole *downstream* pipeline — validation, chart rendering and PDF assembly —
against the committed JSON fixtures in ``examples/``.
"""
import json
import os

import pytest

# Keep the suite hermetic: never let market_data.enrich hit the network.
os.environ["MARKET_DATA"] = "0"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(ROOT, "examples")

# Example reports that ship with the repo; each is a full extractor output.
FIXTURE_FILES = [
    "ICICI_Bank_Research_Report.json",
    "JSW_Energy_Research_Report.json",
]


def _load(name):
    with open(os.path.join(EXAMPLES, name), "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(params=FIXTURE_FILES, ids=lambda n: n.split("_Research")[0])
def report_data(request):
    """Yield each example report dict, parametrized across all fixtures."""
    return _load(request.param)


@pytest.fixture
def icici_data():
    return _load("ICICI_Bank_Research_Report.json")
