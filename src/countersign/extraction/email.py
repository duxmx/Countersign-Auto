"""The text an extractor reads."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EmailText:
    sender: str
    subject: str
    body: str

    @property
    def text(self) -> str:
        """Subject and body together: what grounding checks against."""
        return f"{self.subject}\n{self.body}"

    @property
    def sender_domain(self) -> str | None:
        _, at, domain = self.sender.rpartition("@")
        return domain.lower() if at else None
