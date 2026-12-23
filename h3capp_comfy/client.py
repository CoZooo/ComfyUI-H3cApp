"""Stdlib-only HTTP client for H3cApp's native local API.

No inference code or model state lives here.  The client only submits paths,
JSON parameters and job control requests to an already-installed H3cApp
instance, and reads the real job/status objects that H3cApp returns.
"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

from .errors import (
    H3cAppCancelled,
    H3cAppCompatibilityError,
    H3cAppConnectionError,
    H3cAppError,
    H3cAppTaskError,
)
from .types import API_VERSION, H3cAppConnectionConfig

JOB_TERMINAL_STATES = {"completed", "failed", "cancelled", "interrupted"}


def _short_error_body(payload: Any, fallback: str = "") -> str:
    if isinstance(payload, dict):
        for key in ("error", "message", "detail", "reason"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return json.dumps(payload, ensure_ascii=False)[:2000]
    if payload is not None:
        return str(payload)[:2000]
    return fallback or "request failed"


class H3cAppClient:
    """One short-lived client for one H3cApp base URL.

    A token file is re-read for every request so an H3cApp restart, which can
    regenerate its token, does not leave ComfyUI holding a stale credential.
    """

    def __init__(self, config: H3cAppConnectionConfig) -> None:
        self.config = config
        self._capabilities: dict[str, Any] | None = None
        self._operation_message_baseline: Any = None

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    def _token(self) -> str:
        explicit = (self.config.token or "").strip()
        if explicit:
            return explicit
        import os

        env_token = (os.getenv("H3CAPP_TOKEN") or "").strip()
        if env_token:
            return env_token
        path = self.config.resolved_token_file()
        try:
            with open(path, "r", encoding="utf-8") as handle:
                token = handle.read().strip()
        except FileNotFoundError as exc:
            raise H3cAppError(
                "H3cApp API token was not found. In H3cApp enable its local API "
                f"(it is off by default), or set the token/token-file input. Looked for: {path}"
            ) from exc
        except OSError as exc:
            raise H3cAppError(f"Could not read the H3cApp API token file {path}: {exc}") from exc
        if not token:
            raise H3cAppError(f"The H3cApp API token file is empty: {path}")
        return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        query: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = self.config.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(
                {key: value for key, value in query.items() if value is not None}
            )
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer " + self._token(),
            "User-Agent": "ComfyUI-H3cApp",
        }
        data: bytes | None = None
        if body is not None and raw_body is not None:
            raise H3cAppError("A request cannot have both a JSON body and a raw body.")
        if raw_body is not None:
            data = raw_body
            if content_type:
                headers["Content-Type"] = content_type
        elif body is not None:
            try:
                data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise H3cAppError(f"Could not encode the H3cApp request body: {exc}") from exc
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.config.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            payload: Any = None
            if raw:
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = raw.decode("utf-8", errors="replace")
            message = _short_error_body(payload, exc.reason or "HTTP error")
            raise H3cAppError(message, status=exc.code, body=payload) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise H3cAppConnectionError(
                f"Could not reach H3cApp at {self.config.base_url} ({method} {path}): {reason}"
            ) from exc
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise H3cAppError(
                f"H3cApp returned a non-JSON response for {method} {path}: "
                f"{raw[:300].decode('utf-8', errors='replace')}"
            ) from exc

    # ------------------------------------------------------------------
    # Discovery / health
    # ------------------------------------------------------------------
    def capabilities(self, *, refresh: bool = False) -> dict[str, Any]:
        if self._capabilities is None or refresh:
            payload = self._request("GET", "/api/capabilities")
            if not isinstance(payload, dict):
                raise H3cAppError("H3cApp returned an invalid capabilities object.")
            self._capabilities = payload
        return self._capabilities

    def uploads_enabled(self) -> bool:
        """Return whether this H3cApp instance currently accepts image uploads."""

        uploads = self.capabilities().get("uploads")
        return isinstance(uploads, dict) and uploads.get("enabled") is True

    def compatibility(self) -> dict[str, Any]:
        caps = self.capabilities()
        raw = caps.get("api_version")
        try:
            version = int(raw)
        except (TypeError, ValueError):
            return {
                "compatible": False,
                "api_version": raw,
                "message": "H3cApp did not report a numeric api_version; this plugin requires API v4 or newer.",
            }
        if version < API_VERSION:
            return {
                "compatible": False,
                "api_version": version,
                "message": f"H3cApp API v{version} is older than the supported API v{API_VERSION}.",
            }
        if version == API_VERSION:
            message = f"Compatible: H3cApp API v{version} (tested API surface)."
        else:
            message = (
                f"H3cApp reports API v{version}; this plugin was tested against API v{API_VERSION}. "
                "Only the v4 subset is used."
            )
        return {"compatible": True, "api_version": version, "message": message}

    def ensure_compatible(self) -> dict[str, Any]:
        result = self.compatibility()
        if not result.get("compatible"):
            raise H3cAppCompatibilityError(str(result.get("message", "Unsupported H3cApp API version.")))
        return result

    def status(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/status")
        if not isinstance(payload, dict):
            raise H3cAppError("H3cApp returned an invalid status object.")
        return payload

    # ------------------------------------------------------------------
    # Catalogs
    # ------------------------------------------------------------------
    def models(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/models")
        if not isinstance(payload, list):
            raise H3cAppError("H3cApp returned an invalid model list.")
        return [item for item in payload if isinstance(item, dict)]

    def select_model(self, model_id: str) -> Any:
        return self._request("POST", "/api/models/select", body={"id": model_id})

    def loras(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/loras")
        if not isinstance(payload, list):
            raise H3cAppError("H3cApp returned an invalid LoRA list.")
        return [item for item in payload if isinstance(item, dict)]

    def text_encoders(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/text-encoders")
        if not isinstance(payload, dict) or not isinstance(payload.get("text_encoders"), list):
            raise H3cAppError("H3cApp returned an invalid text-encoder catalog.")
        return payload

    def upscalers(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/upscalers")
        if not isinstance(payload, list):
            raise H3cAppError("H3cApp returned an invalid upscaler list.")
        return [item for item in payload if isinstance(item, dict)]

    def refmods(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/refmods")
        if not isinstance(payload, list):
            raise H3cAppError("H3cApp returned an invalid RefMod list.")
        return [item for item in payload if isinstance(item, dict)]

    def image_models(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/image-models")
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            for key in ("image_models", "models"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
        raise H3cAppError("H3cApp returned an invalid image-model list.")

    # ------------------------------------------------------------------
    # Image uploads (H3cApp 0.14.5+)
    # ------------------------------------------------------------------
    def upload_image(self, path: str) -> dict[str, Any]:
        """Upload one still image with the native multipart upload endpoint."""

        file_path = os.path.abspath(os.path.expanduser(str(path or "")))
        if not os.path.isfile(file_path):
            raise H3cAppError(f"Cannot upload image: file not found: {file_path}")
        content_type = mimetypes.guess_type(file_path)[0] or ""
        if content_type not in ("image/png", "image/jpeg", "image/webp"):
            raise H3cAppError(
                "H3cApp uploads accept PNG, JPEG, or WebP still images. "
                f"Unsupported file: {file_path}"
            )
        try:
            with open(file_path, "rb") as handle:
                picture = handle.read()
        except OSError as exc:
            raise H3cAppError(f"Could not read the image to upload ({file_path}): {exc}") from exc
        if not picture:
            raise H3cAppError(f"Cannot upload an empty image file: {file_path}")

        boundary = "----ComfyUIH3cApp" + uuid.uuid4().hex
        filename = (
            os.path.basename(file_path)
            .replace("\\", "_")
            .replace('"', "_")
            .replace("\r", "_")
            .replace("\n", "_")
        )
        prefix = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
        # H3cApp's upload body deadline is 120 s; its ordinary request timeout
        # (30 s) is too short for a maximum-size picture on a slow link.
        timeout = max(float(self.config.timeout), 125.0)
        result = self._request(
            "POST",
            "/api/uploads",
            raw_body=prefix + picture + suffix,
            content_type=f"multipart/form-data; boundary={boundary}",
            timeout=timeout,
        )
        if not isinstance(result, dict) or not isinstance(result.get("ref"), str):
            raise H3cAppError("H3cApp accepted the image upload but returned no upload reference.")
        ref = str(result["ref"])
        if not ref.startswith("upload:"):
            raise H3cAppError("H3cApp returned an invalid image upload reference.")
        return result

    def delete_upload(self, upload: str) -> Any:
        """Delete one temporary upload, accepting either its ref or its id."""

        value = str(upload or "").strip()
        if value.startswith("upload:"):
            value = value[len("upload:") :]
        if not value:
            raise H3cAppError("An upload id or upload:<id> reference is required.")
        return self._request(
            "DELETE",
            "/api/uploads/" + urllib.parse.quote(value, safe=""),
        )

    # ------------------------------------------------------------------
    # Validation and generation
    # ------------------------------------------------------------------
    def validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._request("POST", "/api/validate", body=payload)
        if not isinstance(result, dict):
            raise H3cAppError("H3cApp returned an invalid validation response.")
        return result

    def submit_generate(
        self,
        payload: dict[str, Any],
        *,
        client_request_id: str | None = None,
        check_interrupt: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        body = dict(payload)
        if client_request_id:
            body["client_request_id"] = client_request_id
        request_id = str(body.get("client_request_id") or "")
        if not request_id:
            request_id = uuid.uuid4().hex
            body["client_request_id"] = request_id
        # A lost POST reply is safe to recover: same client_request_id plus
        # same body is idempotent on H3cApp.  Retry only transport failures.
        last_connection_error: H3cAppConnectionError | None = None
        for attempt in range(3):
            if check_interrupt:
                check_interrupt()
            try:
                result = self._request("POST", "/api/generate", body=body)
                if isinstance(result, dict) and result.get("job_id"):
                    return result
                # A 2xx reply without a job_id is not enough to follow a job.
                raise H3cAppError("H3cApp accepted /api/generate but returned no job_id.")
            except H3cAppConnectionError as exc:
                last_connection_error = exc
                try:
                    found = self.find_job_by_client_id(request_id)
                except H3cAppConnectionError:
                    found = None
                if found is not None:
                    return found
                if attempt < 2:
                    time.sleep(self.config.poll_interval * (attempt + 1))
                    continue
        assert last_connection_error is not None
        raise H3cAppConnectionError(
            f"Could not submit the H3cApp job and could not find it by client_request_id "
            f"{request_id!r}. Check H3cApp and query /api/jobs before retrying; original error: "
            f"{last_connection_error.message}"
        )

    def find_job_by_client_id(self, client_request_id: str) -> dict[str, Any] | None:
        try:
            payload = self._request(
                "GET", "/api/jobs", query={"client_request_id": client_request_id}
            )
        except H3cAppError as exc:
            if exc.status == 404:
                return None
            raise
        if isinstance(payload, dict) and payload.get("job_id"):
            return payload
        if isinstance(payload, dict) and isinstance(payload.get("job"), dict):
            return payload["job"]
        return None

    def get_job(self, job_id: str) -> dict[str, Any]:
        payload = self._request(
            "GET", "/api/jobs/" + urllib.parse.quote(str(job_id), safe="")
        )
        if not isinstance(payload, dict):
            raise H3cAppError("H3cApp returned an invalid job object.")
        return payload

    def cancel_job(self, job_id: str) -> Any:
        return self._request("POST", "/api/cancel", body={"job_id": job_id})

    def _cancel_and_wait(self, job_id: str) -> None:
        """Best-effort cancellation of exactly the job this plugin submitted."""
        try:
            self.cancel_job(job_id)
        except H3cAppError:
            return
        deadline = time.monotonic() + max(2.0, min(10.0, self.config.connection_grace))
        while time.monotonic() < deadline:
            try:
                job = self.get_job(job_id)
            except H3cAppError:
                return
            if str(job.get("state", "")) in JOB_TERMINAL_STATES:
                return
            time.sleep(self.config.poll_interval)

    def wait_for_job(
        self,
        job_id: str,
        *,
        progress: Any = None,
        check_interrupt: Callable[[], None] | None = None,
        timeout_seconds: float = 0,
    ) -> dict[str, Any]:
        """Follow a job to a terminal state, using only real backend progress."""

        deadline = time.monotonic() + timeout_seconds if timeout_seconds and timeout_seconds > 0 else None
        last_fraction = -1.0
        connection_error_since: float | None = None
        terminal = False
        try:
            while True:
                if check_interrupt:
                    check_interrupt()
                try:
                    job = self.get_job(job_id)
                    connection_error_since = None
                except H3cAppConnectionError:
                    now = time.monotonic()
                    if connection_error_since is None:
                        connection_error_since = now
                    if now - connection_error_since >= self.config.connection_grace:
                        raise
                    time.sleep(self.config.poll_interval)
                    continue
                except H3cAppError as exc:
                    if exc.status == 404:
                        raise H3cAppTaskError(
                            f"H3cApp no longer knows job {job_id}. The app may have restarted "
                            "or its job history was replaced. Submit a new request; the old "
                            "job cannot be resumed."
                        ) from exc
                    raise

                state = str(job.get("state", ""))
                if state in JOB_TERMINAL_STATES:
                    terminal = True
                    if state == "completed":
                        if progress is not None:
                            progress.update_absolute(1.0, 1.0)
                        return job
                    detail = str(job.get("message") or "").strip()
                    if state == "failed":
                        raise H3cAppTaskError(
                            "H3cApp job failed" + (f": {detail}" if detail else ".")
                        )
                    if state == "cancelled":
                        raise H3cAppTaskError(
                            "H3cApp job was cancelled" + (f": {detail}" if detail else ".")
                        )
                    if state == "interrupted":
                        raise H3cAppTaskError(
                            "H3cApp job was interrupted (the app may have restarted or quit). "
                            "Submit a new request; the old job cannot be resumed."
                            + (f" Backend message: {detail}" if detail else "")
                        )
                    raise H3cAppTaskError(f"H3cApp job ended in unexpected state {state!r}.")

                if progress is not None:
                    try:
                        status = self.status()
                    except H3cAppError:
                        status = None
                    if isinstance(status, dict) and str(status.get("job_id", "")) == str(job_id):
                        fraction = status.get("progress_fraction")
                        if isinstance(fraction, (int, float)) and not isinstance(fraction, bool):
                            fraction = max(0.0, min(1.0, float(fraction)))
                            if fraction > last_fraction:
                                progress.update_absolute(fraction, 1.0)
                                last_fraction = fraction

                if deadline is not None and time.monotonic() >= deadline:
                    raise H3cAppCancelled(
                        f"Timed out after {timeout_seconds:g}s waiting for H3cApp job {job_id}; "
                        "cancellation was requested."
                    )
                time.sleep(self.config.poll_interval)
        except BaseException:
            if not terminal:
                self._cancel_and_wait(job_id)
            raise

    # ------------------------------------------------------------------
    # Project / continuation
    # ------------------------------------------------------------------
    def project(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/project")
        if not isinstance(payload, dict):
            raise H3cAppError("H3cApp returned an invalid project object.")
        return payload

    def ensure_project(self) -> dict[str, Any]:
        """Return the open project, creating a plugin-named one only if none.

        An existing user project is never closed or replaced: H3cApp jobs append
        their results to the project that is open when they run.
        """

        current = self.project()
        if current.get("open"):
            return current
        name = f"ComfyUI-H3cApp-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        self._request("POST", "/api/project/new", body={"name": name})
        current = self.project()
        if not current.get("open"):
            raise H3cAppError("H3cApp did not open a project for the video job.")
        return current

    def new_project(self, name: str, directory: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if directory.strip():
            body["directory"] = directory.strip()
        self._request("POST", "/api/project/new", body=body)
        return self.project()

    def open_project(self, path: str) -> dict[str, Any]:
        self._request("POST", "/api/project/open", body={"path": path})
        return self.project()

    def close_project(self) -> dict[str, Any]:
        self._request("POST", "/api/project/close", body={})
        return self.project()

    def import_video(
        self,
        path: str,
        *,
        size_profile: str | None = None,
        carry_frames: int | None = None,
        crop_position: list[float] | None = None,
    ) -> str:
        project = self.ensure_project()
        # H3cApp reports an import failure in the project message.  Keep the
        # pre-submit message so wait_for_import can recognise a fast failure
        # even when it misses the short importing_video=true window.
        self._operation_message_baseline = project.get("message")
        body: dict[str, Any] = {"path": path}
        if size_profile:
            body["size_profile"] = size_profile
        if carry_frames is not None:
            body["carry_frames"] = carry_frames
        if crop_position is not None:
            body["crop_position"] = crop_position
        result = self._request("POST", "/api/project/import-video", body=body)
        if not isinstance(result, dict) or not result.get("video"):
            raise H3cAppError("H3cApp accepted the video import but returned no video name.")
        return str(result["video"])

    def wait_for_import(
        self,
        video_name: str,
        *,
        progress: Any = None,
        check_interrupt: Callable[[], None] | None = None,
        timeout_seconds: float = 0,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds if timeout_seconds and timeout_seconds > 0 else None
        last_active = False
        connection_error_since: float | None = None
        try:
            while True:
                if check_interrupt:
                    check_interrupt()
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    raise H3cAppCancelled(
                        f"Timed out waiting for H3cApp to import continuation video {video_name!r}."
                    )
                try:
                    project = self.project()
                    connection_error_since = None
                except H3cAppConnectionError:
                    if connection_error_since is None:
                        connection_error_since = now
                    if now - connection_error_since >= self.config.connection_grace:
                        raise
                    time.sleep(self.config.poll_interval)
                    continue
                videos = project.get("videos") or []
                for item in videos if isinstance(videos, list) else []:
                    if isinstance(item, dict) and str(item.get("file", "")) == video_name:
                        if not project.get("importing_video"):
                            if progress is not None:
                                progress.update_absolute(1.0, 1.0)
                            return item
                active = bool(project.get("importing_video"))
                if active:
                    last_active = True
                elif last_active:
                    message = str(project.get("message") or "").strip()
                    raise H3cAppError(
                        "H3cApp stopped importing the continuation video without listing it."
                        + (f" Backend message: {message}" if message else "")
                    )
                else:
                    message = str(project.get("message") or "").strip()
                    baseline = str(self._operation_message_baseline or "").strip()
                    if message and message != baseline:
                        raise H3cAppError(
                            "H3cApp could not import the continuation video: " + message
                        )
                time.sleep(self.config.poll_interval)
        except BaseException:
            # H3cApp has a dedicated cancel?  Import has no documented cancel
            # endpoint; simply stop waiting and let the app finish its import.
            raise

    # ------------------------------------------------------------------
    # File operations (video upscale, RefMod extraction)
    # ------------------------------------------------------------------
    def upscale_file(
        self,
        path: str,
        output: str,
        *,
        upscaler: str | None = None,
        scale: float | None = None,
    ) -> str:
        try:
            self._operation_message_baseline = self.status().get("message")
        except H3cAppError:
            self._operation_message_baseline = None
        body: dict[str, Any] = {"path": path, "output": output}
        if upscaler:
            body["upscaler"] = upscaler
        if scale is not None:
            body["scale"] = scale
        result = self._request("POST", "/api/upscale-file", body=body)
        if not isinstance(result, dict) or not result.get("output"):
            raise H3cAppError("H3cApp accepted the upscale but returned no output path.")
        return str(result["output"])

    def cancel_upscale(self) -> Any:
        return self._request("POST", "/api/upscale/cancel", body={})

    def wait_for_upscale(
        self,
        output: str,
        *,
        progress: Any = None,
        check_interrupt: Callable[[], None] | None = None,
        timeout_seconds: float = 0,
    ) -> str:
        import os

        deadline = time.monotonic() + timeout_seconds if timeout_seconds and timeout_seconds > 0 else None
        saw_active = False
        last_fraction = -1.0
        connection_error_since: float | None = None
        absent_since: float | None = None
        # Allow for a status/filesystem propagation race after the operation
        # turns inactive. This only delays an error; it never invents progress.
        settle = max(1.0, self.config.poll_interval * 2)
        try:
            while True:
                if check_interrupt:
                    check_interrupt()
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    raise H3cAppCancelled(
                        f"Timed out waiting for H3cApp video upscale to finish: {output}"
                    )
                try:
                    status = self.status()
                    connection_error_since = None
                except H3cAppConnectionError:
                    if connection_error_since is None:
                        connection_error_since = now
                    if now - connection_error_since >= self.config.connection_grace:
                        raise
                    time.sleep(self.config.poll_interval)
                    continue
                active = bool(status.get("upscaling_video"))
                if active:
                    saw_active = True
                    absent_since = None
                    fraction = status.get("upscale_progress")
                    if progress is not None and isinstance(fraction, (int, float)):
                        fraction = max(0.0, min(1.0, float(fraction)))
                        if fraction > last_fraction:
                            progress.update_absolute(fraction, 1.0)
                            last_fraction = fraction
                if os.path.isfile(output):
                    break
                if not active:
                    message = str(status.get("message") or "").strip()
                    baseline = str(self._operation_message_baseline or "").strip()
                    backend_ended = saw_active or bool(message and message != baseline)
                    if backend_ended:
                        if absent_since is None:
                            absent_since = now
                        if now - absent_since >= settle:
                            detail = (
                                f" Backend message: {message}"
                                if message
                                else " H3cApp reported no message for the operation."
                            )
                            raise H3cAppError(
                                "H3cApp did not leave a video upscale output accessible from "
                                f"the ComfyUI host at {output}.{detail} For a remote H3cApp, "
                                "use a shared filesystem and a path visible on both hosts."
                            )
                time.sleep(self.config.poll_interval)
        except BaseException:
            try:
                self.cancel_upscale()
            except H3cAppError:
                pass
            raise
        if progress is not None:
            progress.update_absolute(1.0, 1.0)
        return output

    def extract_refmod(
        self,
        *,
        path: str | None = None,
        paths: list[str] | None = None,
        name: str | None = None,
        resolution_cap: int | None = None,
        latent_frames: int | None = None,
        max_seconds: int | None = None,
    ) -> str:
        try:
            self._operation_message_baseline = self.status().get("message")
        except H3cAppError:
            self._operation_message_baseline = None
        body: dict[str, Any] = {"mode": "full"}
        if paths:
            body["paths"] = paths
        elif path:
            body["path"] = path
        else:
            raise H3cAppError("RefMod extraction needs one file path or a list of still images.")
        if name:
            body["name"] = name
        if resolution_cap is not None:
            body["resolution_cap"] = resolution_cap
        if latent_frames is not None:
            body["latent_frames"] = latent_frames
        if max_seconds is not None:
            body["max_seconds"] = max_seconds
        result = self._request("POST", "/api/refmods/extract", body=body)
        if not isinstance(result, dict) or not result.get("output"):
            raise H3cAppError("H3cApp accepted RefMod extraction but returned no output path.")
        return str(result["output"])

    def cancel_refmod_extract(self) -> Any:
        return self._request("POST", "/api/refmods/extract/cancel", body={})

    def wait_for_refmod(
        self,
        output: str,
        *,
        progress: Any = None,
        check_interrupt: Callable[[], None] | None = None,
        timeout_seconds: float = 0,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds if timeout_seconds and timeout_seconds > 0 else None
        saw_active = False
        last_fraction = -1.0
        connection_error_since: float | None = None
        absent_since: float | None = None
        settle = max(1.0, self.config.poll_interval * 2)
        try:
            while True:
                if check_interrupt:
                    check_interrupt()
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    raise H3cAppCancelled(
                        f"Timed out waiting for H3cApp RefMod extraction: {output}"
                    )
                try:
                    status = self.status()
                    # The listing is authoritative for a completed extraction.
                    items = self.refmods()
                    connection_error_since = None
                except H3cAppConnectionError:
                    if connection_error_since is None:
                        connection_error_since = now
                    if now - connection_error_since >= self.config.connection_grace:
                        raise
                    time.sleep(self.config.poll_interval)
                    continue
                active = bool(status.get("refmod_extracting"))
                if active:
                    saw_active = True
                    absent_since = None
                    fraction = status.get("refmod_extract_progress")
                    if progress is not None and isinstance(fraction, (int, float)):
                        fraction = max(0.0, min(1.0, float(fraction)))
                        if fraction > last_fraction:
                            progress.update_absolute(fraction, 1.0)
                            last_fraction = fraction
                for item in items:
                    if str(item.get("path", "")) == output:
                        if progress is not None:
                            progress.update_absolute(1.0, 1.0)
                        return item
                if not active:
                    message = str(status.get("message") or "").strip()
                    baseline = str(self._operation_message_baseline or "").strip()
                    backend_ended = saw_active or bool(message and message != baseline)
                    if backend_ended:
                        if absent_since is None:
                            absent_since = now
                        if now - absent_since >= settle:
                            detail = (
                                f" Backend message: {message}"
                                if message
                                else " H3cApp reported no message for the operation."
                            )
                            raise H3cAppError(
                                "H3cApp did not add the extracted RefMod to /api/refmods at the "
                                f"expected output path {output}.{detail}"
                            )
                time.sleep(self.config.poll_interval)
        except BaseException:
            try:
                self.cancel_refmod_extract()
            except H3cAppError:
                pass
            raise


def make_client(config: H3cAppConnectionConfig) -> H3cAppClient:
    return H3cAppClient(config)
