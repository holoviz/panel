"""
Material UI widgets, plus the classic widgets that have no Material equivalent.
"""
from typing import Any

from panel_material_ui.widgets import (
    ArrayInput, AutocompleteInput, Avatar, Breadcrumbs, Button, ButtonIcon,
    Checkbox, CheckBoxGroup, CheckButtonGroup, Chip, CircularProgress,
    ColorMap, ColorPicker, CrossSelector, DatePicker, DateRangePicker,
    DateRangeSlider, DateSlider, DatetimeInput, DatetimePicker,
    DatetimeRangeInput, DatetimeRangePicker, DatetimeRangeSlider,
    DatetimeSlider, DictInput, DiscretePlayer, DiscreteSlider,
    EditableFloatSlider, EditableIntRangeSlider, EditableIntSlider,
    EditableRangeSlider, Fab, FileDownload, FileInput, FileSelector,
    FloatInput, FloatSlider, IconButton, IntInput, IntRangeSlider, IntSlider,
    LinearProgress, ListInput, LiteralInput, LoadingSpinner, MenuBar,
    MenuButton, MenuList, MenuToggle, MultiChoice, MultiPill, MultiSelect,
    NestedBreadcrumbs, NestedSelect, NumberInput, Pagination, PasswordInput,
    Pill, Player, Progress, RadioBoxGroup, RadioButtonGroup, RangeSlider,
    Rating, Select, SpeedDial, SplitButton, StaticText, StepperMenu, Switch,
    TabMenu, TextAreaInput, TextInput, TimePicker, Toggle, ToggleGroup,
    ToggleIcon, Tree, TupleInput,
)

from ...widgets import (
    BooleanStatus, CodeEditor, CompositeWidget, Dial, FileDropper, Gauge,
    Grammar, GrammarList, JSONEditor, LinearGauge, Number, SpeechToText,
    Tabulator, Terminal, TextEditor, TextToSpeech, TooltipIcon, Trend,
    Utterance, VideoStream, Voice, Widget, WidgetBase,
)
from .. import _registry
from ..indicators import Tqdm
from .debugger import Debugger

__all__: tuple[str, ...] = (
    "ArrayInput",
    "AutocompleteInput",
    "Avatar",
    "BooleanStatus",
    "Breadcrumbs",
    "Button",
    "ButtonIcon",
    "Checkbox",
    "CheckBoxGroup",
    "CheckButtonGroup",
    "Chip",
    "CircularProgress",
    "CodeEditor",
    "ColorMap",
    "ColorPicker",
    "CompositeWidget",
    "CrossSelector",
    "DatePicker",
    "DateRangePicker",
    "DateRangeSlider",
    "DateSlider",
    "DatetimeInput",
    "DatetimePicker",
    "DatetimeRangeInput",
    "DatetimeRangePicker",
    "DatetimeRangeSlider",
    "DatetimeSlider",
    "Debugger",
    "Dial",
    "DictInput",
    "DiscretePlayer",
    "DiscreteSlider",
    "EditableFloatSlider",
    "EditableIntRangeSlider",
    "EditableIntSlider",
    "EditableRangeSlider",
    "Fab",
    "FileDownload",
    "FileDropper",
    "FileInput",
    "FileSelector",
    "FloatInput",
    "FloatSlider",
    "Gauge",
    "Grammar",
    "GrammarList",
    "IconButton",
    "IntInput",
    "IntRangeSlider",
    "IntSlider",
    "JSONEditor",
    "LinearGauge",
    "LinearProgress",
    "ListInput",
    "LiteralInput",
    "LoadingSpinner",
    "MenuBar",
    "MenuButton",
    "MenuList",
    "MenuToggle",
    "MultiChoice",
    "MultiPill",
    "MultiSelect",
    "NestedBreadcrumbs",
    "NestedSelect",
    "Number",
    "NumberInput",
    "Pagination",
    "PasswordInput",
    "Pill",
    "Player",
    "Progress",
    "RadioBoxGroup",
    "RadioButtonGroup",
    "RangeSlider",
    "Rating",
    "Select",
    "SpeechToText",
    "SpeedDial",
    "SplitButton",
    "StaticText",
    "StepperMenu",
    "Switch",
    "TabMenu",
    "Tabulator",
    "Terminal",
    "TextAreaInput",
    "TextEditor",
    "TextInput",
    "TextToSpeech",
    "TimePicker",
    "Toggle",
    "ToggleGroup",
    "ToggleIcon",
    "TooltipIcon",
    "Tqdm",
    "Tree",
    "Trend",
    "TupleInput",
    "Utterance",
    "VideoStream",
    "Voice",
    "Widget",
    "WidgetBase",
)

try:
    from panel_material_ui.widgets import CommandPalette  # noqa: F401
except ImportError:  # panel-material-ui < 0.18.0rc7
    pass
else:
    __all__ = tuple(sorted((*__all__, "CommandPalette"), key=str.lower))

try:
    from panel_material_ui.widgets import NavigationRail  # noqa: F401
except ImportError:  # panel-material-ui < 0.18
    pass
else:
    __all__ = tuple(sorted((*__all__, "NavigationRail"), key=str.lower))


def __getattr__(name: str) -> Any:
    return _registry.resolve('widgets', name)


def __dir__() -> list[str]:
    return sorted({*globals(), *_registry.names('widgets')})
