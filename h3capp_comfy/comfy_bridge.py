"""Small, lazy bridges to ComfyUI APIs.

The transport and media modules are usable without importing ComfyUI.  These
helpers are only called while a node executes inside ComfyUI.
"""

from __future__ import annotations

from typing import Any


class _NullProgress:
    def update_absolute(self, value: float, total: float | None = None) -> None:
        return None


def progress_bar(total: int = 1) -> Any:
    try:
        from comfy.utils import ProgressBar
    except Exception:
        return _NullProgress()
    return ProgressBar(total)


def check_interrupt() -> None:
    """Raise ComfyUI's interrupt exception when the user cancelled the prompt."""

    try:
        from comfy.model_management import throw_exception_if_processing_interrupted
    except Exception:
        return
    throw_exception_if_processing_interrupted()


def video_from_file(path: str) -> Any:
    """Wrap a file already produced by H3cApp in ComfyUI's current VIDEO type."""

    try:
        from comfy_api.latest import InputImpl
    except Exception as exc:  # pragma: no cover - only outside ComfyUI
        raise RuntimeError(
            "ComfyUI's current VideoInput API is required to return a VIDEO output."
        ) from exc
    return InputImpl.VideoFromFile(path)
