"""Use case: keep the stored alerts in step with the queues."""

import logging
from collections.abc import Mapping
from datetime import datetime

from smart_traffic.application.ports import AlertRepository
from smart_traffic.domain.alert import AlertRule
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.vehicle_queue import VehicleQueue

logger = logging.getLogger(__name__)


class AlertMonitor:
    """Opens an alert when a wait becomes abnormal, and closes it when it ends."""

    def __init__(self, alerts: AlertRepository, rule: AlertRule) -> None:
        self._alerts = alerts
        self._rule = rule

    def update(
        self, junction: Junction, queues: Mapping[MovementId, VehicleQueue], now: datetime
    ) -> None:
        """Compare every movement with its active alert, and store the changes."""
        limit = self._rule.limit(junction.timing)
        active_alerts = {
            alert.movement_id: alert for alert in self._alerts.list_active(junction.junction_id)
        }
        for movement_id, queue in queues.items():
            active = active_alerts.get(movement_id)
            location = (junction.junction_id, movement_id)
            current = self._rule.evaluate(location, queue, active, limit, now)
            if current == active:
                continue
            if active is not None:
                self._alerts.resolve(active, now)
                logger.info("alert resolved: %s at %s/%s", active.kind, *location)
            if current is not None:
                self._alerts.open(current)
                logger.warning("alert opened: %s at %s/%s", current.kind, *location)
