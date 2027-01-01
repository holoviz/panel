from __future__ import annotations

import re
import typing as t

from collections.abc import Iterable
from io import BytesIO
from textwrap import indent
from types import FunctionType

import param

from panel.pane import HTML, Image

from ..io.resources import CDN_DIST
from ..pane.image import ImageBase
from ..viewable import Viewable

Avatar = t.Union[str, BytesIO, bytes, ImageBase]
AvatarDict = dict[str, Avatar]


def to_alpha_numeric(user: str) -> str:
    """
    Convert the user name to an alpha numeric string,
    removing all non-alphanumeric characters.
    """
    return re.sub(r"\W+", "", user).lower()


def avatar_lookup(
    user: str,
    avatar: t.Any,
    avatars: dict[str, t.Any],
    default_avatars: dict[str, t.Any],
) -> Avatar:
    """
    Lookup the avatar for the user.
    """
    alpha_numeric_key = to_alpha_numeric(user)
    # always use the default first
    updated_avatars = default_avatars.copy()
    # update with the user input
    updated_avatars.update(avatars)
    # correct the keys to be alpha numeric
    updated_avatars = {
        to_alpha_numeric(key): value for key, value in updated_avatars.items()
    }

    # now lookup the avatar
    avatar = updated_avatars.get(alpha_numeric_key, avatar)
    if isinstance(avatar, FunctionType):
        avatar = avatar()
    if isinstance(avatar, str):
        avatar = avatar.format(dist_path=CDN_DIST)
    return avatar


def build_avatar_pane(
    avatar: t.Any, css_classes: list[str], width: int = 15, height: int = 15
) -> Viewable:
    avatar_params = {
        "css_classes": css_classes,
        "width": width,
        "height": height,
    }
    if isinstance(avatar, Viewable):
        avatar_pane = avatar
        css_classes = t.cast("list[str]", avatar_params.get("css_classes", []))
        avatar_params["css_classes"] = css_classes + avatar_pane.css_classes
        avatar_pane.param.update(avatar_params)
    elif isinstance(avatar, str) and len(avatar) == 1:
        # single character
        avatar_pane = HTML(avatar, **avatar_params)
    else:
        try:
            avatar_pane = Image(avatar, **avatar_params)
        except ValueError:
            # likely an emoji
            avatar_pane = HTML(avatar, **avatar_params)
    return avatar_pane


def _find_stream_target(
    obj: t.Any,
    object_panel: Viewable | None = None,
    attr: str = "object",
) -> tuple[t.Any, str, str] | None:
    """Recursively find the last non-image text target inside ``obj``."""
    if obj is None:
        return object_panel, attr, ""
    if isinstance(obj, str):
        return object_panel, attr, obj
    if isinstance(obj, ImageBase):
        return None
    if hasattr(obj, "objects"):
        for child in reversed(obj.objects):
            found = _find_stream_target(child, object_panel=obj, attr="objects")
            if found is not None:
                return found
        return None
    if hasattr(obj, "object"):
        return _find_stream_target(obj.object, object_panel=obj, attr="object")
    if hasattr(obj, "value"):
        return _find_stream_target(obj.value, object_panel=obj, attr="value")
    return None


def stream_to(obj, token: str, replace: bool = False, object_panel: Viewable | None = None):
    """
    Updates the message with the new token traversing the object to
    allow updating nested objects. When traversing a nested Panel
    the last object that supports rendering strings is updated, e.g.
    in a layout of `Column(Markdown(...), Image(...))` the Markdown
    pane is updated.

    Parameters
    ----------
    token: str
        The token to stream to the text pane.
    replace: bool (default=False)
        Whether to replace the existing text.
    """
    target = _find_stream_target(obj, object_panel=object_panel, attr="object")
    if target is None:
        raise ValueError(f"Could not find a text-compatible object to stream to in {obj!r}")
    target_panel, attr, current = target
    contents = token if replace else str(current) + token
    setattr(target_panel, attr, contents)
    return target_panel


def get_obj_label(obj):
    """
    Get the label for the object; defaults to specified object name;
    if unspecified, defaults to the type name.
    """
    if hasattr(obj, "label"):
        label = obj.label
    elif hasattr(obj, "name"):
        label = obj.name
    else:
        label = ""
    type_name = type(obj).__name__
    # If the name is just type + ID, simply use type
    # e.g. Column10241 -> Column
    if label.startswith(type_name) or not label:
        label = type_name
    return label


def serialize_recursively(
    obj: t.Any,
    prefix_with_viewable_label: bool = True,
    prefix_with_container_label: bool = True,
) -> str:
    """
    Recursively serialize the object to a string.
    """
    # byte-like objects are iterable, but must reach the placeholder below
    if isinstance(obj, Iterable) and not isinstance(obj, (str, bytes, bytearray, BytesIO)):
        content = tuple(
            serialize_recursively(
                o,
                prefix_with_viewable_label=prefix_with_viewable_label,
                prefix_with_container_label=prefix_with_container_label,
            )
            for o in obj
        )
        if prefix_with_container_label:
            if len(content) == 1:
                return f"{get_obj_label(obj)}({content[0]})"
            else:
                indented_content = indent(",\n".join(content), prefix=" " * 4)
                # outputs like:
                # Row(
                #   1,
                #   "str",
                # )
                return f"{get_obj_label(obj)}(\n{indented_content}\n)"
        else:
            # outputs like:
            # (1, "str")
            return f"({', '.join(content)})"

    string = obj
    if hasattr(obj, "value"):
        string = obj.value
    elif hasattr(obj, "object"):
        string = obj.object

    if hasattr(string, "decode") or isinstance(string, BytesIO):
        param.main.param.warning(
            f"Serializing byte-like objects are not supported yet; "
            f"using the label of the object as a placeholder for {type(obj).__name__}"
        )
        return get_obj_label(obj)

    if prefix_with_viewable_label and isinstance(obj, Viewable):
        label = get_obj_label(obj)
        string = f"{label}={string!r}"

    if not isinstance(string, str):
        string = str(string)

    return string
