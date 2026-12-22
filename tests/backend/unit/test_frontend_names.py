"""The evaluation page filters with names the API accepts.

Its own tests run against a fake server, so a name that the real API refuses would pass them.
"""

import re
from pathlib import Path

import pytest

from app.models import EvalMetricGroup, EvalOutcome

FRONTEND = Path(__file__).parents[3] / "frontend" / "src"


def _block(path: Path, start: str) -> str:
    if not path.exists():
        pytest.skip("the frontend is not part of this checkout")
    text = path.read_text(encoding="utf-8")
    found = re.search(re.escape(start) + r"(.*?)[}\]]", text, re.DOTALL)
    assert found is not None, start
    return found[1]


def test_metric_groups_of_the_evaluation_page_exist() -> None:
    block = _block(FRONTEND / "pages" / "evaluation" / "metrics.ts", "metricGroups")
    names = set(re.findall(r"^\s*(\w+):", block, re.MULTILINE))
    assert names
    assert names <= {group.value for group in EvalMetricGroup}


def test_failed_outcomes_exist_and_mean_a_mistake() -> None:
    block = _block(FRONTEND / "api" / "reporting.ts", "failedOutcomes = [")
    names = set(re.findall(r'"(\w+)"', block))
    assert names == {EvalOutcome.INCORRECT, EvalOutcome.FP, EvalOutcome.FN}
