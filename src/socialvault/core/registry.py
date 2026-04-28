"""Provider plugin registry. Two ways to register:

  1. Decorate the class with `@register_provider("name")`.
  2. Ship it in a separate package and declare an entry point under
     `socialvault.providers`. Discovery is lazy.

Out-of-tree plugins are how the ecosystem grows: publish a wheel that
declares the entry point, install it, and `socialvault providers list`
picks it up.
"""
from __future__ import annotations

import importlib.metadata as ilmd
from typing import Callable, TypeVar

from .exceptions import PluginNotFound

_PROVIDERS: dict[str, type] = {}

T = TypeVar("T", bound=type)


def register_provider(name: str) -> Callable[[T], T]:
    def deco(cls: T) -> T:
        _PROVIDERS[name] = cls
        return cls
    return deco


def _load_entry_points(group: str) -> dict[str, type]:
    out: dict[str, type] = {}
    try:
        eps = ilmd.entry_points(group=group)
    except TypeError:  # pragma: no cover  — Python <3.10 fallback
        eps = ilmd.entry_points().get(group, [])  # type: ignore[assignment]
    for ep in eps:
        try:
            out[ep.name] = ep.load()
        except Exception:  # pragma: no cover  — bad plugin, don't crash discovery
            continue
    return out


def list_providers() -> dict[str, type]:
    out = dict(_load_entry_points("socialvault.providers"))
    out.update(_PROVIDERS)  # decorator wins over EP — useful for tests
    return out


def load_provider(name: str) -> type:
    plugins = list_providers()
    if name not in plugins:
        raise PluginNotFound(f"provider '{name}' not registered")
    return plugins[name]
