"""
Material UI layouts, plus the classic layouts that have no Material equivalent.
"""
from typing import Any

from panel_material_ui.layout import (
    Accordion, Alert, Backdrop, Card, Column, Container, Details, Dialog,
    Divider, Drawer, Feed, FlexBox, FloatPanel, Grid, Paper, Popup, Row, Tabs,
)

from ...layout import (
    GridBox, GridSpec, GridStack, HSpacer, ListLike, ListPanel, Panel, Spacer,
    Swipe, VSpacer,
)
from .. import _registry
from .modal import Modal
from .widgetbox import WidgetBox

__all__ = (
    "Accordion",
    "Alert",
    "Backdrop",
    "Card",
    "Column",
    "Container",
    "Details",
    "Dialog",
    "Divider",
    "Drawer",
    "Feed",
    "FlexBox",
    "FloatPanel",
    "Grid",
    "GridBox",
    "GridSpec",
    "GridStack",
    "HSpacer",
    "ListLike",
    "ListPanel",
    "Modal",
    "Panel",
    "Paper",
    "Popup",
    "Row",
    "Spacer",
    "Swipe",
    "Tabs",
    "VSpacer",
    "WidgetBox",
)


def __getattr__(name: str) -> Any:
    return _registry.resolve('layout', name)


def __dir__() -> list[str]:
    return sorted({*globals(), *_registry.names('layout')})
