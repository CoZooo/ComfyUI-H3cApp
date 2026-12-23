"""Static checks for the shipped workflow examples.

Every node type, link and API-prompt class in the examples must exist in the
installed ComfyUI plus this extension.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path

from _support import ROOT, load_plugin

EXPECTED_WORKFLOWS = {
    "01_text_to_video.json": {"H3cAppVideoGenerate", "SaveVideo"},
    "02_image_to_video.json": {"LoadImage", "H3cAppVideoGenerate", "SaveVideo"},
    "03_advanced_parameters.json": {"H3cAppVideoGenerate", "SaveVideo"},
    "04_lora_pika_flex.json": {"H3cAppLora", "H3cAppVideoGenerate", "SaveVideo"},
    "05_image_and_video_references.json": {
        "LoadImage", "LoadVideo", "H3cAppImageReference", "H3cAppVideoReference",
        "H3cAppCombineReferences", "H3cAppVideoGenerate", "SaveVideo",
    },
    "06_video_and_upscale.json": {"H3cAppVideoGenerate", "H3cAppVideoUpscale", "SaveVideo"},
    "07_mixed_comfyui_nodes.json": {
        "LoadImage", "H3cAppImageReference", "H3cAppImageGenerate",
        "H3cAppVideoGenerate", "SaveVideo", "SaveImage", "GetVideoComponents", "PreviewImage",
    },
    "08_two_calls_and_continuation.json": {
        "H3cAppContinueVideoImport", "H3cAppVideoGenerate", "SaveVideo",
    },
    "09_bf16_quality_and_reuse.json": {"H3cAppTextEncoder", "H3cAppVideoGenerate", "SaveVideo"},
    "10_refmod_extract_and_reference.json": {"H3cAppRefModExtract", "H3cAppVideoGenerate", "SaveVideo"},
}


def _read(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


class ShippedExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        module = load_plugin()
        # Importing ComfyUI's own node registry ensures the standard nodes used
        # by the examples are real, not names invented by this repository.
        import nodes as comfy_nodes

        cls.comfy_nodes = set(comfy_nodes.NODE_CLASS_MAPPINGS)
        # SaveVideo, LoadVideo, GetVideoComponents and PreviewVideo are V3
        # nodes; they are intentionally absent from NODE_CLASS_MAPPINGS.
        from comfy_extras import nodes_video

        video_extension = asyncio.run(nodes_video.comfy_entrypoint())
        video_nodes = asyncio.run(video_extension.get_node_list())
        for node_class in video_nodes:
            cls.comfy_nodes.add(node_class.define_schema().node_id)
        cls.our_node_ids = {
            "H3cAppConnection", "H3cAppServerInfo", "H3cAppCatalog",
            "H3cAppSelectVideoModel", "H3cAppTextEncoder", "H3cAppLora",
            "H3cAppImageReference", "H3cAppVideoReference", "H3cAppAudioReference",
            "H3cAppRefModReference", "H3cAppCombineReferences",
            "H3cAppContinueVideoImport", "H3cAppVideoGenerate", "H3cAppImageGenerate",
            "H3cAppVideoUpscale", "H3cAppRefModExtract", "H3cAppProject",
            "H3cAppJobStatus", "H3cAppCancelJob",
        }
        del module

    def test_all_ten_ui_workflows_have_real_nodes_and_integrity(self):
        for filename, required in EXPECTED_WORKFLOWS.items():
            path = ROOT / "examples" / filename
            self.assertTrue(path.is_file(), filename)
            workflow = _read(path)
            self.assertIsInstance(workflow.get("nodes"), list, filename)
            self.assertIsInstance(workflow.get("links"), list, filename)
            by_id = {node["id"]: node for node in workflow["nodes"]}
            types = {node.get("type") for node in workflow["nodes"]}
            self.assertTrue(required <= types, f"{filename}: missing required node types {required - types}")
            for node_type in types:
                self.assertTrue(
                    node_type in self.our_node_ids or node_type in self.comfy_nodes,
                    f"{filename}: unknown node type {node_type!r}",
                )
            for link in workflow["links"]:
                if isinstance(link, list):
                    if len(link) >= 6:
                        # ComfyUI 0.42's LiteGraph serializer emits
                        # [link_id, origin_id, origin_slot, target_id,
                        #  target_slot, type].
                        _, origin_id, origin_slot, target_id, target_slot = link[:5]
                    else:
                        origin_id, origin_slot, target_id, target_slot = link[:4]
                else:
                    origin_id, origin_slot = link["origin_id"], link["origin_slot"]
                    target_id, target_slot = link["target_id"], link["target_slot"]
                self.assertIn(origin_id, by_id, f"{filename}: link origin missing")
                self.assertIn(target_id, by_id, f"{filename}: link target missing")
                self.assertGreaterEqual(int(origin_slot), 0)
                self.assertGreaterEqual(int(target_slot), 0)

    def test_api_prompts_use_only_registered_nodes(self):
        prompts = sorted((ROOT / "examples" / "api").glob("*.prompt.json"))
        self.assertEqual(len(prompts), 10)
        for path in prompts:
            prompt = _read(path)
            self.assertIsInstance(prompt, dict, path.name)
            for node in prompt.values():
                node_type = node.get("class_type")
                self.assertTrue(
                    node_type in self.our_node_ids or node_type in self.comfy_nodes,
                    f"{path.name}: unknown API node type {node_type!r}",
                )
            # The frontend emits one prompt entry per UI node in these graphs.
            ui_name = path.name.replace(".prompt.json", ".json")
            self.assertEqual(
                len(prompt),
                len(_read(ROOT / "examples" / ui_name)["nodes"]),
                f"{path.name}: prompt/UI node count mismatch",
            )

    def test_bf16_quality_example_does_not_select_low_precision_or_fast_mode(self):
        workflow = _read(ROOT / "examples" / "09_bf16_quality_and_reuse.json")
        generators = [node for node in workflow["nodes"] if node.get("type") == "H3cAppVideoGenerate"]
        self.assertEqual(len(generators), 1)
        widgets = generators[0]["widgets_values"]
        # Widget order is verified against GET_SCHEMA in test_nodes; inspect by
        # the API prompt instead to avoid depending on UI widget ordering.
        prompt = _read(ROOT / "examples" / "api" / "09_bf16_quality_and_reuse.prompt.json")
        gen = next(node["inputs"] for node in prompt.values() if node["class_type"] == "H3cAppVideoGenerate")
        self.assertEqual(gen.get("speed_mode"), "quality")
        self.assertEqual(gen.get("reuse"), 3)
        self.assertEqual(gen.get("compute_mode"), "attentionCache")
        self.assertNotIn("quantization", json.dumps(prompt).lower())
        self.assertTrue(widgets)

    def test_workflows_stay_inside_expected_supported_surface(self):
        text = "\n".join(
            (ROOT / "examples" / name).read_text(encoding="utf-8")
            for name in EXPECTED_WORKFLOWS
        ).lower()
        # Features H3cApp API v4 does not expose must not be advertised by examples.
        for unsupported in ("negative_prompt", "cfg_scale", "interpolate", "frame_interpolation"):
            self.assertNotIn(unsupported, text)


if __name__ == "__main__":
    unittest.main()
