# Node and parameter reference

All nodes belong to the `H3cApp` category. Titles, descriptions, input labels and
tooltips follow ComfyUI's language setting; English is the default and Simplified
Chinese translations are included. The node IDs below are the stable identifiers used
in workflow JSON. Optional `connection` inputs accept `H3CAPP_CONNECTION`; without one,
the README's environment defaults apply.

Custom sockets:

- `H3CAPP_CONNECTION` — connection settings from **Connection**.
- `H3CAPP_TEXT_ENCODER` — an encoder installed in H3cApp.
- `H3CAPP_LORA` — an ordered LoRA stack.
- `H3CAPP_REFERENCE` — ordered image, video, audio or RefMod inputs.

## Connection and discovery

### `H3cAppConnection` — Connection
Inputs: `base_url` (empty), `token` (empty), `token_file` (empty), `timeout` (30 s),
`poll_interval` (0.5 s), `connection_grace` (20 s), `image_transfer` (`auto`).
Outputs: `connection`, `config_json`.

`token` overrides the token file. The token file or `H3CAPP_TOKEN` is preferred over
typing a token in the node because workflow JSON can contain widget values.

`image_transfer` controls still-image inputs only. `auto` keeps loopback paths and
uploads for non-loopback connections when H3cApp reports uploads enabled; `upload`
always uploads (and errors if unsupported); `path` never uploads. Uploads cover image
references, first/last frames and image fields in reference sets or custom clips.
Audio, video and RefMod paths are unchanged. The plugin removes its uploads after the
execution; H3cApp expires leftovers after 24 hours.

### `H3cAppServerInfo` — Server Info
Outputs: `compatible`, `api_version`, `app_version`, `build`, `message`,
`capabilities_json`, `status_json`. `compatible` requires API version 4 or newer.

### `H3cAppCatalog` — Catalog
Outputs: `models_json`, `loras_json`, `text_encoders_json`, `upscalers_json`,
`refmods_json`, `image_models_json`.

### `H3cAppSelectVideoModel` — Select Video Model
Inputs: `model` (installed models), `connection`.
Outputs: `model_id`, `response_json`.

Calls H3cApp's model-select endpoint. It cannot switch while H3cApp is busy.
Image models have no selection endpoint in API v4.

### `H3cAppTextEncoder` — Text Encoder
Inputs: `encoder` (`standard` or another ready encoder), `connection`.
Outputs: `text_encoder`, `id`.

### `H3cAppProject` — Project
Inputs: `action` (`status`, `ensure`, `new`, `open`, `close`), `name`, `directory`,
`path`, `connection`.
Outputs: `project_json`, `open`, `name`, `path`, `message`.

`ensure` creates a project only if none is open. `open` takes an H3cApp-host path.

## Components and references

### `H3cAppLora` — LoRA
Inputs: `lora_name`, `previous`, `use_saved_strength` (true), `strength` (1.0),
`sampler` (`saved`, `auto`, `euler`, `renoise`), `audio_shift` (-1), `connection`.
Outputs: `loras`, `api_json`.

Connect nodes through `previous` to keep order. With `use_saved_strength` enabled, a
bare name is sent and H3cApp keeps the saved strength. Non-default `strength`, `sampler`
or `audio_shift` are saved by H3cApp to that LoRA entry. Use Video Generate's top-level
`sampler` and `audio_shift` for one-job overrides. Pika-H3-Flex is selected by name from
the installed LoRA list. Duplicate names in one stack are rejected by the plugin.

### `H3cAppImageReference` — Image Reference
Inputs: `image` (`IMAGE` or batch). Outputs: `references`, `count`.

Each image is written as an 8-bit RGB PNG.

### `H3cAppVideoReference` — Video Reference
Inputs: `video` (`VIDEO`), `sound` (false). Output: `references`.

`sound` also sends the video's audio as a reference when present.

### `H3cAppAudioReference` — Audio Reference
Inputs: `audio` (`AUDIO`). Output: `references`.

One waveform is written as 16-bit PCM WAV; batches larger than one are rejected.

### `H3cAppRefModReference` — RefMod Reference
Inputs: `refmod` (installed RefMods), `strength` (1.0, range `(0, 1]`), `member`
(-1 to omit), `connection`.
Outputs: `references`, `path`.

### `H3cAppCombineReferences` — Combine References
Inputs: `references_a`, `references_b`, `references_c`, `references_d` (all optional).
Outputs: `references`, `summary`.

### `H3cAppContinueVideoImport` — Continue Video Import
Inputs: `video`, `size_profile` (`video`, `current`, or a generation size name),
`carry_frames` (22, 39 or 56), `crop_x`/`crop_y` (0.5), `timeout_seconds` (0),
`connection`.
Outputs: `continue_from`, `info_json`.

Imports the video into the open H3cApp project and waits for it to appear. Connect
`continue_from` to Video Generate. H3cApp has no cancel endpoint for this import.

### `H3cAppRefModExtract` — RefMod Extract
Inputs: `video` (`VIDEO`) or `images` (`IMAGE` batch), plus `name` (empty),
`resolution_cap` (0), `latent_frames` (16), `max_seconds` (15), `timeout_seconds` (0),
`connection`.
Outputs: `references`, `path`, `info_json`.

Use one source: a video, one image, or an image batch of 2–32. `resolution_cap=0`
keeps H3cApp's default (1024 for video/single image, 512 for an image stack);
otherwise H3cApp accepts 320–4096. `latent_frames` is 1–362 and `max_seconds` is 1–15.
Waits for the new RefMod to appear in H3cApp's catalog before returning.

## Generation

### `H3cAppVideoGenerate` — Video Generate
Outputs: `video` (first result), `videos` (list), `paths_json`, `job_json`.

VideoGenerate accepts a `STRING` prompt from a widget or another node and sends it
unchanged. `first_frame` and `last_frame` take a single image each. Outputs are
standard `VIDEO` values usable by SaveVideo, PreviewVideo, Get Video Components or
other nodes. Video generation ensures a project is open, creating one only when needed.

Core inputs:

| Input | Default | Notes |
|---|---|---|
| `prompt` | required `STRING` | Raw prompt; no negative prompt or CFG field exists |
| `size_profile` | `square` | Exact H3cApp names: `landscape-small`, `landscape-small-x2`, `landscapeNative`, `landscapeUpscaled`, `landscape-large`, `landscape-large-x2`, `square-small`, `square-small-x2`, `square`, `square-medium-x2`, `square-large`, `square-large-x2`, `portrait-small`, `portrait-small-x2`, `portraitNative`, `portraitUpscaled`, `portrait-large`, `portrait-large-x2`, or `custom`. `square` is square-medium (512) |
| `width`, `height` | 512 | Only for `custom`. Without `custom_x2`: 256–1344, step 32. With `custom_x2`: finished output sides 512–2688, step 64 |
| `custom_x2` | false | Only with `size_profile=custom`; sends `custom-WxH-x2` |
| `seconds` | 5 | 1–15 for one generation; 16–90 (or 15) with `chained`; H3cApp validates the combination |
| `count` | 1 | 1–20; batch and chaining rules are checked by H3cApp |
| `seed` | empty | Empty lets H3cApp choose; otherwise decimal string from 0 to 18446744073709551615 |

Sampling and memory inputs:

| Input | Default | Notes |
|---|---|---|
| `steps` | 20 | 2–40. Pika-H3-Flex and HyperFlow Flash require 6; some pi-H3 LoRAs require 2 or 4 |
| `reuse` | 2 | 1–3. Sent to H3cApp; Pika/fast modes may require 1 |
| `compute_mode` | `auto` | `auto` omits the field. Other choices: `attentionCache`, `resident`, `ssdStreaming` |
| `speed_mode` | `quality` | `quality`, `fast`, `fastest` |
| `dit_layers` | 50 | 35–50; Pika-H3-Flex requires 50 |
| `dit_layer_order` | `hyperflow` | `hyperflow` or `h3tiny` |
| `fast_attention` | false | Optional H3cApp flag |
| `sol_attention` | false | Optional H3cApp flag |
| `codecopsd` | false | Optional H3cApp flag; some LoRA combinations reject it |
| `sol_tau` | `0.5` | `0.5` or `1.0` |
| `frame_latents` | false | Optional H3cApp flag |

Inputs and advanced options:

| Input | Default | Notes |
|---|---|---|
| `text_encoder` | omitted | Optional `H3cAppTextEncoder`; omitted uses H3cApp's `standard` encoder |
| `loras` | omitted | Ordered `H3CAPP_LORA` stack |
| `first_frame`, `last_frame` | omitted | One image each; cannot be combined with references |
| `references` | omitted | `H3CAPP_REFERENCE` set of images, videos, audio or RefMods |
| `continue_from` | empty | Project video name from Continue Video Import |
| `forced_audio` | omitted | Audio for lip-sync; `forced_audio_offset` defaults to 0 s |
| `chained` | false | Joined/chained generation; H3cApp sets model and duration rules |
| `chain_clip_seconds` | 7 | 5 or 7 |
| `clip_prompts_json` | empty | JSON array of strings sent as `clip_prompts` |
| `clip_references_json` | empty | JSON array of booleans sent as `clip_references` |
| `clips_json` | empty | JSON array of clip objects sent as `clips` |
| `sampler` | `default` | `default` omits; `auto`, `euler`, `renoise` override this job only |
| `audio_shift` | -1 | -1 omits; 0 is auto; otherwise 0–100 for this job only |
| `timeout_seconds` | 0 | 0 waits indefinitely; a positive value cancels this job on expiry |

Video requests are checked with H3cApp's validation endpoint before submission.
Invalid JSON or values outside the plugin's ranges raise an error without clamping.
Model/LoRA-specific rules are enforced by H3cApp and its message is shown.

### `H3cAppImageGenerate` — Image Generate
Outputs: `images` (`IMAGE` batch), `paths_json`, `job_json`.

Inputs:

| Input | Default | Notes |
|---|---|---|
| `prompt` | required `STRING` | Raw prompt |
| `image_size` | `square-standard` | `landscape`/`square`/`portrait` × `standard`/`large`/`xl`, or `custom` |
| `width`, `height` | 1024 | Only for `custom`; 256–4096, step 32; sent as `canvas-WxH` |
| `text_encoder` | omitted | Optional H3cApp encoder |
| `seed` | empty | Empty or decimal string |
| `count` | 1 | 1–20; returned images must share dimensions to form one batch |
| `references` | omitted | Image-only reference set |
| `reference_short_edge` | 1024 | 512–2048 |
| `reference_latents` | true | H3cApp reference-latent option |
| `codecopsd` | false | Optional H3cApp flag |
| `timeout_seconds` | 0 | Same wait/cancel behavior as video |

Image generation does not call the video-only validation endpoint. It submits the job
directly and reports H3cApp's error or failed job message. H3cApp handles untitled
projects for this request.

## Post-processing and jobs

### `H3cAppVideoUpscale` — Video Upscale
Inputs: `video` (`VIDEO`), `upscaler`, `scale` (2.0; 1–8, step 0.01), `output_path`
(empty), `timeout_seconds` (0), `connection`.
Outputs: `video`, `path`, `info_json`.

The `upscaler` list comes from H3cApp and excludes unavailable engines and `openH3`.
An empty `output_path` uses a new file under ComfyUI's temp area. Existing files are
not overwritten. H3cApp allows one video upscale at a time; timeout or interruption
calls its upscale cancel endpoint.

### `H3cAppJobStatus` — Job Status
Input: `job_id` (`STRING`; empty reads `/api/status`).
Outputs: `state`, `progress_fraction`, `message`, `job_json`, `status_json`.

### `H3cAppCancelJob` — Cancel Job
Input: `job_id` (exact task ID).
Outputs: `accepted`, `response_json`, `message`.

### `VideoGenerate` / `ImageGenerate` outputs
`video` and `images` can connect to standard ComfyUI save, preview and processing
nodes. `videos` is an output list. `continue_from` from Continue Video Import is a
`STRING` input on Video Generate. The `*_json` outputs are `STRING` values.
