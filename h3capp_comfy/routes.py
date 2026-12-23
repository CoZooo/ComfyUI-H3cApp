"""Same-origin catalog routes for the ComfyUI remote-combo widgets.

The frontend fetches these routes when a dynamic dropdown is shown.  They are
read-only projections of H3cApp's native catalog endpoints for the default
connection (``H3CAPP_BASE_URL`` / the local 127.0.0.1:8420 endpoint).
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from .client import H3cAppClient
from .types import H3cAppConnectionConfig

logger = logging.getLogger(__name__)
_registered = False


def _choice(label: Any, item_id: Any) -> str:
    text = str(label or "").strip()
    value = str(item_id or "").strip()
    if not text or text == value:
        return value
    return f"{text} — {value}"


def _default_client() -> H3cAppClient:
    return H3cAppClient(H3cAppConnectionConfig())


def _models(client: H3cAppClient) -> list[str]:
    return [_choice(item.get("name"), item.get("id")) for item in client.models() if item.get("id")]


def _loras(client: H3cAppClient) -> list[str]:
    return [_choice(item.get("name"), item.get("name")) for item in client.loras() if item.get("name")]


def _text_encoders(client: H3cAppClient) -> list[str]:
    payload = client.text_encoders()
    items = payload.get("text_encoders", []) if isinstance(payload, dict) else []
    return [
        _choice(item.get("label"), item.get("id"))
        for item in items
        if isinstance(item, dict) and item.get("id") and item.get("ready") is not False
    ]


def _upscalers(client: H3cAppClient) -> list[str]:
    return [
        _choice(item.get("label"), item.get("id"))
        for item in client.upscalers()
        if item.get("id") and item.get("available") is not False and str(item.get("id")).lower() != "openh3"
    ]


def _refmods(client: H3cAppClient) -> list[str]:
    return [
        _choice(item.get("name"), item.get("path"))
        for item in client.refmods()
        if item.get("path")
    ]


def _image_models(client: H3cAppClient) -> list[str]:
    return [_choice(item.get("name"), item.get("id")) for item in client.image_models() if item.get("id")]


_LOADERS: dict[str, Callable[[H3cAppClient], list[str]]] = {
    "models": _models,
    "loras": _loras,
    "text_encoders": _text_encoders,
    "upscalers": _upscalers,
    "refmods": _refmods,
    "image_models": _image_models,
}


def register_routes() -> bool:
    """Register catalog routes when running inside ComfyUI's web server."""

    global _registered
    if _registered:
        return True
    try:
        from aiohttp import web
        from server import PromptServer
    except Exception as exc:  # outside ComfyUI / during unit tests
        logger.debug("H3cApp catalog routes not registered: %s", exc)
        return False
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return False

    for kind, loader in _LOADERS.items():
        route = f"/h3capp/catalog/{kind}"

        def make_handler(loader: Callable[[H3cAppClient], list[str]], kind: str):
            async def handler(request: Any) -> Any:
                try:
                    return web.json_response(loader(_default_client()))
                except Exception as exc:
                    logger.warning("H3cApp catalog %s unavailable: %s", kind, exc)
                    # Keep the combo widget usable while H3cApp is stopped or
                    # reconnecting; execute() still performs the real request.
                    return web.json_response([])

            return handler

        try:
            instance.routes.get(route)(make_handler(loader, kind))
        except Exception as exc:
            logger.warning("Could not register H3cApp route %s: %s", route, exc)
            return False
    _registered = True
    return True


__all__ = ["register_routes"]
