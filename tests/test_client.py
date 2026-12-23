from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.fake_h3capp import TOKEN, FakeH3cApp  # noqa: E402
from h3capp_comfy.client import H3cAppClient  # noqa: E402
from h3capp_comfy.errors import H3cAppCancelled, H3cAppError, H3cAppTaskError  # noqa: E402
from h3capp_comfy.types import H3cAppConnectionConfig  # noqa: E402


class RecordingProgress:
    def __init__(self) -> None:
        self.updates: list[tuple[float, float]] = []

    def update_absolute(self, value: float, total: float = 1.0) -> None:
        self.updates.append((value, total))


class ClientContractTests(unittest.TestCase):
    """Contract tests against the loopback fake; these are not live H3cApp runs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeH3cApp(Path(self.tmp.name) / "h3capp").start()
        self.config = H3cAppConnectionConfig(
            base_url=self.fake.url,
            token=TOKEN,
            poll_interval=0.01,
            connection_grace=0.2,
            timeout=2.0,
        )
        self.client = H3cAppClient(self.config)

    def tearDown(self) -> None:
        self.fake.close()
        self.tmp.cleanup()

    def _video_payload(self) -> dict:
        return {"kind": "video", "prompt": "test prompt", "size_profile": "square", "seconds": 5, "steps": 20}

    def test_capabilities_catalogs_and_auth(self) -> None:
        self.assertEqual(self.client.compatibility()["api_version"], 4)
        self.assertTrue(self.client.ensure_compatible()["compatible"])
        self.assertEqual(self.client.models()[0]["name"], "MiniMax H3 BF16")
        self.assertEqual(self.client.loras()[0]["name"], "Pika-H3-Flex.safetensors")
        self.assertEqual(self.client.text_encoders()["selected"], "standard")
        self.assertEqual(self.client.upscalers()[0]["id"], "standard")
        self.assertEqual(self.client.refmods()[0]["name"], "test-refmod")
        self.assertEqual(self.client.image_models()[0]["id"], "image-1")
        self.assertTrue(self.client.select_model("model-minimax-bf16")["ok"])
        self.assertEqual(self.fake.model_selects, [{"id": "model-minimax-bf16"}])
        # The test server rejects missing/wrong bearer tokens.
        with self.assertRaises(H3cAppError) as ctx:
            H3cAppClient(H3cAppConnectionConfig(base_url=self.fake.url, token="wrong")).models()
        self.assertEqual(ctx.exception.status, 401)

    def test_project_is_created_only_when_h3capp_has_none(self) -> None:
        self.assertFalse(self.client.project()["open"])
        first = self.client.ensure_project()
        self.assertTrue(first["open"])
        self.assertTrue(first["name"].startswith("ComfyUI-H3cApp-"))
        second = self.client.ensure_project()
        self.assertEqual(first["path"], second["path"])
        self.assertEqual(sum(r["path"] == "/api/project/new" for r in self.fake.requests), 1)

        # A user's project is reused untouched.
        self.fake.project = {"name": "user-own-project", "path": "/user/project", "untitled": False}
        self.fake.project_open = True
        again = self.client.ensure_project()
        self.assertEqual(again["name"], "user-own-project")
        self.assertEqual(sum(r["path"] == "/api/project/new" for r in self.fake.requests), 1)

    def test_video_job_polls_real_progress_and_returns_outputs(self) -> None:
        self.client.ensure_project()
        submit = self.client.submit_generate(self._video_payload())
        progress = RecordingProgress()
        job = self.client.wait_for_job(submit["job_id"], progress=progress)
        self.assertEqual(job["state"], "completed")
        self.assertEqual(progress.updates, [(0.25, 1.0), (0.65, 1.0), (1.0, 1.0)])
        self.assertEqual(len(job["outputs"]), 1)
        self.assertTrue(Path(job["outputs"][0]["path"]).is_file())
        # Payload was passed through verbatim apart from the plugin's request id.
        sent = next(r["body"] for r in self.fake.requests if r["path"] == "/api/generate")
        self.assertEqual(sent["prompt"], "test prompt")
        self.assertEqual(sent["seconds"], 5)
        self.assertTrue(sent["client_request_id"])
        self.assertNotIn("negative_prompt", sent)

    def test_lost_submit_reply_is_recovered_by_client_request_id(self) -> None:
        self.client.ensure_project()
        self.fake.drop_reply_once = True
        submitted = self.client.submit_generate(self._video_payload(), client_request_id="lost-reply-1")
        matching = [j for j in self.fake.jobs.values() if j["client_request_id"] == "lost-reply-1"]
        self.assertEqual(len(matching), 1)
        self.assertEqual(submitted["job_id"], matching[0]["job_id"])

    def test_duplicate_submit_with_same_id_returns_same_job(self) -> None:
        self.client.ensure_project()
        first = self.client.submit_generate(self._video_payload(), client_request_id="same-body-1")
        second = self.client.submit_generate(self._video_payload(), client_request_id="same-body-1")
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(len(self.fake.jobs), 1)

    def test_interrupt_and_timeout_cancel_the_exact_backend_job(self) -> None:
        self.client.ensure_project()
        self.fake.hold_jobs = True
        submit = self.client.submit_generate(self._video_payload())
        job_id = submit["job_id"]
        calls = {"n": 0}

        def interrupt_after_one_poll() -> None:
            calls["n"] += 1
            if calls["n"] >= 3:  # one get_job + one status passed, then interrupt
                raise KeyboardInterrupt("user cancelled")

        with self.assertRaises(KeyboardInterrupt):
            self.client.wait_for_job(job_id, check_interrupt=interrupt_after_one_poll)
        self.assertEqual(self.fake.jobs[job_id]["state"], "cancelled")
        cancels = [r["body"] for r in self.fake.requests if r["path"] == "/api/cancel"]
        self.assertEqual(cancels, [{"job_id": job_id}])

        # Timeout follows the same exact-job cancellation path.
        self.fake.active_job = None
        self.fake.hold_jobs = True
        submit2 = self.client.submit_generate(self._video_payload())
        with self.assertRaises(H3cAppCancelled):
            self.client.wait_for_job(submit2["job_id"], timeout_seconds=0.04)
        self.assertEqual(self.fake.jobs[submit2["job_id"]]["state"], "cancelled")

    def test_failed_and_interrupted_jobs_surface_backend_detail(self) -> None:
        self.client.ensure_project()
        submit = self.client.submit_generate(self._video_payload())
        job = self.fake.jobs[submit["job_id"]]
        job["failure_state"] = "failed"
        job["failure_message"] = "simulated failure detail"
        with self.assertRaises(H3cAppTaskError) as ctx:
            self.client.wait_for_job(submit["job_id"])
        self.assertIn("simulated failure detail", str(ctx.exception))

        self.fake.active_job = None
        submit2 = self.client.submit_generate(self._video_payload())
        job2 = self.fake.jobs[submit2["job_id"]]
        job2["failure_state"] = "interrupted"
        job2["failure_message"] = ""
        with self.assertRaises(H3cAppTaskError) as ctx:
            self.client.wait_for_job(submit2["job_id"])
        self.assertIn("interrupted", str(ctx.exception))

    def test_upscale_and_refmod_file_operations(self) -> None:
        source = Path(self.tmp.name) / "source.mp4"
        source.write_bytes(b"input-stub")
        output = Path(self.tmp.name) / "upscaled.mp4"
        returned = self.client.upscale_file(str(source), str(output), upscaler="standard", scale=2.0)
        self.assertEqual(returned, str(output))
        progress = RecordingProgress()
        final = self.client.wait_for_upscale(returned, progress=progress, timeout_seconds=1.0)
        self.assertEqual(final, str(output))
        self.assertTrue(output.is_file())
        self.assertEqual(self.fake.upscale_requests[0]["upscaler"], "standard")
        self.assertEqual(self.fake.upscale_requests[0]["scale"], 2.0)

        image = Path(self.tmp.name) / "ref.png"
        image.write_bytes(b"image-stub")  # only the path is used by the fake API
        ext = self.client.extract_refmod(paths=[str(image), str(image)], name="my-ref")
        progress2 = RecordingProgress()
        item = self.client.wait_for_refmod(ext, progress=progress2, timeout_seconds=1.0)
        self.assertEqual(item["name"], "my-ref")
        body = self.fake.extract_requests[0]
        self.assertEqual(body["mode"], "full")
        self.assertEqual(len(body["paths"]), 2)
        self.assertNotIn("resolution_cap", body)  # H3cApp selects 512 for a stack

    def test_connection_error_when_h3capp_is_unavailable(self) -> None:
        self.fake.close()
        from h3capp_comfy.errors import H3cAppConnectionError

        with self.assertRaises(H3cAppConnectionError):
            H3cAppClient(self.config).status()

    def test_image_upload_contract_and_delete(self) -> None:
        from PIL import Image

        image = Path(self.tmp.name) / "upload.png"
        Image.new("RGB", (7, 5), (1, 2, 3)).save(image, "PNG")
        self.assertTrue(self.client.uploads_enabled())
        record = self.client.upload_image(str(image))
        self.assertTrue(record["ref"].startswith("upload:"))
        self.assertEqual(record["width"], 7)
        self.assertEqual(record["height"], 5)
        self.assertEqual(record["stored_content_type"], "image/png")
        self.assertEqual(record["normalization_profile"], "png-rgba8-v1")
        self.assertIn(record["upload_id"], self.fake.uploads)
        sent = self.fake.upload_requests[-1]
        self.assertIn("multipart/form-data; boundary=", sent["content_type"])
        self.assertEqual(sent["part_content_type"], "image/png")
        self.assertEqual(sent["bytes"], image.stat().st_size)

        self.client.delete_upload(record["ref"])
        self.assertNotIn(record["upload_id"], self.fake.uploads)
        self.assertEqual(self.fake.deleted_uploads, [record["upload_id"]])
        with self.assertRaises(H3cAppError) as ctx:
            self.client.delete_upload(record["ref"])
        self.assertEqual(ctx.exception.status, 404)

    def test_upload_capability_detection(self) -> None:
        self.assertTrue(self.client.uploads_enabled())
        self.fake.uploads_available = False
        self.assertFalse(self.client.capabilities(refresh=True)["uploads"]["enabled"])
        self.fake.uploads_supported = False
        self.assertNotIn("uploads", self.client.capabilities(refresh=True))
        self.assertFalse(self.client.uploads_enabled())

    def test_upload_session_modes_and_rewritten_video_fields(self) -> None:
        from unittest import mock

        from PIL import Image

        from h3capp_comfy.client import H3cAppClient
        from h3capp_comfy.uploads import ImageUploadSession, upload_session_for

        self.assertIsNone(upload_session_for(self.client))
        with mock.patch("h3capp_comfy.uploads.is_loopback_base_url", return_value=False):
            auto_session = upload_session_for(self.client)
            self.assertIsInstance(auto_session, ImageUploadSession)
            auto_session.close()

        upload_config = H3cAppConnectionConfig(
            base_url=self.fake.url,
            token=TOKEN,
            poll_interval=0.01,
            connection_grace=0.2,
            timeout=2.0,
            image_transfer="upload",
        )
        upload_client = H3cAppClient(upload_config)
        session = upload_session_for(upload_client)
        self.assertIsInstance(session, ImageUploadSession)

        image = Path(self.tmp.name) / "clip.png"
        Image.new("RGB", (6, 4), (20, 30, 40)).save(image, "PNG")
        audio = Path(self.tmp.name) / "audio.wav"
        audio.write_bytes(b"RIFF-not-uploadable")
        payload = {
            "first_frame_path": str(image),
            "reference_paths": ["upload:already", str(image), {"path": str(image), "strength": 0.5}],
            "forced_audio_path": str(audio),
            "clips": [
                {
                    "first_frame_path": str(image),
                    "last_frame_path": str(Path(self.tmp.name) / "not-local.png"),
                    "reference_paths": [str(image)],
                }
            ],
        }
        session.rewrite_video_payload(payload)
        self.assertTrue(payload["first_frame_path"].startswith("upload:"))
        self.assertTrue(payload["reference_paths"][0] == "upload:already")
        self.assertTrue(payload["reference_paths"][1].startswith("upload:"))
        self.assertTrue(payload["reference_paths"][2]["path"].startswith("upload:"))
        self.assertEqual(payload["reference_paths"][2]["strength"], 0.5)
        self.assertEqual(payload["forced_audio_path"], str(audio))
        self.assertTrue(payload["clips"][0]["first_frame_path"].startswith("upload:"))
        self.assertTrue(payload["clips"][0]["reference_paths"][0].startswith("upload:"))
        # One upload is reused for repeated occurrences of the same file.
        self.assertEqual(len(self.fake.upload_requests), 1)
        self.assertEqual(len(self.fake.uploads), 1)
        session.close()
        self.assertEqual(self.fake.uploads, {})

        self.fake.uploads_available = False
        with self.assertRaises(H3cAppError):
            upload_session_for(H3cAppClient(upload_config))


if __name__ == "__main__":
    unittest.main()
