"""Small lifecycle events; no presentation dependencies in the executor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class WorkflowEvent:
    kind: str
    run_id: str
    message: str
    phase: str = ""


EventSink = Callable[[WorkflowEvent], None]


def emit(sink: EventSink | None, kind: str, run_id: str, message: str, phase: str = "") -> None:
    if sink is not None:
        sink(WorkflowEvent(kind, run_id, message, phase))
