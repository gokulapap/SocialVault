"""Provider plugin registry. Two ways to register:

  1. Decorate the class with `@register_provider("name")`.
  2. Ship it in a separate package and declare an entry point under
     `socialvault.providers`. Discovery is lazy.

Out-of-tree plugins are how the ecosystem grows: publish a wheel that
declares the entry point, install it, and `socialvault providers list`
picks it up.
"""

from __future__ import annotations

import importlib
import importlib.metadata as ilmd
from collections.abc import Callable
from typing import TypeVar

from .exceptions import PluginNotFound

_PROVIDERS: dict[str, type] = {}
_BUILTINS_LOADED = False

T = TypeVar("T", bound=type)


def register_provider(name: str) -> Callable[[T], T]:
    if not name or name.strip() != name:
        raise ValueError("provider name must be a non-empty, trimmed string")

    def deco(cls: T) -> T:
        _PROVIDERS[name] = cls
        return cls

    return deco


def _load_entry_points(group: str) -> dict[str, type]:
    out: dict[str, type] = {}
    eps = ilmd.entry_points(group=group)
    for ep in eps:
        try:
            out[ep.name] = ep.load()
        except Exception:  # pragma: no cover  — bad plugin, don't crash discovery
            continue
    return out


def _load_builtin_providers() -> None:
    """Load bundled providers even when running directly from a source tree.

    Installed entry points remain the extension mechanism for third-party
    plugins, but the built-ins must not depend on editable-install metadata.
    """
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    for module in (
        "socialvault.providers.demo",
        "socialvault.providers.github_stars",
        "socialvault.providers.reddit_saved",
        "socialvault.providers.twitter",
        "socialvault.providers.youtube_liked",
    ):
        importlib.import_module(module)
    _BUILTINS_LOADED = True


def list_providers() -> dict[str, type]:
    _load_builtin_providers()
    out = dict(_load_entry_points("socialvault.providers"))
    out.update(_PROVIDERS)  # decorator wins over EP — useful for tests
    return out


def load_provider(name: str) -> type:
    plugins = list_providers()
    if name not in plugins:
        raise PluginNotFound(f"provider '{name}' not registered")
    return plugins[name]
