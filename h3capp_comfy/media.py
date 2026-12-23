"""Loss-minimising adapters between ComfyUI values and files on disk.

H3cApp's API accepts paths on the H3cApp host, so tensors and in-memory video
streams must be materialised as files before a request.  Direct file paths
(the common case for LoadVideo / previous H3cApp outputs) are passed through
without re-encoding.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
import time
import uuid
import wave
from contextlib import contextmanager
from typing import Any, Iterator

import numpy as np
from PIL import Image

from .errors import H3cAppError

try:  # torch is supplied by ComfyUI; unit tests may import this module alone.
    import torch
except ImportError:  # pragma: no cover - exercised only outside ComfyUI
    torch = None  # type: ignore[assignment]


def make_temp_dir(prefix: str = "h3capp-") -> str:
    return tempfile.mkdtemp(prefix=prefix)


def _temp_base() -> str:
    """ComfyUI's temp directory, or H3CAPP_TEMP_DIR for isolated deployments."""

    override = os.environ.get("H3CAPP_TEMP_DIR", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    try:
        import folder_paths  # type: ignore

        return folder_paths.get_temp_directory()
    except Exception:
        return tempfile.gettempdir()


def _work_root() -> str:
    """Use ComfyUI's own temp area when available; otherwise the OS temp area."""

    root = os.path.join(_temp_base(), "h3capp-inputs")
    os.makedirs(root, exist_ok=True)
    return root


def _prune_old_directories(root: str, max_age_seconds: float = 24 * 3600) -> None:
    """Bound abandoned reference workspaces without deleting a live workflow's files."""

    now = time.time()
    try:
        entries = os.scandir(root)
    except OSError:
        return
    with entries:
        for entry in entries:
            try:
                if not entry.is_dir() or now - entry.stat().st_mtime < max_age_seconds:
                    continue
                shutil.rmtree(entry.path, ignore_errors=True)
            except OSError:
                continue


def make_work_dir(prefix: str = "h3capp-") -> str:
    """Create a temporary input workspace and opportunistically prune old ones."""

    root = _work_root()
    _prune_old_directories(root)
    return tempfile.mkdtemp(prefix=prefix, dir=root)


def default_output_dir() -> str:
    """A local directory suitable for H3cApp file-output requests."""

    path = os.path.join(_temp_base(), "h3capp-outputs")
    os.makedirs(path, exist_ok=True)
    return path


def cleanup_temp_dir(path: str) -> None:
    if path and os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def temporary_directory(prefix: str = "h3capp-") -> Iterator[str]:
    path = make_temp_dir(prefix)
    try:
        yield path
    finally:
        cleanup_temp_dir(path)


def _safe_part(value: str, fallback: str = "input") -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("._")
    return text[:80] or fallback


def _image_array(image: Any) -> np.ndarray:
    if torch is not None and isinstance(image, torch.Tensor):
        array = image.detach().cpu().float().numpy()
    else:
        array = np.asarray(image, dtype=np.float32)
    if array.ndim == 3:
        array = array[None, ...]
    if array.ndim != 4:
        raise H3cAppError(f"Expected a ComfyUI IMAGE batch [B,H,W,C], got shape {array.shape}.")
    if array.shape[-1] not in (1, 3, 4):
        raise H3cAppError(f"Expected IMAGE channels 1, 3 or 4, got shape {array.shape}.")
    return array


def images_to_pngs(
    images: Any,
    directory: str,
    prefix: str = "image",
    *,
    max_images: int | None = None,
) -> list[str]:
    """Write a ComfyUI IMAGE batch as PNGs without quantising more than 8-bit RGB."""

    array = _image_array(images)
    count = int(array.shape[0])
    if count == 0:
        raise H3cAppError("The IMAGE input is an empty batch.")
    if max_images is not None and count > max_images:
        raise H3cAppError(f"Expected at most {max_images} image(s), got {count}.")
    os.makedirs(directory, exist_ok=True)
    paths: list[str] = []
    stem = _safe_part(prefix)
    for index in range(count):
        frame = np.clip(array[index], 0.0, 1.0)
        if frame.shape[-1] == 1:
            frame = np.repeat(frame, 3, axis=-1)
        elif frame.shape[-1] == 4:
            frame = frame[..., :3]
        pixels = np.rint(frame * 255.0).astype(np.uint8)
        path = os.path.join(directory, f"{stem}_{index:03d}_{uuid.uuid4().hex[:8]}.png")
        Image.fromarray(pixels, mode="RGB").save(path, format="PNG", compress_level=4)
        paths.append(path)
    return paths


def image_to_png(images: Any, directory: str, prefix: str = "frame") -> str:
    return images_to_pngs(images, directory, prefix, max_images=1)[0]


def pngs_to_image(paths: list[str]) -> Any:
    """Read H3cApp's image results into a ComfyUI IMAGE batch."""

    if not paths:
        raise H3cAppError("H3cApp completed the image job without an image output.")
    arrays: list[np.ndarray] = []
    expected_shape: tuple[int, int] | None = None
    for path in paths:
        if not os.path.isfile(path):
            raise H3cAppError(
                f"H3cApp image output is not accessible from the ComfyUI host: {path}. "
                "For a remote H3cApp, use a shared filesystem visible to both hosts."
            )
        with Image.open(path) as image:
            rgb = image.convert("RGB")
            array = np.asarray(rgb, dtype=np.uint8)
        shape = (int(array.shape[0]), int(array.shape[1]))
        if expected_shape is not None and shape != expected_shape:
            raise H3cAppError(
                "H3cApp returned images of different sizes; ComfyUI IMAGE batches require one size."
            )
        expected_shape = shape
        arrays.append(array)
    batch = np.stack(arrays, axis=0).astype(np.float32) / 255.0
    if torch is None:  # pragma: no cover
        return batch
    return torch.from_numpy(batch)


def video_to_path(video: Any, directory: str, prefix: str = "video") -> str:
    """Return a path for a ComfyUI VIDEO, preferring its existing file source."""

    if isinstance(video, (str, os.PathLike)):
        path = os.fspath(video)
        if os.path.isfile(path):
            return path
        raise H3cAppError(f"VIDEO path does not exist: {path}")
    try:
        source = video.get_stream_source()
    except Exception as exc:
        raise H3cAppError(f"Could not obtain a stream from the VIDEO input: {exc}") from exc
    if isinstance(source, (str, os.PathLike)):
        path = os.fspath(source)
        if os.path.isfile(path):
            return path
        raise H3cAppError(f"The VIDEO source path does not exist: {path}")
    if isinstance(source, (bytes, bytearray)):
        payload = bytes(source)
    elif hasattr(source, "read"):
        payload = source.read()
        if hasattr(source, "seek"):
            try:
                source.seek(0)
            except Exception:
                pass
    else:
        raise H3cAppError("VIDEO.get_stream_source() returned an unsupported value.")
    if not isinstance(payload, (bytes, bytearray)):
        raise H3cAppError("Could not read bytes from the VIDEO input stream.")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{_safe_part(prefix)}_{uuid.uuid4().hex[:10]}.mp4")
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


def audio_to_wav(audio: Any, directory: str, prefix: str = "audio") -> str:
    """Write a ComfyUI AUDIO value as 16-bit PCM WAV."""

    if not isinstance(audio, dict) or "waveform" not in audio:
        raise H3cAppError("AUDIO input must be a ComfyUI AUDIO dictionary with 'waveform' and 'sample_rate'.")
    waveform = audio["waveform"]
    if torch is not None and isinstance(waveform, torch.Tensor):
        array = waveform.detach().cpu().float().numpy()
    else:
        array = np.asarray(waveform, dtype=np.float32)
    if array.ndim == 3:
        if array.shape[0] != 1:
            raise H3cAppError(
                "AUDIO input contains more than one waveform. H3cApp accepts one audio file per input."
            )
        array = array[0]
    if array.ndim == 1:
        array = array[None, :]
    if array.ndim != 2:
        raise H3cAppError(f"Expected AUDIO waveform [B,C,T], got shape {array.shape}.")
    # ComfyUI uses [channels, samples].  A lone [samples, channels] is common
    # too; prefer the interpretation with the smaller channel count.
    if array.shape[0] > array.shape[1] and array.shape[1] <= 8:
        array = array.T
    channels = int(array.shape[0])
    if channels < 1 or channels > 8:
        raise H3cAppError(f"Unsupported AUDIO channel count: {channels}.")
    try:
        sample_rate = int(audio.get("sample_rate", 44100))
    except (TypeError, ValueError) as exc:
        raise H3cAppError("AUDIO sample_rate is not an integer.") from exc
    if sample_rate <= 0:
        raise H3cAppError("AUDIO sample_rate must be positive.")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{_safe_part(prefix)}_{uuid.uuid4().hex[:10]}.wav")
    pcm = np.clip(array, -1.0, 1.0)
    pcm = np.rint(pcm.T * 32767.0).astype("<i2")
    with wave.open(path, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return path


def new_output_path(directory: str, stem: str, suffix: str = ".mp4") -> str:
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, f"{_safe_part(stem)}_{uuid.uuid4().hex[:12]}{suffix}")


def ensure_file(path: str, label: str = "H3cApp output") -> str:
    if not path or not os.path.isfile(path):
        raise H3cAppError(
            f"{label} is not accessible from the ComfyUI host: {path}. "
            "For a remote H3cApp, use a shared filesystem visible to both hosts."
        )
    return path
