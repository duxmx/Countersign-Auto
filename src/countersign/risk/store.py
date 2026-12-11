"""Storing assessments: insert-only, each citing its extraction and policy version."""

from __future__ import annotations

import sqlite3

from pydantic import BaseModel, ConfigDict

from countersign.db.audit import append_audit
from countersign.db.connection import transaction, utc_now
from countersign.db.errors import DataError
from countersign.extraction.store import latest_extraction_with_id
from countersign.risk.policy import Assessment, assess
from countersign.risk.questionnaire import Questionnaire, build_questionnaire


class NotExtractedError(DataError):
    """The request has no extraction yet, so there are no facts to assess."""

    def __init__(self, request_id: int) -> None:
        super().__init__(f"request {request_id} has not been extracted yet")
        self.request_id = request_id


class NotAssessedError(DataError):
    """The request has no assessment yet, so there is nothing to plan from."""

    def __init__(self, request_id: int) -> None:
        super().__init__(f"request {request_id} has not been assessed yet")
        self.request_id = request_id


class AssessmentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: int
    extraction_id: int
    assessment: Assessment
    questionnaire: Questionnaire


def assess_request(conn: sqlite3.Connection, request_id: int, *, actor: str) -> AssessmentRecord:
    """Assess the latest extraction of a request, store the result and audit it."""
    with transaction(conn):
        found = latest_extraction_with_id(conn, request_id)
        if found is None:
            raise NotExtractedError(request_id)
        extraction_id, extraction = found
        result = assess(extraction.facts)
        questionnaire = build_questionnaire(extraction.facts, result.tier)
        row = conn.execute(
            "INSERT INTO assessments (request_id, extraction_id, policy_version, score, tier,"
            " assessment, questionnaire, created_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                request_id,
                extraction_id,
                result.policy_version,
                result.score,
                result.tier.value,
                result.model_dump_json(),
                questionnaire.model_dump_json(),
                actor,
                utc_now(),
            ),
        ).fetchone()
        append_audit(
            conn,
            actor=actor,
            action="request.assessed",
            entity_type="request",
            entity_id=request_id,
            detail={
                "assessment_id": row["id"],
                "extraction_id": extraction_id,
                "tier": result.tier.value,
                "score": result.score,
                "policy_version": result.policy_version,
                "questions": len(questionnaire.questions),
            },
        )
    return AssessmentRecord(
        request_id=request_id,
        extraction_id=extraction_id,
        assessment=result,
        questionnaire=questionnaire,
    )


def latest_assessment(conn: sqlite3.Connection, request_id: int) -> AssessmentRecord | None:
    row = conn.execute(
        "SELECT * FROM assessments WHERE request_id = ? ORDER BY id DESC LIMIT 1",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    return AssessmentRecord(
        request_id=row["request_id"],
        extraction_id=row["extraction_id"],
        assessment=Assessment.model_validate_json(row["assessment"]),
        questionnaire=Questionnaire.model_validate_json(row["questionnaire"]),
    )
