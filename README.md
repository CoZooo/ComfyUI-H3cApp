# ComfyUI-H3cApp

ComfyUI custom nodes for a separately running [H3cApp](https://github.com/JunzoKamahara/H3cApp).
H3cApp owns model loading, text encoding, inference and memory management; this plugin
handles ComfyUI workflow integration and calls H3cApp's HTTP API.

## Requirements

- H3cApp 0.14.4 (API v4), macOS arm64. The API is off by default.
- ComfyUI 0.42.0 or newer with the V3 node API.
- Python 3.10 or newer. No extra packages are installed by this plugin.

## Install

Open H3cApp's settings (⌥⌘,), enable **Use the API**, and start H3cApp. It listens on
`http://127.0.0.1:8420` and writes its token to `~/Library/Application Support/H3cApp/api-token`.

```bash
cd <your-ComfyUI>/custom_nodes
git clone https://github.com/CoZooo/ComfyUI-H3cApp.git
```

Restart ComfyUI. To update, run `git pull --ff-only` in the plugin directory.
The plugin can also be installed from ComfyUI Manager by searching for
`ComfyUI-H3cApp`.

Models, LoRAs, text encoders and upscalers are installed and licensed in H3cApp. This
repository does not download or modify model files. H3cApp keeps the selected model
loaded between jobs; the plugin never loads model weights itself.

## Nodes

All nodes are under the `H3cApp` category. Labels are shown in English and Simplified
Chinese. The `connection` socket is optional; when omitted, the node uses the default
connection described below.

- **H3cApp Connection** — base URL, token, token file, timeouts and reconnect grace.
- **H3cApp Server Info** — checks API compatibility and returns versions and status.
- **H3cApp Catalog** — reads models, LoRAs, text encoders, upscalers, RefMods and image models.
- **H3cApp Select Video Model** — switches H3cApp's active video model while it is idle.
- **H3cApp Text Encoder** — selects an encoder already installed in H3cApp.
- **H3cApp Project** — checks, creates, opens or closes an H3cApp project.
- **H3cApp LoRA** — builds an ordered LoRA stack.
- **H3cApp Image Reference / Video Reference / Audio Reference / RefMod Reference** — supply generation inputs.
- **H3cApp Combine References** — joins up to four reference sets in order.
- **H3cApp Continue Video Import** — imports a video into the open project for continuation.
- **H3cApp Video Generate** — text/image/reference video generation, continuation and advanced H3cApp options.
- **H3cApp Image Generate** — image generation and reference-based image editing.
- **H3cApp Video Upscale** — runs H3cApp's file-based video upscaler.
- **H3cApp RefMod Extract** — creates a RefMod from a video or image set.
- **H3cApp Job Status / Cancel Job** — reads task status and cancels a specific job.

See [docs/NODES.md](docs/NODES.md) for inputs, outputs, defaults and ranges, or
[docs/NODES_zh-CN.md](docs/NODES_zh-CN.md) for the Chinese version.

## Examples

Copy `examples/assets/*` into ComfyUI's `input` directory before opening the workflows.

| Workflow | Purpose |
|---|---|
| `01_text_to_video.json` | Text to video and SaveVideo |
| `02_image_to_video.json` | Image as first frame |
| `03_advanced_parameters.json` | Custom resolution, duration and sampling options |
| `04_lora_pika_flex.json` | Pika-H3-Flex LoRA |
| `05_image_and_video_references.json` | Image and video references |
| `06_video_and_upscale.json` | Generate then upscale |
| `07_mixed_comfyui_nodes.json` | Image editing plus standard ComfyUI save/preview nodes |
| `08_two_calls_and_continuation.json` | Two H3cApp calls and video continuation |
| `09_bf16_quality_and_reuse.json` | Quality settings with the standard text encoder |
| `10_refmod_extract_and_reference.json` | Extract and use a RefMod |

`examples/api/` contains API-prompt snapshots exported by the ComfyUI frontend. Dynamic
choices, such as the LoRA name in example 04, must match what is installed in H3cApp.

## Connection settings

Without a Connection node, settings come from the environment:

| Setting | Default |
|---|---|
| `H3CAPP_BASE_URL` | `http://127.0.0.1:8420` |
| `H3CAPP_TOKEN_FILE` | `~/Library/Application Support/H3cApp/api-token` |
| `H3CAPP_TOKEN` | Used after the Connection node's token and before the token file |
| `H3CAPP_TEMP_DIR` | ComfyUI's temp directory |

The token file is read on each request, so a token replaced after an H3cApp restart does
not require restarting ComfyUI. Prefer the token file or environment variable over
typing a token into a workflow.

Dynamic dropdowns are populated by ComfyUI server routes under `/h3capp/catalog/...`.
Those routes use the process environment above, not the Connection node attached to a
specific prompt. Set the environment for a non-default H3cApp instance and restart
ComfyUI. Execution still uses the Connection attached to the node.

H3cApp accepts paths on its own host. A remote H3cApp therefore needs access to the same
input, output and temp files; there is no upload endpoint. Images are sent as PNG files,
audio as WAV, and file-backed videos by their existing path.

## Behaviour and limitations

- Prompts are ordinary ComfyUI `STRING` values passed to H3cApp unchanged. Text encoding
  is done by H3cApp.
- The plugin uses ComfyUI's `IMAGE`, `VIDEO`, `AUDIO`, `STRING` and numeric sockets. It
  has no `MASK` socket, because the H3cApp API has no mask input.
- H3cApp API v4 has no negative prompt or CFG, generic video-to-video editing, frame
  interpolation, video format conversion, model unload or tensor upload. These are not
  exposed as plugin nodes. Standard ComfyUI nodes remain available for other processing.
- Progress comes from H3cApp's reported fraction for the submitted job. Interrupting or
  timing out cancels that job where the API allows it. Stale or lost replies are matched
  by `client_request_id` rather than submitted again.
- Video generation creates an H3cApp project only when none is open. Outputs are returned
  as standard `VIDEO` or `IMAGE` values for SaveVideo, PreviewVideo and SaveImage.
- LoRA strength, sampler and audio-shift overrides sent from the LoRA node are saved by
  H3cApp in that LoRA's entry. Defaults send only the name. Use Video Generate's
  top-level `sampler` and `audio_shift` for one-job overrides.
- H3cApp allows one GPU job at a time. The plugin does not add a second queue; a 409
  response is reported to the user.
- `openH3` is not offered in Video Upscale because H3cApp's file upscale endpoint cannot
  run it. Video Upscale uses the engines H3cApp reports as available for that endpoint.
- The plugin never quantizes, converts or overwrites models. `quality` is the default
  speed mode and the default text encoder is `standard`; other choices are explicit.

## License

MIT. H3cApp and ComfyUI are separate projects; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
