"""A subscription CLI through aimm's engine: a tenant's listings rated (fake CLI) and notified."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict

import pytest
from ai_marketplace_monitor.engine import Engine, EngineOptions, MemorySource
from ai_marketplace_monitor.evaluations import NOTIFIED, REJECTED, iter_evaluations
from ai_marketplace_monitor.testing import (
    DemoChannel,
    DemoMarketplace,
    MemoryStore,
    demo_listing,
    install_demo_providers,
)

from aimm_subscription import SubscriptionBackend
from tests.conftest import CLAUDE, FakeCLI, answer

FAST: Dict[str, Any] = {
    "poll_interval": 0,
    "notify_settle": 0.005,
    "retry_delay": 0.005,
    "idle_wait": 0.02,
}


def rate(call: SimpleNamespace) -> Any:
    """The Trek is a great match, anything else a poor one (claude, or a plain CLI)."""
    text = "Rating 5: Yes." if "Trek" in call.input else "Rating 2: No."
    return answer(text) if call.argv[0].endswith("/claude") else text


@pytest.mark.parametrize(
    ("name", "section", "program"),
    [
        ("subscription", {"command": CLAUDE}, "/usr/bin/claude"),
        (
            "gemini",
            {"provider": "subscription", "command": "gemini -p", "allow_any_command": True},
            "/usr/bin/gemini",
        ),
    ],
)
async def test_a_tenant_is_rated_through_a_subscription(
    monkeypatch: pytest.MonkeyPatch,
    cli: FakeCLI,
    name: str,
    section: Dict[str, Any],
    program: str,
) -> None:
    install_demo_providers(monkeypatch)
    cli.reply = rate
    source = MemorySource(
        {
            "marketplace": {"demo": {"search_city": "houston"}},
            "ai": {name: section},
            "notification": {"phone": {"type": "demo", "demo_token": "t"}},
        }
    )
    source.set(
        "alice", {"item": {"bike": {"search_phrases": "bike"}}, "user": {"demo_chat": "alice"}}
    )
    engine = Engine(source, EngineOptions(**FAST), store=MemoryStore())
    engine.open()
    assert engine.errors == {}
    for marketplace in engine.instances(DemoMarketplace):
        found = [demo_listing("1", "Trek road bike"), demo_listing("2", "Rusty bike")]
        marketplace.results = {"bike": found}
        for listing in found:
            marketplace.details[listing.id] = demo_listing(
                listing.id, listing.title, description="Good."
            )
    await engine.start()
    await engine.drain()

    [ai] = engine.instances(SubscriptionBackend)
    assert ai.config.name == name
    assert len(cli.calls) == 2 and {c.argv[0] for c in cli.calls} == {program}
    records = {r.id: r.stage for r in iter_evaluations(engine.tenants["alice"].store)}
    assert records == {"1": NOTIFIED, "2": REJECTED}
    assert DemoChannel.sent_to == [("alice", "Found 1 new bike from demo")]
    await engine.stop()
