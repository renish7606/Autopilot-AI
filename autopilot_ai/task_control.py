"""Cooperative cancellation at safe boundaries, scoped to a single dashboard turn."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event
from uuid import uuid4


class Stopped(Exception):
    pass


@dataclass
class Control:
    id: str = field(default_factory=lambda: str(uuid4()))
    stop: Event = field(default_factory=Event)
    verified: list = field(default_factory=list)
    progress: list = field(default_factory=list)


current: ContextVar[Control | None] = ContextVar("dashboard_control", default=None)


def checkpoint():
    control = current.get()
    if control and control.stop.is_set():
        raise Stopped()


def verified(step):
    control = current.get()
    if control:
        control.verified.append(step)
