import datetime
import os
import pathlib

from io import BytesIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import param
import pytest

from panel import Param, bind
from panel.chat.feed import ChatFeed
from panel.chat.icon import ChatReactionIcons
from panel.chat.message import ChatMessage, _FileInputMessage, _render_text
from panel.layout import Column, Row
from panel.pane.image import (
    PDF, PNG, SVG, Image,
)
from panel.pane.markup import (
    HTML, DataFrame, Markdown, Str,
)
from panel.pane.media import Audio, Video
from panel.tests.util import mpl_available, mpl_figure
from panel.widgets.button import Button
from panel.widgets.input import (
    FileInput, IntInput, TextAreaInput, TextInput,
)
from panel.widgets.select import Select

ASSETS = pathlib.Path(__file__).parent.parent / 'pane' / 'assets'

PNG_FILE = 'https://assets.holoviz.org/panel/samples/png_sample.png'
SVG_FILE = 'https://assets.holoviz.org/panel/samples/svg_sample.svg'

class TestChatMessage:
    def test_layout(self):
        message = ChatMessage(object="ABC", header_objects=["Header Test", "Header 2"], footer_objects=["Footer Test", "Footer 2"])
        columns = message._composite.objects
        assert len(columns) == 2

        avatar_pane = columns[0][0]
        assert isinstance(avatar_pane, HTML)
        assert avatar_pane.object == "🧑"

        meta_row = columns[1][0]
        user_pane = meta_row[0]
        assert isinstance(user_pane, HTML)
        assert user_pane.object == "User"

        header_row = columns[1][1]
        assert isinstance(header_row[0], Markdown)
        assert header_row[0].object == "Header Test"
        assert isinstance(header_row[1], Markdown)
        assert header_row[1].object == "Header 2"

        center_row = columns[1][2]
        assert isinstance(center_row, Row)

        object_pane = center_row[0]
        assert isinstance(object_pane.object, Markdown)
        assert object_pane.object.object == "ABC"

        icons = columns[1][4][2]
        assert isinstance(icons, ChatReactionIcons)

        footer_col = columns[1][3]
        assert isinstance(footer_col, Column)

        assert isinstance(footer_col[0], Markdown)
        assert footer_col[0].object == "Footer Test"
        assert isinstance(footer_col[1], Markdown)
        assert footer_col[1].object == "Footer 2"

        timestamp_pane = columns[1][5][0]
        assert isinstance(timestamp_pane, HTML)

    def test_reactions_dynamic(self):
        message = ChatMessage("hi", reactions=["favorite"])
        assert message.reaction_icons.value == ["favorite"]

        message.reactions = ["thumbs-up"]
        assert message.reaction_icons.value == ["thumbs-up"]

    def test_reaction_icons_dynamic(self):
        message = ChatMessage("hi", reaction_icons={"favorite": "heart"})
        assert message.reaction_icons.options == {"favorite": "heart"}

        message.reaction_icons = ChatReactionIcons(options={"like": "thumb-up"})
        assert message._icons_row[-1] == message.reaction_icons

        message.reaction_icons = ChatReactionIcons(options={})

        message = ChatMessage("hi", reaction_icons={})

    def test_reactions_link(self):
        # on init
        message = ChatMessage(reactions=["favorite"])
        assert message.reaction_icons.value == ["favorite"]

        # on change in message
        message.reactions = []
        assert message.reaction_icons.value == []

        # on change in reaction_icons
        message.reactions = ["favorite"]
        assert message.reaction_icons.value == ["favorite"]

    def test_reaction_icons_input_dict(self):
        message = ChatMessage(reaction_icons={"favorite": "heart"})
        assert isinstance(message.reaction_icons, ChatReactionIcons)
        assert message.reaction_icons.options == {"favorite": "heart"}

    def test_update_avatar(self):
        message = ChatMessage(avatar="A")
        columns = message._composite.objects
        avatar_pane = columns[0][0]
        assert isinstance(avatar_pane, HTML)
        assert avatar_pane.object == "A"

        message.avatar = "B"
        avatar_pane = columns[0][0]
        assert avatar_pane.object == "B"

        message.avatar = "❤️"
        avatar_pane = columns[0][0]
        assert avatar_pane.object == "❤️"

        message.avatar = "https://assets.holoviz.org/panel/samples/jpg_sample.jpg"
        avatar_pane = columns[0][0]
        assert isinstance(avatar_pane, Image)
        assert (
            avatar_pane.object
            == "https://assets.holoviz.org/panel/samples/jpg_sample.jpg"
        )

        message.show_avatar = False
        avatar_layout = columns[0]
        assert not avatar_layout.visible

        message.avatar = SVG(
            "https://tabler.io/icons/static/tabler-icons/icons/user.svg"
        )
        avatar_pane = columns[0][0]
        assert isinstance(avatar_pane, SVG)

    def test_update_user(self):
        message = ChatMessage(user="Andrew")
        columns = message._composite.objects
        user_pane = columns[1][0][0]
        assert isinstance(user_pane, HTML)
        assert user_pane.object == "Andrew"

        message.user = "August"
        user_pane = columns[1][0][0]
        assert user_pane.object == "August"

        message.show_user = False
        user_pane = columns[1][0][0]
        assert not user_pane.visible

    def test_update_object(self):
        message = ChatMessage(object="Test")
        columns = message._composite.objects
        object_pane = columns[1][2][0].object
        assert isinstance(object_pane, Markdown)
        assert object_pane.object == "Test"

        message.object = TextInput(value="Also testing...")
        object_pane = columns[1][2][0].object
        assert isinstance(object_pane, TextInput)
        assert object_pane.value == "Also testing..."

        message.object = _FileInputMessage(
            contents=b"I am a file", file_name="test.txt", mime_type="text/plain"
        )
        object_pane = columns[1][2][0].object
        assert isinstance(object_pane, Markdown)
        assert object_pane.object == "I am a file"

    def test_update_timestamp(self):
        # A second `now()` can straddle a minute change.
        message = ChatMessage()
        columns = message._composite.objects
        timestamp_pane = columns[1][5][0]
        assert isinstance(timestamp_pane, HTML)
        assert timestamp_pane.object == message.timestamp.strftime("%H:%M")
        assert message.timestamp.timestamp() == pytest.approx(
            datetime.datetime.now().timestamp(), abs=10
        )

        message = ChatMessage(timestamp_tz="UTC")
        columns = message._composite.objects
        timestamp_pane = columns[1][5][0]
        assert isinstance(timestamp_pane, HTML)
        assert timestamp_pane.object == message.timestamp.strftime("%H:%M")
        assert message.timestamp.tzinfo == ZoneInfo("UTC")
        assert message.timestamp.timestamp() == pytest.approx(
            datetime.datetime.now(datetime.timezone.utc).timestamp(), abs=10
        )

        message = ChatMessage(timestamp_tz="US/Pacific")
        columns = message._composite.objects
        timestamp_pane = columns[1][5][0]
        assert isinstance(timestamp_pane, HTML)
        assert timestamp_pane.object == message.timestamp.strftime("%H:%M")
        assert message.timestamp.tzinfo == ZoneInfo("US/Pacific")
        assert message.timestamp.timestamp() == pytest.approx(
            datetime.datetime.now(tz=ZoneInfo("US/Pacific")).timestamp(), abs=10
        )

        special_dt = datetime.datetime(2023, 6, 24, 15)
        message.timestamp = special_dt
        timestamp_pane = columns[1][5][0]
        dt_str = special_dt.strftime("%H:%M")
        assert timestamp_pane.object == dt_str

        mm_dd_yyyy = "%b %d, %Y"
        message.timestamp_format = mm_dd_yyyy
        timestamp_pane = columns[1][5][0]
        dt_str = special_dt.strftime(mm_dd_yyyy)
        assert timestamp_pane.object == dt_str

        message.show_timestamp = False
        timestamp_pane = columns[1][5][0]
        assert not timestamp_pane.visible

    def test_does_not_turn_widget_into_str(self):
        button = Button()
        message = ChatMessage(object=button)
        assert message.object == button

    def test_include_stylesheets_inplace_on_layouts(self):
        message = ChatMessage(
            Row(Markdown("Hello", css_classes=["message"]), stylesheets=["row.css"]),
            stylesheets=["chat.css"]
        )
        assert message.stylesheets == ["chat.css"]
        assert message.object.stylesheets == message._stylesheets + ["chat.css", "row.css"]

        # # nested
        message = ChatMessage(
            Row(
                Row(Markdown("Hello", css_classes=["message"]), stylesheets=["row2.css"]),
                stylesheets=["row.css"]
            ),
            stylesheets=["chat.css"]
        )
        assert message.object.stylesheets == ChatMessage._stylesheets + ["chat.css", "row.css"]
        assert message.object.objects[0].stylesheets == ChatMessage._stylesheets + ["chat.css", "row2.css"]

    def test_include_message_css_class_inplace(self):
        # markdown
        message = ChatMessage(object=Markdown("hello"))
        assert message.object.css_classes == ["message"]

        # custom css class; no message appended
        message = ChatMessage(object=Markdown("hello", css_classes=["custom"]))
        assert message.object.css_classes == ["custom"]

        # nested in layout; message appended
        message = ChatMessage(object=Row(Markdown("hello")))
        assert message.object.objects[0].css_classes == ["message"]

        # nested in layout as a string; message appended
        message = ChatMessage(object=Row("hello"))
        assert message.object.objects[0].css_classes == ["message"]

        # nested in layout with custom css; no message appended
        message = ChatMessage(object=Row(Markdown("hello", css_classes=["custom"])))
        assert message.object.objects[0].css_classes == ["custom"]

    @mpl_available
    async def test_can_display_any_python_object_that_panel_can_display(self):
        # For example matplotlib figures
        ChatMessage(object=mpl_figure())

        # For example async functions
        async def async_func():
            return "hello"

        ChatMessage(object=async_func)

        # For example async generators
        async def async_generator():
            yield "hello"
            yield "world"

        ChatMessage(object=async_generator)

    def test_can_use_pn_param_without_raising_exceptions(self):
        message = ChatMessage()
        Param(message)

    def test_bind_reactions(self):
        def callback(reactions):
            message.object = " ".join(reactions)

        message = ChatMessage(object="Hello")
        bind(callback, message.param.reactions, watch=True)
        message.reactions = ["favorite"]
        assert message.object == "favorite"

    def test_show_reaction_icons(self):
        message = ChatMessage()
        assert message.reaction_icons.visible
        message.show_reaction_icons = False
        assert not message.reaction_icons.visible

    def test_default_avatars(self):
        assert isinstance(ChatMessage.default_avatars, dict)
        assert (
            ChatMessage(user="Assistant").avatar == ChatMessage(user="assistant").avatar
        )
        assert ChatMessage(object="Hello", user="NoDefaultUserAvatar").avatar == ""

    def test_default_avatars_depends_on_user(self):
        ChatMessage.default_avatars["test1"] = "1"
        ChatMessage.default_avatars["test2"] = "2"

        message = ChatMessage(object="Hello", user="test1")
        assert message.avatar == "1"

        message.user = "test2"
        assert message.avatar == "2"

    def test_default_avatars_can_be_updated_but_the_original_stays(self):
        assert ChatMessage(user="Assistant").avatar == "🤖"
        ChatMessage.default_avatars["assistant"] = "👨"
        assert ChatMessage(user="Assistant").avatar == "👨"

        assert ChatMessage(user="System").avatar == "⚙️"

    def test_chat_copy_icon(self):
        message = ChatMessage(object="testing")
        assert message.chat_copy_icon.visible
        assert message.chat_copy_icon.value == "testing"

    @pytest.mark.parametrize("widget", [TextInput, TextAreaInput])
    def test_chat_copy_icon_text_widget(self, widget):
        message = ChatMessage(object=widget(value="testing"))
        assert message.chat_copy_icon.visible
        assert message.chat_copy_icon.value == "testing"

    def test_chat_copy_icon_disabled(self):
        message = ChatMessage(object="testing", show_copy_icon=False)
        assert not message.chat_copy_icon.visible
        assert not message.chat_copy_icon.value

    @pytest.mark.parametrize("component", [Column, FileInput])
    def test_chat_copy_icon_not_string(self, component):
        message = ChatMessage(object=component())
        assert not message.chat_copy_icon.visible
        assert not message.chat_copy_icon.value

    def test_serialize_text_prefix_with_viewable_type(self):
        message = ChatMessage(Markdown("string"))
        assert message.serialize() == "Markdown='string'"

    def test_serialize_text_prefix_with_viewable_name(self):
        message = ChatMessage(Markdown("string", name="Important Name"))
        assert message.serialize() == "Important Name='string'"

    def test_serialize_text_prefix_with_viewable_and_container_type(self):
        message = ChatMessage(Column(Markdown("string")))
        assert message.serialize() == "Column(Markdown='string')"

    def test_serialize_text_prefix_with_viewable_and_container_name(self):
        message = ChatMessage(
            Column(Markdown("string", name="Important Name"), name="Test Col")
        )
        assert message.serialize() == "Test Col(Important Name='string')"

    def test_serialize_multiple_objects_in_container(self):
        message = ChatMessage(
            Column(Markdown("markdown"), HTML("html"))
        )
        assert message.serialize() == "Column(\n    Markdown='markdown',\n    HTML='html'\n)"

    def test_serialize_nested_objects_in_container(self):
        message = ChatMessage(
            Row(
                Column(IntInput(label='int val')),
                Column(Markdown("markdown"), HTML("html"))
            )
        )
        assert message.serialize() == "Row(\n    Column(int val=0),\n    Column(\n        Markdown='markdown',\n        HTML='html'\n    )\n)"  # noqa

    def test_serialize_png_url(self):
        message = ChatMessage(PNG(PNG_FILE))
        assert message.serialize() == "PNG='https://assets.holoviz.org/panel/samples/png_sample.png'"

    @pytest.mark.internet
    def test_serialize_svg_embed(self):
        svg = SVG(SVG_FILE, embed=True, alt_text="abc")
        with BytesIO(svg._data(SVG_FILE)) as buf:
            message = ChatMessage(SVG(buf))
        assert message.serialize() == "SVG"

    @pytest.mark.skipif(os.name == 'nt', reason="Wrong Windows path")
    def test_serialize_audio(self):
        message = ChatMessage(Audio(str(ASSETS / 'mp3.mp3')))
        assert message.serialize() == f"Audio='{ASSETS / 'mp3.mp3'}'"

    def test_serialize_dataframe(self):
        message = ChatMessage(DataFrame(pd.DataFrame({'a': [1, 2, 3]})))
        assert message.serialize() == "DataFrame=   a\n0  1\n1  2\n2  3"

    @pytest.mark.parametrize("contents", [b"hi", bytearray(b"hi"), BytesIO(b"hi")])
    def test_serialize_byte_like(self, contents):
        message = ChatMessage(contents)
        assert message.serialize() == type(contents).__name__

    def test_repr(self):
        message = ChatMessage(object="Hello", user="User", avatar="A", reactions=["favorite"])
        assert repr(message) == "ChatMessage(object='Hello', user='User', reactions=['favorite'])"

    def test_repr_dataframe(self):
        message = ChatMessage(pd.DataFrame({'a': [1, 2, 3]}), avatar="D")
        assert repr(message) == "ChatMessage(object=   a\n0  1\n1  2\n2  3, user='User', reactions=[])"

    @pytest.mark.parametrize("pane_type,filename,content", [
        (SVG, "sample.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
        (PDF, "sample.pdf", b"%PDF-1.4\n%%EOF\n"),
        (PNG, "sample.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 24),
        (Image, "sample.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
        (Audio, "sample.mp3", b"ID3"),
        (Video, "sample.mp4", b"\x00\x00\x00\x18ftypmp42"),
    ])
    def test_edit_icon_hidden_for_non_text_panes(self, tmp_path, pane_type, filename, content):
        sample = tmp_path / filename
        sample.write_bytes(content)
        pane = pane_type(str(sample))
        message = ChatMessage(object=pane, show_edit_icon=True)

        assert not message.edit_icon.visible

        edited_events = []
        message.param.watch(lambda e: edited_events.append(e), "edited")

        message.edit_icon.value = True
        assert not message.edit_icon.value
        assert message._placeholder.object is message._object_panel

        message._edit_area.value = "replacement text"
        message._edit_area.param.trigger("enter_pressed")
        assert message.object is pane
        assert pane.object == str(sample)
        assert not edited_events

    def test_edit_icon_hidden_for_dispatched_file_pane(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        message = ChatMessage(object=str(svg_path), show_edit_icon=True)

        assert isinstance(message._object_panel, SVG)
        assert not message.edit_icon.visible

        edited_events = []
        message.param.watch(lambda e: edited_events.append(e), "edited")
        message._edit_area.value = "replacement text"
        message._edit_area.param.trigger("enter_pressed")
        assert message.object == str(svg_path)
        assert isinstance(message._object_panel, SVG)
        assert not edited_events

    @pytest.mark.parametrize("make_obj,get_text", [
        (lambda: "Hello", lambda m: m.object),
        (lambda: Markdown("Hello"), lambda m: m.object.object),
        (lambda: HTML("Hello"), lambda m: m.object.object),
        (lambda: Str("Hello"), lambda m: m.object.object),
        (lambda: TextInput(value="Hello"), lambda m: m.object.value),
        (lambda: TextAreaInput(value="Hello"), lambda m: m.object.value),
    ])
    def test_edit_icon_and_submit_for_text_panes_and_widgets(self, make_obj, get_text):
        message = ChatMessage(object=make_obj(), show_edit_icon=True)
        assert message.edit_icon.visible

        edited_events = []
        message.param.watch(lambda e: edited_events.append(e), "edited")

        message.edit_icon.value = True
        assert message._edit_area.value == "Hello"
        assert message._placeholder.object is message._edit_area

        message._edit_area.value = "Updated"
        message._edit_area.param.trigger("enter_pressed")
        assert get_text(message) == "Updated"
        assert not message.edit_icon.value
        assert message._placeholder.object is message._object_panel
        assert len(edited_events) == 1

    def test_non_text_widget_is_not_editable(self):
        message = ChatMessage(object=Select(options=["a", "b"], value="a"), show_edit_icon=True)
        assert not message.edit_icon.visible

        message.edit_icon.value = True
        assert not message.edit_icon.value
        assert message.object.value == "a"

    @pytest.mark.parametrize("renderers", [[], [_render_text]])
    def test_stream_and_edit_reuse_markdown(self, renderers):
        message = ChatMessage(object="First", renderers=renderers, show_edit_icon=True)
        pane = message._object_panel
        assert isinstance(pane, Markdown)

        with patch.object(Markdown, "__init__", autospec=True, side_effect=Markdown.__init__) as init:
            message.stream("\nSecond")
            assert message._object_panel is pane
            assert pane.object == "First\nSecond"
            assert pane.enable_streaming

            message.edit_icon.value = True
            message._edit_area.value = "Edited\ntext"
            message._edit_area.param.trigger("enter_pressed")
            assert message._object_panel is pane
            assert pane.object == "Edited\ntext"
            assert pane.hard_line_break
            init.assert_not_called()

    def test_custom_renderer_precedes_markdown_reuse(self):
        def render(value):
            if value == "custom":
                return Str(value)

        message = ChatMessage(object="First", renderers=[render, _render_text])
        pane = message._object_panel
        message.stream(" token")
        assert message._object_panel is pane
        message.stream("custom", replace=True)
        assert isinstance(message._object_panel, Str)
        assert message._object_panel.object == "custom"

    @pytest.mark.parametrize("kind", ["svg", "pdf", "url"])
    def test_submit_edit_from_non_markdown_text_pane_renders_as_markdown(self, tmp_path, kind):
        if kind == "svg":
            path = tmp_path / "diagram.svg"
            path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
            text = str(path)
        elif kind == "pdf":
            path = tmp_path / "doc.pdf"
            path.write_bytes(b"%PDF-1.4\n%%EOF\n")
            text = str(path)
        else:
            text = PNG_FILE

        message = ChatMessage(
            object="Initial",
            renderers=[lambda v: Str(v) if v == "Initial" else None],
            show_edit_icon=True,
        )
        assert isinstance(message._object_panel, Str)
        assert message.edit_icon.visible

        message.edit_icon.value = True
        message._edit_area.value = text
        message._edit_area.param.trigger("enter_pressed")
        assert message.object == text
        assert isinstance(message._object_panel, Markdown)
        assert message._object_panel.object == text

    def test_edit_icon_updates_when_object_changes(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

        message = ChatMessage(object="Hello", show_edit_icon=True)
        assert message.edit_icon.visible

        message.object = SVG(str(svg_path))
        assert not message.edit_icon.visible

        message.object = "Back to text"
        assert message.edit_icon.visible

    def test_merged_file_renderers_share_message_lifetime(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

        def render(value):
            if value == "Hello":
                return Str(value.upper())

        feed = ChatFeed(renderers=[render])
        feed.queue(_FileInputMessage(b"%PDF-1.4", "document.pdf", "application/pdf"))
        feed.queue(_FileInputMessage(b"Hello", "note.txt", "text/plain"))
        feed.queue(_FileInputMessage(b"ID3", "song.mp3", "audio/mpeg"))
        feed.queue("Caption", renderers=[render, _render_text])
        message = feed.dispatch_queued()

        pdf, text, audio, caption = message.object
        assert isinstance(pdf, PDF)
        assert isinstance(pdf.object, BytesIO)
        assert pdf.object.getvalue() == b"%PDF-1.4"
        assert isinstance(text, Str)
        assert text.object == "HELLO"
        assert isinstance(audio, Audio)
        assert caption.object == "Caption"
        message._exit_stack.close()
        assert pdf.object.closed

    def test_text_file_input_message_renders_as_markdown(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

        message = ChatMessage(
            object=_FileInputMessage(
                contents=str(svg_path).encode("utf-8"),
                file_name="note.txt",
                mime_type="text/plain",
            )
        )
        assert isinstance(message._object_panel, Markdown)
        assert message._object_panel.object == str(svg_path)

    @pytest.mark.parametrize("contents, mime_type, expected", [
        (b"Hello", "text/plain", "Markdown='Hello'"),
        (b"\x89PNG\r\n\x1a\n", "image/png", "Image"),
        (b"%PDF-1.4", "application/pdf", "PDF"),
    ])
    def test_serialize_file_input_message(self, contents, mime_type, expected):
        message = ChatMessage(object=_FileInputMessage(contents, "file", mime_type))
        assert message.serialize() == expected

    def test_toggle_edit_and_copy_icons(self):
        message = ChatMessage("Hello")
        assert message.edit_icon.visible
        assert message.chat_copy_icon.visible
        assert message.chat_copy_icon.value == "Hello"

        message.edit_icon.value = True
        assert message._placeholder.object is message._edit_area

        message.param.update(show_edit_icon=False, show_copy_icon=False)
        assert not message.edit_icon.visible
        assert not message.edit_icon.value
        assert message._placeholder.object is message._object_panel
        assert not message.chat_copy_icon.visible
        assert message.chat_copy_icon.value == ""

        message.param.update(show_edit_icon=True, show_copy_icon=True)
        assert message.edit_icon.visible
        assert message.chat_copy_icon.visible
        assert message.chat_copy_icon.value == "Hello"

        message.object = Button()
        message.param.update(show_edit_icon=False, show_copy_icon=False)
        message.param.update(show_edit_icon=True, show_copy_icon=True)
        assert not message.edit_icon.visible
        assert not message.chat_copy_icon.visible

    def test_reset_timestamp_none(self):
        class Target(param.Parameterized):
            value = param.Parameter()

        message = ChatMessage("Hello", timestamp=datetime.datetime(2023, 6, 24, 15), timestamp_tz="UTC")
        target = Target()
        seen = []
        message.link(target, timestamp="value")
        message.param.watch(lambda event: seen.append(event.new), "timestamp")
        message.get_root()
        message.timestamp = None
        assert message.timestamp is not None
        assert message.timestamp.tzinfo == ZoneInfo("UTC")
        assert message.timestamp.timestamp() == pytest.approx(
            datetime.datetime.now(datetime.timezone.utc).timestamp(), abs=10
        )
        assert message._timestamp_html[0].object == message.timestamp.strftime(message.timestamp_format)
        assert target.value == message.timestamp
        assert seen == [message.timestamp]

    @pytest.mark.parametrize("updates", [
        {"timestamp": None, "timestamp_tz": "UTC"},
        {"timestamp_tz": "UTC", "timestamp": None},
    ], ids=["timestamp_first", "tz_first"])
    def test_reset_timestamp_none_with_tz_update_order(self, updates):
        class Target(param.Parameterized):
            value = param.Parameter()

        message = ChatMessage(
            "Hello",
            timestamp=datetime.datetime(2023, 6, 24, 15, tzinfo=ZoneInfo("Pacific/Auckland")),
            timestamp_tz="Pacific/Auckland",
            timestamp_format="%Y-%m-%d %H:%M %Z",
        )
        target = Target()
        seen = []
        zone = message.param.timestamp.rx().strftime("%Z")
        assert zone.rx.value in ("NZST", "NZDT")
        message.link(target, timestamp="value")
        message.param.watch(lambda event: seen.append(event.new), "timestamp")
        message.get_root()

        message.param.update(**updates)
        assert message.timestamp_tz == "UTC"
        assert message.timestamp.tzinfo == ZoneInfo("UTC")
        assert message._timestamp_html[0].object.endswith("UTC")
        assert target.value == message.timestamp
        assert seen == [message.timestamp]
        assert zone.rx.value == "UTC"

        # Reading an rx expression mid-batch must still invalidate on tz correction
        batched = ChatMessage(
            "Hello",
            timestamp_tz="Pacific/Auckland",
            timestamp_format="%Z",
        )
        batched_seen = []
        batched_zone = batched.param.timestamp.rx().strftime("%Z")
        assert batched_zone.rx.value in ("NZST", "NZDT")
        batched.param.watch(lambda event: batched_seen.append(event.new), "timestamp")
        batched.get_root()
        with param.parameterized.batch_call_watchers(batched):
            for key, value in updates.items():
                setattr(batched, key, value)
                _ = batched_zone.rx.value
        assert batched.timestamp_tz == "UTC"
        assert batched.timestamp.tzinfo == ZoneInfo("UTC")
        assert batched._timestamp_html[0].object == "UTC"
        assert batched_seen == [batched.timestamp]
        assert batched_zone.rx.value == "UTC"

        # A subsequent tz-only update must not overwrite the existing timestamp
        previous = message.timestamp
        message.param.update(timestamp_tz="Pacific/Auckland")
        assert message.timestamp == previous
        assert seen == [previous]

        # An explicit timestamp in the same batch must not be overwritten by tz
        explicit = datetime.datetime(2024, 1, 2, 3, 4, tzinfo=ZoneInfo("Pacific/Auckland"))
        message.param.update(timestamp=explicit, timestamp_tz="UTC")
        assert message.timestamp == explicit
        assert seen == [previous, explicit]

    @pytest.mark.parametrize("tz_first", [False, True], ids=["ts_first", "tz_first"])
    def test_reset_timestamp_null_reference_sequence(self, tz_first):
        class Clock(param.Parameterized):
            dt = param.Date(default=None)

        class Target(param.Parameterized):
            value = param.Parameter()

        clock = Clock()
        message = ChatMessage(
            "Hello",
            timestamp=datetime.datetime(2023, 6, 24, 15, tzinfo=ZoneInfo("Pacific/Auckland")),
            timestamp_tz="Pacific/Auckland",
            timestamp_format="%Y-%m-%d %H:%M %Z",
        )
        target = Target()
        seen = []
        zone = message.param.timestamp.rx().strftime("%Z")
        assert zone.rx.value in ("NZST", "NZDT")
        message.link(target, timestamp="value")
        message.param.watch(lambda event: seen.append(event.new), "timestamp")
        message.get_root()

        updates = (
            {"timestamp_tz": "UTC", "timestamp": clock.param.dt}
            if tz_first else
            {"timestamp": clock.param.dt, "timestamp_tz": "UTC"}
        )
        message.param.update(**updates)
        first = message.timestamp
        assert first is not None
        assert first.tzinfo == ZoneInfo("UTC")
        assert message._timestamp_html[0].object == first.strftime(message.timestamp_format)
        assert target.value == first
        assert seen == [first]
        assert zone.rx.value == "UTC"

        explicit = datetime.datetime(2024, 5, 6, 7, 8, tzinfo=ZoneInfo("UTC"))
        clock.dt = explicit
        assert message.timestamp == explicit
        assert message._timestamp_html[0].object == explicit.strftime(message.timestamp_format)
        assert target.value == explicit
        assert seen == [first, explicit]

        clock.dt = None
        second = message.timestamp
        assert second is not None
        assert second != explicit
        assert second.tzinfo == ZoneInfo("UTC")
        assert message._timestamp_html[0].object == second.strftime(message.timestamp_format)
        assert target.value == second
        assert seen == [first, explicit, second]
        assert zone.rx.value == "UTC"

        # Reading an rx expression mid-batch must still invalidate and keep ref bound
        batched_clock = Clock()
        batched = ChatMessage(
            "Hello",
            timestamp_tz="Pacific/Auckland",
            timestamp_format="%Z",
        )
        batched_seen = []
        batched_zone = batched.param.timestamp.rx().strftime("%Z")
        assert batched_zone.rx.value in ("NZST", "NZDT")
        batched.param.watch(lambda event: batched_seen.append(event.new), "timestamp")
        batched.get_root()
        batched_updates = (
            {"timestamp_tz": "UTC", "timestamp": batched_clock.param.dt}
            if tz_first else
            {"timestamp": batched_clock.param.dt, "timestamp_tz": "UTC"}
        )
        with param.parameterized.batch_call_watchers(batched):
            for key, value in batched_updates.items():
                setattr(batched, key, value)
                _ = batched_zone.rx.value
        b_first = batched.timestamp
        assert b_first.tzinfo == ZoneInfo("UTC")
        assert batched._timestamp_html[0].object == "UTC"
        assert batched_seen == [b_first]
        assert batched_zone.rx.value == "UTC"
        batched_clock.dt = explicit
        assert batched.timestamp == explicit
        assert batched_zone.rx.value == "UTC"
        batched_clock.dt = None
        assert batched.timestamp != explicit
        assert batched.timestamp.tzinfo == ZoneInfo("UTC")
        assert batched_zone.rx.value == "UTC"

        # Direct assignment of an initially null reference outside param.update
        clock2 = Clock()
        direct = ChatMessage(
            "Hello",
            timestamp=datetime.datetime(2023, 6, 24, 15, tzinfo=ZoneInfo("UTC")),
            timestamp_tz="UTC",
            timestamp_format="%Y-%m-%d %H:%M %Z",
        )
        direct_target = Target()
        direct_seen = []
        direct.link(direct_target, timestamp="value")
        direct.param.watch(lambda event: direct_seen.append(event.new), "timestamp")
        direct.get_root()

        direct.timestamp = clock2.param.dt
        d_first = direct.timestamp
        assert d_first is not None
        assert d_first.tzinfo == ZoneInfo("UTC")
        assert direct._timestamp_html[0].object == d_first.strftime(direct.timestamp_format)
        assert direct_target.value == d_first
        assert direct_seen == [d_first]

        clock2.dt = explicit
        assert direct.timestamp == explicit
        clock2.dt = None
        assert direct.timestamp is not None
        assert direct.timestamp != explicit
        assert direct_target.value == direct.timestamp
        assert direct_seen == [d_first, explicit, direct.timestamp]
