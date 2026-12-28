"""Text-only adapters. None is an explicit no-answer signal, never a missing item."""

from collections.abc import Sequence
from typing import Protocol

NO_ANSWER = None


class SimulationError(RuntimeError):
    pass


class Interaction(Protocol):
    def ask(self, prompt: str, attempt: int) -> str | None: ...
    def tell(self, message: str) -> None: ...


class Scripted:
    def __init__(self, responses: Sequence[str | None]):
        if isinstance(responses, str) or any(
            x is not None and not isinstance(x, str) for x in responses
        ):
            raise ValueError("Expected a sequence of text or explicit null responses")
        self.responses = tuple(responses)
        self.history: list[str] = []

    def ask(self, prompt: str, attempt: int) -> str | None:
        if attempt > len(self.responses):
            raise SimulationError(f"Missing scripted response for attempt {attempt}")
        raw = self.responses[attempt - 1]
        if raw is NO_ANSWER:
            self.history.append("Event: No answer")
        else:
            self.history.extend([f"Agent: {prompt}", f"Customer: {raw}"])
        return raw

    def tell(self, message: str) -> None:
        self.history.append(f"Agent: {message}")


class Terminal:
    def ask(self, prompt: str, attempt: int) -> str | None:
        print(f"Attempt {attempt} | Agent: {prompt}")
        raw = input("Customer (:silence for no answer): ")
        return NO_ANSWER if raw.strip() == ":silence" else raw

    def tell(self, message: str) -> None:
        print(f"Agent: {message}")
