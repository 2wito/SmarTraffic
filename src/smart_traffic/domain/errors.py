"""Errors raised when a business rule is broken."""


class DomainError(Exception):
    """Base class for every error raised by the domain layer."""


class InvalidValueError(DomainError):
    """A single value is outside its allowed range or format."""


class InvalidJunctionError(DomainError):
    """The parts of a junction are valid alone but do not fit together."""


class UnknownMovementError(DomainError):
    """A movement was requested that does not belong to the junction."""

    def __init__(self, junction_id: str, movement_id: str) -> None:
        super().__init__(f"junction {junction_id!r} has no movement {movement_id!r}")
        self.junction_id = junction_id
        self.movement_id = movement_id


class UnknownPhaseError(DomainError):
    """A phase was requested that does not belong to the junction."""

    def __init__(self, junction_id: str, phase_id: str) -> None:
        super().__init__(f"junction {junction_id!r} has no phase {phase_id!r}")
        self.junction_id = junction_id
        self.phase_id = phase_id
