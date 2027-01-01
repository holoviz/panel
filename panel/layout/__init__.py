"""
Layout
======

Layouts can layout your python objects and panel components.

Most layouts behave as the Python containers you already know. For example
`Column` and `Row` behaves as lists. I.e. they have a list-like API with
methods to `append`, `extend`, `clear`, `insert`, `pop`, `remove` and
`__setitem__`, which make it possible to interactively update and modify them.

Check out the Panel gallery of layouts
https://panel.holoviz.org/reference/index.html#layouts for inspiration.

How to use layouts in 2 simple steps
------------------------------------

1. Define your Python objects

>>> import panel as pn
>>> pn.extension()
>>> some_python_object = "# Settings"
>>> some_widget = pn.widgets.Checkbox(label="Show details")
>>> some_pane = pn.pane.Markdown("**Details** are hidden by default.")

2. Define your layouts

>>> pn.Column(some_python_object, some_widget, some_pane)

For more detail see the Getting Started Guide
https://panel.holoviz.org/getting_started/index.html
"""
from .accordion import Accordion  # noqa
from .base import (  # noqa
    Column, ListLike, ListPanel, Panel, Row, WidgetBox,
)
from .card import Card  # noqa
from .feed import Feed  # noqa
from .flex import FlexBox  # noqa
from .grid import GridBox, GridSpec  # noqa
from .modal import Modal
from .spacer import (  # noqa
    Divider, HSpacer, Spacer, VSpacer,
)
from .tabs import Tabs  # noqa

# panel.custom imports panes that depend on the layouts above.
from .float import FloatPanel  # isort:skip noqa
from .gridstack import GridStack  # isort:skip noqa
from .swipe import Swipe  # isort:skip noqa

__all__ = (
    "Accordion",
    "Card",
    "Column",
    "Divider",
    "Feed",
    "FloatPanel",
    "FlexBox",
    "GridBox",
    "GridSpec",
    "GridStack",
    "HSpacer",
    "ListLike",
    "ListPanel",
    "Modal",
    "Panel",
    "Row",
    "Spacer",
    "Swipe",
    "Tabs",
    "VSpacer",
    "WidgetBox"
)
