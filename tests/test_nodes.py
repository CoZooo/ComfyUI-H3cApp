from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._support import load_plugin  # noqa: E402
from tests.fake_h3capp import FakeH3cApp  # noqa: E402

plugin = load_plugin()
from h3capp_comfy import nodes  # noqa: E402
from h3capp_comfy.comfy_bridge import video_from_file  # noqa: E402
from h3capp_comfy.errors import H3cAppCancelled, H3cAppError  # noqa: E402
from h3capp_comfy.types import (  # noqa: E402
    H3cAppConnectionConfig,
    H3cLora,
    H3cLoraStack,
    H3cReference,
    H3cReferenceSet,
    H3cTextEncoder,
)

TOKEN = "unit-test-token"


class NodeLocalizationTests(unittest.TestCase):
    """Locale files are separate from node IDs and from ComfyUI schema text."""

    @staticmethod
    def _has_cjk(text: str) -> bool:
        return any("\u4e00" <= char <= "\u9fff" for char in text)

    def test_schema_text_is_english_and_locale_catalogs_cover_every_field(self) -> None:
        node_list = asyncio.run(plugin.H3cAppExtension().get_node_list())
        schemas = {node.define_schema().node_id: node.define_schema() for node in node_list}
        self.assertEqual(len(schemas), 19)

        for node_id, schema in schemas.items():
            for text in (schema.display_name, schema.description):
                self.assertTrue(text, node_id)
                self._assert_english(node_id, text)
            for item in (*schema.inputs, *schema.outputs):
                for attribute in ("display_name", "tooltip"):
                    text = getattr(item, attribute, None)
                    if text:
                        self._assert_english(f"{node_id}.{item.id}.{attribute}", text)

        for language in ("en", "zh"):
            path = ROOT / "locales" / language / "nodeDefs.json"
            catalog = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(set(catalog), set(schemas), language)
            for node_id, schema in schemas.items():
                entry = catalog[node_id]
                self.assertTrue(entry["display_name"], f"{language}:{node_id}")
                self.assertTrue(entry["description"], f"{language}:{node_id}")
                self.assertEqual(
                    set(entry["inputs"]), {item.id for item in schema.inputs}, f"{language}:{node_id}"
                )
                self.assertEqual(
                    set(entry["outputs"]),
                    {str(index) for index in range(len(schema.outputs))},
                    f"{language}:{node_id}",
                )
                for item_id, item in entry["inputs"].items():
                    self.assertTrue(item.get("name"), f"{language}:{node_id}:{item_id}")
                for index, item in entry["outputs"].items():
                    self.assertTrue(item.get("name"), f"{language}:{node_id}:{index}")

        english = json.loads((ROOT / "locales" / "en" / "nodeDefs.json").read_text(encoding="utf-8"))
        chinese = json.loads((ROOT / "locales" / "zh" / "nodeDefs.json").read_text(encoding="utf-8"))
        for node_id, schema in schemas.items():
            self.assertEqual(english[node_id]["display_name"], schema.display_name)
            self.assertEqual(english[node_id]["description"], schema.description)
            self.assertNotEqual(chinese[node_id]["display_name"], english[node_id]["display_name"])
            self.assertTrue(self._has_cjk(chinese[node_id]["display_name"]), node_id)
            self.assertTrue(self._has_cjk(chinese[node_id]["description"]), node_id)
            # The displayed title is localized, while the workflow node type stays stable.
            self.assertNotIn(" (", schema.display_name)

        token = next(
            item for item in schemas["H3cAppConnection"].inputs if item.id == "token"
        )
        self.assertEqual(token.display_name, "Access Token")
        self.assertEqual(chinese["H3cAppConnection"]["inputs"]["token"]["name"], "访问令牌")

    def _assert_english(self, label: str, text: str) -> None:
        self.assertFalse(
            self._has_cjk(text),
            f"Schema text for {label} must be English; use locales/zh/nodeDefs.json for Chinese",
        )


class NodeContractTests(unittest.TestCase):
    """Node-level plumbing against the loopback fake H3cApp contract server."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old_temp_env = os.environ.get("H3CAPP_TEMP_DIR")
        os.environ["H3CAPP_TEMP_DIR"] = str(Path(self.tmp.name) / "plugin-temp")
        import folder_paths

        self._old_output_dir = folder_paths.get_output_directory()
        self._old_temp_dir = folder_paths.get_temp_directory()
        folder_paths.set_output_directory(str(Path(self.tmp.name) / "comfy-output"))
        folder_paths.set_temp_directory(str(Path(self.tmp.name) / "comfy-temp"))
        self.fake = FakeH3cApp(Path(self.tmp.name) / "h3capp").start()
        self.cfg = H3cAppConnectionConfig(
            base_url=self.fake.url,
            token=TOKEN,
            poll_interval=0.01,
            connection_grace=0.2,
            timeout=2.0,
        )

    def tearDown(self) -> None:
        self.fake.close()
        import folder_paths

        folder_paths.set_output_directory(self._old_output_dir)
        folder_paths.set_temp_directory(self._old_temp_dir)
        if self._old_temp_env is None:
            os.environ.pop("H3CAPP_TEMP_DIR", None)
        else:
            os.environ["H3CAPP_TEMP_DIR"] = self._old_temp_env
        self.tmp.cleanup()

    def _last_body(self, path: str) -> dict:
        return next(r["body"] for r in reversed(self.fake.requests) if r["path"] == path)

    def test_extension_and_all_node_schemas(self) -> None:
        registered = asyncio.run(plugin.H3cAppExtension().get_node_list())
        self.assertEqual(len(registered), 19)
        ids = [node.define_schema().node_id for node in registered]
        self.assertEqual(len(ids), len(set(ids)))
        for node in registered:
            schema = node.define_schema()
            self.assertEqual(schema.category, "H3cApp")
            self.assertTrue(schema.display_name)
        video = nodes.H3cAppVideoGenerate.define_schema()
        inputs = {item.id: item for item in video.inputs}
        self.assertEqual(inputs["size_profile"].default, "square")
        self.assertIn("custom", inputs["size_profile"].options)
        self.assertEqual(inputs["width"].max, 2688)
        self.assertEqual(inputs["sol_tau"].default, "0.5")
        # Ensure the size presets are exactly H3cApp raw values and unique.
        from h3capp_comfy.types import VIDEO_SIZE_PROFILES

        self.assertEqual(len(VIDEO_SIZE_PROFILES), len(set(VIDEO_SIZE_PROFILES)))
        self.assertIn("square", VIDEO_SIZE_PROFILES)
        self.assertIn("square-medium-x2", VIDEO_SIZE_PROFILES)
        connection_inputs = {
            item.id: item for item in nodes.H3cAppConnection.define_schema().inputs
        }
        self.assertEqual(connection_inputs["image_transfer"].default, "auto")
        self.assertEqual(connection_inputs["image_transfer"].options, ["auto", "upload", "path"])
        old_transfer = os.environ.get("H3CAPP_IMAGE_TRANSFER")
        os.environ["H3CAPP_IMAGE_TRANSFER"] = "path"
        try:
            self.assertEqual(H3cAppConnectionConfig().image_transfer, "path")
        finally:
            if old_transfer is None:
                os.environ.pop("H3CAPP_IMAGE_TRANSFER", None)
            else:
                os.environ["H3CAPP_IMAGE_TRANSFER"] = old_transfer

    def test_remote_catalog_nodes_override_static_validation(self) -> None:
        # ComfyUI otherwise rejects values returned by a dynamic remote combo
        # because its static schema options are only a fallback list.
        dynamic = (
            nodes.H3cAppSelectVideoModel,
            nodes.H3cAppTextEncoder,
            nodes.H3cAppLora,
            nodes.H3cAppRefModReference,
            nodes.H3cAppVideoUpscale,
        )
        for node_cls in dynamic:
            self.assertIs(
                node_cls.validate_inputs.__func__,
                node_cls.__dict__["validate_inputs"].__func__,
                node_cls.__name__,
            )
            self.assertTrue(node_cls.validate_inputs(model="MiniMax H3 BF16 — model-minimax-bf16"))

    def test_connection_server_info_catalog_and_selectors(self) -> None:
        conn = nodes.H3cAppConnection.execute(
            base_url=self.fake.url,
            token=TOKEN,
            token_file="",
            timeout=2.0,
            poll_interval=0.01,
            connection_grace=0.2,
        ).result
        config, config_json = conn
        self.assertIsInstance(config, H3cAppConnectionConfig)
        self.assertEqual(config.base_url, self.fake.url)
        self.assertEqual(config.image_transfer, "auto")
        self.assertEqual(json.loads(config_json)["base_url"], self.fake.url)
        self.assertEqual(json.loads(config_json)["image_transfer"], "auto")
        self.assertNotIn("token", json.loads(config_json))
        # A config object can flow directly as the custom connection socket.
        server = nodes.H3cAppServerInfo.execute(connection=self.cfg).result
        self.assertTrue(server[0])
        self.assertEqual(server[1], 4)
        self.assertEqual(server[2], "0.14.5-test")
        catalog = nodes.H3cAppCatalog.execute(connection=self.cfg).result
        self.assertIn("MiniMax H3 BF16", catalog[0])
        self.assertIn("Pika-H3-Flex.safetensors", catalog[1])
        self.assertIn("qwen3vl-2b", catalog[2])
        self.assertIn("openH3", catalog[3])
        self.assertIn("test-refmod", catalog[4])
        selected = nodes.H3cAppSelectVideoModel.execute(
            model="MiniMax H3 BF16 — model-minimax-bf16", connection=self.cfg
        ).result
        self.assertEqual(selected[0], "model-minimax-bf16")
        self.assertTrue(json.loads(selected[1])["ok"])
        enc = nodes.H3cAppTextEncoder.execute(
            encoder="Standard (original) — standard", connection=self.cfg
        ).result
        self.assertIsInstance(enc[0], H3cTextEncoder)
        self.assertEqual(enc[0].id, "standard")
        self.assertEqual(enc[1], "standard")
        with self.assertRaises(H3cAppError) as ctx:
            nodes.H3cAppTextEncoder.execute(encoder="qwen3vl-2b", connection=self.cfg)
        self.assertIn("not ready", str(ctx.exception))

    def test_lora_chain_and_reference_nodes(self) -> None:
        first = nodes.H3cAppLora.execute(
            lora_name="Pika-H3-Flex.safetensors", connection=self.cfg
        ).result
        self.assertEqual(first[0].to_api(), ["Pika-H3-Flex.safetensors"])
        second = nodes.H3cAppLora.execute(
            lora_name="Turbo-LoRA.safetensors",
            previous=first[0],
            use_saved_strength=False,
            strength=0.5,
            sampler="euler",
            audio_shift=2.5,
            connection=self.cfg,
        ).result
        stack = second[0]
        self.assertIsInstance(stack, H3cLoraStack)
        self.assertEqual(
            stack.to_api(),
            [
                "Pika-H3-Flex.safetensors",
                {"name": "Turbo-LoRA.safetensors", "strength": 0.5, "sampler": "euler", "audio_shift": 2.5},
            ],
        )
        with self.assertRaises(H3cAppError):
            nodes.H3cAppLora.execute(
                lora_name="Pika-H3-Flex.safetensors", previous=stack, connection=self.cfg
            )

        image_ref = nodes.H3cAppImageReference.execute(
            image=torch.zeros((2, 8, 8, 3), dtype=torch.float32)
        ).result
        self.assertEqual(len(image_ref[0].items), 2)
        self.assertTrue(all(Path(ref.path).is_file() for ref in image_ref[0].items))
        self.assertEqual(image_ref[1], "2")

        source = Path(self.tmp.name) / "source.mp4"
        source.write_bytes(b"video-stub")
        video_ref = nodes.H3cAppVideoReference.execute(
            video=video_from_file(str(source)), sound=True
        ).result
        self.assertEqual(video_ref[0].items[0].kind, "video")
        self.assertTrue(video_ref[0].items[0].sound)
        self.assertEqual(video_ref[0].items[0].path, str(source))

        audio_ref = nodes.H3cAppAudioReference.execute(
            audio={"waveform": torch.zeros((1, 1, 800), dtype=torch.float32), "sample_rate": 8000}
        ).result
        self.assertEqual(audio_ref[0].items[0].kind, "audio")
        self.assertTrue(Path(audio_ref[0].items[0].path).is_file())

        refmod_ref = nodes.H3cAppRefModReference.execute(
            refmod="test-refmod", strength=0.75, member=2, connection=self.cfg
        ).result
        self.assertEqual(refmod_ref[0].to_api(), [{"path": self.fake.refmods[0]["path"], "strength": 0.75, "member": 2}])
        combined = nodes.H3cAppCombineReferences.execute(
            references_a=image_ref[0], references_b=video_ref[0], references_c=audio_ref[0], references_d=refmod_ref[0]
        ).result
        self.assertEqual(len(combined[0].items), 5)
        self.assertIn("image=2", combined[1])
        self.assertIn("refmod=1", combined[1])

    def test_video_generate_payload_outputs_and_project_reuse(self) -> None:
        texts = H3cTextEncoder(id="qwen3vl-4b-4layer", label="Qwen3-VL 4B 4-layer")
        loras = H3cLoraStack(
            (H3cLora("Pika-H3-Flex.safetensors"), H3cLora("Turbo-LoRA.safetensors", strength=0.5, sampler="euler"))
        )
        kwargs = dict(
            connection=self.cfg,
            prompt="raw prompt from another ComfyUI node — do not rewrite",
            size_profile="custom", width=512, height=768, custom_x2=False,
            seconds=5, steps=20, reuse=2, compute_mode="resident", speed_mode="quality",
            dit_layers=45, dit_layer_order="h3tiny", fast_attention=True, sol_attention=False,
            codecopsd=False, sol_tau="1.0", text_encoder=texts, seed="18446744073709551615",
            first_frame=torch.zeros((1, 16, 16, 3)),
            last_frame=torch.ones((1, 16, 16, 3)),
            frame_latents=True, chained=False, chain_clip_seconds=7, count=1,
            clip_prompts_json="", clip_references_json="", clips_json="",
            continue_from="", forced_audio=None, forced_audio_offset=0.0,
            references=None, loras=loras, sampler="euler", audio_shift=2.5, timeout_seconds=0,
        )
        out = nodes.H3cAppVideoGenerate.execute(**kwargs)
        video, videos, paths_json, job_json = out.result
        self.assertIs(type(video).__name__, "VideoFromFile")
        self.assertEqual(len(videos), 1)
        paths = json.loads(paths_json)
        self.assertTrue(Path(paths[0]).is_file())
        job_info = json.loads(job_json)
        self.assertEqual(job_info["state"], "completed")
        body = self.fake.jobs[job_info["job_id"]]["payload"]
        self.assertEqual(body["kind"], "video")
        self.assertEqual(body["prompt"], kwargs["prompt"])
        self.assertEqual(body["size_profile"], "custom-512x768")
        self.assertEqual(body["compute_mode"], "resident")
        self.assertEqual(body["sol_tau"], 1.0)
        self.assertEqual(body["seed"], "18446744073709551615")
        self.assertEqual(body["text_encoder"], "qwen3vl-4b-4layer")
        self.assertEqual(body["sampler"], "euler")
        self.assertEqual(body["audio_shift"], 2.5)
        self.assertEqual(body["loras"], [
            "Pika-H3-Flex.safetensors",
            {"name": "Turbo-LoRA.safetensors", "strength": 0.5, "sampler": "euler"},
        ])
        self.assertTrue(Path(body["first_frame_path"]).name.startswith("first_frame"))
        self.assertTrue(Path(body["last_frame_path"]).name.startswith("last_frame"))
        self.assertNotIn("negative_prompt", body)
        self.assertIn("H3cApp video job", out.ui.as_dict()["text"][0] if hasattr(out.ui, "as_dict") else "H3cApp video job")

        # A second job reuses the same project and never switches/unloads models.
        kwargs.pop("first_frame")
        kwargs.pop("last_frame")
        kwargs.pop("continue_from")
        kwargs.update(first_frame=None, last_frame=None)
        nodes.H3cAppVideoGenerate.execute(**kwargs)
        self.assertEqual(sum(r["path"] == "/api/project/new" for r in self.fake.requests), 1)
        self.assertEqual(len([r for r in self.fake.requests if r["path"] == "/api/generate"]), 2)

    def test_video_custom_x2_ranges_and_chained_validation(self) -> None:
        schema = {item.id: item for item in nodes.H3cAppVideoGenerate.define_schema().inputs}
        self.assertEqual(schema["width"].max, 2688)
        base = dict(connection=self.cfg, prompt="x", size_profile="custom", custom_x2=True,
                    width=640, height=1024, seconds=5, timeout_seconds=0)
        out = nodes.H3cAppVideoGenerate.execute(**base)
        job_id = json.loads(out.result[3])["job_id"]
        self.assertEqual(self.fake.jobs[job_id]["payload"]["size_profile"], "custom-640x1024-x2")
        for bad in (
            dict(base, width=544),       # not a multiple of 64
            dict(base, width=448),       # below the x2 range
            dict(base, size_profile="square"),  # custom_x2 only applies to custom
            dict(base, seconds=5, chained=True),
        ):
            with self.assertRaises(H3cAppError):
                nodes.H3cAppVideoGenerate.execute(**bad)

    def test_stale_reference_workspaces_are_pruned_and_per_call_workspace_is_removed(self) -> None:
        root = Path(self.tmp.name) / "plugin-temp" / "h3capp-inputs"
        abandoned = root / "h3capp-ref-abandoned"
        abandoned.mkdir(parents=True)
        (abandoned / "leftover.png").write_bytes(b"old")
        old_time = time.time() - 2 * 24 * 3600
        os.utime(abandoned, (old_time, old_time))

        nodes.H3cAppVideoGenerate.execute(
            connection=self.cfg, prompt="cleanup check", timeout_seconds=0
        )

        self.assertFalse(abandoned.exists())
        self.assertEqual(list(root.iterdir()), [])

    def test_image_generate_raw_prompt_canvas_path_and_no_validate(self) -> None:
        refs = H3cReferenceSet((H3cReference(path=str(Path(self.tmp.name) / "r.png"), kind="image"),))
        Path(refs.items[0].path).write_bytes(b"png-stub")
        before = len(self.fake.requests)
        out = nodes.H3cAppImageGenerate.execute(
            connection=self.cfg,
            prompt="edit instruction",
            image_size="custom", width=320, height=448,
            text_encoder=H3cTextEncoder(id="standard", label="Standard"), seed="7", count=2,
            references=refs, reference_short_edge=512, reference_latents=False,
            codecopsd=False, timeout_seconds=0,
        )
        images, paths_json, job_json = out.result
        self.assertEqual(tuple(images.shape), (2, 32, 32, 3))
        self.assertEqual(images.dtype, torch.float32)
        self.assertEqual(len(json.loads(paths_json)), 2)
        new_requests = self.fake.requests[before:]
        self.assertFalse(any(r["path"] == "/api/validate" for r in new_requests))
        body = next(r["body"] for r in new_requests if r["path"] == "/api/generate")
        self.assertEqual(body["kind"], "image")
        self.assertEqual(body["image_size"], "canvas-320x448")
        self.assertEqual(body["count"], 2)
        self.assertFalse(body["reference_latents"])
        self.assertEqual(body["references"], [refs.items[0].path])
        self.assertEqual(body["text_encoder"], "standard")
        self.assertEqual(body["seed"], "7")

    def test_project_job_control_upscale_refmod_and_continue(self) -> None:
        conn = self.cfg
        self.assertTrue(nodes.H3cAppProject.execute(action="ensure", name="", directory="", path="", connection=conn).result[1])
        first_project = self.fake.project["name"]
        self.assertTrue(nodes.H3cAppProject.execute(action="ensure", name="", directory="", path="", connection=conn).result[1])
        self.assertEqual(self.fake.project["name"], first_project)
        self.assertEqual(sum(r["path"] == "/api/project/new" for r in self.fake.requests), 1)

        self.fake.hold_jobs = True
        submit = self.fake.handle("POST", "/api/generate", {}, {"kind": "video", "prompt": "held", "client_request_id": "held-1"})[1]
        held_id = submit["job_id"]
        status = nodes.H3cAppJobStatus.execute(job_id=held_id, connection=conn).result
        self.assertIn(status[0], ("accepted", "running"))
        cancelled = nodes.H3cAppCancelJob.execute(job_id=held_id, connection=conn).result
        self.assertTrue(cancelled[0])
        self.assertEqual(self.fake.jobs[held_id]["state"], "cancelled")
        self.fake.hold_jobs = False
        self.fake.active_job = None

        source = Path(self.tmp.name) / "source.mp4"
        source.write_bytes(b"input-video-stub")
        video_in = video_from_file(str(source))
        up = nodes.H3cAppVideoUpscale.execute(
            video=video_in, upscaler="Standard — standard", scale=2.0, output_path="",
            timeout_seconds=0, connection=conn,
        ).result
        self.assertTrue(Path(up[1]).is_file())
        self.assertEqual(self.fake.upscale_requests[-1]["scale"], 2.0)
        self.assertEqual(self.fake.upscale_requests[-1]["upscaler"], "standard")
        with self.assertRaises(H3cAppError):
            nodes.H3cAppVideoUpscale.execute(
                video=video_in, upscaler="openH3", scale=2.0, output_path="", timeout_seconds=0, connection=conn
            )
        with self.assertRaises(H3cAppError):
            nodes.H3cAppVideoUpscale.execute(
                video=video_in, upscaler="RealESRGANGeneral", scale=2.0, output_path="", timeout_seconds=0,
                connection=conn,
            )

        images = torch.zeros((2, 8, 8, 3))
        ext = nodes.H3cAppRefModExtract.execute(
            images=images, name="unit-ref", resolution_cap=0, latent_frames=16, max_seconds=15,
            timeout_seconds=0, connection=conn,
        ).result
        self.assertEqual(Path(ext[1]).suffix, ".safetensors")
        self.assertEqual(ext[0].items[0].kind, "refmod")
        extract_body = self.fake.extract_requests[-1]
        self.assertEqual(extract_body["mode"], "full")
        self.assertEqual(len(extract_body["paths"]), 2)
        self.assertNotIn("resolution_cap", extract_body)

        imported = nodes.H3cAppContinueVideoImport.execute(
            video=video_from_file(str(source)), size_profile="video", carry_frames=22,
            crop_x=0.5, crop_y=0.5, timeout_seconds=0, connection=conn,
        ).result
        self.assertTrue(imported[0].endswith(".mp4"))
        self.assertIn('"continue_from"', imported[1])

    def test_upload_mode_sends_only_upload_refs_and_cleans_up(self) -> None:
        cfg = H3cAppConnectionConfig(
            base_url=self.fake.url,
            token=TOKEN,
            poll_interval=0.01,
            connection_grace=0.2,
            timeout=2.0,
            image_transfer="upload",
        )
        out = nodes.H3cAppVideoGenerate.execute(
            connection=cfg,
            prompt="uploaded frames",
            first_frame=torch.zeros((1, 16, 16, 3), dtype=torch.float32),
            last_frame=torch.ones((1, 16, 16, 3), dtype=torch.float32),
            timeout_seconds=0,
        )
        job_id = json.loads(out.result[3])["job_id"]
        body = self.fake.jobs[job_id]["payload"]
        self.assertTrue(body["first_frame_path"].startswith("upload:"))
        self.assertTrue(body["last_frame_path"].startswith("upload:"))
        self.assertEqual(self.fake.uploads, {})
        self.assertEqual(len(self.fake.deleted_uploads), 2)

        ref_set = nodes.H3cAppImageReference.execute(
            image=torch.zeros((1, 16, 16, 3), dtype=torch.float32)
        ).result[0]
        out = nodes.H3cAppVideoGenerate.execute(
            connection=cfg,
            prompt="uploaded reference",
            references=ref_set,
            timeout_seconds=0,
        )
        job_id = json.loads(out.result[3])["job_id"]
        body = self.fake.jobs[job_id]["payload"]
        self.assertEqual(len(body["reference_paths"]), 1)
        self.assertTrue(body["reference_paths"][0].startswith("upload:"))
        self.assertEqual(self.fake.uploads, {})

        out = nodes.H3cAppImageGenerate.execute(
            connection=cfg,
            prompt="edit uploaded reference",
            references=ref_set,
            timeout_seconds=0,
        )
        job_id = json.loads(out.result[2])["job_id"]
        body = self.fake.jobs[job_id]["payload"]
        self.assertEqual(len(body["references"]), 1)
        self.assertTrue(body["references"][0].startswith("upload:"))
        self.assertEqual(self.fake.uploads, {})

    def test_upload_mode_cleans_up_after_cancellation(self) -> None:
        cfg = H3cAppConnectionConfig(
            base_url=self.fake.url,
            token=TOKEN,
            poll_interval=0.01,
            connection_grace=0.2,
            timeout=2.0,
            image_transfer="upload",
        )
        self.fake.hold_jobs = True
        with self.assertRaises(H3cAppCancelled):
            nodes.H3cAppVideoGenerate.execute(
                connection=cfg,
                prompt="cancel after upload",
                first_frame=torch.zeros((1, 8, 8, 3), dtype=torch.float32),
                timeout_seconds=0.03,
            )
        self.assertEqual(self.fake.uploads, {})
        self.assertEqual(len(self.fake.deleted_uploads), 1)


if __name__ == "__main__":
    unittest.main()
