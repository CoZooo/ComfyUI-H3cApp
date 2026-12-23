"""Errors raised by the H3cApp client and ComfyUI nodes."""

from __future__ import annotations

from typing import Any


class H3cAppError(RuntimeError):
    """An error reported by, or while talking to, the H3cApp backend."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        body: Any = None,
    ) -> None:
        self.message = str(message)
        self.status = status
        self.body = body
        super().__init__(self.message)

    def __str__(self) -> str:
        if self.status is not None:
            return f"H3cApp API error ({self.status}): {self.message}"
        return self.message


class H3cAppConnectionError(H3cAppError):
    """The H3cApp HTTP service could not be reached."""


class H3cAppCompatibilityError(H3cAppError):
    """The connected H3cApp API is older than this plugin supports."""


class H3cAppCancelled(H3cAppError):
    """A task was cancelled locally (ComfyUI interrupt or timeout)."""


class H3cAppTaskError(H3cAppError):
    """An H3cApp job or file operation reached a failed/cancelled state."""
