"""Plugin registry. Two ways to register a plugin:

  1. Decorate it with `@register_provider("name")` / `@register_processor(...)`.
  2. Ship it in a separate package and declare an entry point under
     `socialvault.providers` / `socialvault.processors`. Discovery is lazy.

The plugin marketplace described in the README is just (2): publish a wheel
that declares the entry point, install it, and `socialvault providers list`
will pick it up.
"""
from __future__ import annotations

import importlib.metadata as ilmd
from typing import Callable, TypeVar

from .exceptions import PluginNotFound

_PROVIDERS: dict[str, type] = {}
_PROCESSORS: dict[str, type] = {}

T = TypeVar("T", bound=type)


def register_provider(name: str) -> Callable[[T], T]:
    def deco(cls: T) -> T:
        _PROVIDERS[name] = cls
        return cls
    return deco


def register_processor(content_type: str) -> Callable[[T], T]:
    def deco(cls: T) -> T:
        _PROCESSORS[content_type] = cls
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


def list_processors() -> dict[str, type]:
    out = dict(_load_entry_points("socialvault.processors"))
    out.update(_PROCESSORS)
    return out


def load_provider(name: str) -> type:
    plugins = list_providers()
    if name not in plugins:
        raise PluginNotFound(f"provider '{name}' not registered")
    return plugins[name]


def load_processor(content_type: str) -> type:
    plugins = list_processors()
    if content_type not in plugins:
        raise PluginNotFound(f"processor for '{content_type}' not registered")
    return plugins[content_type]
