"""Small value types shared by the H3cApp client and ComfyUI nodes.

These are only transport/configuration values.  Model weights, text encoders
and inference state remain owned by H3cApp.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from .errors import H3cAppError


API_VERSION = 4
DEFAULT_BASE_URL = "http://127.0.0.1:8420"
DEFAULT_TOKEN_FILE = "~/Library/Application Support/H3cApp/api-token"

CONNECTION_TYPE = "H3CAPP_CONNECTION"
TEXT_ENCODER_TYPE = "H3CAPP_TEXT_ENCODER"
LORA_TYPE = "H3CAPP_LORA"
REFERENCE_TYPE = "H3CAPP_REFERENCE"

IMAGE_TRANSFER_MODES = ["auto", "upload", "path"]
COMPUTE_MODES = ["auto", "attentionCache", "resident", "ssdStreaming"]
SPEED_MODES = ["quality", "fast", "fastest"]
SAMPLERS = ["saved", "auto", "euler", "renoise"]
LORA_SAMPLERS = ["saved", "auto", "euler", "renoise"]
CHAIN_CLIP_SECONDS = [5, 7]
CARRY_FRAMES = [22, 39, 56]

# Exact ``SizeProfile.rawValue`` strings from H3cApp's GenerationModels.swift.
# The six historical names are the values H3cApp itself emits for the original
# native/upscaled medium presets (``square`` is square-medium, 512 x 512).
# Keeping them avoids inventing a parallel naming scheme or losing a setting
# on a round trip.
VIDEO_SIZE_PROFILES = [
    "landscape-small",
    "landscape-small-x2",
    "landscapeNative",
    "landscapeUpscaled",
    "landscape-large",
    "landscape-large-x2",
    "square-small",
    "square-small-x2",
    "square",
    "square-medium-x2",
    "square-large",
    "square-large-x2",
    "portrait-small",
    "portrait-small-x2",
    "portraitNative",
    "portraitUpscaled",
    "portrait-large",
    "portrait-large-x2",
]
# /api/project/import-video accepts the two aliases plus every SizeProfile name.
IMPORT_SIZE_PROFILES = ["video", "current"] + VIDEO_SIZE_PROFILES
IMAGE_SIZE_PROFILES = [
    f"{shape}-{tier}"
    for shape in ("landscape", "square", "portrait")
    for tier in ("standard", "large", "xl")
]


def default_base_url() -> str:
    return (os.getenv("H3CAPP_BASE_URL") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL


def default_token_file() -> str:
    value = (os.getenv("H3CAPP_TOKEN_FILE") or DEFAULT_TOKEN_FILE).strip()
    return os.path.expanduser(value)


def default_image_transfer() -> str:
    return (os.getenv("H3CAPP_IMAGE_TRANSFER") or "auto").strip().lower() or "auto"


def normalize_base_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        raw = default_base_url()
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise H3cAppError(f"Invalid H3cApp base URL: {value!r}. Use an http:// or https:// URL.")
    return raw.rstrip("/")


@dataclass(frozen=True)
class H3cAppConnectionConfig:
    """Everything needed to address one H3cApp instance."""

    base_url: str = field(default_factory=default_base_url)
    token: str = field(default="", repr=False)
    token_file: str = ""
    timeout: float = 30.0
    poll_interval: float = 0.5
    connection_grace: float = 20.0
    image_transfer: str = field(default_factory=default_image_transfer)

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", normalize_base_url(self.base_url))
        object.__setattr__(self, "timeout", max(0.1, float(self.timeout)))
        object.__setattr__(self, "poll_interval", max(0.05, float(self.poll_interval)))
        object.__setattr__(self, "connection_grace", max(0.0, float(self.connection_grace)))
        transfer = str(self.image_transfer or "auto").strip().lower()
        if transfer not in IMAGE_TRANSFER_MODES:
            raise H3cAppError(
                f"Invalid image_transfer mode {self.image_transfer!r}. "
                f"Use one of: {', '.join(IMAGE_TRANSFER_MODES)}."
            )
        object.__setattr__(self, "image_transfer", transfer)

    def resolved_token_file(self) -> str:
        return os.path.expanduser(self.token_file.strip()) if self.token_file.strip() else default_token_file()


@dataclass(frozen=True)
class H3cTextEncoder:
    id: str
    label: str = ""


@dataclass(frozen=True)
class H3cLora:
    name: str
    strength: float | None = None
    sampler: str | None = None
    audio_shift: float | None = None

    def to_api(self) -> Any:
        if self.strength is None and self.sampler is None and self.audio_shift is None:
            return self.name
        payload: dict[str, Any] = {"name": self.name}
        if self.strength is not None:
            payload["strength"] = self.strength
        if self.sampler is not None:
            payload["sampler"] = self.sampler
        if self.audio_shift is not None:
            payload["audio_shift"] = self.audio_shift
        return payload


@dataclass(frozen=True)
class H3cLoraStack:
    """An ordered LoRA stack.  The order is the order H3cApp receives."""

    items: tuple[H3cLora, ...] = ()

    def with_lora(self, lora: H3cLora) -> "H3cLoraStack":
        if any(existing.name == lora.name for existing in self.items):
            raise H3cAppError(
                f"LoRA {lora.name!r} is already in this stack. "
                "Remove the duplicate node or adjust its strength instead."
            )
        return H3cLoraStack(self.items + (lora,))

    def to_api(self) -> list[Any]:
        return [item.to_api() for item in self.items]


@dataclass(frozen=True)
class H3cReference:
    path: str
    kind: str = "image"
    sound: bool = False
    strength: float = 1.0
    member: int | None = None
    owned_dir: str | None = field(default=None, repr=False, compare=False)

    def to_api(self) -> Any:
        if self.kind == "refmod":
            payload: dict[str, Any] = {"path": self.path, "strength": self.strength}
            if self.member is not None:
                payload["member"] = self.member
            return payload
        if self.kind == "video" and self.sound:
            return {"path": self.path, "sound": True}
        return self.path


@dataclass(frozen=True)
class H3cReferenceSet:
    """Ordered references from one or more reference nodes."""

    items: tuple[H3cReference, ...] = ()

    def extend(self, other: "H3cReferenceSet") -> "H3cReferenceSet":
        return H3cReferenceSet(self.items + other.items)

    def to_api(self) -> list[Any]:
        return [item.to_api() for item in self.items]


def as_reference_set(value: Any) -> H3cReferenceSet:
    if value is None:
        return H3cReferenceSet()
    if isinstance(value, H3cReferenceSet):
        return value
    if isinstance(value, H3cReference):
        return H3cReferenceSet((value,))
    raise H3cAppError("Expected H3cApp references from an H3cApp reference node.")


def as_lora_stack(value: Any) -> H3cLoraStack:
    if value is None:
        return H3cLoraStack()
    if isinstance(value, H3cLoraStack):
        return value
    if isinstance(value, H3cLora):
        return H3cLoraStack((value,))
    raise H3cAppError("Expected a LoRA stack from an H3cApp LoRA node.")


def choice_to_id(value: str, items: list[dict[str, Any]], *, id_key: str = "id", label_key: str = "label") -> str:
    """Resolve a remote-combo label like ``"label — id"`` back to an API id.

    Exact ids and exact labels are accepted too, which keeps saved workflows
    working if the label changes.
    """

    value = str(value).strip()
    for item in items:
        item_id = str(item.get(id_key, ""))
        label = str(item.get(label_key, ""))
        if value in (item_id, label, f"{label} — {item_id}"):
            return item_id
    raise H3cAppError(f"Unknown H3cApp choice {value!r}. Refresh the node's catalog and choose an installed item.")
