"""Subcommand: ``strategy`` — strategy audit queue + approve/reject.

Public entry points:

- :func:`list_strategy_audit_queue` — list pending and reviewed proposals
- :func:`audit_strategy_proposal` — approve or reject a single proposal
"""
from __future__ import annotations

import json
import logging

from ..strategy_rules import load_strategy_proposals, review_strategy_proposal

logger = logging.getLogger(__name__)


def list_strategy_audit_queue() -> str:
    """Return pending and reviewed strategy change proposals as JSON."""
    return json.dumps(load_strategy_proposals(), ensure_ascii=False, indent=2)


def audit_strategy_proposal(
    proposal_id: str,
    *,
    action: str,
    reviewer: str,
    comment: str = "",
) -> str:
    """Approve/reject a strategy change proposal without mutating live config.

    Approval records intent only; it does not mutate live strategy config.
    See :func:`strategy_rules.review_strategy_proposal` for the persistent
    audit queue mechanics.
    """
    record = review_strategy_proposal(
        proposal_id,
        action=action,
        reviewer=reviewer,
        comment=comment,
    )
    return json.dumps(record, ensure_ascii=False, indent=2)
