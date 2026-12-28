"""
Tiny event hooks so modules stay independent.

Example: deleting a schedule (onboarding) must also remove it from data products (catalog).
Onboarding doesn't know about catalog tables; it emits "cadence.deleting" and the catalog
module, if it's switched on, cleans up its own rows in the SAME database transaction.

    events.on("cadence.deleting", handler)      # handler(c, cadence_id)
    events.emit("cadence.deleting", c, cadence_id)
"""

from collections import defaultdict
from typing import Callable

_handlers: dict[str, list[Callable]] = defaultdict(list)


def on(event: str, handler: Callable) -> Callable:
    if handler not in _handlers[event]:
        _handlers[event].append(handler)
    return handler


def emit(event: str, *args) -> None:
    for handler in list(_handlers[event]):
        handler(*args)
