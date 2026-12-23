"""Loopback HTTP stand-in for the H3cApp API used by unit tests.

It exercises this plugin's HTTP, polling, cancellation and file handling code.
It is not H3cApp and does not run models.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

TOKEN = "unit-test-token"
RESULT_VIDEO = Path(__file__).with_name("fixtures") / "fake_result.mp4"


class FakeH3cApp:
    def __init__(self, root: str | os.PathLike[str], *, token: str = TOKEN, port: int = 0) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.token = token
        self.port = port
        self.lock = threading.RLock()
        self.requests: list[dict[str, Any]] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.by_request_id: dict[str, str] = {}
        self.active_job: str | None = None
        self.hold_jobs = False
        self.drop_reply_once = False
        self.project_open = False
        self.project: dict[str, Any] = {}
        self.videos: list[dict[str, Any]] = []
        self.images: list[dict[str, Any]] = []
        self.refmods: list[dict[str, Any]] = [
            {"id": "ref-1", "name": "test-refmod", "path": str(self.root / "library" / "test-refmod.safetensors")}
        ]
        self.upscale_requests: list[dict[str, Any]] = []
        self.extract_requests: list[dict[str, Any]] = []
        self.uploads: dict[str, dict[str, Any]] = {}
        self.upload_requests: list[dict[str, Any]] = []
        self.deleted_uploads: list[str] = []
        self.uploads_supported = True
        self.uploads_available = True
        self.model_selects: list[dict[str, Any]] = []
        self.models = [
            {"id": "model-minimax-bf16", "name": "MiniMax H3 BF16", "path": "/models/h3-bf16.safetensors", "active": True},
            {"id": "model-other", "name": "Other video model", "path": "/models/other.gguf", "active": False},
        ]
        self.loras = [
            {"id": "lora-pika", "name": "Pika-H3-Flex.safetensors", "path": "/loras/pika.safetensors",
             "strength": 1.0, "recommended_steps": 6, "enabled": True, "sampler": "auto", "audio_shift": 0},
            {"id": "lora-turbo", "name": "Turbo-LoRA.safetensors", "path": "/loras/turbo.safetensors",
             "strength": 0.8, "recommended_steps": 8, "enabled": True},
        ]
        self.encoders = [
            {"id": "standard", "label": "Standard (original)", "ready": True, "selected": True},
            {"id": "qwen3vl-4b-4layer", "label": "Qwen3-VL 4B 4-layer", "ready": True, "selected": False},
            {"id": "qwen3vl-2b", "label": "Qwen3-VL 2B (not installed)", "ready": False, "selected": False},
        ]
        self.upscalers = [
            {"id": "standard", "label": "Standard", "available": True, "min_scale": 1.0, "max_scale": 4.0},
            {"id": "openH3", "label": "Open-H3 (project)", "available": True, "min_scale": 1.0, "max_scale": 2.0},
            {"id": "RealESRGANGeneral", "label": "Real-ESRGAN General", "available": False, "reason": "not installed"},
        ]
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    # -- server lifecycle -------------------------------------------------
    def start(self) -> "FakeH3cApp":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _raw_body(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return b""
                return self.rfile.read(length)

            def _send(self, status: int, payload: Any) -> None:
                if status == 204:
                    self.send_response(status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method: str) -> None:
                parsed = urlparse(self.path)
                raw = self._raw_body() if method in ("POST", "DELETE") else b""
                if method == "POST" and parsed.path != "/api/uploads":
                    body: Any = json.loads(raw.decode("utf-8")) if raw else {}
                elif method == "POST":
                    body = raw
                else:
                    body = None
                if self.headers.get("Authorization") != "Bearer " + fake.token:
                    self._send(401, {"error": "unauthorized"})
                    return
                with fake.lock:
                    fake.requests.append({"method": method, "path": parsed.path, "query": parsed.query, "body": body})
                    status, payload, drop = fake.handle(
                        method,
                        parsed.path,
                        parse_qs(parsed.query),
                        body,
                        content_type=str(self.headers.get("Content-Type") or ""),
                    )
                if drop:
                    self.close_connection = True
                    try:
                        self.connection.close()
                    except OSError:
                        pass
                    return
                self._send(status, payload)

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    @property
    def url(self) -> str:
        assert self.httpd is not None
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=5)
            self.thread = None

    # -- helpers ----------------------------------------------------------
    def _project_payload(self) -> dict[str, Any]:
        if not self.project_open:
            return {"open": False}
        return copy.deepcopy(
            {
                "open": True,
                "name": self.project.get("name", "untitled"),
                "path": self.project.get("path", str(self.root / "projects" / "untitled")),
                "untitled": bool(self.project.get("untitled", False)),
                "message": self.project.get("message", ""),
                "importing_video": False,
                "videos": self.videos,
                "images": self.images,
            }
        )

    def _job_public(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "job_id": job["job_id"],
            "client_request_id": job.get("client_request_id"),
            "request_hash": job.get("request_hash"),
            "kind": job["kind"],
            "state": job["state"],
            "outputs": job["outputs"],
            "project_path": job.get("project_path"),
            "message": job.get("message", ""),
            "created_at": 1,
            "started_at": 2,
            "finished_at": 3 if job["state"] in ("completed", "failed", "cancelled", "interrupted") else None,
            "cancel_requested": bool(job.get("cancel_requested", False)),
            "result": job.get("result"),
        }

    def _make_outputs(self, job: dict[str, Any]) -> None:
        out = self.root / "outputs"
        out.mkdir(exist_ok=True)
        body = job["payload"]
        paths: list[str] = []
        if job["kind"] == "image":
            from PIL import Image
            for index in range(2 if int(body.get("count", 1)) > 1 else 1):
                path = out / f"image-{job['job_id']}-{index}.png"
                mode = "RGB"
                Image.new(mode, (32, 32), (40 + 30 * index, 90, 140)).save(path, "PNG")
                self.images.append({"file": path.name, "path": str(path)})
                paths.append(str(path))
        else:
            path = out / f"video-{job['job_id']}.mp4"
            # A tiny real H.264 MP4 so an end-to-end ComfyUI smoke test can
            # pass this path through VIDEO inputs and native SaveVideo nodes.
            path.write_bytes(RESULT_VIDEO.read_bytes())
            self.videos.append({"file": path.name, "path": str(path)})
            paths.append(str(path))
        job["outputs"] = [{"file": Path(p).name, "path": p, "joined_clips": False} for p in paths]
        job["result"] = paths[-1] if paths else None

    def _advance(self, job: dict[str, Any]) -> None:
        if job["terminal_polls"] is not None and job["polls"] >= 99:
            return
        if job["terminal_polls"] is not None and job["polls"] >= job["terminal_polls"]:
            if job["state"] not in ("completed", "failed", "cancelled", "interrupted"):
                job["state"] = job["failure_state"] or "completed"
                if job["state"] == "completed":
                    job["progress"] = 1.0
                    self._make_outputs(job)
                else:
                    job["message"] = job["failure_message"]
                if self.active_job == job["job_id"]:
                    self.active_job = None
            return
        if job["state"] == "accepted":
            job["state"] = "running"
        if not job.get("hold"):
            job["polls"] += 1
            if job["polls"] == 1:
                job["progress"] = 0.25
            elif job["polls"] == 2:
                job["progress"] = 0.65

    def _upload_ids(self, value: Any) -> list[str]:
        found: list[str] = []
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, str) and item.startswith("upload:"):
                found.append(item[len("upload:") :])
            elif isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)
        return found

    def _active_job_uses_upload(self, upload_id: str) -> bool:
        for job in self.jobs.values():
            if job["state"] in ("accepted", "running") and upload_id in self._upload_ids(job.get("payload")):
                return True
        return False

    def handle(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        body: Any,
        content_type: str = "",
    ) -> tuple[int, Any, bool]:
        if path == "/api/capabilities":
            capabilities: dict[str, Any] = {
                "api_version": 4,
                "app_version": "0.14.5-test",
                "build": "test",
                "endpoints": ["status", "jobs", "generate", "validate", "upscale-file", "refmods-extract", "models", "loras", "text-encoders", "upscalers", "refmods"],
                "jobs": {"states": ["accepted", "running", "completed", "failed", "cancelled", "interrupted"]},
            }
            if self.uploads_supported:
                capabilities["endpoints"] = capabilities["endpoints"] + ["uploads", "uploads-delete"]
                capabilities["uploads"] = {
                    "enabled": self.uploads_available,
                    "field": "file",
                    "ref_prefix": "upload:",
                    "allowed_content_types": ["image/png", "image/jpeg", "image/webp"],
                    "max_files": 1,
                    "max_bytes": 33554432,
                    "max_body_bytes": 33619968,
                    "max_pixels": 33554432,
                    "max_concurrent": 2,
                    "quota_bytes": 1073741824,
                    "ttl_seconds": 86400,
                    "requires_content_length": True,
                    "max_stored_bytes": 167772160,
                    "stored_content_type": "image/png",
                    "normalization_profile": "png-rgba8-v1",
                    "fields": {
                        "image": ["references"],
                        "video": [
                            "first_frame_path",
                            "last_frame_path",
                            "reference_paths",
                            "clips[].first_frame_path",
                            "clips[].last_frame_path",
                            "clips[].reference_paths",
                        ],
                    },
                }
            return 200, capabilities, False
        if path == "/api/uploads" and method == "POST":
            if not self.uploads_supported:
                return 404, {"error": "upload route not supported"}, False
            if not self.uploads_available:
                return 503, {"error": "uploads are unavailable"}, False
            if not content_type.lower().startswith("multipart/form-data; boundary="):
                return 415, {"error": "multipart/form-data required"}, False
            boundary = content_type.split("boundary=", 1)[1].strip().strip('"')
            if not isinstance(body, (bytes, bytearray)) or not boundary:
                return 400, {"error": "invalid multipart body"}, False
            prefix = ("--" + boundary + "\r\n").encode("ascii")
            suffix = ("\r\n--" + boundary + "--\r\n").encode("ascii")
            if not body.startswith(prefix) or not body.endswith(suffix):
                return 400, {"error": "malformed multipart boundaries"}, False
            part = bytes(body[len(prefix) : -len(suffix)])
            if b"\r\n\r\n" not in part:
                return 400, {"error": "missing multipart headers"}, False
            header_bytes, picture = part.split(b"\r\n\r\n", 1)
            headers = header_bytes.decode("utf-8", "replace")
            if 'name="file"' not in headers:
                return 400, {"error": "expected one part named file"}, False
            part_type = ""
            for line in headers.split("\r\n"):
                if line.lower().startswith("content-type:"):
                    part_type = line.split(":", 1)[1].strip().lower()
            if part_type not in ("image/png", "image/jpeg", "image/webp"):
                return 415, {"error": "unsupported image type"}, False
            if len(picture) > 33554432:
                return 413, {"error": "image too large"}, False
            try:
                from PIL import Image

                with Image.open(io.BytesIO(picture)) as picture_image:
                    width, height = picture_image.size
            except Exception:
                return 400, {"error": "not a decodable image"}, False
            upload_id = uuid.uuid4().hex
            digest = hashlib.sha256(picture).hexdigest()
            record = {
                "upload_id": upload_id,
                "ref": "upload:" + upload_id,
                "content_type": part_type,
                "width": width,
                "height": height,
                "bytes": len(picture),
                "sha256": digest,
                "stored_content_type": "image/png",
                "stored_bytes": len(picture),
                "stored_sha256": digest,
                "normalization_profile": "png-rgba8-v1",
                "expires_at": "fake-expiry",
                "expires_in": 86400,
            }
            self.uploads[upload_id] = record
            self.upload_requests.append(
                {"content_type": content_type, "part_content_type": part_type, "bytes": len(picture)}
            )
            return 201, copy.deepcopy(record), False
        if path.startswith("/api/uploads/") and method == "DELETE":
            upload_id = unquote(path[len("/api/uploads/") :])
            if upload_id not in self.uploads:
                return 404, {"error": "upload not found"}, False
            if self._active_job_uses_upload(upload_id):
                return 409, {"error": "upload is being read by an active job"}, False
            self.uploads.pop(upload_id, None)
            self.deleted_uploads.append(upload_id)
            return 204, None, False
        if path == "/api/status":
            active = self.jobs.get(self.active_job or "")
            return 200, {
                "engine_state": "idle" if active and active["state"] not in ("accepted", "running") or not active else "generating",
                "job_id": active["job_id"] if active else None,
                "progress_fraction": active["progress"] if active else None,
                "stage_title": "fake stage",
                "message": self.project.get("message", ""),
                "upscaling_video": False,
                "upscale_progress": None,
                "refmod_extracting": False,
                "refmod_extract_progress": None,
                "is_generating": bool(active and active["state"] in ("accepted", "running")),
            }, False
        if path == "/api/models":
            return 200, copy.deepcopy(self.models), False
        if path == "/api/loras":
            return 200, copy.deepcopy(self.loras), False
        if path == "/api/text-encoders":
            return 200, {"text_encoders": copy.deepcopy(self.encoders), "selected": "standard", "license_accepted": True}, False
        if path == "/api/upscalers":
            return 200, copy.deepcopy(self.upscalers), False
        if path == "/api/refmods":
            return 200, copy.deepcopy(self.refmods), False
        if path == "/api/image-models":
            return 200, {"models": [{"id": "image-1", "name": "Image model", "path": "/models/image.safetensors", "active": True}], "setup": {}}, False
        if path == "/api/project":
            return 200, self._project_payload(), False
        if path == "/api/project/new":
            name = str((body or {}).get("name") or "untitled")
            self.project_open = True
            self.videos = []
            self.images = []
            self.project = {"name": name, "path": str(self.root / "projects" / name), "untitled": False, "message": ""}
            return 200, {"ok": True}, False
        if path == "/api/project/close":
            self.project_open = False
            self.project = {}
            return 200, {"ok": True}, False
        if path == "/api/project/import-video":
            if not self.project_open:
                return 400, {"error": "no project open"}, False
            name = f"imported-{len(self.videos) + 1}.mp4"
            self.videos.append({"file": name, "path": str(body.get("path", ""))})
            self.project["message"] = "imported"
            return 202, {"ok": True, "video": name}, False
        if path == "/api/models/select":
            if self.active_job and self.jobs[self.active_job]["state"] in ("accepted", "running"):
                return 409, {"error": "a job is running"}, False
            self.model_selects.append(body)
            return 200, {"ok": True}, False
        if path == "/api/validate":
            return 200, {"valid": True, "problems": [], "warnings": [], "normalized": {"kind": "video"}}, False
        if path == "/api/generate":
            request_id = str((body or {}).get("client_request_id") or "")
            existing = self.by_request_id.get(request_id)
            if existing:
                other = self.jobs[existing]["payload"]
                comparable = {k: v for k, v in body.items() if k != "client_request_id"}
                if comparable != other:
                    return 409, {"error": "client_request_id reused with a different request"}, False
                return 200, {"ok": True, "duplicate": True, "job_id": existing, "state": self.jobs[existing]["state"]}, False
            if self.active_job and self.jobs[self.active_job]["state"] in ("accepted", "running"):
                return 409, {"error": "another job is active"}, False
            job_id = uuid.uuid4().hex
            kind = str((body or {}).get("kind") or "video")
            job = {
                "job_id": job_id,
                "kind": kind,
                "payload": {k: v for k, v in copy.deepcopy(body).items() if k != "client_request_id"},
                "client_request_id": request_id,
                "request_hash": str(hash(json.dumps(body, sort_keys=True))),
                "state": "accepted",
                "progress": 0.0,
                "polls": 0,
                "hold": self.hold_jobs,
                "terminal_polls": None if self.hold_jobs else 3,
                "failure_state": None,
                "failure_message": "",
                "outputs": [],
                "result": None,
                "project_path": self.project.get("path") if self.project_open else None,
            }
            self.jobs[job_id] = job
            if request_id:
                self.by_request_id[request_id] = job_id
            self.active_job = job_id
            if self.drop_reply_once:
                self.drop_reply_once = False
                return 202, {}, True
            return 202, {"ok": True, "job_id": job_id, "state": "accepted"}, False
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            job = self.jobs.get(job_id)
            if job is None:
                return 404, {"error": "job not found"}, False
            if job["state"] in ("completed", "failed", "cancelled", "interrupted"):
                return 200, self._job_public(job), False
            # Each poll advances the simulated job one stage.
            if job["polls"] < 2 and job["terminal_polls"] is not None:
                job["polls"] += 1
                if job["polls"] == 1:
                    job["progress"] = 0.25
                    job["state"] = "running"
                elif job["polls"] == 2:
                    job["progress"] = 0.65
            elif job["terminal_polls"] is not None:
                job["state"] = job["failure_state"] or "completed"
                if job["state"] == "completed":
                    job["progress"] = 1.0
                    self._make_outputs(job)
                else:
                    job["message"] = job["failure_message"]
                if self.active_job == job_id:
                    self.active_job = None
            return 200, self._job_public(job), False
        if path == "/api/jobs":
            client_request_id = (query.get("client_request_id") or [None])[0]
            if client_request_id:
                job_id = self.by_request_id.get(client_request_id)
                if not job_id:
                    return 404, {"error": "job not found"}, False
                return 200, self._job_public(self.jobs[job_id]), False
            return 200, {"jobs": [self._job_public(j) for j in self.jobs.values()], "active_job": self.active_job}, False
        if path == "/api/cancel":
            job_id = str((body or {}).get("job_id") or "")
            job = self.jobs.get(job_id)
            if job is None or job["state"] not in ("accepted", "running"):
                return 409, {"error": "job is not active"}, False
            job["state"] = "cancelled"
            job["message"] = "cancelled by test"
            if self.active_job == job_id:
                self.active_job = None
            return 200, {"ok": True, "job_id": job_id}, False
        if path == "/api/upscale-file":
            source = str(body.get("path") or "")
            output = str(body.get("output") or "")
            self.upscale_requests.append(copy.deepcopy(body))
            if not output.lower().endswith(".mp4") or output == source:
                return 400, {"error": "invalid output"}, False
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_bytes(RESULT_VIDEO.read_bytes())
            return 202, {"ok": True, "output": output}, False
        if path == "/api/upscale/cancel":
            return 200, {"ok": True}, False
        if path == "/api/refmods/extract":
            output = str(self.root / "library" / f"refmod-{uuid.uuid4().hex}.safetensors")
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_bytes(b"unit-test-refmod-stub")
            name = str((body or {}).get("name") or Path(output).stem)
            self.refmods.append({"id": Path(output).stem, "name": name, "path": output})
            self.extract_requests.append(copy.deepcopy(body))
            return 202, {"ok": True, "output": output}, False
        if path == "/api/refmods/extract/cancel":
            return 200, {"ok": True}, False
        return 404, {"error": f"unsupported fake route {path}"}, False
