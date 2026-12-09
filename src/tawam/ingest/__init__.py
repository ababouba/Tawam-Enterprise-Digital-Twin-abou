"""Ingestion: validate, dedupe, append, dead-letter.

SPDX-License-Identifier: Apache-2.0

The rule: the twin never guesses. An event that cannot be validated is not "cleaned", it is
rejected with a reason a human can read, and it lands in the dead-letter table where the
data steward can find it. A rejected event never changes state.
"""

from tawam.ingest.ingester import Ingester, IngestSummary, ValidationError

__all__ = ["IngestSummary", "Ingester", "ValidationError"]
