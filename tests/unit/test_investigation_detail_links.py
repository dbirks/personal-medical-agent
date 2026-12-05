from __future__ import annotations

from types import SimpleNamespace

import pytest

from health_research.api.routes_investigations import get_investigation
from health_research.domain.research import ResearchObjective
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.workspaces import WorkspaceRepo


@pytest.fixture
def linked_investigations(db):
    ws = WorkspaceRepo(db).create("Testy McFixture", "synthetic")
    repo = InvestigationRepo(db)
    review = repo.create(
        ws.id,
        ResearchObjective(
            question="Fictional review",
            motivation="Fixture",
            expected_contribution="Fixture",
            mode="independent_review",
            context_policy="fresh_evidence",
        ),
        "user",
        1,
        0,
    )
    reconciliation = repo.create(
        ws.id,
        ResearchObjective(
            question="Fictional reconciliation",
            motivation="Fixture",
            expected_contribution="Fixture",
            mode="consolidation",
            context_policy="informed",
        ),
        "system_event",
        1,
        0,
        parent_id=review.id,
        dedupe_key=f"reconcile:{review.id}",
    )
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(services=SimpleNamespace(db=db))))
    return request, review.id, reconciliation.id


def test_review_links_to_reconciliation(linked_investigations):
    request, review, reconciliation = linked_investigations
    detail = get_investigation(review, request)
    assert detail.reconciliation_id == reconciliation
    assert detail.reconciles_review_id is None


def test_reconciliation_links_to_review(linked_investigations):
    request, review, reconciliation = linked_investigations
    detail = get_investigation(reconciliation, request)
    assert detail.reconciles_review_id == review
    assert detail.reconciliation_id is None
