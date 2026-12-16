"""Exception types.

Every error that should reach the model with a readable message derives from
``CatiaMcpError``. The server layer turns them into MCP ``ToolError`` results;
anything else is reported with its COM description (see ``describe_exception``).
"""

from __future__ import annotations


class CatiaMcpError(Exception):
    """Base class for anticipated failures. ``hint`` tells the model what to try next."""

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.hint = hint

    def __str__(self) -> str:
        base = super().__str__()
        return f"{base}\nHint: {self.hint}" if self.hint else base


class CatiaNotAvailableError(CatiaMcpError):
    """CATIA is not running / not registered as a COM server / pywin32 missing."""


class CatiaBusyError(CatiaMcpError):
    """CATIA kept rejecting calls (usually a modal dialog is open)."""


class CatiaDisconnectedError(CatiaMcpError):
    """The CATIA process went away; the session will reconnect on the next call."""


class CatiaTimeoutError(CatiaMcpError):
    """CATIA did not answer within the call timeout."""


class DocumentError(CatiaMcpError):
    """No active document, wrong document type, unknown document name."""


class ReferenceError_(CatiaMcpError):
    """A geometry reference token could not be resolved (or was ambiguous)."""


class FeatureError(CatiaMcpError):
    """A feature failed to build; whatever it left in the tree has been removed."""


class SafetyError(CatiaMcpError):
    """The call needs a higher safety tier or touches a path outside the work dir."""


class ValidationError_(CatiaMcpError):
    """Arguments are syntactically valid but semantically wrong."""
