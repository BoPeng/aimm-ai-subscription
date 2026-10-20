"""One rating by the real ``claude`` on the PATH, when asked for.

Set AIMM_SUBSCRIPTION_LIVE=1 to run it; it uses a little of the subscription claude is signed
in with. It is skipped otherwise, or when claude is not installed. aimm's home stays a
temporary one; only claude gets the user's home, where its login is.
"""

from __future__ import annotations

import os
import shutil

import pytest
from ai_marketplace_monitor.ai import ai_backend_class, ai_section
from ai_marketplace_monitor.marketplaces.base import ItemConfig, MarketplaceConfig
from ai_marketplace_monitor.testing import demo_listing

from tests.conftest import REAL_HOME

LIVE = os.environ.get("AIMM_SUBSCRIPTION_LIVE") == "1"
COMMAND = os.environ.get("AIMM_SUBSCRIPTION_LIVE_COMMAND", "claude -p --model haiku")


@pytest.mark.live
@pytest.mark.skipif(not LIVE, reason="set AIMM_SUBSCRIPTION_LIVE=1 to rate with the real claude")
def test_a_live_rating(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    if shutil.which("claude") is None:
        pytest.skip("claude is not installed")
    monkeypatch.setenv("HOME", REAL_HOME)
    config = ai_section("subscription", {"command": COMMAND, "max_retries": 1})
    ai = ai_backend_class(config)(config)
    listing = demo_listing(
        "1", "Trek Domane AL 2 road bike, 56cm", price="$450", description="Barely ridden."
    )
    res = ai.evaluate(
        listing,
        ItemConfig(name="bike", search_phrases=["road bike"], description="A road bike, 54-58cm"),
        MarketplaceConfig(name="home"),
    )
    assert 1 <= res.score <= 5 and res.comment
    with capsys.disabled():
        print(f"\n{COMMAND} rated {res.score}: {res.comment} {ai.usage_note()}")
