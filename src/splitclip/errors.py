class SplitclipError(Exception):
    """A problem the user can fix. The CLI prints the message without a traceback."""


class Cancelled(SplitclipError):
    """The user stopped a job."""


class Conflict(SplitclipError):
    """Somebody else changed the same thing first."""
