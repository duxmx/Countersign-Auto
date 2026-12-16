"""The Graph live-check script, run against the emulator.

These prove the script, not Microsoft Graph: a pass here says the script
checks what it claims to and reports failures plainly, never that the
connector works against a real mailbox.
"""

from __future__ import annotations

import importlib.util
import io
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
from fakes.graph import FakeGraph

from countersign.connectors.models import InboundEmail

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "graph_live_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("graph_live_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


check = _load()


def env_file(tmp_path: Path, fake: FakeGraph, **extra: str) -> Path:
    values = {"GRAPH_CLIENT_ID": fake.public_client_id, **extra}
    path = tmp_path / "graph.env"
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    return path


def inbox(fake: FakeGraph, count: int = 2) -> FakeGraph:
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    for n in range(count):
        fake.deliver(
            InboundEmail(
                message_id=f"<test-{n}@gmail.example>",
                sender="requester@gmail.example",
                subject=f"Vendor review {n}",
                body="Please review Brightwater Analytics for customer names and emails.",
                received_at=start + timedelta(minutes=n),
            )
        )
    return fake


def run(tmp_path: Path, fake: FakeGraph, sleeps: list[float] | None = None) -> tuple[int, str]:
    out = io.StringIO()
    wiring = check.Wiring(
        transport=httpx2.MockTransport(fake),
        sleep=(sleeps if sleeps is not None else []).append,
        rand=lambda: 1.0,
    )
    code = check.run(env_file(tmp_path, fake), out, wiring=wiring)
    return code, out.getvalue()


def test_every_check_holds_against_a_faithful_mailbox(tmp_path):
    """Covers: M5-REQ-06b, M5-REQ-07, JD-R2"""
    code, output = run(tmp_path, inbox(FakeGraph()))
    assert code == 0, output
    for stage in ("sign-in", "read", "since", "send", "poll", "idempotency", "execute"):
        assert f"ok    {stage}:" in output
    assert "ok    bad token: refused with HTTP 401" in output
    assert output.rstrip().endswith("Every check held.")


def test_the_sign_in_waits_for_the_person_and_asks_only_for_what_it_needs(tmp_path):
    """Covers: M5-REQ-06b"""
    fake = inbox(FakeGraph(pending_polls=3))
    sleeps: list[float] = []
    code, output = run(tmp_path, fake, sleeps)
    assert code == 0, output
    assert "enter the code EMUL8TOR" in output
    assert sleeps[:4] == [5.0] * 4  # three pending answers, then the token
    (asked,) = fake.device_code_requests
    assert asked["scope"].split() == [
        "https://graph.microsoft.com/Mail.Read",
        "https://graph.microsoft.com/Mail.Send",
        "https://graph.microsoft.com/User.Read",
    ]


def test_nothing_is_sent_to_anyone_but_the_test_mailbox(tmp_path):
    """The full run rejects every proposal but its own request's
    questionnaire, so the other senders in the inbox get nothing.

    Covers: M5-REQ-06b, JD-S3"""
    fake = inbox(FakeGraph())
    code, output = run(tmp_path, fake)
    assert code == 0, output
    sent = fake.sent()
    assert len(sent) == 2  # the script's request, then the questionnaire
    assert all(e.to == (fake.mailbox,) for e in sent)
    assert sent[1].subject.startswith("Vendor risk review:")


def test_no_secret_reaches_the_output(tmp_path):
    """The token, the client ID and the mailbox's address are scrubbed.

    Covers: M5-REQ-05b"""
    fake = inbox(FakeGraph())
    code, output = run(tmp_path, fake)
    assert code == 0, output
    assert "emulated-user-token" not in output
    assert fake.public_client_id not in output
    assert fake.mailbox not in output


def test_an_empty_inbox_stops_at_read_with_a_hint(tmp_path):
    """Covers: M5-REQ-06b"""
    code, output = run(tmp_path, FakeGraph())
    assert code == 1
    assert "FAIL  read: the inbox is empty; send the test emails first (check Junk too)" in output
    assert "ok    send" not in output


def test_a_declined_sign_in_stops_the_run(tmp_path):
    """Covers: M5-REQ-06b"""
    fake = inbox(FakeGraph())
    fake.declines = True
    code, output = run(tmp_path, fake)
    assert code == 1
    assert "FAIL  sign-in: sign-in ended: authorization_declined" in output


def test_a_token_without_mail_send_names_the_missing_permission(tmp_path):
    """Covers: M5-REQ-06b"""
    fake = inbox(FakeGraph())
    fake.granted_scope = (
        "https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/User.Read"
    )
    code, output = run(tmp_path, fake)
    assert code == 1
    assert "the token lacks Mail.Send" in output


def test_mail_that_never_arrives_fails_after_the_wait(tmp_path):
    """Covers: M5-REQ-06b"""
    fake = inbox(FakeGraph())
    fake.delivers_to_self = False
    sleeps: list[float] = []
    code, output = run(tmp_path, fake, sleeps)
    assert code == 1
    assert "FAIL  send: the message sent to the mailbox did not arrive in 180s" in output
    assert sleeps.count(check.ARRIVAL_POLL_S) >= check.ARRIVAL_WAIT_S / check.ARRIVAL_POLL_S


def test_an_unregistered_app_stops_at_sign_in(tmp_path):
    """Covers: M5-REQ-06b"""
    fake = inbox(FakeGraph())
    out = io.StringIO()
    wiring = check.Wiring(transport=httpx2.MockTransport(fake), sleep=lambda s: None)
    path = env_file(tmp_path, fake, GRAPH_CLIENT_ID="00000000-0000-0000-0000-000000000000")
    assert check.run(path, out, wiring=wiring) == 1
    assert "could not start the sign-in: unauthorized_client" in out.getvalue()


def test_a_missing_settings_file_says_where_it_looked(tmp_path):
    """Covers: M5-REQ-06b"""
    out = io.StringIO()
    assert check.run(tmp_path / "nope.env", out) == 2
    assert f"no settings file at {tmp_path / 'nope.env'}" in out.getvalue()


def test_a_missing_client_id_or_a_bad_authority_is_named(tmp_path):
    """Covers: M5-REQ-06b"""
    path = tmp_path / "graph.env"
    path.write_text("# nothing\n", encoding="utf-8")
    out = io.StringIO()
    assert check.run(path, out) == 2
    assert "does not set GRAPH_CLIENT_ID" in out.getvalue()
    path.write_text("GRAPH_CLIENT_ID=x\nGRAPH_AUTHORITY=organizations\n", encoding="utf-8-sig")
    out = io.StringIO()
    assert check.run(path, out) == 2
    assert "GRAPH_AUTHORITY must be consumers or common" in out.getvalue()


def test_page_links_not_followed_to_the_end_fail_the_read(tmp_path, monkeypatch):
    """Paging is checked, not assumed: a connector that stopped after one
    page would read fewer messages one per page than in one page.

    Covers: M5-REQ-06b"""
    from countersign.connectors import graph

    monkeypatch.setattr(graph, "MAX_PAGES", 1)
    code, output = run(tmp_path, inbox(FakeGraph(), count=3))
    assert code == 1
    assert "FAIL  read: one per page gave 1 message(s), one page gave 3" in output
