"""An in-memory ServiceNow Table API, for the incident table.

Implements only what ``ServiceNowTicketSystem`` and the live-check script
(``scripts/servicenow_live_check.py``) call, from the public Table API
documentation: create, read by sys_id, update by sys_id (PATCH, used by the
script to resolve an incident as a person would), and list with an encoded
query of ``field=value`` conditions and ``ORDERBY``. ``sys_user`` can be
listed, to find a caller; ``caller_id`` must name a user that exists. It is strict where the real API
is lenient (unknown fields are an error here, ignored there) so that a typo
in the connector fails a test instead of being silently dropped.
"""

from __future__ import annotations

import base64
import itertools
import json
import uuid
from urllib.parse import parse_qs, unquote

import httpx2

from fakes.failures import FailureQueue

INSTANCE = "https://dev00000.service-now.com"
WRITABLE = {
    "short_description",
    "description",
    "urgency",
    "impact",
    "correlation_id",
    "correlation_display",
    "caller_id",
}
# What the live-check script changes on an existing incident.
UPDATABLE = {"state", "close_code", "close_notes", "correlation_id"}


def _error(status: int, message: str, detail: str = "") -> httpx2.Response:
    return httpx2.Response(
        status, json={"error": {"message": message, "detail": detail}, "status": "failure"}
    )


class FakeServiceNow:
    def __init__(
        self, *, username: str = "svc.countersign", password: str = "emulator-password-1"
    ) -> None:
        self.instance = INSTANCE
        self.username = username
        self.password = password
        self.records: dict[str, dict[str, str]] = {}
        self.users: dict[str, dict[str, str]] = {}
        self.add_user(username, email="")
        self.requests: list[httpx2.Request] = []
        self.failures = FailureQueue()
        self._numbers = itertools.count(10001)
        self._clock = itertools.count(1)

    # The outside world --------------------------------------------------------

    def set_state(self, sys_id: str, state: str) -> None:
        self.records[sys_id]["state"] = state

    def count(self) -> int:
        return len(self.records)

    def add_user(self, user_name: str, *, email: str, active: bool = True) -> str:
        sys_id = uuid.uuid4().hex
        self.users[sys_id] = {
            "sys_id": sys_id,
            "user_name": user_name,
            "email": email,
            "active": "true" if active else "false",
        }
        return sys_id

    # Transport ----------------------------------------------------------------

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.failures.run(request, self._handle)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        expected = "Basic " + base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        if request.headers.get("Authorization") != expected:
            return _error(401, "User Not Authenticated", "Required to provide Auth information")
        if "application/json" not in request.headers.get("Accept", ""):
            return _error(406, "Accept header must ask for JSON")

        raw_path, _, raw_query = request.url.raw_path.decode().partition("?")
        segments = [unquote(s) for s in raw_path.strip("/").split("/")]
        query = {k: v[0] for k, v in parse_qs(raw_query).items()}
        if segments[:3] != ["api", "now", "table"] or len(segments) not in (4, 5):
            return _error(400, "Invalid path")
        if segments[3] == "sys_user" and len(segments) == 4 and request.method == "GET":
            return self._list(self.users, query)
        if segments[3] != "incident":
            return _error(400, "Invalid table", segments[3])

        if len(segments) == 5:
            if request.method not in ("GET", "PATCH"):
                return _error(405, "Method not allowed")
            record = self.records.get(segments[4])
            if record is None:
                return _error(
                    404,
                    "No Record found",
                    "Record doesn't exist or ACL restricts the record retrieval",
                )
            if request.method == "PATCH":
                return self._update(request, record, query)
            return httpx2.Response(200, json={"result": self._fields(record, query)})
        if request.method == "GET":
            return self._list(self.records, query)
        if request.method == "POST":
            return self._create(request, query)
        return _error(405, "Method not allowed")

    def _create(self, request: httpx2.Request, query: dict[str, str]) -> httpx2.Response:
        if request.headers.get("Content-Type") != "application/json":
            return _error(415, "Content-Type must be application/json")
        body = json.loads(request.content)
        if not isinstance(body, dict) or set(body) - WRITABLE:
            return _error(400, "Unknown fields", ",".join(sorted(set(body) - WRITABLE)))
        if not body.get("short_description"):
            return _error(400, "short_description is required")
        if "caller_id" in body and body["caller_id"] not in self.users:
            return _error(400, "caller_id is not a user", str(body["caller_id"]))
        sys_id = uuid.uuid4().hex
        record = {
            **{k: str(v) for k, v in body.items()},
            "sys_id": sys_id,
            "number": f"INC{next(self._numbers):07d}",
            "state": "1",
            "sys_created_on": f"2026-12-11 09:{next(self._clock):05d}",
        }
        self.records[sys_id] = record
        return httpx2.Response(201, json={"result": self._fields(record, query)})

    def _update(
        self, request: httpx2.Request, record: dict[str, str], query: dict[str, str]
    ) -> httpx2.Response:
        if request.headers.get("Content-Type") != "application/json":
            return _error(415, "Content-Type must be application/json")
        body = json.loads(request.content)
        if not isinstance(body, dict) or set(body) - UPDATABLE:
            return _error(400, "Unknown fields", ",".join(sorted(set(body) - UPDATABLE)))
        record.update({k: str(v) for k, v in body.items()})
        return httpx2.Response(200, json={"result": self._fields(record, query)})

    def _list(self, table: dict[str, dict[str, str]], query: dict[str, str]) -> httpx2.Response:
        rows = list(table.values())
        order = None
        for condition in query.get("sysparm_query", "").split("^"):
            if not condition:
                continue
            if condition.startswith("ORDERBY"):
                order = condition.removeprefix("ORDERBY")
                continue
            field, sep, value = condition.partition("=")
            if not sep:
                return _error(400, "Unsupported query", condition)
            rows = [r for r in rows if r.get(field, "") == value]
        if order:
            rows.sort(key=lambda r: r.get(order, ""))
        if "sysparm_limit" in query:
            rows = rows[: int(query["sysparm_limit"])]
        return httpx2.Response(200, json={"result": [self._fields(r, query) for r in rows]})

    @staticmethod
    def _fields(record: dict[str, str], query: dict[str, str]) -> dict[str, str]:
        if "sysparm_fields" not in query:
            return dict(record)
        wanted = query["sysparm_fields"].split(",")
        return {f: record.get(f, "") for f in wanted}
