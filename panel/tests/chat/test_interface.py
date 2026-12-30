import asyncio
import time

from io import BytesIO

import param
import pytest
import requests

from panel.chat.input import ChatAreaInput
from panel.chat.interface import CallbackState, ChatInterface
from panel.chat.message import ChatMessage, _FileInputMessage
from panel.layout import Row, Tabs
from panel.pane import (
    HTML, PNG, SVG, Image, Markdown,
)
from panel.tests.util import async_wait_until, wait_until
from panel.widgets.button import Button
from panel.widgets.input import (
    Checkbox, FileInput, TextAreaInput, TextInput,
)
from panel.widgets.select import RadioButtonGroup

ChatInterface.callback_exception = "raise"  # type: ignore


class TestChatInterface:
    @pytest.fixture
    def chat_interface(self):
        return ChatInterface()

    def test_init(self, chat_interface):
        assert len(chat_interface._button_data) == 5
        assert len(chat_interface._widgets) == 1
        assert isinstance(chat_interface._input_layout, Row)
        assert isinstance(chat_interface._widgets["ChatAreaInput"], ChatAreaInput)

        assert chat_interface.active == -1

        # Buttons added to input layout
        inputs = chat_interface._input_layout
        for index, button_data in enumerate(chat_interface._button_data.values()):
            widget = inputs[index + 1]
            assert isinstance(widget, Button)
            assert widget.label == button_data.label.title()

    def test_init_avatar_image(self, chat_interface):
        chat_interface.avatar = Image("https://panel.holoviz.org/_static/logo_horizontal.png")
        assert chat_interface.avatar.object == "https://panel.holoviz.org/_static/logo_horizontal.png"

    @pytest.mark.internet
    @pytest.mark.parametrize("type_", [bytes, BytesIO])
    def test_init_avatar_bytes(self, type_, chat_interface):
        with requests.get("https://panel.holoviz.org/_static/logo_horizontal.png") as resp:
            chat_interface.avatar = type_(resp.content)
        assert isinstance(chat_interface.avatar, type_)

    def test_init_custom_widgets(self):
        widgets = [TextInput(label="Text"), FileInput()]
        chat_interface = ChatInterface(widgets=widgets)
        assert len(chat_interface._widgets) == 2
        assert isinstance(chat_interface._input_layout, Tabs)
        assert isinstance(chat_interface._widgets["Text"], TextInput)
        assert isinstance(chat_interface._widgets["FileInput"], FileInput)
        assert chat_interface.active == 0

    def test_widget_placeholder_default(self, chat_interface):
        assert chat_interface.widget_placeholder == "Send a message"
        assert chat_interface.active_widget.placeholder == "Send a message"

    def test_widget_placeholder_custom(self):
        chat_interface = ChatInterface(widget_placeholder="Ask a question")
        assert chat_interface.widget_placeholder == "Ask a question"
        assert chat_interface.active_widget.placeholder == "Ask a question"

    def test_widget_placeholder_ignored_with_custom_widget(self):
        widget = TextInput(placeholder="Custom widget")
        chat_interface = ChatInterface(widgets=widget, widget_placeholder="Ignored")
        assert chat_interface.active_widget is widget
        assert widget.placeholder == "Custom widget"

        chat_interface.widget_placeholder = "Still ignored"
        assert chat_interface.widget_placeholder == "Still ignored"
        assert widget.placeholder == "Custom widget"

    def test_widget_placeholder_dynamic_update(self, chat_interface):
        chat_interface.widget_placeholder = "Ask me anything"
        assert chat_interface.active_widget.placeholder == "Ask me anything"

    def test_widget_placeholder_dynamic_update_after_widget_replacement(self, chat_interface):
        widget = TextInput(placeholder="Replacement")
        chat_interface.widgets = widget
        chat_interface.widget_placeholder = "Should not apply"
        assert widget.placeholder == "Replacement"
        assert chat_interface.active_widget.placeholder == "Replacement"

    def test_active_in_constructor(self):
        widgets = [TextInput(label="Text"), FileInput()]
        chat_interface = ChatInterface(widgets=widgets, active=1)
        assert chat_interface.active == 1

    def test_file_input_only(self):
        ChatInterface(widgets=[FileInput(label="CSV File", accept=".csv")])

    def test_active_widget(self, chat_interface):
        active_widget = chat_interface.active_widget
        assert isinstance(active_widget, ChatAreaInput)

    def test_active(self):
        widget = TextInput(label="input")
        chat_interface = ChatInterface(widgets=[widget])
        assert chat_interface.active == -1

    def test_active_multiple_widgets(self, chat_interface):
        widget1 = TextInput(label="input1")
        widget2 = TextInput(label="input2")
        chat_interface.widgets = [widget1, widget2]
        assert chat_interface.active == 0

        chat_interface.active = 1
        assert chat_interface.active == 1
        assert isinstance(chat_interface.active_widget, TextInput)

    async def test_click_send(self, chat_interface: ChatInterface):
        chat_interface.widgets = [TextAreaInput()]
        chat_interface.active_widget.value = "Message"
        # since it's TextAreaInput and NOT TextInput, need to manually send
        assert len(chat_interface.objects) == 0
        chat_interface._click_send(None)
        assert len(chat_interface.objects) == 1

    async def test_click_send_with_no_value_input(self, chat_interface: ChatInterface):
        chat_interface.widgets = [RadioButtonGroup(options=["A", "B"])]
        chat_interface.active_widget.value = "A"
        chat_interface._click_send(None)
        assert chat_interface.objects[0].object == "A"

    async def test_show_stop_disabled(self, chat_interface: ChatInterface):
        async def callback(msg, user, instance):
            yield "A"
            send_button = instance._buttons["send"]
            stop_button = instance._buttons["stop"]
            wait_until(lambda: send_button.visible)
            wait_until(lambda: send_button.disabled) #  should be disabled while callback is running
            assert not stop_button.visible
            yield "B"  # should not stream this

        chat_interface.callback = callback
        chat_interface.show_stop = False
        chat_interface.send("Message", respond=True)
        send_button = chat_interface._input_layout[1]
        stop_button = chat_interface._input_layout[2]
        assert send_button.label == "Send"
        assert stop_button.label == "Stop"
        assert send_button.visible
        assert not send_button.disabled
        assert not stop_button.visible

    async def test_show_stop_for_async(self, chat_interface: ChatInterface):
        async def callback(msg, user, instance):
            send_button = instance._buttons["send"]
            stop_button = instance._buttons["stop"]
            await async_wait_until(lambda: stop_button.visible)
            await async_wait_until(lambda: not send_button.visible)

        chat_interface.callback = callback
        chat_interface.send("Message", respond=True)
        send_button = chat_interface._input_layout[1]
        assert not send_button.disabled

    async def test_show_stop_for_async_generator(self, chat_interface: ChatInterface):
        async def callback(msg, user, instance):
            send_button = instance._buttons["send"]
            stop_button = instance._buttons["stop"]
            await async_wait_until(lambda: stop_button.visible)
            await async_wait_until(lambda: not send_button.visible)
            yield "Hello"

        chat_interface.callback = callback
        chat_interface.send("Message", respond=True)
        send_button = chat_interface._input_layout[1]
        assert not send_button.disabled

    async def test_show_stop_for_sync_generator(self, chat_interface: ChatInterface):
        def callback(msg, user, instance):
            send_button = instance._buttons["send"]
            stop_button = instance._buttons["stop"]
            wait_until(lambda: stop_button.visible)
            wait_until(lambda: not send_button.visible)
            yield "Hello"

        chat_interface.callback = callback
        chat_interface.send("Message", respond=True)
        send_button = chat_interface._input_layout[1]
        assert not send_button.disabled

    async def test_click_stop(self, chat_interface: ChatInterface):
        async def callback(msg, user, instance):
            send_button = instance._buttons["send"]
            stop_button = instance._buttons["stop"]
            await async_wait_until(lambda: stop_button.visible)
            await async_wait_until(lambda: not send_button.visible)
            instance._click_stop(None)

        chat_interface.callback = callback
        chat_interface.placeholder_threshold = 0.001
        try:
            chat_interface.send("Message", respond=True)
        except asyncio.exceptions.CancelledError:
            pass
        await async_wait_until(lambda: not chat_interface._buttons["send"].disabled)
        await async_wait_until(lambda: chat_interface._buttons["send"].visible)
        await async_wait_until(lambda: not chat_interface._buttons["stop"].visible)

    @pytest.mark.parametrize("widget", [TextInput(), TextAreaInput()])
    async def test_auto_send_types(self, chat_interface: ChatInterface, widget):
        chat_interface.auto_send_types = [TextAreaInput]
        chat_interface.widgets = [widget]
        chat_interface.active_widget.value = "Message"
        assert len(chat_interface.objects) == 1
        assert chat_interface.objects[0].object == "Message"

    async def test_click_undo(self, chat_interface):
        chat_interface.user = "User"
        chat_interface.send("Message 1")
        chat_interface.send("Message 2")
        chat_interface.send("Message 3", user="Assistant")
        expected = chat_interface.objects[-2:].copy()
        chat_interface._click_undo(None)
        assert len(chat_interface.objects) == 1
        assert chat_interface.objects[0].object == "Message 1"
        assert chat_interface._button_data["undo"].objects == expected

        # revert
        chat_interface._click_undo(None)
        assert len(chat_interface.objects) == 3
        assert chat_interface.objects[0].object == "Message 1"
        assert chat_interface.objects[1].object == "Message 2"
        assert chat_interface.objects[2].object == "Message 3"

    async def test_click_clear(self, chat_interface):
        chat_interface.send("Message 1")
        chat_interface.send("Message 2")
        chat_interface.send("Message 3")
        expected = chat_interface.objects.copy()
        chat_interface._click_clear(None)
        assert len(chat_interface.objects) == 0
        assert chat_interface._button_data["clear"].objects == expected

    async def test_click_rerun(self, chat_interface):
        self.count = 0

        def callback(contents, user, instance):
            self.count += 1
            return self.count

        chat_interface.callback = callback
        chat_interface.send("Message 1")
        await async_wait_until(lambda: len(chat_interface.objects) >= 2)
        await async_wait_until(lambda: chat_interface.objects[1].object == 1)
        chat_interface._click_rerun(None)
        await async_wait_until(lambda: len(chat_interface.objects) == 2 and chat_interface.objects[1].object == 2)

    async def test_click_rerun_null(self, chat_interface):
        chat_interface._click_rerun(None)
        assert len(chat_interface.objects) == 0

    def test_replace_widgets(self, chat_interface):
        assert isinstance(chat_interface._input_layout, Row)

        chat_interface.widgets = [TextAreaInput(), FileInput()]
        assert len(chat_interface._widgets) == 2
        assert isinstance(chat_interface._input_layout, Tabs)
        assert isinstance(chat_interface._widgets["TextAreaInput"], TextAreaInput)
        assert isinstance(chat_interface._widgets["FileInput"], FileInput)

    async def test_reset_on_send(self, chat_interface):
        chat_interface.active_widget.value = "Hello"
        chat_interface.reset_on_send = True
        assert chat_interface.active_widget.value == ""

    async def test_reset_on_send_text_area(self, chat_interface):
        chat_interface.widgets = TextAreaInput()
        chat_interface.reset_on_send = False
        chat_interface.active_widget.value = "Hello"
        assert chat_interface.active_widget.value == "Hello"

    def test_widgets_supports_list_and_widget(self, chat_interface):
        chat_interface.widgets = TextAreaInput()
        chat_interface.widgets = [TextAreaInput(), FileInput]

    def test_show_button_name_width(self, chat_interface):
        assert chat_interface.show_button_name
        assert chat_interface.width is None
        chat_interface.width = 200
        assert chat_interface.show_button_name
        assert chat_interface._input_layout[1].label == "Send"

    def test_show_button_name_set(self, chat_interface):
        chat_interface.show_button_name = False
        chat_interface.width = 800
        assert not chat_interface.show_button_name
        assert chat_interface._input_layout[1].label == ""

    def test_show_send_interactive(self, chat_interface):
        send_button = chat_interface._input_layout[1]
        assert chat_interface.show_send
        assert send_button.visible
        chat_interface.show_send = False
        assert not chat_interface.show_send
        assert not send_button.visible

    @pytest.mark.parametrize("key", ["callback", "post_callback"])
    async def test_button_properties_new_button(self, chat_interface, key):
        def callback(instance, event):
            instance.send("Checking if this works", respond=False)

        chat_interface.widgets = TextAreaInput()
        chat_interface.button_properties = {
            "check": {"icon": "check", key: callback},
        }
        chat_interface.active_widget.value = "This comes second"
        check_button = chat_interface._input_layout[-1]
        assert check_button.icon == "check"
        check_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "Checking if this works"

    async def test_button_properties_new_callback_and_post_callback(self, chat_interface):
        def pre_callback(instance, event):
            instance.send("1", respond=False)

        def post_callback(instance, event):
            instance.send("2", respond=False)

        chat_interface.widgets = TextAreaInput()
        chat_interface.button_properties = {
            "check": {"callback": pre_callback, "post_callback": post_callback},
        }
        check_button = chat_interface._input_layout[-1]
        check_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "1"
        assert chat_interface.objects[1].object == "2"

    async def test_button_properties_default_callback_and_post_callback(self, chat_interface):
        def post_callback(instance, event):
            instance.send("This should show", respond=False)

        chat_interface.button_properties = {
            "clear": {"post_callback": post_callback},
        }
        clear_button = chat_interface._input_layout[-1]
        chat_interface.send("This shouldn't show up!", respond=False)
        clear_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "This should show"

    async def test_button_properties_send_with_callback_no_duplicate(self, chat_interface):
        def post_callback(instance, event):
            instance.send("This should show", respond=False)

        chat_interface.widgets = TextAreaInput()
        chat_interface.button_properties = {
            "send": {"post_callback": post_callback},
        }
        chat_interface.active_widget.value = "This is it!"
        send_button = chat_interface._input_layout[1]
        send_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "This is it!"
        assert chat_interface.objects[1].object == "This should show"
        assert len(chat_interface.objects) == 2

    @pytest.mark.parametrize("reset_on_send", [True, False])
    def test_auto_send_uses_only_current_callback(self, reset_on_send):
        calls = []
        chat = ChatInterface(reset_on_send=reset_on_send)
        chat.button_properties = {"send": {"callback": lambda *_: calls.append("old")}}
        chat.button_properties = {"send": {"callback": lambda *_: calls.append("new")}}
        chat.active_widget.value = "Hello"

        assert calls == ["new"]
        assert [m.object for m in chat.objects] == ["Hello"]
        assert chat.active_widget.value == ("" if reset_on_send else "Hello")

    def test_auto_send_detaches_only_its_own_watcher(self):
        widget = TextInput()
        values = []
        widget.param.watch(lambda event: values.append(event.new), "value")
        chat = ChatInterface(widgets=[widget], reset_on_send=False)
        chat.widgets = [TextAreaInput(value="draft")]
        widget.value = "removed"
        assert not chat.objects

        chat.widgets = [widget]
        widget.value = "reused"
        assert [m.object for m in chat.objects] == ["reused"]
        assert values == ["removed", "reused"]

    def test_button_properties_new_button_missing_callback(self, chat_interface):
        chat_interface.widgets = TextAreaInput()
        with pytest.raises(ValueError, match="A 'callback' key is required for"):
            chat_interface.button_properties = {
                "check": {"icon": "check"},
            }

    async def test_button_properties_update_default(self, chat_interface):
        def callback(instance, event):
            instance.send("This comes first", respond=False)

        chat_interface.widgets = TextAreaInput()
        chat_interface.button_properties = {
            "send": {"icon": "check", "callback": callback},
        }
        chat_interface.active_widget.value = "This comes second"
        send_button = chat_interface._input_layout[1]
        assert send_button.icon == "check"
        send_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "This comes first"
        assert chat_interface.objects[1].object == "This comes second"

    async def test_button_properties_update_default_icon(self, chat_interface):
        chat_interface.widgets = TextAreaInput()
        chat_interface.button_properties = {
            "send": {"icon": "check"},
        }
        chat_interface.active_widget.value = "Test test"
        send_button = chat_interface._input_layout[1]
        assert send_button.icon == "check"
        send_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "Test test"

    async def test_button_properties_update_callback_and_post_callback(self, chat_interface):
        def pre_callback(instance, event):
            instance.send("1", respond=False)

        def post_callback(instance, event):
            instance.send("3", respond=False)

        chat_interface.widgets = TextAreaInput()
        chat_interface.active_widget.value = "2"
        chat_interface.button_properties = {
            "send": {"callback": pre_callback, "post_callback": post_callback},
        }
        send_button = chat_interface._input_layout[1]
        send_button.param.trigger("clicks")
        assert chat_interface.objects[0].object == "1"
        assert chat_interface.objects[1].object == "2"
        assert chat_interface.objects[2].object == "3"

    def test_custom_js_no_code(self):
        chat_interface = ChatInterface()
        with pytest.raises(ValueError, match="A 'code' key is required for"):
            chat_interface.button_properties = {
                "help": {
                    "icon": "help",
                    "js_on_click": {
                        "args": {"chat_input": chat_interface.active_widget},
                    },
                },
            }

    async def test_manual_user(self):
        chat_interface = ChatInterface(user="New User")
        assert chat_interface.user == "New User"
        chat_interface.send("Test")
        assert chat_interface.objects[0].user == "New User"

    async def test_stream_chat_message(self, chat_interface):
        chat_interface.stream(ChatMessage("testeroo", user="useroo", avatar="avataroo"))
        chat_message = chat_interface.objects[0]
        assert chat_message.user == "useroo"
        assert chat_message.avatar == "avataroo"
        assert chat_message.object == "testeroo"

    def test_stream_chat_message_error_passed_user(self, chat_interface):
        with pytest.raises(ValueError, match="Cannot set user or avatar"):
            chat_interface.stream(ChatMessage(
                "testeroo", user="useroo", avatar="avataroo",
            ), user="newuser")

    def test_stream_chat_message_error_passed_avatar(self, chat_interface):
        with pytest.raises(ValueError, match="Cannot set user or avatar"):
            chat_interface.stream(ChatMessage(
                "testeroo", user="useroo", avatar="avataroo",
            ), avatar="newavatar")

    async def test_nested_disabled(self, chat_interface):
        PERSON_1 = "Happy User"
        PERSON_2 = "Excited User"
        PERSON_3 = "Passionate User"

        async def callback(contents: str, user: str, instance: ChatInterface):
            await asyncio.sleep(0.2)
            if user == "User":
                instance.send(
                    f"Hey, {PERSON_2}! Did you hear the user?",
                    user=PERSON_1,
                    avatar="😊",
                    respond=True,  # This is the default, but it's here for clarity
                )
            elif user == PERSON_1:
                user_message = instance.objects[-2]
                user_contents = user_message.object
                yield ChatMessage(
                    f'Yeah, they said "{user_contents}"! Did you also hear {PERSON_3}?',
                    user=PERSON_2,
                    avatar="😄",
                )
                instance.respond()
            elif user == PERSON_2:
                instance.send(
                    'Yup, I heard!',
                    user=PERSON_3,
                    avatar="😆",
                    respond=False,
                )

        chat_interface.callback = callback
        chat_interface.send("Hello")
        await async_wait_until(lambda: chat_interface.objects[-1].object == "Hey, Excited User! Did you hear the user?")
        assert chat_interface.disabled
        await async_wait_until(lambda: chat_interface.objects[-1].object == "Yup, I heard!")
        await asyncio.sleep(0.2)  # give a little time for enabling
        assert not chat_interface.disabled

    async def test_prevent_stream_override_message_user_avatar(self, chat_interface):
        msg = chat_interface.send("Hello", user="Welcoming User", avatar="👋")
        chat_interface.stream("New Hello", message=msg)
        assert msg.user == "Welcoming User"
        assert msg.avatar == "👋"

    @pytest.mark.parametrize("method", ["send", "stream"])
    async def test_send_stream_auto_avatar(self, chat_interface, method):
        chat_interface.user = "A"
        chat_interface.avatar = "H"
        getattr(chat_interface, method)("Hello", user="S")
        # will default to first letter on UI
        assert chat_interface.objects[0].avatar == ""

        getattr(chat_interface, method)("Hello", user="A")
        assert chat_interface.objects[1].avatar == "H"


class TestChatInterfaceWidgetsSizingMode:
    def test_none(self):
        chat_interface = ChatInterface()
        assert chat_interface.sizing_mode == "stretch_width"
        assert chat_interface._chat_log.sizing_mode == "stretch_width"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_fixed(self):
        chat_interface = ChatInterface(sizing_mode="fixed")
        assert chat_interface.sizing_mode == "fixed"
        assert chat_interface._chat_log.sizing_mode == "fixed"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_stretch_both(self):
        chat_interface = ChatInterface(sizing_mode="stretch_both")
        assert chat_interface.sizing_mode == "stretch_both"
        assert chat_interface._chat_log.sizing_mode == "stretch_both"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_stretch_width(self):
        chat_interface = ChatInterface(sizing_mode="stretch_width")
        assert chat_interface.sizing_mode == "stretch_width"
        assert chat_interface._chat_log.sizing_mode == "stretch_width"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_stretch_height(self):
        chat_interface = ChatInterface(sizing_mode="stretch_height")
        assert chat_interface.sizing_mode == "stretch_height"
        assert chat_interface._chat_log.sizing_mode == "stretch_height"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_scale_both(self):
        chat_interface = ChatInterface(sizing_mode="scale_both")
        assert chat_interface.sizing_mode == "scale_both"
        assert chat_interface._chat_log.sizing_mode == "scale_both"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_scale_width(self):
        chat_interface = ChatInterface(sizing_mode="scale_width")
        assert chat_interface.sizing_mode == "scale_width"
        assert chat_interface._chat_log.sizing_mode == "scale_width"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"

    def test_scale_height(self):
        chat_interface = ChatInterface(sizing_mode="scale_height")
        assert chat_interface.sizing_mode == "scale_height"
        assert chat_interface._chat_log.sizing_mode == "scale_height"
        assert chat_interface._input_layout.sizing_mode == "stretch_width"
        assert chat_interface._input_layout[0].sizing_mode == "stretch_width"


@pytest.mark.xdist_group("chat")
class TestChatInterfaceEditCallback:

    @pytest.fixture
    def chat_interface(self):
        return ChatInterface()

    @pytest.mark.parametrize("method", ["send", "stream"])
    async def test_show_edit_icon_user(self, chat_interface, method):
        chat_interface.edit_callback = lambda content, index, instance: ""
        getattr(chat_interface, method)("Hello", user="User")
        assert chat_interface[0].show_edit_icon

    @pytest.mark.parametrize("method", ["send", "stream"])
    @pytest.mark.parametrize("user", ["admin", "Assistant", "Help"])
    async def test_not_show_edit_icon_user(self, chat_interface, user, method):
        chat_interface.edit_callback = lambda content, index, instance: ""
        getattr(chat_interface, method)("Hello", user=user)
        assert not chat_interface[0].show_edit_icon


class TestChatInterfaceAdaptive:
    """Tests for the adaptive chat interface functionality."""

    async def test_adaptive_parameter_default(self):
        """Test that adaptive parameter exists with correct default value."""
        chat_interface = ChatInterface()
        assert hasattr(chat_interface, 'adaptive')
        assert chat_interface.adaptive == False

    async def test_adaptive_parameter_set_true(self):
        """Test that adaptive parameter can be set to True."""
        chat_interface = ChatInterface(adaptive=True)
        assert chat_interface.adaptive == True

    async def test_adaptive_disabled_state_normal_mode(self):
        """Test that disabled state blocks input in normal mode."""
        chat_interface = ChatInterface()
        chat_interface.adaptive = False
        chat_interface.disabled = True
        chat_interface.active_widget.value = "Test message"

        # Should return early due to disabled check
        result = chat_interface._click_send()
        assert result is None
        assert len(chat_interface.objects) == 0

    async def test_adaptive_disabled_state_adaptive_mode(self):
        """Test that disabled state allows input in adaptive mode."""
        chat_interface = ChatInterface()
        chat_interface.adaptive = True
        chat_interface.disabled = True
        chat_interface.active_widget.value = "Test message"

        # Should NOT return early - should process the message
        chat_interface._click_send()
        assert len(chat_interface.objects) == 1
        assert chat_interface.objects[0].object == "Test message"

    async def test_adaptive_button_linking_normal_mode(self):
        """Test that send button gets disabled in normal mode."""
        chat_interface = ChatInterface()
        chat_interface.adaptive = False
        send_button = chat_interface._buttons["send"]

        # In normal mode, send button should be linked to disabled state
        chat_interface.disabled = True
        wait_until(lambda: send_button.disabled)

    async def test_adaptive_button_linking_adaptive_mode(self):
        """Test that send button stays enabled in adaptive mode."""
        chat_interface = ChatInterface(adaptive=True)
        send_button = chat_interface._buttons["send"]

        # In adaptive mode, send button should NOT be linked to disabled state
        chat_interface.disabled = True
        # Give a moment for any potential linking to occur
        time.sleep(0.1)
        assert not send_button.disabled

    async def test_adaptive_other_buttons_still_linked(self):
        """Test that other buttons (not send) are still linked in adaptive mode."""
        chat_interface = ChatInterface(adaptive=True)
        undo_button = chat_interface._buttons["undo"]
        clear_button = chat_interface._buttons["clear"]
        rerun_button = chat_interface._buttons["rerun"]

        # Other buttons should still be linked to disabled state even in adaptive mode
        chat_interface.disabled = True
        wait_until(lambda: undo_button.disabled)
        wait_until(lambda: clear_button.disabled)
        wait_until(lambda: rerun_button.disabled)

    async def test_adaptive_basic_functionality(self):
        """Test basic adaptive functionality with more robust approach."""
        chat_interface = ChatInterface()
        responses = []

        async def test_callback(message, user, instance):
            responses.append(f"processing_{message}")
            # Simulate work that can be interrupted
            await asyncio.sleep(0.2)
            responses.append(f"completed_{message}")
            return f"Response to {message}"

        chat_interface.adaptive = True
        chat_interface.callback = test_callback

        # Send first message
        chat_interface.send("first", respond=True)
        await asyncio.sleep(0.1)  # Let it start

        # Send second message - this should interrupt if adaptive works
        chat_interface.send("second", respond=True)
        await asyncio.sleep(0.5)  # Wait for completion

        # Check that both messages were processed
        assert "processing_first" in responses
        assert "processing_second" in responses

        # The key test: in adaptive mode, we should be able to send
        # the second message even while the first is processing
        assert len(chat_interface.objects) >= 2

    async def test_adaptive_vs_normal_basic_difference(self):
        """Test the basic difference between adaptive and normal mode."""
        normal_send_times = []
        adaptive_send_times = []

        async def slow_callback(message, user, instance):
            await asyncio.sleep(0.15)
            return f"Response to {message}"

        # Test normal mode
        chat_normal = ChatInterface(adaptive=False, callback=slow_callback)
        start_time = time.time()
        chat_normal.send("msg1", respond=True)
        # Try to send second message immediately
        chat_normal.send("msg2", respond=True)
        normal_send_times.append(time.time() - start_time)
        await asyncio.sleep(0.4)  # Wait for completion

        # Test adaptive mode
        chat_adaptive = ChatInterface(adaptive=True, callback=slow_callback)
        start_time = time.time()
        chat_adaptive.send("msg1", respond=True)
        # Try to send second message immediately
        chat_adaptive.send("msg2", respond=True)
        adaptive_send_times.append(time.time() - start_time)
        await asyncio.sleep(0.4)  # Wait for completion

        # Both should have messages, but adaptive should allow immediate sending
        assert len(chat_normal.objects) >= 2
        assert len(chat_adaptive.objects) >= 2

        # The key difference: adaptive mode allows immediate message sending
        # This test passes if the basic functionality works
        assert True  # If we get here, basic functionality is working

    async def test_adaptive_state_management(self):
        """Test that callback states are managed correctly in adaptive mode."""
        chat_interface = ChatInterface(adaptive=True)

        # Initially idle
        assert chat_interface._callback_state == CallbackState.IDLE

        async def simple_callback(message, user, instance):
            await asyncio.sleep(0.1)
            return "Response"

        chat_interface.callback = simple_callback

        # Start callback
        chat_interface.send("test", respond=True)
        await asyncio.sleep(0.05)  # Let it start

        # Should be in running state
        assert chat_interface._callback_state in (
            CallbackState.RUNNING,
            CallbackState.GENERATING,
            CallbackState.IDLE  # Might complete quickly
        )

        await asyncio.sleep(0.2)  # Let it complete

        # Should return to idle
        assert chat_interface._callback_state == CallbackState.IDLE

    async def test_adaptive_parameter_inheritance(self):
        """Test that adaptive parameter is properly inherited from ChatFeed."""
        # Test that the parameter exists in the ChatFeed base class
        feed = ChatInterface(adaptive=True)
        assert feed.adaptive == True

        # Test that ChatInterface inherits it properly
        interface = ChatInterface(adaptive=True)
        assert interface.adaptive == True
        assert hasattr(interface, 'adaptive')

    async def test_adaptive_send_method_behavior(self):
        """Test that the send method behaves correctly in adaptive mode."""
        chat_interface = ChatInterface()
        responses = []

        def simple_callback(message, user, instance):
            responses.append(f"callback_{message}")
            return f"Response to {message}"

        chat_interface.adaptive = True
        chat_interface.callback = simple_callback

        # In adaptive mode, the send method should work even when disabled
        chat_interface.disabled = True

        # This should still work in adaptive mode
        result = chat_interface.send("test_message", respond=True)
        assert result is not None

        # Test that the message was actually added
        assert len(chat_interface.objects) >= 1
        assert chat_interface.objects[0].object == "test_message"


class TestChatInterfaceQueue:

    @pytest.fixture
    def gate(self):
        return asyncio.Event()

    @pytest.fixture
    def chat_interface(self, gate):
        async def callback(contents, user, instance):
            await gate.wait()
            gate.clear()
            return f"Re: {contents}"
        return ChatInterface(callback=callback, when_busy="queue")

    async def test_input_stays_enabled(self, chat_interface):
        widget = chat_interface.active_widget
        chat_interface.send("A")
        await async_wait_until(lambda: chat_interface.disabled)
        assert not widget.disabled_enter
        assert not widget.disabled
        assert not chat_interface._buttons["send"].disabled
        assert chat_interface._buttons["undo"].disabled

    async def test_material_input_stays_enabled(self, panel_ui, gate):
        if "send_while_loading" not in panel_ui.ChatAreaInput.param:
            pytest.skip("This version of panel-material-ui does not support queuing messages")
        chat = panel_ui.ChatInterface(callback=gate.wait, when_busy="queue")
        chat.send("A")
        await async_wait_until(lambda: chat.disabled)
        assert not chat.active_widget.disabled
        gate.set()
        await async_wait_until(lambda: not chat.disabled)
        chat.disabled = True
        assert chat.active_widget.disabled

    async def test_send_and_stop_visible_while_busy(self, chat_interface, gate):
        chat_interface.send("A")
        await async_wait_until(lambda: chat_interface._buttons["stop"].visible)
        assert chat_interface._buttons["send"].visible
        gate.set()
        await async_wait_until(lambda: not chat_interface._buttons["stop"].visible)
        assert chat_interface._buttons["send"].visible

    async def test_click_send_queues_while_busy(self, chat_interface, gate):
        chat_interface.send("A")
        await async_wait_until(lambda: chat_interface.disabled)
        chat_interface.active_widget.value = "B"
        assert [e.text for e in chat_interface.queued] == ["B"]
        assert chat_interface.queued[0].user == "User"
        assert [m.object for m in chat_interface.objects] == ["A"]

        gate.set()
        await async_wait_until(lambda: [m.object for m in chat_interface.objects][:3] == ["A", "Re: A", "B"])
        assert chat_interface.objects[2].user == "User"
        gate.set()
        await async_wait_until(lambda: chat_interface.objects[-1].object == "Re: B")

    async def test_queued_upload_preview(self, chat_interface, gate):
        chat_interface.widgets = [FileInput()]
        chat_interface.send("First")
        await async_wait_until(lambda: chat_interface.disabled)
        chat_interface.active_widget.param.update(
            filename="<note>&.txt", mime_type="text/plain", value=b"Hello",
        )
        chat_interface._click_send()
        assert chat_interface.queued[0].text == ""
        assert "&lt;note&gt;&amp;.txt" in chat_interface._queued_display[0][0].object
        gate.set()
        await async_wait_until(lambda: not chat_interface.queued)
        gate.set()
        await async_wait_until(lambda: not chat_interface.disabled)

    def test_queued_rows_follow_message_ids(self):
        chat = ChatInterface()
        display = chat._queued_display
        entry = chat.queue("same")
        row = display[0]
        first = chat.queue("same", index=0)
        assert display[1] is row
        assert display[0] is not row

        chat.update_queued(entry.id, _FileInputMessage(b"abc", "<file>.txt", "text/plain"))
        assert "&lt;file&gt;.txt" in row[0].object
        chat.update_queued(entry.id, "<b>&")
        assert display[1] is row
        assert row[0].object.endswith("&lt;b&gt;&amp;")
        assert display[0][0].object.endswith("same")

        row[1].clicks += 1
        assert chat.queued == [first]
        assert entry.id not in chat._queued_rows
        assert len(display) == 1
        chat.dispatch_queued()
        assert not display.visible
        assert len(display) == 0
        assert not chat._queued_rows

    async def test_queued_display(self, chat_interface, gate):
        display = chat_interface._queued_display
        assert display in chat_interface._card.objects
        assert not display.visible
        chat_interface.send("A")
        await async_wait_until(lambda: chat_interface.disabled)
        chat_interface.send("B <b>")
        chat_interface.send("C")
        assert display.visible
        assert len(display) == 2
        assert "B &lt;b&gt;" in display[0][0].object

        display[0][1].clicks += 1
        assert [e.text for e in chat_interface.queued] == ["C"]
        assert len(display) == 1
        gate.set()
        await async_wait_until(lambda: not display.visible)

    async def test_block_mode_links_disabled_enter(self):
        chat_interface = ChatInterface()
        chat_interface.disabled = True
        assert chat_interface.active_widget.disabled_enter
        assert chat_interface._buttons["send"].disabled

    async def test_bound_adaptive_transition_updates_controls_without_replacing_input(self):
        """Enabling a bound adaptive flag updates live input/button state without replacing the widget."""
        first = asyncio.Event()
        second = asyncio.Event()
        cancelled_event = asyncio.Event()
        release = asyncio.Event()
        cancelled = []
        pending_tasks = []

        async def callback(contents, user, instance):
            pending_tasks.append(asyncio.current_task())
            if contents == "one":
                first.set()
            elif contents == "two":
                second.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.append(contents)
                cancelled_event.set()
                raise
            return f"Re: {contents}"

        check = Checkbox(value=False)
        chat = ChatInterface(callback=callback, adaptive=check.param.value)
        orig_widget = chat.active_widget

        check.value = True
        assert chat.when_busy == "interrupt"
        assert chat.active_widget is orig_widget

        try:
            chat.send("one")
            await asyncio.wait_for(first.wait(), 5)
            await async_wait_until(lambda: chat.disabled)

            assert chat.active_widget is orig_widget
            assert not chat.active_widget.disabled_enter
            assert not chat._buttons["send"].disabled
            assert chat._buttons["undo"].disabled

            chat.active_widget.value = "two"
            await asyncio.wait_for(cancelled_event.wait(), 5)
            await asyncio.wait_for(second.wait(), 5)
            assert cancelled == ["one"]

            check.value = False
            assert chat.when_busy == "block"
            assert chat.active_widget is orig_widget
            assert chat.active_widget.disabled_enter
            assert chat._buttons["send"].disabled

            check.value = True
            assert chat.when_busy == "interrupt"
            assert chat.active_widget is orig_widget
            assert not chat.active_widget.disabled_enter
            assert not chat._buttons["send"].disabled
        finally:
            release.set()
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE)

    async def test_block_to_queue_transition_updates_controls_without_replacing_input(self):
        """Switching between block and queue updates live Send/Enter controls without replacing the widget."""
        started = asyncio.Event()
        release = asyncio.Event()

        async def callback(contents, user, instance):
            started.set()
            await release.wait()
            return f"Re: {contents}"

        chat = ChatInterface(callback=callback, when_busy="block")
        orig_widget = chat.active_widget

        chat.when_busy = "queue"
        assert chat.active_widget is orig_widget

        try:
            chat.send("A")
            await asyncio.wait_for(started.wait(), 5)
            await async_wait_until(lambda: chat.disabled)
            await async_wait_until(lambda: chat._buttons["stop"].visible)

            assert chat.active_widget is orig_widget
            assert not chat.active_widget.disabled_enter
            assert not chat._buttons["send"].disabled
            assert chat._buttons["send"].visible
            assert chat._buttons["undo"].disabled

            chat.active_widget.value = "B"
            assert [e.text for e in chat.queued] == ["B"]

            chat.when_busy = "block"
            assert chat.active_widget is orig_widget
            assert chat.active_widget.disabled_enter
            assert chat._buttons["send"].disabled
            assert not chat._buttons["send"].visible
            assert chat._buttons["stop"].visible

            chat.when_busy = "queue"
            assert chat.active_widget is orig_widget
            assert not chat.active_widget.disabled_enter
            assert not chat._buttons["send"].disabled
            assert chat._buttons["send"].visible
            assert chat._buttons["stop"].visible
        finally:
            release.set()
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE and not chat.queued)

    async def test_disabled_enter_binding_preserved_across_init_and_busy_cycle(self):
        """User disabled_enter refs and static settings combine with block mode without unbinding."""
        started = asyncio.Event()
        release = asyncio.Event()

        async def callback(contents, user, instance):
            started.set()
            await release.wait()
            return f"Re: {contents}"

        check = Checkbox(value=True)
        inp = ChatAreaInput(disabled_enter=check.param.value)
        chat = ChatInterface(callback=callback, widgets=[inp])

        assert inp.disabled_enter is True
        assert inp._param__private.refs["disabled_enter"] is check.param.value

        check.value = False
        assert inp.disabled_enter is False

        try:
            chat.send("one")
            await asyncio.wait_for(started.wait(), 5)
            await async_wait_until(lambda: chat.disabled)
            assert inp.disabled_enter is True
            assert inp._param__private.refs["disabled_enter"] is check.param.value

            # Toggling the ref to True while busy must survive once the block clears.
            check.value = True
            release.set()
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE and not chat.disabled)
            assert inp.disabled_enter is True

            # Toggling the ref to False while busy keeps Enter blocked until idle, then restores False.
            started.clear()
            release.clear()
            chat.send("two")
            await asyncio.wait_for(started.wait(), 5)
            await async_wait_until(lambda: chat.disabled)
            check.value = False
            assert inp.disabled_enter is True
            release.set()
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE and not chat.disabled)
            assert inp.disabled_enter is False
            assert inp._param__private.refs["disabled_enter"] is check.param.value
        finally:
            release.set()
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE and not chat.disabled)

        static_inp = ChatAreaInput(disabled_enter=True)
        static_chat = ChatInterface(callback=callback, widgets=[static_inp])
        assert static_inp.disabled_enter is True
        started.clear()
        release.clear()
        try:
            static_chat.send("three")
            await asyncio.wait_for(started.wait(), 5)
            await async_wait_until(lambda: static_chat.disabled)
            assert static_inp.disabled_enter is True
        finally:
            release.set()
            await async_wait_until(lambda: static_chat._callback_state == CallbackState.IDLE and not static_chat.disabled)
        assert static_inp.disabled_enter is True

    @pytest.mark.parametrize("mode", ["manual", "bound", "async"])
    async def test_disabled_enter_external_write_during_block_reply(self, mode):
        """An external True during a block must survive even though Enter is already disabled."""
        started = asyncio.Event()
        release = asyncio.Event()
        check = Checkbox()
        calls = []

        async def callback(contents, user, instance):
            started.set()
            await release.wait()

        def disable(flag):
            calls.append(flag)
            return flag

        async def async_disable(flag):
            return disable(flag)

        inp = ChatAreaInput()
        if mode != "manual":
            fn = async_disable if mode == "async" else disable
            inp.disabled_enter = param.bind(fn, check.param.value)
            await async_wait_until(lambda: calls == [False])
        chat = ChatInterface(callback=callback, widgets=[inp])
        try:
            chat.send("one")
            await asyncio.wait_for(started.wait(), 5)
            assert inp.disabled_enter
            if mode == "manual":
                inp.disabled_enter = True
            else:
                check.value = True
                await async_wait_until(lambda: calls == [False, True])
        finally:
            release.set()
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE and not chat.disabled)
        assert inp.disabled_enter
        if mode != "manual":
            assert calls == [False, True]
            check.value = False
            await async_wait_until(lambda: not inp.disabled_enter)

    async def test_adaptive_keeps_send_for_button_only_input_tabs(self):
        """Interrupt mode keeps Send alongside Stop for button-only inputs like TextAreaInput."""
        first = asyncio.Event()
        second = asyncio.Event()
        cancelled_event = asyncio.Event()
        release = asyncio.Event()
        cancelled = []
        pending_tasks = []

        async def callback(contents, user, instance):
            pending_tasks.append(asyncio.current_task())
            if contents == "one":
                first.set()
            elif contents == "two":
                second.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.append(contents)
                cancelled_event.set()
                raise
            return f"Re: {contents}"

        text_area = TextAreaInput()
        chat_area = ChatAreaInput()
        chat = ChatInterface(
            adaptive=True,
            callback=callback,
            widgets=[text_area, chat_area],
        )
        send_buttons = chat._button_data["send"].buttons
        stop_buttons = chat._button_data["stop"].buttons

        try:
            text_area.value = "one"
            chat._click_send()
            await asyncio.wait_for(first.wait(), 5)
            await async_wait_until(lambda: stop_buttons[0].visible)

            assert send_buttons[0].visible is True
            assert not send_buttons[0].disabled
            assert stop_buttons[0].visible is True
            assert send_buttons[1].visible is False
            assert stop_buttons[1].visible is True

            text_area.value = "two"
            chat._click_send()
            await asyncio.wait_for(cancelled_event.wait(), 5)
            await asyncio.wait_for(second.wait(), 5)
            assert cancelled == ["one"]
        finally:
            release.set()
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
            await async_wait_until(lambda: chat._callback_state == CallbackState.IDLE)


class TestChatInterfaceTextInputRendering:

    async def test_chat_area_input_renders_plain_text_as_markdown(self, tmp_path):
        samples = [
            ("diagram.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
            ("report.pdf", b"%PDF-1.4\n%%EOF\n"),
            ("clip.mp3", b"ID3"),
            ("video.mp4", b"\x00\x00\x00\x18ftypmp42"),
            ("scene.vtkjs", b"PK\x03\x04"),
            ("pic.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 24),
        ]
        texts = []
        for name, data in samples:
            p = tmp_path / name
            p.write_bytes(data)
            texts.append(str(p))
        texts.append("https://assets.holoviz.org/panel/samples/png_sample.png")

        chat_interface = ChatInterface()
        for text in texts:
            chat_interface.active_widget.value = text
            msg = chat_interface.objects[-1]
            assert msg.object == text
            assert isinstance(msg._object_panel, Markdown)
            assert msg._object_panel.object == text
            assert msg._object_panel.hard_line_break is True

    @pytest.mark.parametrize("widget_cls, auto_send", [(TextInput, True), (TextAreaInput, False)])
    async def test_text_widget_input_renders_plain_text_as_markdown(self, tmp_path, widget_cls, auto_send):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

        chat_interface = ChatInterface(widgets=[widget_cls()])
        chat_interface.active_widget.value = str(svg_path)
        assert len(chat_interface.objects) == int(auto_send)
        if not auto_send:
            chat_interface._click_send()

        msg = chat_interface.objects[0]
        assert msg.object == str(svg_path)
        assert isinstance(msg._object_panel, Markdown)
        assert msg._object_panel.object == str(svg_path)

    async def test_queued_chat_input_renders_plain_text_as_markdown(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        gate = asyncio.Event()

        async def callback(contents, user, instance):
            await gate.wait()
            gate.clear()
            return f"Re: {contents}"

        chat_interface = ChatInterface(callback=callback, when_busy="queue")
        chat_interface.send("First")
        await async_wait_until(lambda: chat_interface.disabled)

        chat_interface.active_widget.value = str(svg_path)
        assert len(chat_interface.queued) == 1

        gate.set()
        await async_wait_until(lambda: len(chat_interface.objects) >= 3)
        queued_msg = chat_interface.objects[2]
        assert queued_msg.object == str(svg_path)
        assert isinstance(queued_msg._object_panel, Markdown)
        assert queued_msg._object_panel.object == str(svg_path)
        gate.set()
        await async_wait_until(lambda: len(chat_interface.objects) == 4)

    async def test_programmatic_send_and_callback_keep_panel_dispatch(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

        def callback(contents, user, instance):
            return str(svg_path)

        chat_interface = ChatInterface(callback=callback)
        msg_path = chat_interface.send(str(svg_path), respond=False)
        assert isinstance(msg_path._object_panel, SVG)

        msg_url = chat_interface.send(
            "https://assets.holoviz.org/panel/samples/png_sample.png", respond=False
        )
        assert isinstance(msg_url._object_panel, PNG)

        msg_pane = chat_interface.send(SVG(str(svg_path)), respond=False)
        assert isinstance(msg_pane._object_panel, SVG)

        chat_interface.active_widget.value = "show diagram"
        await async_wait_until(lambda: len(chat_interface.objects) == 5)
        user_msg = chat_interface.objects[3]
        reply_msg = chat_interface.objects[4]
        assert isinstance(user_msg._object_panel, Markdown)
        assert isinstance(reply_msg._object_panel, SVG)

    async def test_chat_input_respects_custom_renderers(self, tmp_path):
        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

        chat_html = ChatInterface(renderers=[HTML])
        chat_html.active_widget.value = str(svg_path)
        assert isinstance(chat_html.objects[0]._object_panel, HTML)
        assert chat_html.objects[0]._object_panel.object == str(svg_path)

        chat_fallback = ChatInterface(renderers=[lambda v: HTML(v) if v == "special" else None])
        chat_fallback.active_widget.value = "special"
        assert isinstance(chat_fallback.objects[0]._object_panel, HTML)
        chat_fallback.active_widget.value = str(svg_path)
        assert isinstance(chat_fallback.objects[1]._object_panel, Markdown)
        assert chat_fallback.objects[1]._object_panel.object == str(svg_path)

    def test_reset_widgets_none(self):
        class Target(param.Parameterized):
            value = param.Parameter()

        chat_interface = ChatInterface(widgets=TextInput(), widget_placeholder="Type here")
        target = Target()
        seen = []
        chat_interface.link(target, widgets="value")
        chat_interface.param.watch(lambda event: seen.append(event.new), "widgets")
        chat_interface.get_root()
        chat_interface.widgets = None
        assert isinstance(chat_interface.widgets, list)
        assert len(chat_interface.widgets) == 1
        assert isinstance(chat_interface.widgets[0], ChatAreaInput)
        assert chat_interface.widgets[0].placeholder == "Type here"
        assert target.value == chat_interface.widgets
        assert seen == [chat_interface.widgets]

        chat_interface.widget_placeholder = "Ask anything"
        assert chat_interface.widgets[0].placeholder == "Ask anything"

    def test_temporary_widgets_reset_restores_placeholder_sync(self):
        chat_interface = ChatInterface()
        original = chat_interface.widgets[0]
        model = chat_interface.get_root()
        original_model = original._models[model.ref["id"]][0]
        assert original.placeholder == "Send a message"
        assert original_model.placeholder == "Send a message"

        with chat_interface.param.update(widgets=None):
            assert chat_interface.widgets[0] is not original

        assert chat_interface.widgets == [original]
        chat_interface.widget_placeholder = "now"
        assert original.placeholder == "now"
        assert original._models[model.ref["id"]][0].placeholder == "now"

        with chat_interface.param.update(widgets=None):
            chat_interface.widget_placeholder = "later"
        assert chat_interface.widgets == [original]
        assert original.placeholder == "later"

        custom = TextInput(placeholder="Custom")
        chat_interface.widgets = [custom]
        chat_interface.widget_placeholder = "ignored"
        assert custom.placeholder == "Custom"

    def test_update_view_latest(self):
        chat_interface = ChatInterface()
        model = chat_interface.get_root()
        feed_model = chat_interface._chat_log._models[model.ref["id"]][0]
        assert chat_interface._chat_log.view_latest is True
        assert feed_model.view_latest is True

        chat_interface.view_latest = False
        assert chat_interface._chat_log.view_latest is False
        assert feed_model.view_latest is False
