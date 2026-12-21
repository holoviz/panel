import asyncio

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.chat import ChatAreaInput, ChatInterface, ChatMessage
from panel.layout import Column
from panel.pane import SVG, Markdown
from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    Button, Checkbox, FileInput, TextAreaInput,
)

pytestmark = [pytest.mark.ui, pytest.mark.internet]


def test_chat_interface_help(page):
    chat_interface = ChatInterface(
        help_text="This is a test help text"
    )
    serve_component(page, chat_interface)

    expect(page.locator("p")).to_have_text("This is a test help text")


def test_chat_interface_custom_js(page):
    chat_interface = ChatInterface()
    chat_interface.button_properties={
        "help": {
            "icon": "help",
            "js_on_click": {
                "code": "console.log(`Typed: '${chat_input.value}'`)",
                "args": {"chat_input": chat_interface.active_widget},
            },
        },
    }
    serve_component(page, chat_interface)

    chat_input = page.locator(".bk-input")
    chat_input.fill("Hello")

    with page.expect_console_message() as msg_info:
        page.locator("button", has_text="help").click()
        msg = msg_info.value

    assert msg.args[0].json_value() == "Typed: 'Hello'"


def test_chat_interface_custom_js_string(page):
    chat_interface = ChatInterface()
    chat_interface.button_properties={
        "help": {
            "icon": "help",
            "js_on_click": "console.log(`Clicked`)",
        },
    }
    serve_component(page, chat_interface)

    chat_input = page.locator(".bk-input")
    chat_input.fill("Hello")

    with page.expect_console_message() as msg_info:
        page.locator("button", has_text="help").click()
        msg = msg_info.value

    assert msg.args[0].json_value() == "Clicked"



def test_chat_interface_show_button_tooltips(page):
    chat_interface = ChatInterface(show_button_tooltips=True)
    serve_component(page, chat_interface)

    help_button = page.locator("button", has_text="send")
    help_button.hover()

    expect(page.locator(".bk-Tooltip")).to_be_visible()


def test_chat_interface_edit_message(page):
    def echo_callback(content, index, instance):
        return content

    def edit_callback(content, index, instance):
        instance.objects[index + 1].object = content

    chat_interface = ChatInterface(edit_callback=edit_callback, callback=echo_callback)
    chat_interface.send("Edit this")

    serve_component(page, chat_interface)

    # find the edit icon and click .ti.ti-edit
    # trict mode violation: locator(".ti-edit") resolved to 2 elements
    page.locator(".ti-edit").first.click()

    # find the input field and type new message
    chat_input = page.locator(".bk-input").first
    page.wait_for_timeout(200)
    chat_input.fill("Edited")

    # click enter
    chat_input.press("Enter")

    expect(page.locator(".message").first).to_have_text("Edited")
    for object in chat_interface.objects:
        assert object.object == "Edited"


def test_chat_interface_adaptive(page):
    import os

    # Use longer delays in CI environments
    delay = 1.0 if os.getenv('CI') or os.getenv('GITHUB_ACTIONS') else 0.5

    async def echo_callback(content, user, instance):
        for i in range(3):
            await asyncio.sleep(delay)
            instance.send(content + str(i), respond=False)

    chat_interface = ChatInterface(adaptive=True, callback=echo_callback)

    serve_component(page, chat_interface)

    chat_input = page.locator(".bk-input").first
    chat_input.fill("Hello")
    chat_input.press("Enter")
    expect(page.locator(".message").first).to_have_text("Hello")

    # Wait for the first callback response to appear
    expect(page.locator(".message").nth(1)).to_have_text("Hello0", timeout=5000)

    # Send another message while callback is still running
    chat_input.fill("World")
    chat_input.press("Enter")

    # Use longer delays in CI environments
    wait_time = 2000 if os.getenv('CI') or os.getenv('GITHUB_ACTIONS') else 1000
    page.wait_for_timeout(wait_time)

    # If not in expected positions, check all messages
    world_found = False
    for i in range(4):
        messages = page.locator(".message")
        try:
            expect(messages.nth(i)).to_contain_text("World", timeout=1000)
            world_found = True
            break
        except Exception:
            # If the message is not found in this position, try the next one
            continue
    assert world_found, "Expected to find 'World' message after interruption"

    # Wait for responses to complete
    page.wait_for_timeout(wait_time)

    # In adaptive mode, the second message interrupts the first callback
    # So we should have fewer messages than if both callbacks completed fully
    messages = page.locator(".message")  # Re-query to get final count
    message_count = messages.count()
    assert message_count < 8, f"Expected less than 8 messages, got {message_count}"


def test_chat_interface_enter_after_button_rebuild(page):
    chat = ChatInterface(reset_on_send=False)
    for icon in ("check", "send"):
        chat.button_properties = {"send": {"icon": icon}}
    serve_component(page, chat)

    chat_input = page.locator(".bk-input").first
    chat_input.fill("Hello")
    chat_input.press("Enter")
    expect(page.locator(".message")).to_have_text(["Hello"])
    assert len(chat.objects) == 1


def test_chat_interface_queue(page):
    released = []

    async def callback(contents, user, instance):
        turn = len(released)
        while len(released) == turn:
            await asyncio.sleep(0.05)
        return f"Re: {contents}"

    # The callback is held open, so without this the placeholder message
    # would appear after a second and be counted as a message.
    chat_interface = ChatInterface(when_busy="queue", callback=callback, placeholder_threshold=0)
    serve_component(page, chat_interface)

    chat_input = page.locator(".bk-input").first
    chat_input.fill("First")
    chat_input.press("Enter")
    expect(page.locator(".message").first).to_have_text("First")
    expect(page.get_by_role("button", name="Stop")).to_be_visible()

    expect(chat_input).to_be_enabled()
    chat_input.fill("Second")
    chat_input.press("Enter")
    expect(chat_input).to_have_value("")
    chat_input.fill("Third")
    page.get_by_role("button", name="Send").click()
    expect(chat_input).to_have_value("")

    expect(page.locator(".message")).to_have_count(1)
    expect(page.get_by_text("Queued")).to_have_count(2)
    expect(page.get_by_text("Second")).to_be_visible()

    released.append(True)
    expect(page.locator(".message").nth(1)).to_have_text("Re: First")
    expect(page.locator(".message").nth(2)).to_contain_text("Second")
    expect(page.locator(".message").nth(2)).to_contain_text("Third")
    expect(page.get_by_text("Queued")).to_have_count(0)

    released.append(True)
    expect(page.locator(".message").nth(3)).to_contain_text("Re: Second")
    expect(page.get_by_role("button", name="Stop")).to_be_hidden()
    assert chat_interface.queued == []


def test_chat_interface_queue_insert_edit_remove(page):
    chat = ChatInterface()
    entry = chat.queue("Original")
    edit = Button(label="Edit queue")
    dispatch = Button(label="Dispatch")

    def edit_queue(event):
        chat.queue("First", index=0)
        chat.update_queued(entry.id, "<second>")
        chat.update_queued(entry.id, "<edited> & done")

    edit.on_click(edit_queue)
    dispatch.on_click(lambda event: chat.dispatch_queued())
    serve_component(page, Column(chat, edit, dispatch))

    queue = page.locator(".chat-interface-queued")
    expect(queue.get_by_text("Original")).to_be_visible()
    page.get_by_role("button", name="Edit queue").click()
    expect(queue.get_by_text("<edited> & done")).to_be_visible()
    queue.locator(".bk-TablerIcon").nth(1).click()
    expect(queue.get_by_text("Queued")).to_have_count(1)
    expect(queue.get_by_text("First")).to_be_visible()
    page.get_by_role("button", name="Dispatch").click()
    expect(queue).to_be_hidden()
    expect(page.locator(".message")).to_have_text("First")


def test_chat_interface_queued_upload_with_caption(page):
    async def callback(contents):
        if contents == "First":
            await asyncio.Event().wait()
        return "Received: " + ", ".join(pane.object for pane in contents)

    upload = FileInput(label="Upload")
    chat = ChatInterface(
        widgets=[ChatAreaInput(label="Text"), upload], when_busy="queue",
        callback=callback, placeholder_threshold=0,
    )
    serve_component(page, chat)
    chat_input = page.locator("textarea.bk-input")
    chat_input.fill("First")
    chat_input.press("Enter")
    stop = page.get_by_role("button", name="Stop")
    expect(stop).to_be_visible()

    page.get_by_text("Upload", exact=True).click()
    page.locator('input[type="file"]').set_input_files({
        "name": "note.txt", "mimeType": "text/plain", "buffer": b"Hello",
    })
    wait_until(lambda: upload.value == b"Hello", page)
    page.get_by_role("button", name="Send").click()
    expect(page.get_by_text("Queued note.txt")).to_be_visible()
    stop.click()
    expect(stop).to_be_hidden()

    page.get_by_text("Text", exact=True).click()
    chat_input.fill("Caption")
    chat_input.press("Enter")
    expect(page.locator(".message")).to_have_text(["First", "Hello", "Caption", "Received: Hello, Caption"])


def test_chat_interface_exception_renders_classic_alert(page):
    def callback(contents, user, instance):
        raise KeyError('prices')

    chat_interface = ChatInterface(callback=callback, callback_exception='verbose')
    serve_component(page, chat_interface)
    chat_interface.send('Summarise', respond=True)

    alert = page.locator('.alert-danger')
    expect(alert).to_contain_text('Traceback (most recent call last)')
    expect(alert).to_contain_text("KeyError: 'prices'")
    expect(page.locator('.MuiAlert-root')).to_have_count(0)


def test_chat_interface_text_input_renders_as_text(page, tmp_path):
    svg_path = tmp_path / "diagram.svg"
    svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'><circle r='5'/></svg>", encoding="utf-8")

    chat_interface = ChatInterface()
    serve_component(page, chat_interface)

    chat_input = page.locator(".bk-input").first
    chat_input.fill(str(svg_path))
    chat_input.press("Enter")

    expect(page.locator(".message").first).to_have_text(str(svg_path))
    expect(page.locator("img")).to_have_count(0)


def test_chat_message_file_pane_hides_edit_icon(page, tmp_path):
    svg_path = tmp_path / "diagram.svg"
    svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'><circle r='5'/></svg>", encoding="utf-8")

    message = ChatMessage(SVG(str(svg_path)), show_edit_icon=True)
    serve_component(page, message)

    expect(page.locator("img")).to_be_visible()
    expect(page.locator(".ti-edit")).to_be_hidden()


def test_chat_interface_preserves_disabled_enter_binding(page):
    check = Checkbox(label="Disable enter", value=True)
    chat_area = ChatAreaInput(disabled_enter=check.param.value)
    chat_interface = ChatInterface(widgets=[chat_area])
    status = Markdown(chat_area.param.disabled_enter.rx().rx.pipe(lambda v: f"disabled_enter={v}"))
    serve_component(page, Column(check, status, chat_interface))

    chat_input = page.locator("textarea.bk-input").first
    checkbox = page.locator('input[type="checkbox"]').first

    expect(page.get_by_text("disabled_enter=True")).to_be_visible()
    chat_input.fill("draft")
    chat_input.press("Enter")
    expect(chat_input).to_have_value("draft")
    expect(page.locator(".message")).to_have_count(0)

    checkbox.uncheck()
    expect(page.get_by_text("disabled_enter=False")).to_be_visible()
    chat_input.focus()
    chat_input.press("Enter")
    expect(page.locator(".message")).to_have_count(1)
    expect(page.locator(".message").first).to_contain_text("draft")
    expect(chat_input).to_have_value("")

    checkbox.check()
    expect(page.get_by_text("disabled_enter=True")).to_be_visible()
    chat_input.fill("held")
    chat_input.press("Enter")
    expect(chat_input).to_have_value("held")
    expect(page.locator(".message")).to_have_count(1)


def test_chat_interface_adaptive_button_only_tab_keeps_send(page):
    started = []
    cancelled = []
    released = []

    async def callback(contents, user, instance):
        started.append(contents)
        try:
            while not released:
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            cancelled.append(contents)
            raise
        return f"Re: {contents}"

    chat_interface = ChatInterface(
        adaptive=True,
        callback=callback,
        widgets=[TextAreaInput(), ChatAreaInput()],
        placeholder_threshold=0,
    )
    serve_component(page, chat_interface)

    chat_input = page.locator("textarea.bk-input").first
    send_button = page.get_by_role("button", name="Send")
    stop_button = page.get_by_role("button", name="Stop")

    chat_input.fill("First")
    send_button.click()
    expect(page.locator(".message")).to_have_count(1)
    expect(page.locator(".message").first).to_have_text("First")
    expect(stop_button).to_be_visible()
    expect(send_button).to_be_visible()
    expect(send_button).to_be_enabled()

    chat_input.fill("Second")
    send_button.click()
    expect(page.locator(".message")).to_have_count(2)
    expect(page.locator(".message").nth(1)).to_have_text("Second")

    released.append(True)
    expect(page.locator(".message")).to_have_count(3)
    expect(page.locator(".message").nth(2)).to_have_text("Re: Second")
    expect(stop_button).to_be_hidden()
    assert started == ["First", "Second"]
    assert cancelled == ["First"]


def test_chat_interface_queued_validation_allows_corrected_draft(page):
    """Queued validation must release Enter when it is the only way to send."""
    inp = ChatAreaInput()
    chat = ChatInterface(widgets=[inp], show_send=False)
    status = Markdown("Ready")

    def validate(event):
        chat.disabled = len(event.new) > 5
        status.object = "Too long" if chat.disabled else "Ready"

    inp.param.watch(validate, "value_input", queued=True)
    serve_component(page, Column(status, chat))
    draft = page.locator("textarea.bk-input")
    draft.fill("Too many characters")
    expect(page.get_by_text("Too long")).to_be_visible()
    draft.fill("Short")
    expect(page.get_by_text("Ready")).to_be_visible()
    draft.press("Enter")
    expect(page.locator(".message")).to_have_text("Short")
