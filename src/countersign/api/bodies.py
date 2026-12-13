"""What clients send: validated before any operation runs (M9-REQ-04)."""

from __future__ import annotations

from datetime import UTC
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# RFC 5322 caps a header line at 998 characters; a message ID or subject
# is one header.
HEADER_MAX = 998
# An address: something, one @, something, no spaces. Enough to refuse
# garbage; whether the mailbox exists is the mail server's business.
ADDRESS = r"^[^@\s]+@[^@\s]+$"


class IntakeBody(BaseModel):
    """A vendor request from another system, shaped like the email the
    inbox would have stored."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_message_id: Annotated[
        str,
        Field(
            min_length=1,
            max_length=HEADER_MAX,
            description=(
                "The source system's ID for this request. Sending the same ID again"
                " stores nothing new."
            ),
        ),
    ]
    sender: Annotated[
        str,
        Field(
            min_length=3,
            max_length=320,
            pattern=ADDRESS,
            description="The requester's address. Questionnaire emails go here once approved.",
        ),
    ]
    subject: Annotated[str, Field(min_length=1, max_length=HEADER_MAX)]
    body: Annotated[str, Field(min_length=1, max_length=100_000)]
    received_at: Annotated[
        AwareDatetime, Field(description="When the request arrived, with its time zone.")
    ]

    def received_at_utc(self) -> str:
        """The time as the inbox stores it: UTC, so stored times sort in
        time order (M9-REQ-04c)."""
        return self.received_at.astimezone(UTC).isoformat()
