"""AI command-line tools signed in with a subscription, such as Claude Code, for aimm."""

from .ai import SubscriptionBackend, SubscriptionConfig, SubscriptionError

__version__ = "0.1.0"

__all__ = ["SubscriptionBackend", "SubscriptionConfig", "SubscriptionError"]
