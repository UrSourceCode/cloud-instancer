"""Executors must converge idempotently, including after partial completion."""

from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Protocol


class Uncertain(RuntimeError):
    """An operation may still be running or its state cannot be trusted."""


class Resources(Enum):
    ABSENT = auto()
    PRESENT = auto()
    UNKNOWN = auto()  # Includes any operation that may still be running.


@dataclass(frozen=True)
class Context:
    generation: str
    snapshot: dict
    secret_ref: Path
    workspace: Path


class Executor(Protocol):
    def apply(self, ctx: Context) -> None: ...
    def setup(self, ctx: Context) -> None: ...
    def check(self, ctx: Context) -> dict | None: ...
    def cleanup(self, ctx: Context) -> None: ...
    def destroy(self, ctx: Context) -> None: ...
    def inspect(self, ctx: Context) -> Resources: ...
