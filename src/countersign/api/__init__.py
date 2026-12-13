"""Countersign's REST API, mounted at ``/api/v1`` beside the dashboard
(M9, ADR-0016)."""

from countersign.api.app import PREFIX, create_api

__all__ = ["PREFIX", "create_api"]
