class SplitclipError(Exception):
    """A problem the user can fix. The CLI prints the message without a traceback."""


class Cancelled(SplitclipError):
    """The user stopped a job."""


class Conflict(SplitclipError):
    """Somebody else changed the same thing first."""


def not_started(name: str, error: Exception) -> SplitclipError:
    """Why a program or library did not start. On some Windows 11 computers only programs known to Microsoft may."""
    # Python has no number for a blocked library, only the words of Windows, in the language of the computer.
    words = ("Application Control", "应用程序控制", "應用程式控制")
    blocked = getattr(error, "winerror", 0) == 4551 or any(w in str(error) for w in words)
    return SplitclipError(f"{'Windows blocked' if blocked else 'Could not start'} {name}: {error}")
