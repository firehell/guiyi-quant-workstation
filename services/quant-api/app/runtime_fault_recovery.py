"""Shared host constraints for supervised service handoff."""

from app.runtime_cohort import CALENDARS as CALENDARS, CONTINUOUS as CONTINUOUS


class FaultRecoveryError(RuntimeError):
    pass


def require(value, code):
    if not value:
        raise FaultRecoveryError(code)
