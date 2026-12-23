"""ComfyUI V3 extension exposing the H3cApp nodes."""

from __future__ import annotations

from comfy_api.latest import ComfyExtension

from .nodes import (
    H3cAppAudioReference,
    H3cAppCancelJob,
    H3cAppCatalog,
    H3cAppCombineReferences,
    H3cAppConnection,
    H3cAppContinueVideoImport,
    H3cAppImageGenerate,
    H3cAppImageReference,
    H3cAppJobStatus,
    H3cAppLora,
    H3cAppProject,
    H3cAppRefModExtract,
    H3cAppRefModReference,
    H3cAppSelectVideoModel,
    H3cAppServerInfo,
    H3cAppTextEncoder,
    H3cAppVideoGenerate,
    H3cAppVideoReference,
    H3cAppVideoUpscale,
)


class H3cAppExtension(ComfyExtension):
    async def get_node_list(self):
        return [
            H3cAppConnection,
            H3cAppServerInfo,
            H3cAppCatalog,
            H3cAppSelectVideoModel,
            H3cAppTextEncoder,
            H3cAppLora,
            H3cAppImageReference,
            H3cAppVideoReference,
            H3cAppAudioReference,
            H3cAppRefModReference,
            H3cAppCombineReferences,
            H3cAppContinueVideoImport,
            H3cAppVideoGenerate,
            H3cAppImageGenerate,
            H3cAppVideoUpscale,
            H3cAppRefModExtract,
            H3cAppProject,
            H3cAppJobStatus,
            H3cAppCancelJob,
        ]


__all__ = ["H3cAppExtension"]
