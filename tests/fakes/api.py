"""Calling the REST API in tests."""

from __future__ import annotations

from countersign.api.problems import MODELS, Problem

PROBLEM = "application/problem+json"


def bearer(issued) -> dict[str, str]:
    """The header that authenticates as ``issued``'s principal."""
    return {"Authorization": f"Bearer {issued.raw_key}"}


def assert_problem(response, status):
    """An RFC 9457 problem with ``status``, in the shape the contract
    documents for it; returns its body."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == status
    assert body["title"]
    assert body["detail"]
    MODELS.get(status, Problem).model_validate(body)
    return body
