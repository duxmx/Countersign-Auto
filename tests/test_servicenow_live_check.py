"""The ServiceNow live-check script, run against the emulator.

These prove the script, not ServiceNow: a pass here says the script checks
what it claims to and reports failures plainly, never that the connector
works against a real instance.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import sys
from pathlib import Path

import httpx2
import pytest
from fakes.servicenow import INSTANCE, FakeServiceNow
from fakes.wiring import http_service

from countersign.connectors.models import TicketDraft
from countersign.connectors.servicenow import ServiceNowTicketSystem

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "servicenow_live_check.py"
PASSWORD = "emulator-password-1"


def _load():
    spec = importlib.util.spec_from_file_location("servicenow_live_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


check = _load()


def env_file(tmp_path: Path, password: str = PASSWORD, **overrides: str) -> Path:
    values = {
        "SERVICENOW_INSTANCE_URL": INSTANCE,
        "SERVICENOW_USERNAME": "svc.countersign",
        "SERVICENOW_PASSWORD": password,
        **overrides,
    }
    path = tmp_path / "servicenow.env"
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    return path


def run(path: Path, transport) -> tuple[int, str]:
    out = io.StringIO()
    wiring = check.Wiring(transport=transport, sleep=lambda _: None, rand=lambda: 1.0)
    return check.run(path, out, wiring=wiring), out.getvalue()


def emulator(fake) -> httpx2.MockTransport:
    return httpx2.MockTransport(fake)


def test_every_check_holds_against_a_faithful_instance(tmp_path):
    """Covers: M5-REQ-06a, M6-REQ-06a"""
    fake = FakeServiceNow()
    code, out = run(env_file(tmp_path), emulator(fake))
    assert code == 0, out
    for step in ("sign-in", "file", "fields", "idempotency", "read state", "plan", "execute"):
        assert f"ok    {step}:" in out
    assert "the agent closed request 1" in out
    assert out.rstrip().endswith("Every check held.")
    # One incident from the connector check, one from the full run, both resolved.
    assert fake.count() == 2
    assert {r["state"] for r in fake.records.values()} == {"6"}


def test_no_credential_reaches_the_output(tmp_path):
    """Covers: ADR-0006"""
    code, out = run(env_file(tmp_path), emulator(FakeServiceNow()))
    assert code == 0
    assert PASSWORD not in out
    assert "dev00000" not in out
    assert "devxxxxx.service-now.com" in out


def test_a_second_run_files_new_incidents_instead_of_finding_the_first(tmp_path):
    """Action ids restart at 1 in each scratch database, so without renaming
    the first run's key the second would find its incident and prove nothing.

    Covers: M5-REQ-06a
    """
    fake = FakeServiceNow()
    path = env_file(tmp_path)
    assert run(path, emulator(fake))[0] == 0
    code, out = run(path, emulator(fake))
    assert code == 0, out
    assert fake.count() == 4


def test_an_incident_already_carrying_the_runs_key_stops_the_full_run(tmp_path, monkeypatch):
    """Keys carry a random id per database, so this needs a key fixed in
    advance to happen at all.

    Covers: M5-REQ-06a
    """
    monkeypatch.setattr(check, "ticket_key", lambda conn, action_id: "countersign-action-2")
    fake = FakeServiceNow()
    left_over = ServiceNowTicketSystem(
        http_service("servicenow", fake, base_url=fake.instance, auth=(fake.username, PASSWORD))
    ).create_ticket(
        TicketDraft(idempotency_key="countersign-action-2", summary="left over", description="")
    )
    code, out = run(env_file(tmp_path), emulator(fake))
    assert code == 1
    assert f"FAIL  full run: {left_over.number} already carries the key countersign-action-2" in out
    assert "ok    execute" not in out
    # The left-over and the connector check's incident; the agent filed nothing.
    assert fake.count() == 2


class DropsAField(FakeServiceNow):
    """Ignores ``description`` on create, as the real Table API ignores any
    field it does not know."""

    def _create(self, request, query):
        response = super()._create(request, query)
        for record in self.records.values():
            record.pop("description", None)
        return response


def test_a_field_the_instance_does_not_keep_fails_the_check(tmp_path):
    """Covers: M5-REQ-06a"""
    code, out = run(env_file(tmp_path), emulator(DropsAField()))
    assert code == 1
    assert "FAIL  connector: the instance did not keep: description" in out
    assert "Stopped." in out


class IgnoresState(FakeServiceNow):
    def _update(self, request, record, query):
        state = record["state"]
        response = super()._update(request, record, query)
        record["state"] = state
        return response


def test_a_resolve_that_does_not_take_is_reported(tmp_path):
    """Covers: M6-REQ-06a"""
    code, out = run(env_file(tmp_path), emulator(IgnoresState()))
    assert code == 1
    assert "FAIL  connector: after resolving, the connector read new" in out


def test_a_wrong_password_stops_at_sign_in_without_echoing_it(tmp_path):
    """Covers: ADR-0006"""
    fake = FakeServiceNow()
    code, out = run(env_file(tmp_path, password="typo-password-9"), emulator(fake))
    assert code == 1
    assert "FAIL  sign-in:" in out
    assert "check the username and password" in out
    assert "typo-password-9" not in out
    assert fake.count() == 0


class AcceptsAnyPassword(FakeServiceNow):
    def __call__(self, request):
        right = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        request.headers["Authorization"] = f"Basic {right}"
        return super().__call__(request)


def test_an_instance_that_accepts_a_wrong_password_fails_the_last_check(tmp_path):
    code, out = run(env_file(tmp_path), emulator(AcceptsAnyPassword()))
    assert code == 1
    assert "FAIL  wrong password: the instance accepted a wrong password" in out


def test_a_sleeping_instance_gets_a_hint_to_wake_it(tmp_path):
    def wake_up_page(request):
        return httpx2.Response(200, text="<html>Your instance is hibernating</html>")

    code, out = run(env_file(tmp_path), httpx2.MockTransport(wake_up_page))
    assert code == 1
    assert "FAIL  sign-in:" in out
    assert "wake it from developer.servicenow.com" in out


def test_a_missing_credentials_file_says_where_it_looked(tmp_path):
    code, out = run(tmp_path / "absent.env", emulator(FakeServiceNow()))
    assert code == 2
    assert "no credentials file at" in out


def test_a_missing_setting_is_named_and_no_value_is_shown(tmp_path):
    path = env_file(tmp_path, SERVICENOW_USERNAME="")
    code, out = run(path, emulator(FakeServiceNow()))
    assert code == 2
    assert "does not set SERVICENOW_USERNAME" in out
    assert PASSWORD not in out


def test_the_file_may_have_a_bom_comments_quotes_and_export(tmp_path):
    path = tmp_path / "servicenow.env"
    path.write_text(
        "\ufeff# written by PowerShell\n\n"
        f'export SERVICENOW_INSTANCE_URL="{INSTANCE}/"\n'
        "SERVICENOW_USERNAME='svc.countersign'\n"
        f"SERVICENOW_PASSWORD={PASSWORD}\n",
        encoding="utf-8",
    )
    creds = check.read_env_file(path)
    assert creds == check.Credentials(INSTANCE, "svc.countersign", PASSWORD)


def test_a_plain_http_instance_is_refused(tmp_path):
    path = env_file(tmp_path, SERVICENOW_INSTANCE_URL="http://dev00000.service-now.com")
    with pytest.raises(check.EnvFileError, match="https"):
        check.read_env_file(path)


def test_the_report_scrubs_a_secret_from_any_line():
    out = io.StringIO()
    check.Report(out, ["s3cret-value"]).fail("x", "server said s3cret-value was wrong")
    assert out.getvalue() == "FAIL  x: server said [redacted] was wrong\n"


class EchoesTheCredentials(FakeServiceNow):
    """Repeats whatever credentials it was sent in its 401 message."""

    def _handle(self, request):
        response = super()._handle(request)
        if response.status_code == 401:
            sent = base64.b64decode(request.headers["Authorization"].split()[1]).decode()
            return httpx2.Response(401, json={"error": {"message": f"bad login {sent}"}})
        return response


def test_an_error_that_repeats_the_password_fails_the_last_check(tmp_path):
    """Covers: ADR-0006"""
    code, out = run(env_file(tmp_path), emulator(EchoesTheCredentials()))
    assert code == 1
    assert "FAIL  wrong password: the error repeats a password" in out


def run_by_hand(path: Path, fake, sleep) -> tuple[int, str]:
    out = io.StringIO()
    wiring = check.Wiring(transport=emulator(fake), sleep=sleep, rand=lambda: 1.0)
    return check.run(path, out, wiring=wiring, by_hand=True), out.getvalue()


@pytest.mark.parametrize("state", ["6", "7"], ids=["resolved", "closed"])
def test_by_hand_the_script_waits_for_a_person_to_finish_each_incident(tmp_path, state):
    """Covers: M5-REQ-06a, M6-REQ-06a"""
    fake = FakeServiceNow()
    waits: list[float] = []

    def person_finishes_open_incidents(seconds: float) -> None:
        waits.append(seconds)
        for record in fake.records.values():
            if record["state"] == "1":
                fake.set_state(record["sys_id"], state)

    code, out = run_by_hand(env_file(tmp_path), fake, person_finishes_open_incidents)
    assert code == 0, out
    assert "todo  resolve INC0010001 in ServiceNow now" in out
    assert "todo  resolve INC0010002 in ServiceNow now" in out
    assert "the agent closed request 1" in out
    assert waits == [10.0, 10.0]
    # The script itself changed no state: only the person did.
    assert not [r for r in fake.requests if r.method == "PATCH" and b'"state"' in r.content]


def test_by_hand_an_incident_left_open_fails_after_the_wait(tmp_path):
    waits: list[float] = []
    code, out = run_by_hand(env_file(tmp_path), FakeServiceNow(), waits.append)
    assert code == 1
    assert "FAIL  connector: INC0010001 was not resolved within 15 minutes" in out
    assert len(waits) == 90


class RequiresAResolutionCode(FakeServiceNow):
    """Refuses to resolve, as a data policy does when the user cannot set
    the resolution code."""

    def _update(self, request, record, query):
        if b'"state"' in request.content:
            return httpx2.Response(
                403,
                json={
                    "error": {
                        "message": "Operation Failed",
                        "detail": "Data Policy Exception: \n\tThe following fields are mandatory:"
                        " Resolution code",
                    },
                    "status": "failure",
                },
            )
        return super()._update(request, record, query)


def test_a_refused_resolve_shows_the_reason_and_suggests_resolving_by_hand(tmp_path):
    code, out = run(env_file(tmp_path), emulator(RequiresAResolutionCode()))
    assert code == 1
    assert "The following fields are mandatory: Resolution code" in out
    assert "run with --resolve-by-hand" in out


class SetsNoCaller(FakeServiceNow):
    """Drops ``caller_id``, as an instance would for a user it cannot see."""

    def _create(self, request, query):
        response = super()._create(request, query)
        for record in self.records.values():
            record.pop("caller_id", None)
        return response


def test_an_incident_filed_without_a_caller_fails_the_check(tmp_path):
    code, out = run(env_file(tmp_path), emulator(SetsNoCaller()))
    assert code == 1
    assert "FAIL  connector: no caller was set" in out


def test_by_hand_a_dropped_connection_does_not_end_the_wait(tmp_path):
    """The first live attempt at this stopped when the laptop lost the
    instance for a few minutes in the middle of the wait."""
    fake = FakeServiceNow()
    polls: list[float] = []

    def outage_then_a_person(seconds: float) -> None:
        polls.append(seconds)
        if len(polls) == 1:
            fake.failures.add(httpx2.ConnectError, method="GET", times=8)
        for record in fake.records.values():
            if record["state"] == "1" and len(polls) > 3:
                fake.set_state(record["sys_id"], "6")

    code, out = run_by_hand(env_file(tmp_path), fake, outage_then_a_person)
    assert code == 0, out
    assert out.count("wait  the instance did not answer; still waiting") == 1


def test_the_full_run_says_when_the_caller_is_the_integration_user(tmp_path):
    code, out = run(env_file(tmp_path), emulator(FakeServiceNow()))
    assert code == 0, out
    assert "caller is the integration user" in out
    assert "matching by email was not exercised" in out


def test_the_full_run_checks_the_requester_is_the_caller_when_they_are_a_user(tmp_path):
    """Covers: M5-REQ-06a"""
    fake = FakeServiceNow()
    fake.add_user("j.rivera", email="j.rivera@pharma.example")
    code, out = run(env_file(tmp_path), emulator(fake))
    assert code == 0, out
    assert "caller is the requester, matched by email" in out


class FilesUnderSomeoneElse(FakeServiceNow):
    """Replaces any caller with an unrelated user."""

    def __init__(self):
        super().__init__()
        self.stranger = self.add_user("stranger", email="stranger@corp.example")

    def _create(self, request, query):
        response = super()._create(request, query)
        for record in self.records.values():
            record["caller_id"] = self.stranger
        return response


def test_a_caller_who_is_neither_the_requester_nor_the_integration_user_fails(tmp_path):
    fake = FilesUnderSomeoneElse()
    fake.add_user("j.rivera", email="j.rivera@pharma.example")
    code, out = run(env_file(tmp_path), emulator(fake))
    assert code == 1
    assert "caller is not the requester, who is a user here" in out
