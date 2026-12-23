# Third-party notices

ComfyUI-H3cApp is an independent ComfyUI client. It does not redistribute the
H3cApp application, H3cApp source code, MiniMax model weights, LoRA adapters,
text encoders, upscalers, RefMods, or ComfyUI.

## H3cApp

- Project: H3cApp, upstream `https://github.com/JunzoKamahara/H3cApp`
- Inspected revision: `0278cf31fa058221b9a91c049a6701fc0fc6f6d5` (H3cApp 0.14.5)
- License: MIT, Copyright (c) 2026 Salvatore Sanfilippo
- Use in this repository: its public API documentation and native API
  implementation were inspected to define the HTTP contract. This plugin
  communicates with an independently installed and running H3cApp process.
  No H3cApp code or binary is bundled in this repository.

## ComfyUI

- Project: ComfyUI, upstream `https://github.com/comfyanonymous/ComfyUI`
- Use in this repository: the plugin imports ComfyUI's V3 node/IO API,
  `folder_paths`, progress and interrupt helpers. ComfyUI is installed and
  licensed separately by the user.

## Models and optional components

MiniMax H3 (including BF16 weights and pruned variants), Pika-H3-Flex, LoRAs,
text encoders, upscalers, RefMods, and any model downloads remain subject to
their own licenses and terms. H3cApp manages download, license acceptance,
loading and inference. This plugin ships no model weights and never accepts a
license, downloads a model, converts a checkpoint, or changes a model file.

## Example media and test fixture

The tiny PNG/MP4 files under `examples/assets/` and the H.264 fixture under
`tests/fixtures/` are generated project fixtures covered by this repository's
MIT license. They are placeholders for workflow wiring and tests, not generated
MiniMax H3 results.
