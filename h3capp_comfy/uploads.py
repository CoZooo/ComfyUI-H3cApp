"""Optional image uploads for H3cApp 0.14.5 and newer.

H3cApp's upload endpoint accepts one still picture at a time.  This module
keeps the temporary ``upload:<id>`` references used by one ComfyUI execution
and removes them after that execution has finished.  A path-mode connection
never enters this module.
"""

from __future__ import annotations

import ipaddress
import mimetypes
import os
from typing import Any
from urllib.parse import urlparse

from .client import H3cAppClient
from .errors import H3cAppError
from .types import H3cReferenceSet

UPLOADABLE_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


def is_loopback_base_url(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def upload_session_for(client: H3cAppClient) -> "ImageUploadSession | None":
    """Build a session according to the connection's image-transfer mode."""

    mode = client.config.image_transfer
    if mode == "path":
        return None
    available = client.uploads_enabled()
    if mode == "upload":
        if not available:
            raise H3cAppError(
                "This connection is set to upload images, but H3cApp reports image uploads "
                "as unavailable. Use H3cApp 0.14.5 or newer, enable uploads in H3cApp, "
                "or set image_transfer to auto or path."
            )
        return ImageUploadSession(client)
    # auto: keep local loopback paths zero-copy; upload for remote instances.
    if available and not is_loopback_base_url(client.config.base_url):
        return ImageUploadSession(client)
    return None


class ImageUploadSession:
    """Upload the images used by one execution, then delete those uploads."""

    def __init__(self, client: H3cAppClient) -> None:
        self.client = client
        self._by_path: dict[str, str] = {}
        self._refs: list[str] = []
        self._closed = False

    def upload(self, path: str) -> str:
        text = str(path or "").strip()
        if not text:
            raise H3cAppError("Cannot upload an empty image path.")
        if text.startswith("upload:"):
            return text
        expanded = os.path.abspath(os.path.expanduser(text))
        key = os.path.realpath(expanded)
        existing = self._by_path.get(key)
        if existing is not None:
            return existing
        result = self.client.upload_image(expanded)
        ref = str(result["ref"])
        self._by_path[key] = ref
        if ref not in self._refs:
            self._refs.append(ref)
        return ref

    def _maybe_upload_local_image(self, value: Any) -> Any:
        """Upload a path only when it names an existing local image file.

        Advanced custom-clip JSON can also contain paths that already live on
        the H3cApp host (or shared filesystem).  Those are left untouched.
        """

        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text or text.startswith("upload:"):
            return value
        expanded = os.path.abspath(os.path.expanduser(text))
        try:
            is_file = os.path.isfile(expanded)
        except OSError:
            is_file = False
        if not is_file:
            return value
        if mimetypes.guess_type(expanded)[0] not in UPLOADABLE_IMAGE_TYPES:
            return value
        return self.upload(expanded)

    def _rewrite_reference_paths(self, value: Any) -> Any:
        if isinstance(value, list):
            return [self._rewrite_reference_paths(item) for item in value]
        if isinstance(value, dict):
            rewritten = dict(value)
            if isinstance(rewritten.get("path"), str):
                rewritten["path"] = self._maybe_upload_local_image(rewritten["path"])
            return rewritten
        return self._maybe_upload_local_image(value)

    def references_to_api(self, refs: H3cReferenceSet) -> list[Any]:
        """Convert an H3cApp reference set, uploading its image entries."""

        result: list[Any] = []
        for item in refs.items:
            if item.kind == "image":
                result.append(self.upload(item.path))
            else:
                result.append(item.to_api())
        return result

    def rewrite_video_payload(self, payload: dict[str, Any]) -> None:
        """Upload top-level frame images and local image paths in custom clips."""

        for key in ("first_frame_path", "last_frame_path"):
            if isinstance(payload.get(key), str) and payload[key]:
                payload[key] = self.upload(payload[key])
        if "reference_paths" in payload:
            payload["reference_paths"] = self._rewrite_reference_paths(
                payload["reference_paths"]
            )
        clips = payload.get("clips")
        if not isinstance(clips, list):
            return
        for clip in clips:
            if not isinstance(clip, dict):
                continue
            for key in ("first_frame_path", "last_frame_path"):
                if isinstance(clip.get(key), str) and clip[key]:
                    clip[key] = self._maybe_upload_local_image(clip[key])
            if "reference_paths" in clip:
                clip["reference_paths"] = self._rewrite_reference_paths(clip["reference_paths"])

    def close(self) -> None:
        """Best-effort deletion; uploads also expire automatically."""

        if self._closed:
            return
        self._closed = True
        refs, self._refs = self._refs, []
        for ref in refs:
            try:
                self.client.delete_upload(ref)
            except H3cAppError:
                # Cleanup must not hide a generation error.  H3cApp also
                # expires uploads after 24 hours.
                pass
