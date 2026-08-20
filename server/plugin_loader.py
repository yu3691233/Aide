"""Manifest-based loader for optional AideLink plugins.

Loading is fail-closed: a plugin is imported only when its feature flag is
explicitly enabled. One broken plugin cannot stop the core service.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple

from adapter_core import PluginContext, PluginManifest
from feature_flags import is_feature_enabled
from floating_window_ui_registry import (
    FloatingWindowUiRegistry,
    floating_window_ui_registry,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PLUGINS_DIR = PROJECT_ROOT / "plugins"
MANIFEST_NAME = "aidelink-plugin.json"
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class PluginManifestError(ValueError):
    pass


def _read_manifest(path: Path) -> PluginManifest:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PluginManifestError(f"cannot read manifest: {exc}") from exc
    if not isinstance(raw, dict):
        raise PluginManifestError("manifest root must be an object")

    plugin_id = str(raw.get("id") or "").strip()
    if not _PLUGIN_ID_RE.fullmatch(plugin_id):
        raise PluginManifestError(f"invalid plugin id: {plugin_id!r}")
    if int(raw.get("schema_version") or 0) != 1:
        raise PluginManifestError("unsupported schema_version")

    entrypoint = str(raw.get("entrypoint") or "").strip()
    if ":" not in entrypoint:
        raise PluginManifestError("entrypoint must use '<file.py>:<factory>'")
    module_name, factory_name = entrypoint.split(":", 1)
    if not module_name.endswith(".py") or not factory_name.isidentifier():
        raise PluginManifestError("invalid entrypoint")

    root = path.parent.resolve()
    module_path = (root / module_name).resolve()
    if root not in module_path.parents or not module_path.is_file():
        raise PluginManifestError("entrypoint file is missing or outside plugin root")

    capabilities = raw.get("capabilities") or []
    if not isinstance(capabilities, list):
        raise PluginManifestError("capabilities must be a list")

    return PluginManifest(
        plugin_id=plugin_id,
        name=str(raw.get("name") or plugin_id).strip(),
        version=str(raw.get("version") or "0.0.0").strip(),
        root=root,
        entrypoint=entrypoint,
        feature_flag=str(raw.get("feature_flag") or plugin_id).strip(),
        capabilities=tuple(str(item).strip() for item in capabilities if str(item).strip()),
        metadata=raw,
    )


def discover_plugins(plugins_dir: Optional[Path] = None) -> Tuple[List[PluginManifest], List[Dict[str, str]]]:
    root = Path(plugins_dir or DEFAULT_PLUGINS_DIR)
    manifests: List[PluginManifest] = []
    errors: List[Dict[str, str]] = []
    if not root.is_dir():
        return manifests, errors

    seen = set()
    for path in sorted(root.glob(f"*/{MANIFEST_NAME}")):
        try:
            manifest = _read_manifest(path)
            if manifest.plugin_id in seen:
                raise PluginManifestError(f"duplicate plugin id: {manifest.plugin_id}")
            seen.add(manifest.plugin_id)
            manifests.append(manifest)
        except PluginManifestError as exc:
            errors.append({"manifest": str(path), "error": str(exc)})
    return manifests, errors


def _load_factory(manifest: PluginManifest):
    module_file, factory_name = manifest.entrypoint.split(":", 1)
    module_path = manifest.root / module_file
    module_key = f"aidelink_plugin_{manifest.plugin_id.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(module_key, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create import spec for {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_key] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_key, None)
        raise
    factory = getattr(module, factory_name, None)
    if not callable(factory):
        raise TypeError(f"plugin factory is not callable: {factory_name}")
    return factory


def get_plugin_manifest(plugin_id: str, plugins_dir: Optional[Path] = None) -> PluginManifest:
    manifests, errors = discover_plugins(plugins_dir)
    manifest = next((item for item in manifests if item.plugin_id == plugin_id), None)
    if manifest is not None:
        return manifest
    detail = next(
        (item["error"] for item in errors if plugin_id in item.get("manifest", "")),
        "plugin is not installed",
    )
    raise PluginManifestError(f"{plugin_id}: {detail}")


def instantiate_plugin(plugin_id: str, plugins_dir: Optional[Path] = None):
    """Instantiate an installed plugin for a transitional compatibility proxy."""
    manifest = get_plugin_manifest(plugin_id, plugins_dir)
    return _load_factory(manifest)(), manifest


def load_enabled_plugins(
    *,
    app=None,
    plugins_dir: Optional[Path] = None,
    flags: Optional[Mapping[str, bool]] = None,
    ui_registry: Optional[FloatingWindowUiRegistry] = None,
) -> Dict[str, object]:
    manifests, errors = discover_plugins(plugins_dir)
    registry = ui_registry or floating_window_ui_registry
    loaded: List[str] = []
    disabled: List[str] = []

    for manifest in manifests:
        enabled = (
            bool(flags.get(manifest.feature_flag, manifest.metadata.get("default_enabled", False)))
            if flags is not None
            else is_feature_enabled(
                manifest.feature_flag,
                default=bool(manifest.metadata.get("default_enabled", False)),
            )
        )
        if not enabled:
            disabled.append(manifest.plugin_id)
            continue
        try:
            registry.unregister_owner(manifest.plugin_id)
            plugin = _load_factory(manifest)()
            register = getattr(plugin, "register", None)
            if not callable(register):
                raise TypeError("plugin must provide register(context)")
            register(PluginContext(app=app, ui_registry=registry, manifest=manifest))
            loaded.append(manifest.plugin_id)
        except Exception as exc:
            registry.unregister_owner(manifest.plugin_id)
            errors.append({"plugin": manifest.plugin_id, "error": str(exc)})

    return {
        "loaded": loaded,
        "disabled": disabled,
        "errors": errors,
        "discovered": [manifest.plugin_id for manifest in manifests],
    }
