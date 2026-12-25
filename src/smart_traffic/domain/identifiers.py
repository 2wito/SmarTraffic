"""Distinct identifier types, so the type checker catches swapped arguments."""

from typing import NewType

JunctionId = NewType("JunctionId", str)
MovementId = NewType("MovementId", str)
PhaseId = NewType("PhaseId", str)
EventId = NewType("EventId", str)
