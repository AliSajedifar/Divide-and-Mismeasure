"""Bind a supplied effective result to its recorded physical attempt."""
from pathlib import Path

from ..contracts import require


def select_attempt(row):
    """Locate the attempt for an already selected output during manifest preparation."""
    output = Path(row["effective_result"]["path"]).resolve()
    attempts = [
        attempt for attempt in row["physical_attempts"]
        if output.is_relative_to(Path(attempt["directory"]).resolve())
    ]
    require(len(attempts) == 1, "SELECTED_ATTEMPT_CONTAINMENT")
    selected = attempts[0]
    if row["route"] == "LOCAL":
        require(selected["completed"] is True, "SELECTED_ATTEMPT_INCOMPLETE")
    return selected
