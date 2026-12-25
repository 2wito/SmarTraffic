"""How the services deal with events that are late because something was down."""

from datetime import timedelta
from typing import Final

from smart_traffic.application.analysis import AnalysisPolicy
from smart_traffic.application.ingestion import IngestionPolicy

LONGEST_OUTAGE: Final = timedelta(minutes=15)
"""City time for which the queue or the ingest may be down without losing an event."""

HISTORY: Final = timedelta(hours=24)
"""Older traffic and measurements are deleted."""

INGESTION_POLICY: Final = IngestionPolicy(
    max_clock_skew=timedelta(seconds=10), max_delay=LONGEST_OUTAGE
)
ANALYSIS_POLICY: Final = AnalysisPolicy(settling_time=LONGEST_OUTAGE + timedelta(seconds=30))
