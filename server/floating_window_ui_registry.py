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


@dataclass(frozen=True)
class FloatingWindowContribution:
    contribution_id: str
    host_tab: str
    slot: str
    render: Callable
    order: int = 100
    owner: str = "core"


class FloatingWindowUiRegistry:
    def __init__(self) -> None:
        self._tabs: Dict[str, FloatingWindowTab] = {}
        self._contributions: Dict[str, FloatingWindowContribution] = {}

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
        self._contributions = {
            contribution_id: contribution
            for contribution_id, contribution in self._contributions.items()
            if contribution.owner != owner
        }

    def get_tab(self, tab_id: str) -> Optional[FloatingWindowTab]:
        return self._tabs.get(tab_id)

    def list_tabs(self) -> List[FloatingWindowTab]:
        return sorted(self._tabs.values(), key=lambda tab: (tab.order, tab.tab_id))

    def register_contribution(self, contribution: FloatingWindowContribution) -> None:
        if not contribution.contribution_id.strip():
            raise ValueError("contribution_id must not be empty")
        if contribution.contribution_id in self._contributions:
            raise ValueError(
                f"floating-window contribution already registered: "
                f"{contribution.contribution_id}"
            )
        self._contributions[contribution.contribution_id] = contribution

    def list_contributions(
        self,
        host_tab: str,
        slot: Optional[str] = None,
    ) -> List[FloatingWindowContribution]:
        items = [
            contribution
            for contribution in self._contributions.values()
            if contribution.host_tab == host_tab
            and (slot is None or contribution.slot == slot)
        ]
        return sorted(items, key=lambda item: (item.order, item.contribution_id))


floating_window_ui_registry = FloatingWindowUiRegistry()
