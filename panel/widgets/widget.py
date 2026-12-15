from __future__ import annotations

import typing as t

from collections.abc import Iterable, Mapping
from decimal import Decimal
from inspect import Parameter, isasyncgenfunction, iscoroutinefunction
from numbers import Integral, Real

empty = Parameter.empty

import param

from param.parameterized import resolve_ref

from .base import Widget, WidgetBase
from .input import Checkbox, TextInput
from .select import Select
from .slider import DiscreteSlider, FloatSlider, IntSlider


class fixed(param.Parameterized):
    """
    A pseudo-widget whose value is fixed and never synced to the client.
    """

    description = param.String(default='')

    value: t.Any = param.Parameter(allow_refs=False, doc="Any Python object")  # type: ignore[assignment]

    def __init__(self, value: t.Any, **kwargs: t.Any):
        super().__init__(value=value, **kwargs)

    def get_interact_value(self):
        """
        Return the value for this widget which should be passed to
        interactive functions. Custom widgets can change this method
        to process the raw value ``self.value``.
        """
        return self.value


def _get_min_max_value(
    minimum: int | float | None,
    maximum: int | float | None,
    value: int | float | None = None,
    step: int | float | None = None
) -> tuple[int | float, int | float, int | float]:
    """Return min, max, value given input values with possible None."""
    # Either min and max need to be given, or value needs to be given
    if value is None:
        if minimum is None or maximum is None:
            raise ValueError(f'unable to infer range, value from: ({minimum}, {maximum}, {value})')

        min_val, max_val = minimum, maximum
        diff = maximum - minimum
        value = minimum + (diff / 2)
        # Ensure that value has the same type as diff
        if not isinstance(value, type(diff)):
            value = minimum + (diff // 2)
    else:  # value is not None
        if not isinstance(value, Real):
            raise TypeError(f'expected a real number, got: {value!r}')
        # Infer min/max from value
        if value == 0:
            # This gives (0, 1) of the correct type
            vrange = (value, value + 1)
        elif value > 0:
            vrange = (-value, 3*value)
        else:
            vrange = (3*value, -value)
        min_val = vrange[0] if minimum is None else minimum
        max_val = vrange[1] if maximum is None else maximum
    if step is not None:
        # ensure value is on a step
        tick = round((value - min_val) / step)
        # Only step back when rounding overshot max; out-of-range values must still raise below
        in_range = value <= max_val
        if isinstance(min_val, Integral) and isinstance(step, Integral) or not (
            isinstance(min_val, (int, float)) and isinstance(step, (int, float))
        ):
            # Exact arithmetic types (ints, Fractions, ...) need no Decimal round trip
            snapped = min_val + tick * step
            if in_range and snapped > max_val:
                snapped -= step
        else:
            # Decimal arithmetic avoids float residue such as 2.2000000000000011
            snapped = float(Decimal(str(min_val)) + tick * Decimal(str(step)))
            if in_range and snapped > max_val:
                snapped = float(Decimal(str(snapped)) - Decimal(str(step)))
        value = snapped
    if not (min_val <= value <= max_val):
        raise ValueError(f'value must be between min and max (min={min_val}, value={value}, max={max_val})')
    return min_val, max_val, value


def _matches(o: tuple[t.Any, ...], pattern: tuple[type, ...]) -> bool:
    """Match a pattern of types in a sequence."""
    if not len(o) == len(pattern):
        return False
    comps = zip(o, pattern)
    return all(isinstance(obj, kind) for obj, kind in comps)


class widget(param.ParameterizedFunction):
    """
    Attempts to find a widget appropriate for a given value.

    Parameters
    ----------
    label: str
        The label of the resulting widget.
    value: Any
        The value to deduce a widget from.
    default: Any
        The default value for the resulting widget.
    **params: Any
        Additional keyword arguments to pass to the widget.

    Returns
    -------
    Widget
    """

    def __call__(self, value: t.Any, label: str, default=empty, **params) -> WidgetBase | fixed | None:
        """Build a ValueWidget instance given an abbreviation or Widget."""
        widget: WidgetBase | fixed | None
        if isinstance(value, WidgetBase):
            widget = value
        elif isinstance(value, tuple):
            widget = self.widget_from_tuple(value, label, default)
        else:
            # Try single value
            widget = self.widget_from_single_value(value, label)

            # Something iterable (list, dict, generator, ...). Note that str and
            # tuple should be handled before, that is why we check this case last.
            if widget is None and isinstance(value, Iterable):
                widget = self.widget_from_iterable(value, label, default)
        if widget is None:
            widget = fixed(value)
        if params:
            widget.param.update(**params)
        return widget

    @staticmethod
    def _construct(cls: type[Widget], default=empty, **params) -> Widget:
        # Design-system widgets may depend on their initial state, so a
        # literal function default goes to the constructor.
        from ..theme.base import resolve_component
        widget_type = resolve_component(cls)
        is_ref = default is not empty and bool(
            resolve_ref(default, widget_type.param['value'].nested_refs)
            or iscoroutinefunction(default) or isasyncgenfunction(default)
        )
        if default is empty or is_ref:
            widget = widget_type(**params)
            # A reference is assigned once as sliders copy a constructor
            # value into value_throttled, evaluating it a second time.
            if is_ref:
                try:
                    widget.value = default
                except Exception:
                    pass
            return widget
        try:
            return widget_type(**dict(params, value=default))
        except (TypeError, ValueError):
            return widget_type(**params)

    @staticmethod
    def widget_from_single_value(o, label: str) -> Widget | None:
        """Make widgets from single values, which can be used as parameter defaults."""
        from ..theme.base import resolve_component
        if isinstance(o, str):
            return resolve_component(TextInput)(value=str(o), label=label)
        elif isinstance(o, bool):
            return resolve_component(Checkbox)(value=o, label=label)
        elif isinstance(o, Integral):
            min, max, value = _get_min_max_value(None, None, o)  # type: ignore[arg-type]
            return resolve_component(IntSlider)(value=o, start=min, end=max, label=label)
        elif isinstance(o, Real):
            min, max, value = _get_min_max_value(None, None, o)  # type: ignore[arg-type]
            return resolve_component(FloatSlider)(value=o, start=min, end=max, label=label)
        else:
            return None

    @staticmethod
    def widget_from_tuple(o, label: str, default=empty) -> Widget | None:
        """Make widgets from a tuple abbreviation."""
        int_default = (default is empty or isinstance(default, int))
        cls: type[Widget]
        if _matches(o, (Real, Real)):
            min, max, value = _get_min_max_value(o[0], o[1])
            if all(isinstance(_, Integral) for _ in o) and int_default:
                cls = IntSlider
            else:
                cls = FloatSlider
            return widget._construct(cls, default, value=value, start=min, end=max, label=label)
        elif _matches(o, (Real, Real, Real)):
            step = o[2]
            if step <= 0:
                raise ValueError(f"step must be >= 0, not {step!r}")
            min, max, value = _get_min_max_value(o[0], o[1], step=step)
            if all(isinstance(_, Integral) for _ in o) and int_default:
                cls = IntSlider
            else:
                cls = FloatSlider
            return widget._construct(cls, default, value=value, start=min, end=max, step=step, label=label)
        elif _matches(o, (Real, Real, Real, Real)):
            step = o[2]
            if step <= 0:
                raise ValueError(f"step must be >= 0, not {step!r}")
            min, max, value = _get_min_max_value(o[0], o[1], value=o[3], step=step)
            if all(isinstance(_, Integral) for _ in o):
                cls = IntSlider
            else:
                cls = FloatSlider
            return widget._construct(cls, default, value=value, start=min, end=max, step=step, label=label)
        elif len(o) == 4:
            min, max, value = _get_min_max_value(o[0], o[1], value=o[3])
            if all(isinstance(_, Integral) for _ in [o[0], o[1], o[3]]):
                cls = IntSlider
            else:
                cls = FloatSlider
            return widget._construct(cls, default, value=value, start=min, end=max, label=label)
        return None

    @staticmethod
    def widget_from_iterable(o, label: str, default=empty) -> Widget | None:
        """Make widgets from an iterable. This should not be done for
        a string or tuple."""
        # Select expects a dict or list, so we convert an arbitrary
        # iterable to either of those.
        values = list(o.values()) if isinstance(o, Mapping) else list(o)
        widget_type = DiscreteSlider if all(param._is_number(v) for v in values) else Select
        if isinstance(o, (list, dict)):
            options = o
        elif isinstance(o, Mapping):
            options = list(o.items())
        else:
            options = values
        return widget._construct(widget_type, default, options=options, label=label)
