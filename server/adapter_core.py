"""Stable contracts shared by AideLink core and optional plugins."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, Tuple, runtime_checkable


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    version: str
    root: Path
    entrypoint: str
    feature_flag: str
    capabilities: Tuple[str, ...] = field(default_factory=tuple)
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginContext:
    app: Optional[Any]
    ui_registry: Any
    manifest: PluginManifest


@runtime_checkable
class AideLinkPlugin(Protocol):
    """Minimal lifecycle required from an optional plugin."""

    def register(self, context: PluginContext) -> None:
        ...
