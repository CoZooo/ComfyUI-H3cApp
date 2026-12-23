"""ComfyUI-H3cApp: native H3cApp API nodes for ComfyUI.

H3cApp is the independent inference backend.  This package never loads H3cApp
models or text encoders into ComfyUI.
"""

from .h3capp_comfy.extension import H3cAppExtension
from .h3capp_comfy.routes import register_routes


async def comfy_entrypoint():
    register_routes()
    return H3cAppExtension()


__all__ = ["comfy_entrypoint", "H3cAppExtension"]
