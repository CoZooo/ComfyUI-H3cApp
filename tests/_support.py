"""Import helpers for tests run with ComfyUI's own Python environment."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _comfyui_path() -> Path:
    """Use COMFYUI_PATH, or infer the checkout for an installed custom node."""
    configured = os.environ.get("COMFYUI_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    candidates = [Path.cwd(), *Path.cwd().parents]
    if ROOT.parent.name == "custom_nodes":
        candidates.insert(0, ROOT.parents[1])
    for candidate in candidates:
        if (candidate / "comfy_api").is_dir():
            return candidate.resolve()
    raise RuntimeError(
        "ComfyUI checkout not found. Run these tests from an installed "
        "custom_nodes/ComfyUI-H3cApp directory, or set COMFYUI_PATH to the "
        "ComfyUI directory containing comfy_api/."
    )


COMFYUI = _comfyui_path()


def load_plugin():
    if not (COMFYUI / "comfy_api").is_dir():
        raise RuntimeError(f"ComfyUI checkout not found at {COMFYUI}; set COMFYUI_PATH.")
    if str(COMFYUI) not in sys.path:
        sys.path.insert(0, str(COMFYUI))
    name = "comfy_h3c_plugin"
    module = sys.modules.get(name)
    if module is not None:
        return module
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
