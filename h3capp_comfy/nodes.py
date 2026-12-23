"""ComfyUI V3 nodes for the H3cApp custom-node plugin.

All inference, model loading, text encoding, scheduling, cancellation and
resource management stay in H3cApp.  These nodes only exchange files,
parameters and real backend status with H3cApp's native API.
"""

from __future__ import annotations

import json
import os
from typing import Any

from comfy_api.latest import io, ui

from . import comfy_bridge
from .client import H3cAppClient
from .errors import H3cAppError
from .media import (
    audio_to_wav,
    cleanup_temp_dir,
    default_output_dir,
    ensure_file,
    image_to_png,
    images_to_pngs,
    make_work_dir,
    new_output_path,
    pngs_to_image,
    video_to_path,
)
from .types import (
    CHAIN_CLIP_SECONDS,
    COMPUTE_MODES,
    CONNECTION_TYPE,
    CARRY_FRAMES,
    IMAGE_TRANSFER_MODES,
    H3cAppConnectionConfig,
    H3cLora,
    H3cLoraStack,
    H3cReference,
    H3cReferenceSet,
    H3cTextEncoder,
    IMAGE_SIZE_PROFILES,
    IMPORT_SIZE_PROFILES,
    LORA_SAMPLERS,
    LORA_TYPE,
    REFERENCE_TYPE,
    SAMPLERS,
    SPEED_MODES,
    TEXT_ENCODER_TYPE,
    VIDEO_SIZE_PROFILES,
    as_lora_stack,
    as_reference_set,
    choice_to_id,
)
from .uploads import upload_session_for

CATEGORY = "H3cApp"
SEED_MAX = 2**64 - 1

ConnectionType = io.Custom(CONNECTION_TYPE)
TextEncoderType = io.Custom(TEXT_ENCODER_TYPE)
LoraType = io.Custom(LORA_TYPE)
ReferencesType = io.Custom(REFERENCE_TYPE)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _connection_input() -> Any:
    return ConnectionType.Input(
        "connection",
        optional=True,
        tooltip="Connect an H3cApp Connection node; omit it to use the local default.",
    )


def _config(connection: Any) -> H3cAppConnectionConfig:
    if connection is None:
        return H3cAppConnectionConfig()
    if isinstance(connection, H3cAppConnectionConfig):
        return connection
    raise H3cAppError("connection must come from an H3cApp Connection node.")


def _client(connection: Any, *, require_compatible: bool = True) -> H3cAppClient:
    client = H3cAppClient(_config(connection))
    if require_compatible:
        client.ensure_compatible()
    return client


def _remote(route: str) -> io.RemoteOptions:
    return io.RemoteOptions(
        route=route,
        refresh_button=True,
        control_after_refresh="first",
        timeout=10000,
        max_retries=1,
        refresh=5000,
    )


def _parse_seed(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if not text.isdigit():
        raise H3cAppError(
            "seed must be an empty string (H3cApp chooses) or a decimal integer "
            f"from 0 to {SEED_MAX}."
        )
    number = int(text)
    if number < 0 or number > SEED_MAX:
        raise H3cAppError(f"seed must be between 0 and {SEED_MAX}.")
    return str(number)


def _parse_json_value(value: Any, expected: type, name: str) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        raise H3cAppError(f"{name} must be JSON text.")
    text = value.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise H3cAppError(f"{name} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, expected):
        raise H3cAppError(f"{name} must decode to a JSON {expected.__name__}.")
    return parsed


def _validation_error(problems: Any) -> str:
    if isinstance(problems, list):
        return "; ".join(str(item) for item in problems)
    return str(problems)


def _validate_or_raise(client: H3cAppClient, payload: dict[str, Any]) -> dict[str, Any]:
    result = client.validate(payload)
    if result.get("valid") is False:
        message = _validation_error(result.get("problems") or "H3cApp rejected the request.")
        raise H3cAppError(f"H3cApp validation failed: {message}", status=400, body=result)
    return result


def _output_paths(job: dict[str, Any], *, prefer_joined: bool = True) -> list[str]:
    outputs = job.get("outputs")
    rows = [item for item in outputs if isinstance(item, dict)] if isinstance(outputs, list) else []
    if prefer_joined:
        joined = [item for item in rows if item.get("joined_clips")]
        if joined:
            rows = joined
    paths: list[str] = []
    for item in rows:
        path = item.get("path")
        if isinstance(path, str) and path and path not in paths:
            paths.append(path)
    if not paths:
        result = job.get("result")
        if isinstance(result, str) and result:
            paths.append(result)
    return paths


def _cleanup_if_empty(directory: str | None) -> None:
    if not directory:
        return
    try:
        if os.path.isdir(directory) and not os.listdir(directory):
            os.rmdir(directory)
    except OSError:
        pass


def _reference_summary(refs: H3cReferenceSet) -> str:
    counts: dict[str, int] = {}
    for item in refs.items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "none"


# ---------------------------------------------------------------------------
# Connection and catalog
# ---------------------------------------------------------------------------


class H3cAppConnection(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppConnection",
            display_name="H3cApp Connection (连接配置)",
            category=CATEGORY,
            description=(
                "Configure the H3cApp native API endpoint. H3cApp remains an independent "
                "application; this node does not start or load it."
            ),
            inputs=[
                io.String.Input(
                    "base_url",
                    default="",
                    tooltip="http://127.0.0.1:8420 by default (or H3CAPP_BASE_URL).",
                ),
                io.String.Input(
                    "token",
                    default="",
                    tooltip="Optional explicit API token. Prefer the token file or H3CAPP_TOKEN.",
                    advanced=True,
                ),
                io.String.Input(
                    "token_file",
                    default="",
                    tooltip="Optional token file. Default: ~/Library/Application Support/H3cApp/api-token",
                    advanced=True,
                ),
                io.Float.Input("timeout", default=30.0, min=0.1, max=600.0, step=0.5, advanced=True),
                io.Float.Input("poll_interval", default=0.5, min=0.05, max=30.0, step=0.05, advanced=True),
                io.Float.Input(
                    "connection_grace",
                    default=20.0,
                    min=0.0,
                    max=600.0,
                    step=1.0,
                    advanced=True,
                    tooltip="Seconds to tolerate a temporary connection loss before failing a job.",
                ),
                io.Combo.Input(
                    "image_transfer",
                    options=IMAGE_TRANSFER_MODES,
                    default="auto",
                    tooltip=(
                        "How still images reach H3cApp. auto: upload for non-loopback "
                        "connections when supported, keep paths locally; upload: always "
                        "use /api/uploads (H3cApp 0.14.5+); path: send H3cApp-host paths. "
                        "Videos, audio and RefMods remain paths."
                    ),
                ),
            ],
            outputs=[
                ConnectionType.Output("connection"),
                io.String.Output("config_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        base_url: str,
        token: str,
        token_file: str,
        timeout: float,
        poll_interval: float,
        connection_grace: float,
        image_transfer: str = "auto",
    ) -> io.NodeOutput:
        config = H3cAppConnectionConfig(
            base_url=base_url or "",
            token=token or "",
            token_file=token_file or "",
            timeout=timeout,
            poll_interval=poll_interval,
            connection_grace=connection_grace,
            image_transfer=image_transfer or "auto",
        )
        public = {
            "base_url": config.base_url,
            "token_file": config.resolved_token_file(),
            "timeout": config.timeout,
            "poll_interval": config.poll_interval,
            "connection_grace": config.connection_grace,
            "image_transfer": config.image_transfer,
        }
        return io.NodeOutput(config, _json(public))


class H3cAppServerInfo(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppServerInfo",
            display_name="H3cApp Server Info (连接与版本)",
            category=CATEGORY,
            description="Check the H3cApp connection, API compatibility, app version and live status.",
            inputs=[_connection_input()],
            outputs=[
                io.Boolean.Output("compatible"),
                io.Int.Output("api_version"),
                io.String.Output("app_version"),
                io.String.Output("build"),
                io.String.Output("message"),
                io.String.Output("capabilities_json"),
                io.String.Output("status_json"),
            ],
        )

    @classmethod
    def execute(cls, connection: Any = None) -> io.NodeOutput:
        client = _client(connection, require_compatible=False)
        compatibility = client.compatibility()
        capabilities = client.capabilities()
        try:
            status = client.status()
        except H3cAppError as exc:
            status = {"error": str(exc)}
        try:
            api_version = int(capabilities.get("api_version", 0))
        except (TypeError, ValueError):
            api_version = 0
        app_version = str(capabilities.get("app_version", ""))
        build = str(capabilities.get("build", ""))
        message = str(compatibility.get("message", ""))
        preview = (
            f"compatible={bool(compatibility.get('compatible'))} api_version={api_version} "
            f"app_version={app_version} build={build}\n{message}"
        )
        return io.NodeOutput(
            bool(compatibility.get("compatible")),
            api_version,
            app_version,
            build,
            message,
            _json(capabilities),
            _json(status),
            ui=ui.PreviewText(preview),
        )


class H3cAppCatalog(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppCatalog",
            display_name="H3cApp Catalog (目录列表)",
            category=CATEGORY,
            description="Fetch the live model, LoRA, text encoder, upscaler, RefMod and image-model catalogs from H3cApp.",
            inputs=[_connection_input()],
            outputs=[
                io.String.Output("models_json"),
                io.String.Output("loras_json"),
                io.String.Output("text_encoders_json"),
                io.String.Output("upscalers_json"),
                io.String.Output("refmods_json"),
                io.String.Output("image_models_json"),
            ],
        )

    @classmethod
    def execute(cls, connection: Any = None) -> io.NodeOutput:
        client = _client(connection)
        models = client.models()
        loras = client.loras()
        encoders = client.text_encoders()
        upscalers = client.upscalers()
        refmods = client.refmods()
        image_models = client.image_models()
        preview = (
            f"models={len(models)} loras={len(loras)} "
            f"text_encoders={len(encoders.get('text_encoders', []))} "
            f"upscalers={len(upscalers)} refmods={len(refmods)} image_models={len(image_models)}"
        )
        return io.NodeOutput(
            _json(models),
            _json(loras),
            _json(encoders),
            _json(upscalers),
            _json(refmods),
            _json(image_models),
            ui=ui.PreviewText(preview),
        )


class H3cAppSelectVideoModel(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppSelectVideoModel",
            display_name="H3cApp Select Video Model (选择视频模型)",
            category=CATEGORY,
            description=(
                "Select an installed H3cApp video model. H3cApp switches only while idle; "
                "the model stays loaded in H3cApp and is reused by later jobs."
            ),
            inputs=[
                _connection_input(),
                io.Combo.Input(
                    "model",
                    options=[""],
                    default="",
                    remote=_remote("/h3capp/catalog/models"),
                    tooltip="Installed models from H3cApp; use the refresh button to reload.",
                ),
            ],
            outputs=[
                io.String.Output("model_id"),
                io.String.Output("response_json"),
            ],
        )

    @classmethod
    def execute(cls, model: str, connection: Any = None) -> io.NodeOutput:
        client = _client(connection)
        items = client.models()
        model_id = choice_to_id(model, items, id_key="id", label_key="name")
        response = client.select_model(model_id)
        return io.NodeOutput(model_id, _json(response))

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        # The installed-model catalog is remote; ComfyUI's static combo list is
        # only a fallback. execute() resolves and validates the live value.
        return True


class H3cAppTextEncoder(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppTextEncoder",
            display_name="H3cApp Text Encoder (文本编码器)",
            category=CATEGORY,
            description=(
                "Choose the text encoder H3cApp uses internally. The default is H3cApp's "
                "original standard encoder; no encoder is loaded in ComfyUI."
            ),
            inputs=[
                _connection_input(),
                io.Combo.Input(
                    "encoder",
                    options=["standard"],
                    default="standard",
                    remote=_remote("/h3capp/catalog/text_encoders"),
                    tooltip="Ready encoders from GET /api/text-encoders.",
                ),
            ],
            outputs=[
                TextEncoderType.Output("text_encoder"),
                io.String.Output("id"),
            ],
        )

    @classmethod
    def execute(cls, encoder: str, connection: Any = None) -> io.NodeOutput:
        client = _client(connection)
        payload = client.text_encoders()
        items = payload.get("text_encoders")
        if not isinstance(items, list):
            raise H3cAppError("H3cApp returned an invalid text-encoder catalog.")
        encoder_id = choice_to_id(encoder, items, id_key="id", label_key="label")
        chosen = next((item for item in items if str(item.get("id")) == encoder_id), None)
        if chosen is None:
            raise H3cAppError(f"H3cApp text encoder {encoder_id!r} is not installed.")
        if chosen.get("ready") is False:
            reason = chosen.get("reason") or chosen.get("message") or "it is not ready"
            raise H3cAppError(f"H3cApp text encoder {encoder_id!r} is not ready: {reason}")
        label = str(chosen.get("label") or chosen.get("name") or encoder_id)
        return io.NodeOutput(H3cTextEncoder(id=encoder_id, label=label), encoder_id)

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True


# ---------------------------------------------------------------------------
# LoRA stack and references
# ---------------------------------------------------------------------------


class H3cAppLora(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppLora",
            display_name="H3cApp LoRA (扩展组件)",
            category=CATEGORY,
            description=(
                "Add one installed H3cApp LoRA to an ordered stack. Pika-H3-Flex is selected "
                "the same way; H3cApp validates its model-specific rules."
            ),
            inputs=[
                _connection_input(),
                io.Combo.Input(
                    "lora_name",
                    options=[""],
                    default="",
                    remote=_remote("/h3capp/catalog/loras"),
                    tooltip="Installed LoRA names from GET /api/loras.",
                ),
                LoraType.Input("previous", optional=True, tooltip="Connect another H3cApp LoRA node to build a stack."),
                io.Boolean.Input(
                    "use_saved_strength",
                    default=True,
                    tooltip="Use H3cApp's saved strength. Turn off to send the strength below.",
                ),
                io.Float.Input(
                    "strength",
                    default=1.0,
                    step=0.05,
                    tooltip="Only sent when use_saved_strength is off.",
                    advanced=True,
                ),
                io.Combo.Input(
                    "sampler",
                    options=LORA_SAMPLERS,
                    default="saved",
                    tooltip=(
                        "saved keeps H3cApp's entry setting. H3cApp documents that choosing "
                        "auto/euler/renoise here is saved back to that LoRA entry, not just "
                        "this job. The Video Generate sampler input is the job-only override."
                    ),
                    advanced=True,
                ),
                io.Float.Input(
                    "audio_shift",
                    default=-1.0,
                    min=-1.0,
                    max=100.0,
                    step=0.5,
                    tooltip=(
                        "-1 keeps the saved setting; 0 means auto; otherwise 0–100. "
                        "A non-negative value is saved to H3cApp's LoRA entry, as documented "
                        "for the API; use Video Generate's audio_shift for a job-only override."
                    ),
                    advanced=True,
                ),
            ],
            outputs=[
                LoraType.Output("loras"),
                io.String.Output("api_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        lora_name: str,
        previous: Any = None,
        use_saved_strength: bool = True,
        strength: float = 1.0,
        sampler: str = "saved",
        audio_shift: float = -1.0,
        connection: Any = None,
    ) -> io.NodeOutput:
        client = _client(connection)
        items = client.loras()
        name = choice_to_id(lora_name, items, id_key="name", label_key="name")
        if sampler not in LORA_SAMPLERS:
            raise H3cAppError(f"Unsupported LoRA sampler {sampler!r}.")
        if audio_shift < -1.0 or audio_shift > 100.0:
            raise H3cAppError("audio_shift must be -1 (saved), 0 (auto), or a value from 0 to 100.")
        lora = H3cLora(
            name=name,
            strength=None if use_saved_strength else float(strength),
            sampler=None if sampler == "saved" else sampler,
            audio_shift=None if audio_shift < 0 else float(audio_shift),
        )
        stack = as_lora_stack(previous).with_lora(lora)
        return io.NodeOutput(stack, _json(stack.to_api()))

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True


class H3cAppImageReference(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppImageReference",
            display_name="H3cApp Image Reference (参考图片)",
            category=CATEGORY,
            description=(
                "Turn a ComfyUI IMAGE batch into ordered image reference files for H3cApp. "
                "PNG is lossless for ComfyUI's 8-bit image tensors."
            ),
            inputs=[io.Image.Input("image", tooltip="One image or a batch; each image becomes one reference.")],
            outputs=[ReferencesType.Output("references"), io.String.Output("count")],
        )

    @classmethod
    def execute(cls, image: Any) -> io.NodeOutput:
        workdir = make_work_dir("h3capp-ref-")
        try:
            paths = images_to_pngs(image, workdir, "image")
        except Exception:
            cleanup_temp_dir(workdir)
            raise
        refs = H3cReferenceSet(
            tuple(H3cReference(path=path, kind="image", owned_dir=workdir) for path in paths)
        )
        return io.NodeOutput(refs, str(len(paths)))


class H3cAppVideoReference(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppVideoReference",
            display_name="H3cApp Video Reference (参考视频)",
            category=CATEGORY,
            description="Use a ComfyUI VIDEO as an H3cApp reference; a file source is passed through without re-encoding.",
            inputs=[
                io.Video.Input("video", tooltip="ComfyUI VIDEO input."),
                io.Boolean.Input(
                    "sound",
                    default=False,
                    tooltip="Bring the video's own sound as a reference too (H3cApp validates support).",
                ),
            ],
            outputs=[ReferencesType.Output("references")],
        )

    @classmethod
    def execute(cls, video: Any, sound: bool = False) -> io.NodeOutput:
        workdir = make_work_dir("h3capp-ref-")
        try:
            path = video_to_path(video, workdir, "video")
        except Exception:
            cleanup_temp_dir(workdir)
            raise
        _cleanup_if_empty(workdir)
        return io.NodeOutput(
            H3cReferenceSet((H3cReference(path=path, kind="video", sound=bool(sound)),))
        )


class H3cAppAudioReference(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppAudioReference",
            display_name="H3cApp Audio Reference (参考音频)",
            category=CATEGORY,
            description="Write a ComfyUI AUDIO value as PCM WAV for H3cApp reference or lip-sync input.",
            inputs=[io.Audio.Input("audio", tooltip="ComfyUI AUDIO input.")],
            outputs=[ReferencesType.Output("references")],
        )

    @classmethod
    def execute(cls, audio: Any) -> io.NodeOutput:
        workdir = make_work_dir("h3capp-ref-")
        try:
            path = audio_to_wav(audio, workdir, "audio")
        except Exception:
            cleanup_temp_dir(workdir)
            raise
        return io.NodeOutput(
            H3cReferenceSet((H3cReference(path=path, kind="audio", owned_dir=workdir),))
        )


class H3cAppRefModReference(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppRefModReference",
            display_name="H3cApp RefMod Reference (RefMod 参考)",
            category=CATEGORY,
            description="Reference an installed H3cApp RefMod. A bundle member can be selected by its zero-based index.",
            inputs=[
                _connection_input(),
                io.Combo.Input(
                    "refmod",
                    options=[""],
                    default="",
                    remote=_remote("/h3capp/catalog/refmods"),
                    tooltip="RefMods from GET /api/refmods.",
                ),
                io.Float.Input(
                    "strength",
                    default=1.0,
                    min=0.01,
                    max=1.0,
                    step=0.01,
                    tooltip="RefMod strength; H3cApp requires (0, 1].",
                ),
                io.Int.Input(
                    "member",
                    default=-1,
                    min=-1,
                    max=1024,
                    step=1,
                    advanced=True,
                    tooltip="Zero-based member index for a bundle; -1 omits the member field.",
                ),
            ],
            outputs=[ReferencesType.Output("references"), io.String.Output("path")],
        )

    @classmethod
    def execute(
        cls,
        refmod: str,
        strength: float = 1.0,
        member: int = -1,
        connection: Any = None,
    ) -> io.NodeOutput:
        client = _client(connection)
        items = client.refmods()
        path = choice_to_id(refmod, items, id_key="path", label_key="name")
        if strength <= 0.0 or strength > 1.0:
            raise H3cAppError("RefMod strength must be greater than 0 and at most 1.")
        if member < -1:
            raise H3cAppError("RefMod member must be -1 (omit) or a zero-based member index.")
        ref = H3cReference(
            path=path,
            kind="refmod",
            strength=float(strength),
            member=None if member < 0 else int(member),
        )
        return io.NodeOutput(H3cReferenceSet((ref,)), path)

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True


class H3cAppCombineReferences(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppCombineReferences",
            display_name="H3cApp Combine References (组合参考)",
            category=CATEGORY,
            description="Combine up to four H3cApp reference groups in input order. Chain nodes for more.",
            inputs=[
                ReferencesType.Input("references_a", optional=True),
                ReferencesType.Input("references_b", optional=True),
                ReferencesType.Input("references_c", optional=True),
                ReferencesType.Input("references_d", optional=True),
            ],
            outputs=[ReferencesType.Output("references"), io.String.Output("summary")],
        )

    @classmethod
    def execute(
        cls,
        references_a: Any = None,
        references_b: Any = None,
        references_c: Any = None,
        references_d: Any = None,
    ) -> io.NodeOutput:
        combined = H3cReferenceSet()
        for value in (references_a, references_b, references_c, references_d):
            combined = combined.extend(as_reference_set(value))
        return io.NodeOutput(combined, _reference_summary(combined))


class H3cAppContinueVideoImport(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppContinueVideoImport",
            display_name="H3cApp Continue Video Import (延长视频导入)",
            category=CATEGORY,
            description=(
                "Import a ComfyUI VIDEO into the open H3cApp project and wait until it is "
                "listed as a continuation source. Output feeds VideoGenerate.continue_from."
            ),
            inputs=[
                _connection_input(),
                io.Video.Input("video", tooltip="Video to import into the open project."),
                io.Combo.Input(
                    "size_profile",
                    options=IMPORT_SIZE_PROFILES,
                    default="video",
                    tooltip="'video' picks the closest size; 'current' keeps the form's; or choose a preset.",
                ),
                io.Combo.Input(
                    "carry_frames",
                    options=CARRY_FRAMES,
                    default=22,
                    tooltip="How many end frames H3cApp carries into the continuation.",
                ),
                io.Float.Input("crop_x", default=0.5, min=0.0, max=1.0, step=0.01, advanced=True),
                io.Float.Input("crop_y", default=0.5, min=0.0, max=1.0, step=0.01, advanced=True),
                io.Int.Input(
                    "timeout_seconds",
                    default=0,
                    min=0,
                    max=604800,
                    step=1,
                    advanced=True,
                    tooltip="0 waits indefinitely; a positive value cancels the wait after this many seconds.",
                ),
            ],
            outputs=[
                io.String.Output("continue_from"),
                io.String.Output("info_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        video: Any,
        size_profile: str,
        carry_frames: int,
        crop_x: float,
        crop_y: float,
        timeout_seconds: int,
        connection: Any = None,
    ) -> io.NodeOutput:
        client = _client(connection)
        workdir = make_work_dir("h3capp-continue-")
        progress = comfy_bridge.progress_bar(1)
        try:
            path = video_to_path(video, workdir, "continue")
            name = client.import_video(
                path,
                size_profile=str(size_profile),
                carry_frames=int(carry_frames),
                crop_position=[float(crop_x), float(crop_y)],
            )
            item = client.wait_for_import(
                name,
                progress=progress,
                check_interrupt=comfy_bridge.check_interrupt,
                timeout_seconds=float(timeout_seconds),
            )
        finally:
            cleanup_temp_dir(workdir)
        info = {"continue_from": name, "video": item}
        return io.NodeOutput(name, _json(info))


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


class H3cAppVideoGenerate(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppVideoGenerate",
            display_name="H3cApp Video Generate (视频生成)",
            category=CATEGORY,
            description=(
                "Submit a video generation request to H3cApp's native API and return the "
                "finished VIDEO files. Parameters are passed to H3cApp without quantising "
                "or changing the active model. BF16 quality is preserved by H3cApp."
            ),
            inputs=[
                _connection_input(),
                io.String.Input(
                    "prompt",
                    multiline=True,
                    default="",
                    dynamic_prompts=True,
                    tooltip="Raw prompt STRING. H3cApp performs text encoding with the selected encoder.",
                ),
                io.Combo.Input(
                    "size_profile",
                    options=VIDEO_SIZE_PROFILES + ["custom"],
                    default="square",
                    tooltip=(
                        "H3cApp size preset. Choose custom to use width/height; a -x2 preset "
                        "returns an upscaled result."
                    ),
                ),
                # For custom_x2 these are the finished output sides. The UI cannot
                # change min/max/step when a boolean toggles, so validation below
                # applies 512..2688/step64 for x2; H3cApp also checks pixel limits.
                io.Int.Input("width", default=512, min=256, max=2688, step=32, advanced=True),
                io.Int.Input("height", default=512, min=256, max=2688, step=32, advanced=True),
                io.Boolean.Input(
                    "custom_x2",
                    default=False,
                    advanced=True,
                    tooltip="Only with size_profile=custom: request the 2x-upscaled output.",
                ),
                io.Int.Input(
                    "seconds",
                    default=5,
                    min=1,
                    max=90,
                    step=1,
                    tooltip="1–15 s for one generation; 16–90 s (or 15 with chained) for joined generation.",
                ),
                io.Int.Input(
                    "steps",
                    default=20,
                    min=2,
                    max=40,
                    step=1,
                    tooltip=(
                        "2–40. H3cApp may require different values: 6 for HyperFlow Flash or "
                        "Pika-H3-Flex, 2 or 4 for supported pi-H3 LoRAs, or a Turbo LoRA's "
                        "recommended count. H3cApp validates the final model/LoRA combination."
                    ),
                ),
                io.Int.Input("reuse", default=2, min=1, max=3, step=1, advanced=True),
                io.Combo.Input(
                    "compute_mode",
                    options=["auto"] + COMPUTE_MODES[1:],
                    default="auto",
                    advanced=True,
                    tooltip="auto omits the field so H3cApp uses its GPU-specific default.",
                ),
                io.Combo.Input("speed_mode", options=SPEED_MODES, default="quality"),
                io.Int.Input("dit_layers", default=50, min=35, max=50, step=1, advanced=True),
                io.Combo.Input(
                    "dit_layer_order",
                    options=["hyperflow", "h3tiny"],
                    default="hyperflow",
                    advanced=True,
                ),
                io.Boolean.Input("fast_attention", default=False, advanced=True),
                io.Boolean.Input("sol_attention", default=False, advanced=True),
                io.Boolean.Input("codecopsd", default=False, advanced=True),
                io.Combo.Input(
                    "sol_tau",
                    options=["0.5", "1.0"],
                    default="0.5",
                    advanced=True,
                    tooltip="Sol-Attn sparsity: 0.5 (Faster) or 1.0 (Fastest).",
                ),
                TextEncoderType.Input(
                    "text_encoder",
                    optional=True,
                    tooltip="Connect H3cApp Text Encoder. Omitted uses H3cApp's original standard encoder.",
                ),
                io.String.Input(
                    "seed",
                    default="",
                    tooltip=(
                        "Decimal 0–18446744073709551615. A string preserves the full range; "
                        "empty lets H3cApp choose a random seed."
                    ),
                ),
                io.Image.Input("first_frame", optional=True),
                io.Image.Input("last_frame", optional=True),
                io.Boolean.Input("frame_latents", default=False, advanced=True),
                io.Boolean.Input("chained", default=False, advanced=True),
                io.Combo.Input(
                    "chain_clip_seconds",
                    options=CHAIN_CLIP_SECONDS,
                    default=7,
                    advanced=True,
                ),
                io.Int.Input("count", default=1, min=1, max=20, step=1),
                io.String.Input(
                    "clip_prompts_json",
                    default="",
                    advanced=True,
                    tooltip="Optional JSON array of strings (H3cApp clip_prompts), joined generation only.",
                ),
                io.String.Input(
                    "clip_references_json",
                    default="",
                    advanced=True,
                    tooltip="Optional JSON array of booleans (H3cApp clip_references), joined generation only.",
                ),
                io.String.Input(
                    "clips_json",
                    default="",
                    advanced=True,
                    tooltip="Optional JSON array of custom clip objects (H3cApp clips), advanced use.",
                ),
                io.String.Input(
                    "continue_from",
                    default="",
                    optional=True,
                    tooltip="A video name from the open project; connect Continue Video Import.",
                ),
                io.Audio.Input("forced_audio", optional=True, tooltip="Lip-sync audio input."),
                io.Float.Input(
                    "forced_audio_offset",
                    default=0.0,
                    min=0.0,
                    step=0.01,
                    advanced=True,
                    tooltip="Seconds into forced_audio to start from.",
                ),
                ReferencesType.Input("references", optional=True),
                LoraType.Input("loras", optional=True),
                io.Combo.Input(
                    "sampler",
                    options=["default"] + SAMPLERS[1:],
                    default="default",
                    advanced=True,
                    tooltip="default omits the field; otherwise overrides this job's step rule.",
                ),
                io.Float.Input(
                    "audio_shift",
                    default=-1.0,
                    min=-1.0,
                    max=100.0,
                    step=0.5,
                    advanced=True,
                    tooltip="-1 omits the field; 0 means auto; otherwise 0–100.",
                ),
                io.Int.Input(
                    "timeout_seconds",
                    default=0,
                    min=0,
                    max=604800,
                    step=1,
                    advanced=True,
                    tooltip="0 waits indefinitely; a positive value cancels this job after this many seconds.",
                ),
            ],
            outputs=[
                io.Video.Output("video", tooltip="First returned video."),
                io.Video.Output("videos", is_output_list=True, tooltip="All returned videos in job order."),
                io.String.Output("paths_json"),
                io.String.Output("job_json"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        # Dynamic remote combos and H3cApp-dependent ranges are validated against
        # the live H3cApp API in execute().
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            return "prompt must not be empty."
        try:
            _parse_seed(kwargs.get("seed", ""))
        except H3cAppError as exc:
            return str(exc)
        size_profile = str(kwargs.get("size_profile") or "square")
        width = int(kwargs.get("width", 512))
        height = int(kwargs.get("height", 512))
        if size_profile == "custom":
            custom_x2 = bool(kwargs.get("custom_x2", False))
            multiple = 64 if custom_x2 else 32
            low, high = (512, 2688) if custom_x2 else (256, 1344)
            if width % multiple or height % multiple:
                return f"Custom width and height must be multiples of {multiple}."
            if not (low <= width <= high and low <= height <= high):
                return f"Custom width and height must be between {low} and {high}."
        elif kwargs.get("custom_x2"):
            return "custom_x2 can only be used when size_profile is custom."
        seconds = int(kwargs.get("seconds", 5))
        chained = bool(kwargs.get("chained", False))
        if chained and not (15 <= seconds <= 90):
            return "Chained generation requires seconds between 15 and 90."
        if not chained and not (1 <= seconds <= 15):
            return "A single generation requires seconds between 1 and 15; enable chained for longer clips."
        return True

    @classmethod
    def execute(cls, **kwargs: Any) -> io.NodeOutput:
        client = _client(kwargs.get("connection"))
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            raise H3cAppError("prompt must not be empty.")

        workdir = make_work_dir("h3capp-video-")
        progress = comfy_bridge.progress_bar(1)
        upload_session = None
        try:
            upload_session = upload_session_for(client)
            size_profile = str(kwargs.get("size_profile") or "square")
            if size_profile == "custom":
                width = int(kwargs.get("width", 512))
                height = int(kwargs.get("height", 512))
                custom_x2 = bool(kwargs.get("custom_x2", False))
                multiple = 64 if custom_x2 else 32
                low, high = (512, 2688) if custom_x2 else (256, 1344)
                if width % multiple or height % multiple:
                    raise H3cAppError(f"Custom width and height must be multiples of {multiple}.")
                if not (low <= width <= high and low <= height <= high):
                    raise H3cAppError(f"Custom width and height must be between {low} and {high}.")
                size_profile = f"custom-{width}x{height}" + ("-x2" if custom_x2 else "")
            elif kwargs.get("custom_x2"):
                raise H3cAppError("custom_x2 can only be used when size_profile is custom.")

            seconds = int(kwargs.get("seconds", 5))
            chained = bool(kwargs.get("chained", False))
            if chained and not (15 <= seconds <= 90):
                raise H3cAppError("Chained generation requires seconds between 15 and 90.")
            if not chained and not (1 <= seconds <= 15):
                raise H3cAppError("A single generation requires seconds between 1 and 15; enable chained for longer clips.")

            payload: dict[str, Any] = {
                "kind": "video",
                "prompt": prompt,
                "size_profile": size_profile,
                "seconds": seconds,
                "steps": int(kwargs.get("steps", 20)),
                "reuse": int(kwargs.get("reuse", 2)),
                "speed_mode": str(kwargs.get("speed_mode", "quality")),
                "dit_layers": int(kwargs.get("dit_layers", 50)),
                "dit_layer_order": str(kwargs.get("dit_layer_order", "hyperflow")),
                "fast_attention": bool(kwargs.get("fast_attention", False)),
                "sol_attention": bool(kwargs.get("sol_attention", False)),
                "codecopsd": bool(kwargs.get("codecopsd", False)),
                "sol_tau": float(kwargs.get("sol_tau", "0.5")),
                "frame_latents": bool(kwargs.get("frame_latents", False)),
                "chained": chained,
                "chain_clip_seconds": int(kwargs.get("chain_clip_seconds", 7)),
                "count": int(kwargs.get("count", 1)),
            }
            compute_mode = str(kwargs.get("compute_mode", "auto"))
            if compute_mode != "auto":
                payload["compute_mode"] = compute_mode
            seed = _parse_seed(kwargs.get("seed", ""))
            if seed is not None:
                payload["seed"] = seed

            encoder = kwargs.get("text_encoder")
            if encoder is not None:
                if isinstance(encoder, H3cTextEncoder):
                    payload["text_encoder"] = encoder.id
                elif isinstance(encoder, str) and encoder.strip():
                    payload["text_encoder"] = encoder.strip()
                else:
                    raise H3cAppError("text_encoder must come from an H3cApp Text Encoder node.")

            first_frame = kwargs.get("first_frame")
            if first_frame is not None:
                payload["first_frame_path"] = image_to_png(first_frame, workdir, "first_frame")
            last_frame = kwargs.get("last_frame")
            if last_frame is not None:
                payload["last_frame_path"] = image_to_png(last_frame, workdir, "last_frame")

            refs = as_reference_set(kwargs.get("references"))
            if refs.items:
                payload["reference_paths"] = refs.to_api()

            loras = as_lora_stack(kwargs.get("loras"))
            if loras.items:
                payload["loras"] = loras.to_api()
            sampler = str(kwargs.get("sampler", "default"))
            if sampler != "default":
                payload["sampler"] = sampler
            audio_shift = float(kwargs.get("audio_shift", -1.0))
            if audio_shift < -1.0 or audio_shift > 100.0:
                raise H3cAppError("audio_shift must be -1 (omit), 0 (auto), or a value from 0 to 100.")
            if audio_shift >= 0:
                payload["audio_shift"] = audio_shift

            continue_from = str(kwargs.get("continue_from") or "").strip()
            if continue_from:
                payload["continue_from"] = continue_from
            forced_audio = kwargs.get("forced_audio")
            forced_offset = float(kwargs.get("forced_audio_offset", 0.0))
            if forced_audio is not None:
                payload["forced_audio_path"] = audio_to_wav(forced_audio, workdir, "forced_audio")
                payload["forced_audio_offset"] = forced_offset
            elif forced_offset != 0.0:
                raise H3cAppError("forced_audio_offset requires a forced_audio input.")

            for field, expected in (
                ("clip_prompts_json", list),
                ("clip_references_json", list),
                ("clips_json", list),
            ):
                parsed = _parse_json_value(kwargs.get(field), expected, field)
                if parsed is not None:
                    payload[field.removesuffix("_json")] = parsed

            if upload_session is not None:
                # H3cApp 0.14.5+ accepts upload refs only for still-image
                # inputs: frames, image references, and custom-clip image paths.
                upload_session.rewrite_video_payload(payload)

            # Video output discovery is project-based.  Reuse an open project;
            # create a plugin-named one only when H3cApp has none open.
            client.ensure_project()
            validation = _validate_or_raise(client, payload)
            submit = client.submit_generate(payload, check_interrupt=comfy_bridge.check_interrupt)
            job_id = str(submit.get("job_id", ""))
            if not job_id:
                raise H3cAppError("H3cApp returned no job_id for the video request.")
            job = client.wait_for_job(
                job_id,
                progress=progress,
                check_interrupt=comfy_bridge.check_interrupt,
                timeout_seconds=float(kwargs.get("timeout_seconds", 0)),
            )
            paths = _output_paths(job, prefer_joined=True)
            if not paths:
                raise H3cAppError(f"H3cApp job {job_id} completed without a video output.")
            for path in paths:
                ensure_file(path, "H3cApp video output")
            videos = [comfy_bridge.video_from_file(path) for path in paths]
            info = {
                "job_id": job_id,
                "state": job.get("state"),
                "paths": paths,
                "job": job,
                "validation": validation,
            }
            return io.NodeOutput(
                videos[0],
                videos,
                _json(paths),
                _json(info),
                ui=ui.PreviewText(f"H3cApp video job {job_id}: {len(videos)} output(s)"),
            )
        finally:
            if upload_session is not None:
                upload_session.close()
            cleanup_temp_dir(workdir)


class H3cAppImageGenerate(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppImageGenerate",
            display_name="H3cApp Image Generate (图像生成)",
            category=CATEGORY,
            description=(
                "Generate or edit still images with H3cApp's active image model. "
                "Returns a ComfyUI IMAGE batch."
            ),
            inputs=[
                _connection_input(),
                io.String.Input("prompt", multiline=True, default="", dynamic_prompts=True),
                io.Combo.Input(
                    "image_size",
                    options=IMAGE_SIZE_PROFILES + ["custom"],
                    default="square-standard",
                    tooltip="An H3cApp image-size preset, or custom to use width/height.",
                ),
                io.Int.Input("width", default=1024, min=256, max=4096, step=32, advanced=True),
                io.Int.Input("height", default=1024, min=256, max=4096, step=32, advanced=True),
                TextEncoderType.Input(
                    "text_encoder",
                    optional=True,
                    tooltip="Connect H3cApp Text Encoder; omitted uses H3cApp's standard encoder.",
                ),
                io.String.Input("seed", default="", tooltip="Decimal string; empty lets H3cApp choose."),
                io.Int.Input("count", default=1, min=1, max=20, step=1),
                ReferencesType.Input(
                    "references",
                    optional=True,
                    tooltip="Image references for an edit. Only image references are accepted.",
                ),
                io.Int.Input(
                    "reference_short_edge",
                    default=1024,
                    min=512,
                    max=2048,
                    step=32,
                    advanced=True,
                ),
                io.Boolean.Input("reference_latents", default=True, advanced=True),
                io.Boolean.Input("codecopsd", default=False, advanced=True),
                io.Int.Input(
                    "timeout_seconds",
                    default=0,
                    min=0,
                    max=604800,
                    step=1,
                    advanced=True,
                ),
            ],
            outputs=[
                io.Image.Output("images"),
                io.String.Output("paths_json"),
                io.String.Output("job_json"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        if not str(kwargs.get("prompt") or "").strip():
            return "prompt must not be empty."
        try:
            _parse_seed(kwargs.get("seed", ""))
        except H3cAppError as exc:
            return str(exc)
        if str(kwargs.get("image_size") or "square-standard") == "custom":
            width = int(kwargs.get("width", 1024))
            height = int(kwargs.get("height", 1024))
            if width % 32 or height % 32:
                return "Custom image width and height must be multiples of 32."
            if not (256 <= width <= 4096 and 256 <= height <= 4096):
                return "Custom image width and height must be between 256 and 4096."
        return True

    @classmethod
    def execute(cls, **kwargs: Any) -> io.NodeOutput:
        client = _client(kwargs.get("connection"))
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            raise H3cAppError("prompt must not be empty.")
        workdir = make_work_dir("h3capp-image-")
        progress = comfy_bridge.progress_bar(1)
        upload_session = None
        try:
            upload_session = upload_session_for(client)
            image_size = str(kwargs.get("image_size") or "square-standard")
            if image_size == "custom":
                width = int(kwargs.get("width", 1024))
                height = int(kwargs.get("height", 1024))
                if width % 32 or height % 32:
                    raise H3cAppError("Custom image width and height must be multiples of 32.")
                if not (256 <= width <= 4096 and 256 <= height <= 4096):
                    raise H3cAppError("Custom image width and height must be between 256 and 4096.")
                # ImageSizeProfile's canonical rawValue for a custom canvas.
                image_size = f"canvas-{width}x{height}"

            payload: dict[str, Any] = {
                "kind": "image",
                "prompt": prompt,
                "image_size": image_size,
                "count": int(kwargs.get("count", 1)),
                "reference_short_edge": int(kwargs.get("reference_short_edge", 1024)),
                "reference_latents": bool(kwargs.get("reference_latents", True)),
                "codecopsd": bool(kwargs.get("codecopsd", False)),
            }
            seed = _parse_seed(kwargs.get("seed", ""))
            if seed is not None:
                payload["seed"] = seed
            encoder = kwargs.get("text_encoder")
            if encoder is not None:
                if isinstance(encoder, H3cTextEncoder):
                    payload["text_encoder"] = encoder.id
                elif isinstance(encoder, str) and encoder.strip():
                    payload["text_encoder"] = encoder.strip()
                else:
                    raise H3cAppError("text_encoder must come from an H3cApp Text Encoder node.")
            refs = as_reference_set(kwargs.get("references"))
            if refs.items:
                non_images = [item for item in refs.items if item.kind != "image"]
                if non_images:
                    raise H3cAppError("Image edit references must be image references only.")
                if upload_session is not None:
                    payload["references"] = upload_session.references_to_api(refs)
                else:
                    payload["references"] = [item.path for item in refs.items]
            # /api/validate is a video-only endpoint in H3cApp 0.14.4. It must
            # not gate image requests; H3cApp /api/generate is authoritative.
            submit = client.submit_generate(payload, check_interrupt=comfy_bridge.check_interrupt)
            job_id = str(submit.get("job_id", ""))
            if not job_id:
                raise H3cAppError("H3cApp returned no job_id for the image request.")
            job = client.wait_for_job(
                job_id,
                progress=progress,
                check_interrupt=comfy_bridge.check_interrupt,
                timeout_seconds=float(kwargs.get("timeout_seconds", 0)),
            )
            paths = _output_paths(job, prefer_joined=False)
            if not paths:
                raise H3cAppError(f"H3cApp job {job_id} completed without an image output.")
            for path in paths:
                ensure_file(path, "H3cApp image output")
            images = pngs_to_image(paths)
            info = {
                "job_id": job_id,
                "state": job.get("state"),
                "paths": paths,
                "job": job,
            }
            return io.NodeOutput(
                images,
                _json(paths),
                _json(info),
                ui=ui.PreviewImage(images),
            )
        finally:
            if upload_session is not None:
                upload_session.close()
            cleanup_temp_dir(workdir)


# ---------------------------------------------------------------------------
# Post-processing and task control
# ---------------------------------------------------------------------------


class H3cAppVideoUpscale(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppVideoUpscale",
            display_name="H3cApp Video Upscale (视频放大)",
            category=CATEGORY,
            description=(
                "Run H3cApp's native /api/upscale-file on a VIDEO. File upscalers report "
                "availability in H3cApp's catalog; Open-H3 is project-only upstream."
            ),
            inputs=[
                _connection_input(),
                io.Video.Input("video"),
                io.Combo.Input(
                    "upscaler",
                    options=["standard"],
                    default="standard",
                    remote=_remote("/h3capp/catalog/upscalers"),
                    tooltip="Available file-upscale engines reported by H3cApp.",
                ),
                io.Float.Input(
                    "scale",
                    default=2.0,
                    min=1.0,
                    max=8.0,
                    step=0.01,
                    tooltip="H3cApp validates the engine-specific range.",
                ),
                io.String.Input(
                    "output_path",
                    default="",
                    advanced=True,
                    tooltip=(
                        "Optional output path on the H3cApp host (shared filesystem for remote). "
                        "Empty uses a unique ComfyUI temp path."
                    ),
                ),
                io.Int.Input("timeout_seconds", default=0, min=0, max=604800, step=1, advanced=True),
            ],
            outputs=[
                io.Video.Output("video"),
                io.String.Output("path"),
                io.String.Output("info_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        video: Any,
        upscaler: str,
        scale: float,
        output_path: str,
        timeout_seconds: int,
        connection: Any = None,
    ) -> io.NodeOutput:
        client = _client(connection)
        items = client.upscalers()
        upscaler_id = choice_to_id(upscaler, items, id_key="id", label_key="label")
        chosen = next((item for item in items if str(item.get("id")) == upscaler_id), None)
        if chosen is None:
            raise H3cAppError(f"H3cApp upscaler {upscaler_id!r} is not installed.")
        if chosen.get("available") is False:
            reason = chosen.get("reason") or chosen.get("busy_reason") or "not available"
            raise H3cAppError(f"H3cApp upscaler {upscaler_id!r} is not available: {reason}")
        if upscaler_id == "openH3":
            raise H3cAppError(
                "H3cApp's openH3 upscaler is only exposed through the project video endpoint, "
                "not /api/upscale-file. Choose another file upscaler."
            )
        if not (1.0 <= float(scale) <= 8.0):
            raise H3cAppError("scale must be between 1.0 and 8.0.")
        workdir = make_work_dir("h3capp-upscale-")
        progress = comfy_bridge.progress_bar(1)
        try:
            source = video_to_path(video, workdir, "input")
            if output_path.strip():
                output = os.path.abspath(os.path.expanduser(output_path.strip()))
                if not output.lower().endswith(".mp4"):
                    raise H3cAppError("H3cApp file-upscale output_path must end with .mp4.")
                if os.path.exists(output):
                    raise H3cAppError(f"Refusing to overwrite an existing upscale output: {output}")
                parent = os.path.dirname(output)
                if parent:
                    os.makedirs(parent, exist_ok=True)
            else:
                output = new_output_path(default_output_dir(), "h3capp_upscale", ".mp4")
            if os.path.realpath(output) == os.path.realpath(source):
                raise H3cAppError("Upscale output must not be the same file as its input.")
            result = client.upscale_file(source, output, upscaler=upscaler_id, scale=float(scale))
            final = client.wait_for_upscale(
                result,
                progress=progress,
                check_interrupt=comfy_bridge.check_interrupt,
                timeout_seconds=float(timeout_seconds),
            )
            info = {"upscaler": upscaler_id, "scale": float(scale), "output": final}
            return io.NodeOutput(
                comfy_bridge.video_from_file(final),
                final,
                _json(info),
                ui=ui.PreviewText(f"H3cApp upscale complete: {final}"),
            )
        finally:
            cleanup_temp_dir(workdir)

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True


class H3cAppRefModExtract(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppRefModExtract",
            display_name="H3cApp RefMod Extract (提取 RefMod)",
            category=CATEGORY,
            description=(
                "Create a Full RefMod with H3cApp from one VIDEO/IMAGE or a batch of images. "
                "The result is added to H3cApp's RefMod library."
            ),
            inputs=[
                _connection_input(),
                io.Video.Input("video", optional=True),
                io.Image.Input("images", optional=True, tooltip="One image or a batch (H3cApp accepts 2–32 for a stack)."),
                io.String.Input("name", default="", tooltip="Optional RefMod name; empty lets H3cApp choose."),
                io.Int.Input(
                    "resolution_cap",
                    default=0,
                    min=0,
                    max=4096,
                    step=1,
                    advanced=True,
                    tooltip=(
                        "0 omits the field so H3cApp uses its default (1024 for a video or "
                        "single image, 512 for an image stack). Otherwise H3cApp accepts 320–4096."
                    ),
                ),
                io.Int.Input("latent_frames", default=16, min=1, max=362, step=1, advanced=True),
                io.Int.Input("max_seconds", default=15, min=1, max=15, step=1, advanced=True),
                io.Int.Input("timeout_seconds", default=0, min=0, max=604800, step=1, advanced=True),
            ],
            outputs=[
                ReferencesType.Output("references"),
                io.String.Output("path"),
                io.String.Output("info_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        video: Any = None,
        images: Any = None,
        name: str = "",
        resolution_cap: int = 0,
        latent_frames: int = 16,
        max_seconds: int = 15,
        timeout_seconds: int = 0,
        connection: Any = None,
    ) -> io.NodeOutput:
        if (video is None) == (images is None):
            raise H3cAppError("Connect exactly one of video or images to RefMod Extract.")
        if resolution_cap and not (320 <= int(resolution_cap) <= 4096):
            raise H3cAppError("resolution_cap must be 0 (H3cApp default) or between 320 and 4096.")
        resolution = int(resolution_cap) if resolution_cap > 0 else None
        client = _client(connection)
        workdir = make_work_dir("h3capp-refmod-")
        progress = comfy_bridge.progress_bar(1)
        try:
            if video is not None:
                source = video_to_path(video, workdir, "refmod")
                output = client.extract_refmod(
                    path=source,
                    name=name.strip() or None,
                    resolution_cap=resolution,
                    latent_frames=int(latent_frames),
                    max_seconds=int(max_seconds),
                )
            else:
                paths = images_to_pngs(images, workdir, "refmod", max_images=32)
                if len(paths) == 1:
                    output = client.extract_refmod(
                        path=paths[0],
                        name=name.strip() or None,
                        resolution_cap=resolution,
                        latent_frames=int(latent_frames),
                        max_seconds=int(max_seconds),
                    )
                else:
                    output = client.extract_refmod(
                        paths=paths,
                        name=name.strip() or None,
                        resolution_cap=resolution,
                        latent_frames=int(latent_frames),
                        max_seconds=int(max_seconds),
                    )
            item = client.wait_for_refmod(
                output,
                progress=progress,
                check_interrupt=comfy_bridge.check_interrupt,
                timeout_seconds=float(timeout_seconds),
            )
            path = str(item.get("path") or output)
            ref = H3cReference(path=path, kind="refmod", strength=1.0)
            return io.NodeOutput(
                H3cReferenceSet((ref,)),
                path,
                _json(item),
                ui=ui.PreviewText(f"H3cApp RefMod created: {path}"),
            )
        finally:
            cleanup_temp_dir(workdir)


class H3cAppProject(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppProject",
            display_name="H3cApp Project (项目管理)",
            category=CATEGORY,
            description="Inspect or manage the open H3cApp project. The plugin never closes an existing project automatically.",
            inputs=[
                _connection_input(),
                io.Combo.Input(
                    "action",
                    options=["status", "ensure", "new", "open", "close"],
                    default="status",
                ),
                io.String.Input("name", default="", tooltip="Used by action=new."),
                io.String.Input("directory", default="", advanced=True, tooltip="Optional parent directory for action=new."),
                io.String.Input("path", default="", tooltip="Used by action=open."),
            ],
            outputs=[
                io.String.Output("project_json"),
                io.Boolean.Output("open"),
                io.String.Output("name"),
                io.String.Output("path"),
                io.String.Output("message"),
            ],
        )

    @classmethod
    def execute(
        cls,
        action: str,
        name: str,
        directory: str,
        path: str,
        connection: Any = None,
    ) -> io.NodeOutput:
        client = _client(connection)
        if action == "status":
            project = client.project()
        elif action == "ensure":
            project = client.ensure_project()
        elif action == "new":
            if not name.strip():
                raise H3cAppError("Project action 'new' requires a name.")
            project = client.new_project(name.strip(), directory.strip())
        elif action == "open":
            if not path.strip():
                raise H3cAppError("Project action 'open' requires a path.")
            project = client.open_project(path.strip())
        elif action == "close":
            project = client.close_project()
        else:
            raise H3cAppError(f"Unknown project action: {action!r}")
        message = str(project.get("message") or "")
        return io.NodeOutput(
            _json(project),
            bool(project.get("open")),
            str(project.get("name") or ""),
            str(project.get("path") or ""),
            message,
            ui=ui.PreviewText(message or f"project open={bool(project.get('open'))}"),
        )


class H3cAppJobStatus(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppJobStatus",
            display_name="H3cApp Job Status (任务状态)",
            category=CATEGORY,
            description="Read one H3cApp job and its live backend status; progress is reported only when the backend is following this job.",
            inputs=[
                _connection_input(),
                io.String.Input("job_id", default="", tooltip="Job id returned by H3cApp; empty shows only /api/status."),
            ],
            outputs=[
                io.String.Output("state"),
                io.Float.Output("progress_fraction"),
                io.String.Output("message"),
                io.String.Output("job_json"),
                io.String.Output("status_json"),
            ],
        )

    @classmethod
    def execute(cls, job_id: str, connection: Any = None) -> io.NodeOutput:
        client = _client(connection)
        status = client.status()
        job: dict[str, Any] | None = None
        job_key = job_id.strip()
        if job_key:
            job = client.get_job(job_key)
        progress = -1.0
        if job_key and str(status.get("job_id", "")) == job_key:
            raw = status.get("progress_fraction")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                progress = float(raw)
        state = str(job.get("state", "")) if job is not None else ""
        message = str((job or {}).get("message") or status.get("message") or "")
        return io.NodeOutput(
            state,
            progress,
            message,
            _json(job) if job is not None else "{}",
            _json(status),
            ui=ui.PreviewText(message or state or f"status.job_id={status.get('job_id')}"),
        )


class H3cAppCancelJob(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="H3cAppCancelJob",
            display_name="H3cApp Cancel Job (取消任务)",
            category=CATEGORY,
            description="Ask H3cApp to cancel one exact job id. This does not cancel other jobs or GUI operations.",
            inputs=[
                _connection_input(),
                io.String.Input("job_id", default="", tooltip="Exact job id to cancel."),
            ],
            outputs=[
                io.Boolean.Output("accepted"),
                io.String.Output("response_json"),
                io.String.Output("message"),
            ],
        )

    @classmethod
    def execute(cls, job_id: str, connection: Any = None) -> io.NodeOutput:
        if not job_id.strip():
            raise H3cAppError("job_id must not be empty.")
        client = _client(connection)
        response = client.cancel_job(job_id.strip())
        accepted = bool(response.get("ok", True)) if isinstance(response, dict) else True
        message = (
            str(response.get("message") or "Cancellation request accepted.")
            if isinstance(response, dict)
            else "Cancellation request accepted."
        )
        return io.NodeOutput(accepted, _json(response), message)


__all__ = [
    "H3cAppConnection",
    "H3cAppServerInfo",
    "H3cAppCatalog",
    "H3cAppSelectVideoModel",
    "H3cAppTextEncoder",
    "H3cAppLora",
    "H3cAppImageReference",
    "H3cAppVideoReference",
    "H3cAppAudioReference",
    "H3cAppRefModReference",
    "H3cAppCombineReferences",
    "H3cAppContinueVideoImport",
    "H3cAppVideoGenerate",
    "H3cAppImageGenerate",
    "H3cAppVideoUpscale",
    "H3cAppRefModExtract",
    "H3cAppProject",
    "H3cAppJobStatus",
    "H3cAppCancelJob",
]
