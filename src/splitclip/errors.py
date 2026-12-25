class SplitclipError(Exception):
    """A problem the user can fix. The CLI prints the message without a traceback."""


class Cancelled(SplitclipError):
    """The user stopped a job."""


class Conflict(SplitclipError):
    """Somebody else changed the same thing first."""


def not_started(name: str, error: Exception) -> SplitclipError:
    """Why a program or library did not start. On some Windows 11 computers only programs known to Microsoft may."""
    blocked = getattr(error, "winerror", 0) == 4551 or "Application Control" in str(error)
    return SplitclipError(f"{'Windows blocked' if blocked else 'Could not start'} {name}: {error}")
