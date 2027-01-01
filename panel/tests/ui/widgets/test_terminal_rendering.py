import sys

from io import StringIO
from threading import Thread

import pytest

from bokeh.resources import INLINE

import panel as pn

from panel.io.profile import get_profiles
from panel.tests.util import not_windows, serve_component, wait_until
from panel.widgets import Terminal

pytest.importorskip('playwright')
from playwright.sync_api import expect

from .test_terminal import _assert_terminal_text

pytestmark = pytest.mark.ui


@pytest.mark.parametrize(('params', 'cols', 'rows'), [
    ({}, 80, 24),
    ({'height': 200}, 80, None),
    ({'max_width': 1000}, 80, 24),
    ({'min_width': 100}, 80, 24),
    ({'options': {'cols': 100, 'rows': 10}}, 100, 10),
])
def test_intrinsic_size(page, params, cols, rows):
    terminal = Terminal('Hello', **params)
    serve_component(page, terminal)
    expect(page.locator('.xterm-rows')).to_contain_text('Hello')
    wait_until(lambda: terminal.nrows > 0, page)
    assert terminal.ncols == cols
    assert page.locator('.xterm-screen').bounding_box()['width'] > 400
    if rows is None:
        assert terminal.nrows < 24
    else:
        assert terminal.nrows == rows


@pytest.mark.parametrize(('params', 'axis'), [
    ({'width_policy': 'max', 'height': 200}, 'width'),
    ({'width_policy': 'fit', 'height': 200}, 'width'),
    ({'max_width': 300, 'height': 200}, 'width'),
    ({'min_height': 600}, 'height'),
    ({'max_height': 250}, 'height'),
    ({'min_width': 900}, 'width'),
    ({'height_policy': 'max'}, 'height'),
    ({'height_policy': 'fit'}, 'height'),
])
def test_fit_constrained_axis(page, params, axis):
    policy = params.get(f'{axis}_policy')
    if policy == 'fit':
        page.set_viewport_size({'width': 500, 'height': 300})
    terminal = Terminal('Hello', **params)
    serve_component(page, terminal)
    expect(page.locator('.xterm-rows')).to_contain_text('Hello')
    wait_until(lambda: terminal.nrows > 0, page)
    available = page.locator('.terminal-container').evaluate('el => el.getRootNode().host.getBoundingClientRect()')[axis]
    if policy:
        assert 0 <= page.viewport_size[axis] - available < 40
    used = page.locator('.xterm-screen').bounding_box()[axis]
    # Allow for the scrollbar and one partial cell.
    assert 0 <= available - used < 32


def test_terminal_visibility(page):
    terminal = Terminal('message', visible=False)
    toggle = pn.widgets.Button(label='Toggle', on_click=lambda _: setattr(terminal, 'visible', not terminal.visible))
    serve_component(page, pn.Column(toggle, terminal))
    screen = page.locator('.xterm-screen')
    expect(screen).to_be_attached()
    expect(screen).to_be_hidden()
    assert terminal.ncols == terminal.nrows == 0
    button = page.get_by_role('button', name='Toggle')
    for _ in range(2):
        button.click()
        expect(screen).to_be_visible()
        expect(page.locator('.xterm-rows')).to_contain_text('message')
        wait_until(lambda: terminal.ncols > 0 and terminal.nrows > 0, page)
        button.click()
        expect(screen).to_be_hidden()


def test_web_links(page):
    url = 'https://example.org/terminal'
    serve_component(page, Terminal(url))
    expect(page.locator('.xterm-rows')).to_contain_text(url)
    page.evaluate('window.open = () => window.popup = {location: {}}')
    screen = page.locator('.xterm-screen')
    position = {'x': 30, 'y': 8}
    screen.hover(position=position)
    expect(screen).to_have_css('cursor', 'pointer')
    screen.click(position=position)
    assert page.evaluate('window.popup.location.href') == url


def test_reset_replacement_and_held_output(page):
    terminal = Terminal()
    clear = pn.widgets.Button(label='Clear', on_click=terminal.clear)
    replace = pn.widgets.Button(label='Replace', on_click=lambda _: setattr(terminal, 'output', 'hi'))
    write = pn.widgets.Button(label='Write')

    def write_lines(event):
        with pn.io.hold():
            terminal.write('discard')
            terminal.clear()
            terminal.write('new')
            terminal.write(' text')

    write.on_click(write_lines)
    append = pn.widgets.Button(label='Append', on_click=lambda _: terminal.write('!'))
    serve_component(page, pn.Column(clear, replace, write, append, terminal))
    expect(page.locator('.xterm-screen')).to_be_visible()
    page.evaluate("""() => {
      const model = [...Bokeh.documents[0].all_models].find(m => m.class_name === 'Terminal')
      Bokeh.index.find_one_by_id(model.id).term.write('local state')
    }""")
    _assert_terminal_text(page, 'local state')
    page.get_by_role('button', name='Clear').click()
    _assert_terminal_text(page, '')
    page.get_by_role('button', name='Write').click()
    _assert_terminal_text(page, 'new text')
    page.get_by_role('button', name='Replace').click()
    _assert_terminal_text(page, 'hi')
    page.get_by_role('button', name='Append').click()
    _assert_terminal_text(page, 'hi!')
    assert page.evaluate("""() => {
      const model = [...Bokeh.documents[0].all_models].find(m => m.class_name === 'Terminal')
      return [model.history, model.output, ...model.data._output.slice(-2)]
    }""") == ['hi!', '!', False, '!']


def test_terminal_worker_clears_preserve_latest_output(page):
    terminal = Terminal('old')

    def write():
        for text in ('first', 'second'):
            terminal.clear()
            terminal.write(text)

    def reset(event):
        # Queue both clears before the document processes the next tick.
        worker = Thread(target=write)
        worker.start()
        worker.join()

    button = pn.widgets.Button(label='Reset', on_click=reset)
    serve_component(page, pn.Column(button, terminal))
    _assert_terminal_text(page, 'old')
    page.get_by_role('button', name='Reset').click()
    _assert_terminal_text(page, 'second')
    assert page.evaluate("""() =>
      [...Bokeh.documents[0].all_models].find(m => m.class_name === 'Terminal').history
    """) == terminal.output == 'second'


def test_print_preserves_newlines_and_input(page):
    """#7300: print writes its newline separately, even in a combined update."""
    terminal = Terminal(width=480, height=240, options={'fontSize': 18})
    keys = []
    terminal.param.watch(lambda e: keys.append(e.new), 'value')
    button = pn.widgets.Button(label='Print')

    def write(event):
        with pn.io.hold():
            for _ in range(3):
                print('hello', file=terminal)  # noqa: T201
                print('world', file=terminal)  # noqa: T201

    button.on_click(write)
    serve_component(page, pn.Column(button, terminal))
    page.get_by_role('button', name='Print').click()
    _assert_terminal_text(page, 'hello\nworld\n' * 3)
    wait_until(lambda: terminal.ncols > 0 and terminal.nrows > 0, page)
    page.locator('.xterm-screen').click()
    page.keyboard.type('aa')
    wait_until(lambda: keys == ['a', 'a'], page)
    assert terminal.value == ''
    assert terminal._subprocess is None


def test_terminal_js_callbacks(page):
    terminal = Terminal('start', options={'fontSize': 18})
    button = pn.widgets.Button(label='Write')
    button.js_on_click(args={'target': terminal}, code="""
      target.setv({output: ` ${target.output} ${target.options.fontSize}`})
    """)
    serve_component(page, pn.Column(button, terminal))
    _assert_terminal_text(page, 'start')
    page.get_by_role('button', name='Write').click()
    _assert_terminal_text(page, 'start start 18')


def test_terminal_js_clear_then_write(page):
    terminal = Terminal('old')
    button = pn.widgets.Button(label='Reset')
    button.js_on_click(args={'target': terminal}, code="target._clears += 1; target.output = 'fresh'")
    append = pn.widgets.Button(label='Append', on_click=lambda _: terminal.write('!'))
    serve_component(page, pn.Column(button, append, terminal))
    _assert_terminal_text(page, 'old')
    page.get_by_role('button', name='Reset').click()
    wait_until(lambda: terminal.output == '', page)
    page.get_by_role('button', name='Append').click()
    _assert_terminal_text(page, 'fresh!')


def test_profile_and_console_output(page, panel_ui, monkeypatch):
    monkeypatch.setattr(sys.modules['panel.io.profile'], 'render_memray', lambda *args: ('Allocation tree', ''))
    stream = StringIO()
    monkeypatch.setattr(sys, '__stdout__', stream)

    def app():
        [(path, terminal)] = get_profiles({('/app', 'memray'): [b'profile']})
        terminal.write_to_console = True
        button = pn.widgets.Button(label='Print', on_click=lambda _: terminal.write(path))
        return pn.Column(button, terminal)

    serve_component(page, app)
    _assert_terminal_text(page, 'Allocation tree')
    page.get_by_role('button', name='Print').click()
    _assert_terminal_text(page, 'Allocation tree/app')
    assert stream.getvalue().endswith('/app')


def test_inline_export_with_amd_loader(page, tmp_path):
    """#7086 and #7877: inline JS works with an AMD host and no xterm globals."""
    filename = tmp_path / 'terminal.html'
    terminal = Terminal('offline', width=400, height=200)
    mirror = pn.widgets.TextInput(label='Transcript')
    terminal.jslink(mirror, output='value')
    clear = pn.widgets.Button(label='Clear')
    clear.js_on_click(args={'target': terminal}, code='target._clears += 1')
    with pn.config.set(inline=True):
        pn.Column(clear, mirror, terminal).save(str(filename), resources=INLINE)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.add_init_script("window.define = () => {throw Error('anonymous AMD module')}; window.define.amd = {}")
    page.route('https://**', lambda route: route.abort())
    page.goto(filename.as_uri())
    expect(page.locator('.xterm')).to_be_visible()
    _assert_terminal_text(page, 'offline')
    expect(page.get_by_label('Transcript')).to_have_value('offline')
    page.get_by_role('button', name='Clear').click()
    _assert_terminal_text(page, '')
    expect(page.get_by_label('Transcript')).to_have_value('')
    assert not errors


@pytest.mark.parametrize('theme', ['default', 'dark'])
@pytest.mark.parametrize('material', [False, True])
def test_multiple_views_and_fit(page, theme, material, panel_ui):
    layout = panel_ui.Column if material else pn.Column
    terminal = Terminal('shared', sizing_mode='stretch_width', height=150)
    other = Terminal('separate', sizing_mode='stretch_width', height=150)
    write = pn.widgets.Button(label='Append', on_click=lambda _: terminal.write(' log'))
    # Bokeh rejects the same model twice in one parent's children (E-1027).
    second = layout(terminal, sizing_mode='stretch_width')
    with pn.config.set(theme=theme, design=panel_ui.MaterialUIDesign if material else None):
        serve_component(page, layout(write, terminal, other, second, sizing_mode='stretch_width'))
    screens = page.locator('.xterm-screen')
    expect(screens).to_have_count(3)
    if material:
        expect(page.locator('.xterm').first).to_have_css('border-top-width', '1px')
    assert len(set(screens.evaluate_all('els => els.map(el => el.getBoundingClientRect().top)'))) == 3
    wait_until(lambda: terminal.ncols > 0 and other.nrows > 0, page)
    original = terminal.ncols
    page.set_viewport_size({'width': 600, 'height': 800})
    wait_until(lambda: 0 < terminal.ncols < original, page)
    page.get_by_role('button', name='Append').click()
    expect(page.locator('.xterm-rows').filter(has_text='shared log')).to_have_count(2)
    expect(page.locator('.xterm-rows').filter(has_text='separate')).to_have_count(1)


def test_late_mount_and_disposal(page):
    terminal = Terminal('first', height=200, width=400)
    toggle = pn.widgets.Button(label='Toggle')
    column = pn.Column(toggle)

    def toggle_terminal(event):
        column.objects = [toggle] if len(column) > 1 else [toggle, terminal]

    toggle.on_click(toggle_terminal)
    serve_component(page, column, prefix='/prefix', suffix='/prefix')
    button = page.get_by_role('button', name='Toggle')
    button.click()
    expect(page.locator('.xterm')).to_be_visible()
    _assert_terminal_text(page, 'first')
    page.evaluate("""() => {
      const model = [...Bokeh.documents[0].all_models].find(m => m.class_name === 'Terminal')
      const term = Bokeh.index.find_one_by_id(model.id).term
      const dispose = term.dispose.bind(term)
      term.dispose = () => {window.disposed = true; dispose()}
    }""")
    button.click()
    expect(page.locator('.xterm')).to_have_count(0)
    page.wait_for_function('window.disposed === true', timeout=5000)


@not_windows
def test_process_input_and_output(page):
    terminal = Terminal(width=480, height=240)
    start = pn.widgets.Button(label='Ask')
    start.on_click(lambda _: terminal.subprocess.run(sys.executable, '-uc', "print('received:', input('name?'))"))
    serve_component(page, pn.Column(start, terminal))
    page.get_by_role('button', name='Ask').click()
    try:
        _assert_terminal_text(page, 'name?')
        page.locator('.xterm-screen').click()
        page.keyboard.type('Ada')
        page.keyboard.press('Enter')
        _assert_terminal_text(page, 'name?Ada\nreceived: Ada')
        wait_until(lambda: not terminal.subprocess.running, page)
    finally:
        terminal.subprocess._stop()


@pytest.mark.parametrize('onload', [False, True])
def test_undeclared_component_renders(page, onload):
    def app():
        pn.extension()
        column = pn.Column()

        def add():
            column.append(Terminal(height=200, width=400))

        if onload:
            pn.state.onload(add)
        else:
            add()
        return column

    msgs, _ = serve_component(page, app)
    expect(page.locator('.xterm').first).to_be_visible(timeout=20000)
    assert [m for m in msgs if m.type == 'error' and 'favicon' not in m.location['url']] == []


@not_windows
def test_session_expiry_stops_process(page):
    """The cleanup hook must run even when the browser disappears mid-command."""
    terminal = Terminal(width=480, height=240)
    start = pn.widgets.Button(label='Start')
    command = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
print('ready')
time.sleep(120)
"""
    start.on_click(lambda _: terminal.subprocess.run(sys.executable, '-uc', command))
    serve_component(page, pn.Column(start, terminal), check_unused_sessions_milliseconds=100, unused_session_lifetime_milliseconds=100)
    try:
        page.get_by_role('button', name='Start').click()
        _assert_terminal_text(page, 'ready')
        thread = terminal.subprocess._thread
        page.goto('about:blank')
        wait_until(lambda: not thread.is_alive(), page)
        assert not terminal.subprocess.running
        assert terminal.subprocess._fd == 0
    finally:
        terminal.subprocess._stop()
