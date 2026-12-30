"""
The message module provides a low-level API for rendering chat messages.
"""

from __future__ import annotations

import datetime
import importlib
import typing as t

from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import param

from param.parameterized import instance_descriptor

_batch_queue = getattr(param.parameterized, "_batch_queue", None)

from ..io.resources import CDN_DIST, get_dist_path
from ..io.state import state
from ..layout import Column, Row
from ..pane.base import Pane, ReplacementPane, panel as _panel
from ..pane.image import (
    PDF, FileBase, Image, ImageBase,
)
from ..pane.markup import (
    HTML, DataFrame, HTMLBasePane, Markdown,
)
from ..pane.media import Audio, Video
from ..pane.placeholder import Placeholder
from ..param import ParamFunction, ParamRef
from ..viewable import Children, ServableMixin, Viewable
from ..widgets.base import Widget
from ..widgets.icon import ToggleIcon
from ..widgets.input import TextAreaInput, TextInput
from .icon import ChatCopyIcon, ChatReactionIcons
from .input import ChatAreaInput
from .utils import (
    avatar_lookup, build_avatar_pane, serialize_recursively, stream_to,
)

Avatar = t.Union[str, BytesIO, bytes, ImageBase]
AvatarDict = dict[str, Avatar]

if t.TYPE_CHECKING:
    from collections.abc import Callable

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

    class MessageParams(t.TypedDict, total=False):
        avatar: Avatar
        user: str
        object: t.Any
        value: t.Any

USER_LOGO = "🧑"
ASSISTANT_LOGO = "🤖"
SYSTEM_LOGO = "⚙️"
ERROR_LOGO = "❌"
HELP_LOGO = "❓"
INPUT_LOGO = "❗"
GPT_3_LOGO = "{dist_path}assets/logo/gpt-3.svg"
GPT_4_LOGO = "{dist_path}assets/logo/gpt-4.svg"
WOLFRAM_LOGO = "{dist_path}assets/logo/wolfram.svg"
LUMEN_LOGO = "{dist_path}assets/logo/lumen.svg"
HOLOVIEWS_LOGO = "{dist_path}assets/logo/holoviews.svg"
HVPLOT_LOGO = "{dist_path}assets/logo/hvplot.svg"
PANEL_LOGO = "{dist_path}images/icon-vector.svg"

DEFAULT_AVATARS = {
    # User
    "client": USER_LOGO,
    "customer": USER_LOGO,
    "employee": USER_LOGO,
    "human": USER_LOGO,
    "person": USER_LOGO,
    "user": USER_LOGO,
    # Assistant
    "agent": ASSISTANT_LOGO,
    "ai": ASSISTANT_LOGO,
    "assistant": ASSISTANT_LOGO,
    "bot": ASSISTANT_LOGO,
    "chatbot": ASSISTANT_LOGO,
    "machine": ASSISTANT_LOGO,
    "robot": ASSISTANT_LOGO,
    # System
    "system": SYSTEM_LOGO,
    "exception": ERROR_LOGO,
    "error": ERROR_LOGO,
    "help": HELP_LOGO,
    "input": INPUT_LOGO,
    # Human
    "adult": "🧑",
    "baby": "👶",
    "boy": "👦",
    "child": "🧒",
    "girl": "👧",
    "man": "👨",
    "woman": "👩",
    # Machine
    "chatgpt": GPT_3_LOGO,
    "gpt3": GPT_3_LOGO,
    "gpt4": GPT_4_LOGO,
    "dalle": GPT_4_LOGO,
    "openai": GPT_4_LOGO,
    "huggingface": "🤗",
    "calculator": "🧮",
    "langchain": "🦜",
    "retriever": "📄",
    "tool": "🛠️",
    "translator": "🌐",
    "wolfram": WOLFRAM_LOGO,
    "wolfram alpha": WOLFRAM_LOGO,
    # Llama
    "llama": "🦙",
    "llama2": "🐪",
    # Plotting
    "plot": "📊",
    "lumen": LUMEN_LOGO,
    "holoviews": HOLOVIEWS_LOGO,
    "hvplot": HVPLOT_LOGO,
    "panel": PANEL_LOGO,
}


def _read_csv(contents: bytes) -> t.Any:
    """
    Reads CSV contents with the first available DataFrame library,
    returning None if none is installed.
    """
    for module in ('pandas', 'polars', 'pyarrow.csv'):
        try:
            lib = importlib.import_module(module)
        except ImportError:
            continue
        with BytesIO(contents) as buf:
            return lib.read_csv(buf)
    return None


def _render_text(value: t.Any) -> Viewable | None:
    if isinstance(value, str):
        return Markdown(value, hard_line_break=True)
    return None


@dataclass
class _FileInputMessage:
    """
    A dataclass to hold the contents of a file input message.

    Parameters
    ----------
    contents : bytes
        The contents of the file.
    file_name : str
        The name of the file.
    mime_type : str
        The mime type of the file.
    """

    contents: bytes
    file_name: str
    mime_type: str


@dataclass
class _MessageParts:
    parts: list[t.Any]


def _get_batch_events(obj):
    if _batch_queue is not None:
        queue = _batch_queue(obj)
        return None if queue is None else queue.events
    if getattr(obj.param, "_BATCH_WATCH", False):
        return obj.param._events
    return None


class _Timestamp(param.Date):

    def _set_normalized(self, obj, val, old=None):
        # Ensure Param sees a change even when instants fall in the same microsecond.
        obj._param__private.values[self.name] = None if old is None or old == val else old
        with param.parameterized._syncing(obj, (self.name,)):
            super().__set__(obj, val)

    @instance_descriptor
    def __set__(self, obj, val):
        if obj is None:
            super().__set__(obj, val)
            return
        if val is None:
            val = obj._default_timestamp(obj.timestamp_tz)
            obj._timestamp_reset_value = val
            super().__set__(obj, val)
            if _get_batch_events(obj) is None:
                obj._timestamp_reset_value = None
            return
        obj._timestamp_reset_value = None
        if not obj._param__private.initialized:
            super().__set__(obj, val)
            return
        already_batched = _get_batch_events(obj) is not None
        prev = obj._param__private.values.get(self.name, self.default)
        obj._timestamp_needs_reset = False
        with param.parameterized.batch_call_watchers(obj):
            super().__set__(obj, val)
            if obj._timestamp_needs_reset:
                obj._timestamp_needs_reset = False
                reset_val = obj._default_timestamp(obj.timestamp_tz)
                obj._timestamp_reset_value = reset_val
                self._set_normalized(obj, reset_val, old=prev)
        if not already_batched:
            obj._timestamp_reset_value = None

    def _post_setter(self, obj, val):
        if obj is not None and val is None:
            if not obj._param__private.initialized:
                obj._param__private.values[self.name] = obj._default_timestamp(obj.timestamp_tz)
            else:
                obj._timestamp_needs_reset = True
        super()._post_setter(obj, val)


class _TimestampTz(param.String):

    @instance_descriptor
    def __set__(self, obj, val):
        super().__set__(obj, val)
        if obj is None:
            return
        reset_val = getattr(obj, "_timestamp_reset_value", None)
        if reset_val is None:
            return
        events = _get_batch_events(obj)
        if events is None:
            return
        ts_events = [e for e in events if e.name == "timestamp"]
        if not any(e.new is reset_val for e in ts_events):
            return
        prev = ts_events[0].old
        new_ts = obj._default_timestamp(obj.timestamp_tz)
        obj._timestamp_reset_value = new_ts
        obj.param["timestamp"]._set_normalized(obj, new_ts, old=prev)


class ChatMessage(Pane):
    """
    Renders another component as a chat message with an associated user
    and avatar with support for various content types.

    This widget provides a structured view of chat messages, including features like:

    - Displaying user avatars, which can be text, emoji, or images.
    - Showing the user's name.
    - Displaying the message timestamp in a customizable format.
    - Associating reactions with messages and mapping them to icons.
    - Rendering various content types including text, images, audio, video, and more.

    Reference: https://panel.holoviz.org/reference/chat/ChatMessage.html

    :Example:

    >>> ChatMessage(object="Hello world!", user="New User", avatar="😊")
    """

    avatar = param.ClassSelector(default="", class_=(str, BytesIO, bytes, ImageBase), doc="""
        The avatar to use for the user. Can be a single character
        text, an emoji, or anything supported by `pn.pane.Image`. If
        not set, checks if the user is available in the
        default_avatars mapping; else uses the first character of the
        name.""")

    avatar_lookup = param.Callable(default=None, doc="""
        A function that can lookup an `avatar` from a user name. The
        function signature should be `(user: str) -> Avatar`. If this
        is set, `default_avatars` is disregarded.""")

    css_classes = param.List(default=["chat-message"],doc="""
        The CSS classes to apply to the widget.""")

    default_avatars = param.Dict(default=DEFAULT_AVATARS, doc="""
        A default mapping of user names to their corresponding avatars
        to use when the user is specified but the avatar is. You can
        modify, but not replace the dictionary.""")

    edited = param.Event(doc="""
        An event that is triggered when the message is edited.""")

    footer_objects = Children(default=[], doc="""
        A list of objects to display in the column of the footer of the message.""")

    header_objects = Children(default=[], doc="""
        A list of objects to display in the row of the header of the message.""")

    max_width = param.Integer(default=1200, bounds=(0, None), allow_None=True)

    object = param.Parameter(allow_refs=False, doc="""
        The message contents. Can be any Python object that panel can display.""")

    reactions = param.List(item_type=str, doc="""
        Reactions to associate with the message.""")

    reaction_icons = param.ClassSelector(class_=ChatReactionIcons, doc="""
        A mapping of reactions to their reaction icons; if not provided
        defaults to `{"favorite": "heart"}`.""", allow_refs=False)

    timestamp = _Timestamp(doc="""
        Timestamp of the message. Defaults to the creation time.""")

    timestamp_format = param.String(default="%H:%M", doc="The timestamp format.")

    timestamp_tz = _TimestampTz(default=None, doc="""
        The timezone to used for the creation timestamp; only applicable
        if timestamp is not set. If None, tries to use pn.state.browser_info.timezone,
        else, the default tz of datetime.datetime.now(); see `zoneinfo.available_timezones()`
        for a list of valid timezones.
    """)

    show_avatar = param.Boolean(default=True, doc="""
         Whether to display the avatar of the user.""")

    show_edit_icon = param.Boolean(default=True, doc="""
        Whether to display the edit icon.""")

    show_user = param.Boolean(default=True, doc="""
        Whether to display the name of the user.""")

    show_timestamp = param.Boolean(default=True, doc="""
        Whether to display the timestamp of the message.""")

    show_reaction_icons = param.Boolean(default=True, doc="""
        Whether to display the reaction icons.""")

    show_copy_icon = param.Boolean(default=True, doc="""
        Whether to display the copy icon.""")

    show_activity_dot = param.Boolean(default=False, doc="""
        Whether to show the activity dot.""")

    renderers = param.HookList(doc="""
        A callable or list of callables that accept the object and return a
        Panel object to render the object. If a list is provided, will
        attempt to use the first renderer that does not raise an
        exception. If None, will attempt to infer the renderer
        from the object."""
    )

    user: str = param.Parameter(default="User", doc="""
        Name of the user who sent the message.""")  # type: ignore[assignment, ty:invalid-assignment]

    _stylesheets: t.ClassVar[list[str]] = [f"{CDN_DIST}css/chat_message.css"]

    # Declares whether Pane supports updates to the Bokeh model
    _updates: t.ClassVar[bool] = True

    @staticmethod
    def _default_timestamp(tz: str | None = None) -> datetime.datetime:
        tzinfo = None
        if tz is not None:
            tzinfo = ZoneInfo(tz)
        elif state.browser_info and state.browser_info.timezone:
            tzinfo = ZoneInfo(state.browser_info.timezone)
        return datetime.datetime.now(tz=tzinfo)

    def __init__(self, object=None, **params):
        self._exit_stack = ExitStack()
        self._timestamp_reset_value: datetime.datetime | None = None
        if params.get("timestamp") is None:
            params["timestamp"] = self._default_timestamp(params.get("timestamp_tz"))
        elif "timestamp_tz" in params:
            ts = params.pop("timestamp")
            params["timestamp"] = ts

        reaction_icons = params.get("reaction_icons", {"favorite": "heart"})
        if isinstance(reaction_icons, dict):
            params["reaction_icons"] = ChatReactionIcons(options=reaction_icons, default_layout=Row, sizing_mode=None)
        self._internal = True
        super().__init__(object=object, **params)
        self._timestamp_reset_value = None
        self.param.watch(self._clear_timestamp_reset, "timestamp")
        if isinstance(object, _MessageParts):
            # The final message must own the streams opened by the file renderers.
            self.object = Column(*(
                self._create_panel(part) if isinstance(part, _FileInputMessage) else part
                for part in object.parts
            ))
        self.edit_icon = ToggleIcon(
            icon="edit", active_icon="x", width=15, height=15,
            stylesheets=self._stylesheets + self.param.stylesheets.rx(), css_classes=["edit-icon"],
        )
        self.chat_copy_icon = ChatCopyIcon(
            visible=False, width=15, height=15, css_classes=["edit-icon"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )
        if not self.avatar:
            self._update_avatar()
        self._build_layout()

    def _clear_timestamp_reset(self, event):
        self._timestamp_reset_value = None

    def _build_layout(self):
        self._left_col = left_col = Column(
            self._render_avatar(),
            max_width=60,
            height=100,
            css_classes=["left"],
            visible=self.param.show_avatar,
            sizing_mode=None,
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )
        self.param.watch(self._update_avatar_pane, "avatar")

        self._object_panel = self._create_panel(self.object)
        self._placeholder = Placeholder(
            object=self._object_panel,
            css_classes=["placeholder"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
            sizing_mode=None,
        )
        self._edit_area = ChatAreaInput(
            css_classes=["edit-area"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx()
        )

        self._update_chat_copy_icon()
        self._update_edit_widgets()
        self._center_row = Row(
            self._placeholder,
            css_classes=["center"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
            sizing_mode=None
        )
        self.param.watch(self._update_object_pane, "object")
        self.param.watch(self._update_chat_copy_icon, "show_copy_icon")
        self.param.watch(self._update_edit_widgets, "show_edit_icon")
        self.param.watch(self._update_reaction_icons, "reaction_icons")
        self.edit_icon.param.watch(self._toggle_edit, "value")
        self._edit_area.param.watch(self._submit_edit, "enter_pressed")

        self._user_html = HTML(
            self.param.user, height=20,
            css_classes=["name"],
            visible=self.param.show_user,
            sizing_mode=None,
        )

        self._activity_dot = HTML(
            "●",
            css_classes=["activity-dot"],
            margin=(5, 0),
            sizing_mode=None,
            visible=self.param.show_activity_dot,
        )

        meta_row = Row(
            self._user_html,
            self._activity_dot,
            css_classes=["meta"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )

        header_col = Column(
            objects=self.param.header_objects.rx(),
            sizing_mode="stretch_width",
            css_classes=["header"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )

        footer_col = Column(
            objects=self.param.footer_objects.rx(),
            sizing_mode="stretch_width",
            css_classes=["footer"],
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )

        self._timestamp_html = HTML(
            self.param.timestamp.rx().rx.pipe(
                lambda ts, fmt: "" if ts is None else ts.strftime(fmt),
                self.param.timestamp_format,
            ),
            css_classes=["timestamp"],
            visible=self.param.show_timestamp,
        )

        self._icons_row = Row(
            self.edit_icon,
            self.chat_copy_icon,
            self._render_reaction_icons(),
            css_classes=["icons"],
            sizing_mode="stretch_width",
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )

        self._right_col = right_col = Column(
            meta_row,
            header_col,
            self._center_row,
            footer_col,
            self._icons_row,
            self._timestamp_html,
            css_classes=["right"],
            sizing_mode=None,
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
        )
        viewable_params = {
            p: self.param[p] for p in self.param if p in Viewable.param
            if p in Viewable.param and p != 'name'
        }
        viewable_params['stylesheets'] = self._stylesheets + self.param.stylesheets.rx()
        self._composite = Row(left_col, right_col, **viewable_params)

    def __str__(self) -> str:
        """
        Serialize the message object to a string.
        """
        return str(self.serialize())

    @property
    def _synced_params(self) -> list[str]:
        return []

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = self._composite._get_model(doc, root, parent, comm)
        if not comm:
            # If not in a notebook environment we potentially need to
            # replace path to avatar with server URL
            avatar = model.children[0].children[0]
            avatar.text = avatar.text.replace(CDN_DIST, get_dist_path())
        ref = (root or model).ref['id']
        self._models[ref] = (model, parent)
        return model

    def _select_renderer(
        self,
        contents: t.Any,
        mime_type: str,
    ) -> tuple[t.Any, type[Pane] | Callable[..., Pane | ServableMixin | Viewable | None]]:
        """
        Determine the renderer to use based on the mime type.
        """
        renderer: type[Pane] | Callable[..., Pane | ServableMixin | Viewable | None] = _panel
        if mime_type == "application/pdf":
            contents = self._exit_stack.enter_context(BytesIO(contents))
            renderer = partial(PDF, embed=True)
        elif mime_type.startswith("audio/"):
            file = self._exit_stack.enter_context(
                NamedTemporaryFile(suffix=".mp3", delete=False)
            )
            file.write(contents)
            file.seek(0)
            contents = file.name
            renderer = Audio
        elif mime_type.startswith("video/"):
            contents = self._exit_stack.enter_context(BytesIO(contents))
            renderer = Video
        elif mime_type.startswith("image/"):
            contents = self._exit_stack.enter_context(BytesIO(contents))
            renderer = Image
        elif mime_type.endswith("/csv") and (frame := _read_csv(contents)) is not None:
            contents, renderer = frame, DataFrame
        elif mime_type.startswith("text"):
            if isinstance(contents, bytes):
                contents = contents.decode("utf-8")
            renderer = _render_text
        return contents, renderer

    @staticmethod
    def _is_text_pane(obj: t.Any) -> bool:
        return isinstance(obj, HTMLBasePane) and not isinstance(obj, FileBase)

    def _editable_text(self) -> str | None:
        object_panel = self._object_panel
        if self._is_text_pane(object_panel) and isinstance(object_panel.object, str):
            return object_panel.object
        if isinstance(object_panel, (TextInput, TextAreaInput)):
            return object_panel.value
        return None

    def _include_styles(self, obj):
        obj = _panel(obj)
        for o in obj.select():
            params = {
                "stylesheets": [
                    stylesheet for stylesheet in self._stylesheets + self.stylesheets
                    if stylesheet not in o.stylesheets
                ] + o.stylesheets
            }
            is_markup = self._is_text_pane(o)
            if is_markup:
                params["sizing_mode"] = None
                if not o.css_classes and len(str(o.object)) > 0:  # only show a background if there is content
                    params["css_classes"] = [
                        *(css for css in o.css_classes if css != "message"), "message"
                    ]
            o.param.update(**params)

    def _set_params(self, obj, **params):
        """
        Set the sizing mode and height of the object.
        """
        self._include_styles(obj)
        if not isinstance(obj, (FileBase, HTMLBasePane)):
            if obj.sizing_mode is None and not obj.width:
                params['sizing_mode'] = "stretch_width"
            if obj.height is None and not isinstance(obj, (ParamFunction, ParamRef)):
                params['height'] = 500
        obj.param.update(params)

    @staticmethod
    def _is_widget_renderer(renderer):
        return isinstance(renderer, type) and issubclass(renderer, Widget)

    def _create_panel(self, value, old=None):
        """
        Create a panel object from the value.
        """
        if isinstance(value, Viewable):
            self._internal = False
            self._include_styles(value)
            return value

        renderer = None
        renderers = self.renderers.copy()
        if isinstance(value, _FileInputMessage):
            # A caption's text renderer must not claim an audio file's temporary path.
            renderers = [r for r in renderers if r is not _render_text]
            contents = value.contents
            mime_type = value.mime_type
            value, renderer = self._select_renderer(contents, mime_type)
        elif isinstance(value, (bytes, bytearray)):
            try:
                import magic

                mime_type = magic.from_buffer(value, mime=True)
                value, renderer = self._select_renderer(value, mime_type)
            except Exception:
                pass

        if renderer is not None:
            renderers.append(renderer)
        reuse_markdown = isinstance(old, Markdown) and isinstance(value, str)
        for renderer in renderers:
            if renderer is _render_text and reuse_markdown:
                break
            try:
                if self._is_widget_renderer(renderer):
                    object_panel = renderer(value=value)
                else:
                    object_panel = renderer(value)
                if isinstance(object_panel, Viewable):
                    break
            except Exception:
                pass
        else:
            renderer = None

        if reuse_markdown and renderer in (None, _render_text):
            self._set_params(old, enable_streaming=True, object=value)
            return old
        if renderer is None:
            object_panel = _panel(value)
            if isinstance(object_panel, Markdown) and not object_panel.hard_line_break:
                object_panel.hard_line_break = True

        self._set_params(object_panel)
        if type(old) is type(object_panel) and self._internal:
            ReplacementPane._recursive_update(old, object_panel)
            return object_panel

        self._internal = True
        return object_panel

    def _render_avatar(self) -> Viewable:
        """
        Render the avatar pane as some HTML text or Image pane.
        """
        avatar = self.avatar
        if not avatar and self.user:
            avatar = self.user[0]

        avatar_pane = build_avatar_pane(
            avatar, css_classes=["avatar"], height=35, width=35
        )
        return avatar_pane

    def _update_avatar_pane(self, event=None):
        new_avatar = self._render_avatar()
        old_type = type(self._left_col[0])
        new_type = type(new_avatar)
        if isinstance(event.old, (HTML, ImageBase)) or new_type is not old_type:
            self._left_col[:] = [new_avatar]
        else:
            params = {p: getattr(new_avatar, p) for p in new_avatar.param}
            del params['name']
            self._left_col[0].param.update(**params)

    def _render_reaction_icons(self):
        reaction_icons = self.reaction_icons
        reaction_icons.param.update(
            width=15,
            height=15,
            value=self.param.reactions,
            stylesheets=self._stylesheets + self.param.stylesheets.rx(),
            visible=self.param.show_reaction_icons
        )
        reaction_icons.link(self, value="reactions", bidirectional=True)
        return reaction_icons

    def _update_reaction_icons(self, _):
        self._icons_row[-1] = self._render_reaction_icons()

    def _update(self, ref: str, model: "Model") -> None:
        """
        Internals will be updated inplace.
        """

    def _update_object_pane(self, event=None):
        old = self._object_panel
        self._object_panel = new = self._create_panel(self.object, old=old)
        if old is not new:
            self._placeholder.update(new)
        self._update_chat_copy_icon()
        self._update_edit_widgets()

    @param.depends("avatar_lookup", "user", watch=True)
    def _update_avatar(self):
        """
        Update the avatar based on the user name.

        We do not use on_init here because if avatar is set,
        we don't want to override the provided avatar.

        However, if the user is updated, we want to update the avatar.
        """
        if self.avatar_lookup:
            self.avatar = self.avatar_lookup(self.user)
        else:
            self.avatar = avatar_lookup(
                self.user,
                self.avatar,
                self.default_avatars,
                DEFAULT_AVATARS,
            )

    def _update_chat_copy_icon(self, event=None):
        object_panel = self._object_panel
        if isinstance(object_panel, HTMLBasePane):
            object_panel = object_panel.object
        elif isinstance(object_panel, Widget):
            object_panel = object_panel.value
        if isinstance(object_panel, str) and self.show_copy_icon:
            self.chat_copy_icon.value = object_panel
            self.chat_copy_icon.visible = True
        else:
            self.chat_copy_icon.value = ""
            self.chat_copy_icon.visible = False

    def _update_edit_widgets(self, event=None):
        editable = self._editable_text() is not None and self.show_edit_icon
        self.edit_icon.visible = editable
        if not editable and self.edit_icon.value:
            self.edit_icon.value = False

    def _toggle_edit(self, event):
        if event.new:
            text = self._editable_text()
            if text is None:
                self.edit_icon.value = False
                return
            with param.discard_events(self):
                self._edit_area.value = text
            self._placeholder.update(object=self._edit_area)
        else:
            self._placeholder.update(object=self._object_panel)

    def _submit_edit(self, event):
        if self._editable_text() is None:
            self.edit_icon.value = False
            return
        if self._is_text_pane(self.object):
            self.object.object = self._edit_area.value
            self.param.trigger("object")
        elif isinstance(self.object, Widget):
            self.object.value = self._edit_area.value
            self.param.trigger("object")
        else:
            if _render_text not in self.renderers:
                self.renderers = [*self.renderers, _render_text]
            if self.object == self._edit_area.value:
                self.param.trigger("object")
            else:
                self.object = self._edit_area.value
        self.edit_icon.value = False
        self.edited = True

    def _cleanup(self, root=None) -> None:
        """
        Cleanup the exit stack.
        """
        self._composite._cleanup(root)
        return super()._cleanup(root)

    def stream(self, token: str, replace: bool = False):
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
        stream_to(obj=self.object, token=token, replace=replace, object_panel=self)

    def update(
        self,
        value: MessageParams | ChatMessage | t.Any,
        user: str | None = None,
        avatar: str | bytes | BytesIO | None = None,
    ):
        """
        Updates the message with a new value, user and avatar.

        Parameters
        ----------
        value : ChatMessage | dict | Any
            The message contents to send.
        user : str | None
            The user to send as; overrides the message message's user if provided.
        avatar : str | bytes | BytesIO | None
            The avatar to use; overrides the message message's avatar if provided.
        """
        updates: MessageParams = {}
        if isinstance(value, dict):
            updates.update(value)  # type: ignore
            if user:
                updates["user"] = user
            if avatar:
                updates["avatar"] = avatar
            if "value" in updates and "object" in updates:
                raise ValueError(
                    "Cannot set both 'value' and 'object' in the update dict."
                )
            updates["object"] = updates.pop("value", updates.get("object"))
        elif isinstance(value, ChatMessage):
            if user is not None or avatar is not None:
                raise ValueError(
                    "Cannot set user or avatar when explicitly sending "
                    "a ChatMessage. Set them directly on the ChatMessage."
                )
            updates = t.cast("MessageParams", value.param.values())
        else:
            updates["object"] = value
        self.param.update(**updates)

    def select(
        self, selector: type | Callable[[Viewable], bool] | None = None
    ) -> list[Viewable]:
        return super().select(selector) + self._composite.select(selector)

    def serialize(
        self,
        prefix_with_viewable_label: bool = True,
        prefix_with_container_label: bool = True
    ) -> str:
        """
        Format the object to a string.

        Parameters
        ----------
        prefix_with_viewable_label : bool
            Whether to include the name of the Viewable, or type
            of the viewable if no name is specified.
        prefix_with_container_label : bool
            Whether to include the name of the container, or type
            of the container if no name is specified.

        Returns
        -------
        str
            The serialized string.
        """
        # An upload holds raw bytes, so serialize the pane rendered from them
        obj = self._object_panel if isinstance(self.object, _FileInputMessage) else self.object
        return serialize_recursively(
            obj,
            prefix_with_viewable_label=prefix_with_viewable_label,
            prefix_with_container_label=prefix_with_container_label,
        )

    def __repr__(self, depth: int = 0) -> str:
        return f"ChatMessage(object={self.object!r}, user={self.user!r}, reactions={self.reactions!r})"
