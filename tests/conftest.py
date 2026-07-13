from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

# The two ingest adapters' renderings of the SAME PR (carbonscott/psdata #23).
#   psdata-23.gh.diff        <- `gh pr diff 23 --repo carbonscott/psdata`   (GitHub's renderer)
#   psdata-23.portfolio.diff <- the pr-review portfolio's copy              (local `git diff`)
# Vendored so the suite is offline: the running app makes zero network calls, and so do the
# tests. Ingest is build-time, like `git fetch`.
GH_DIFF = FIXTURES / "psdata-23.gh.diff"
PORTFOLIO_DIFF = FIXTURES / "psdata-23.portfolio.diff"


@pytest.fixture(scope="session")
def gh_text() -> str:
    return GH_DIFF.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def portfolio_text() -> str:
    return PORTFOLIO_DIFF.read_text(encoding="utf-8")
