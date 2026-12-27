"""Shared lifecycle adapted from The Ever Given and Neverland's Cave."""

from dataclasses import dataclass
from enum import StrEnum


class State(StrEnum):
    REQUESTED = "REQUESTED"
    APPLYING = "APPLYING"
    PROVISIONING = "PROVISIONING"
    CHECKING = "CHECKING"
    READY = "READY"
    STOPPING = "STOPPING"
    DESTROYING = "DESTROYING"
    DESTROYED = "DESTROYED"
    FAILED = "FAILED"


CREATING = {State.REQUESTED, State.APPLYING, State.PROVISIONING, State.CHECKING}
TRANSITIONS = {
    State.REQUESTED: {State.APPLYING, State.STOPPING, State.FAILED},
    State.APPLYING: {State.PROVISIONING, State.STOPPING, State.FAILED},
    State.PROVISIONING: {State.CHECKING, State.STOPPING, State.FAILED},
    State.CHECKING: {State.READY, State.STOPPING, State.FAILED},
    State.READY: {State.STOPPING},
    State.STOPPING: {State.DESTROYING, State.FAILED},
    State.DESTROYING: {State.DESTROYED, State.FAILED},
    State.FAILED: {State.STOPPING},
    State.DESTROYED: set(),
}


class QuotaError(RuntimeError):
    pass


class Conflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Slot:
    event: str
    platform: str
    challenge: str
    team: str

    def __post_init__(self):
        if any(not isinstance(v, str) or not v.strip() for v in self.key):
            raise ValueError("nonempty slot identifiers required")

    @property
    def key(self):
        return self.event, self.platform, self.challenge, self.team


@dataclass(frozen=True)
class Endpoint:
    kind: str
    host: str
    port: int

    @property
    def url(self):
        default = {"https": 443, "http": 80}.get(self.kind)
        port = "" if self.port == default else f":{self.port}"
        return f"{self.kind}://{self.host}{port}"


@dataclass(frozen=True)
class View:
    generation: str | None = None
    state: State | None = None
    expires_at_ms: int | None = None
    endpoints: tuple[Endpoint, ...] = ()
    instructions: str | None = None
