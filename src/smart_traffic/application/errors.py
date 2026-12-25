"""Errors raised by the use cases and by the adapters behind the ports."""

from smart_traffic.domain.identifiers import JunctionId


class ApplicationError(Exception):
    """Base class for every error raised by the application layer."""


class UnknownJunctionError(ApplicationError):
    """A junction was requested that is not configured in the system."""

    def __init__(self, junction_id: JunctionId) -> None:
        super().__init__(f"unknown junction {junction_id!r}")
        self.junction_id = junction_id


class JunctionAlreadyExistsError(ApplicationError):
    """A junction was added with an identifier that is already in use."""

    def __init__(self, junction_id: JunctionId) -> None:
        super().__init__(f"junction {junction_id!r} already exists")
        self.junction_id = junction_id
