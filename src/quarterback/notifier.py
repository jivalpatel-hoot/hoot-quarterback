"""Escalation notifier. A stub interface for now; wire to paging, email or the practice queue.

Notifications carry ids and roles only. The handoff note stays in the database and dashboard.
"""

from __future__ import annotations

import logging
from typing import Protocol

from quarterback.twin import Escalation

log = logging.getLogger(__name__)


class Notifier(Protocol):
    async def notify(self, escalation: Escalation) -> None: ...


class LoggingNotifier:
    async def notify(self, escalation: Escalation) -> None:
        log.warning(
            "escalation raised",
            extra={
                "escalation_id": escalation.escalation_id,
                "patient_id": escalation.patient_id,
                "account_id": escalation.account_id,
                "assignee_role": escalation.assignee_role,
                "categories": ",".join(escalation.categories),
            },
        )


class RecordingNotifier:
    """Test double."""

    def __init__(self) -> None:
        self.sent: list[Escalation] = []

    async def notify(self, escalation: Escalation) -> None:
        self.sent.append(escalation)
