"""Declarative registry for optional floating-window UI contributions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


@dataclass(frozen=True)
class FloatingWindowTab:
    tab_id: str
    label: str
    render: Callable
    order: int = 100
    owner: str = "core"


class FloatingWindowUiRegistry:
    def __init__(self) -> None:
        self._tabs: Dict[str, FloatingWindowTab] = {}

    def register_tab(self, tab: FloatingWindowTab) -> None:
        if not tab.tab_id.strip():
            raise ValueError("tab_id must not be empty")
        if tab.tab_id in self._tabs:
            raise ValueError(f"floating-window tab already registered: {tab.tab_id}")
        self._tabs[tab.tab_id] = tab

    def unregister_owner(self, owner: str) -> None:
        self._tabs = {
            tab_id: tab for tab_id, tab in self._tabs.items() if tab.owner != owner
        }

    def get_tab(self, tab_id: str) -> Optional[FloatingWindowTab]:
        return self._tabs.get(tab_id)

    def list_tabs(self) -> List[FloatingWindowTab]:
        return sorted(self._tabs.values(), key=lambda tab: (tab.order, tab.tab_id))


floating_window_ui_registry = FloatingWindowUiRegistry()
