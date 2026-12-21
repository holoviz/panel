import os
import re
import subprocess
import sys
import tempfile

from textwrap import dedent
from urllib.parse import urljoin

import pytest
import requests

from panel.tests.util import (
    NBSR, linux_only, run_panel_serve, unix_only, wait_for_port,
    wait_for_regex, wait_until, write_file,
)


@pytest.fixture(params=['tornado', 'fastapi', 'asgi'])
def server(request):
    """
    The value of the --server argument to serve with.
    """
    if request.param != 'tornado':
        pytest.importorskip('uvicorn')
    if request.param == 'fastapi':
        pytest.importorskip('fastapi')
    return request.param


@linux_only
def test_autoreload_app(server, py_file):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    app2 = "import panel as pn; pn.Row('# Example 2').servable(title='B')"
    write_file(app, py_file.file)

    app_name = os.path.basename(py_file.name)[:-3]

    with run_panel_serve(["--port", "0", "--server", server, '--autoreload', py_file.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/{app_name}")
        assert r.status_code == 200
        assert "<title>A</title>" in r.content.decode('utf-8')

        write_file(app2, py_file.file)

        r2 = requests.get(f"http://localhost:{port}/{app_name}")
        assert r2.status_code == 200
        assert "<title>B</title>" in r2.content.decode('utf-8')


@linux_only
@pytest.mark.flaky(reruns=3, reason="See test_reload_on_update_of_module_recorded_after_watching")
def test_autoreload_app_local_module(py_files):
    py_file1, py_file2 = py_files
    app_name = os.path.basename(py_file1.name)[:-3]
    mod_name = os.path.basename(py_file2.name)[:-3]
    app = f"import panel as pn; from {mod_name} import title; pn.Row('# Example').servable(title=title)"
    write_file(app, py_file1.file)
    write_file("title = 'A'", py_file2.file)

    with run_panel_serve(["--port", "0", '--autoreload', py_file1.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/{app_name}")
        assert r.status_code == 200
        assert "<title>A</title>" in r.content.decode('utf-8')

        write_file("title = 'B'", py_file2.file)
        py_file2.file.close()

        def reloaded():
            r2 = requests.get(f"http://localhost:{port}/{app_name}")
            assert r2.status_code == 200
            assert "<title>B</title>" in r2.content.decode('utf-8')

        wait_until(reloaded)


@linux_only
def test_serve_admin(server, py_file):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    write_file(app, py_file.file)

    with run_panel_serve(["--port", "0", "--server", server, '--admin', py_file.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/admin")
        assert r.status_code == 200
        assert "Admin" in r.content.decode('utf-8')

@linux_only
def test_serve_num_loops(tmp_path):
    app = tmp_path / 'app.py'
    app.write_text('''
import threading
import panel as pn

pn.Row('Example').servable(title=threading.current_thread().name)
''')
    with run_panel_serve([
        '--address', 'localhost', '--port', '0', '--num-loops', '2', '--num-threads', '4',
        '--admin', '--admin-endpoint', 'manage', '--prefix', 'prefix', app,
    ]) as p:
        port = wait_for_port(p.stdout)
        url = f'http://localhost:{port}/prefix'
        pages = [requests.get(f'{url}/app', timeout=10) for _ in range(2)]
        assert all(page.headers['Connection'] == 'close' for page in pages)
        assert any('panel-loop-1' in page.text for page in pages)
        assert any('MainThread' in page.text for page in pages)
        admin = requests.get(f'{url}/manage', timeout=10)
        assert admin.status_code == 200
        assert 'Admin' in admin.text


@linux_only
def test_serve_admin_custom_endpoint(server, py_file):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    write_file(app, py_file.file)

    with run_panel_serve(["--port", "0", "--server", server, '--admin', '--admin-endpoint', 'foo', py_file.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/foo")
        assert r.status_code == 200
        assert "Admin" in r.content.decode('utf-8')
        r2 = requests.get(f"http://localhost:{port}/admin")
        assert r2.status_code == 404

@linux_only
def test_serve_admin_endpoint_env(server, py_file, monkeypatch):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    write_file(app, py_file.file)
    monkeypatch.setenv('PANEL_ADMIN_ENDPOINT', 'foo')

    with run_panel_serve(["--port", "0", "--server", server, '--admin', py_file.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/foo")
        assert r.status_code == 200
        assert "Admin" in r.content.decode('utf-8')
        assert requests.get(f"http://localhost:{port}/admin").status_code == 404

@linux_only
def test_serve_admin_endpoint_cli_overrides_env(server, py_file, monkeypatch):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    write_file(app, py_file.file)
    monkeypatch.setenv('PANEL_ADMIN_ENDPOINT', 'foo')

    with run_panel_serve(["--port", "0", "--server", server, '--admin', '--admin-endpoint', 'bar', py_file.name]) as p:
        port = wait_for_port(p.stdout)
        assert requests.get(f"http://localhost:{port}/bar").status_code == 200
        assert requests.get(f"http://localhost:{port}/foo").status_code == 404

@linux_only
def test_serve_admin_endpoint_env_without_admin(server, py_file, monkeypatch):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    write_file(app, py_file.file)
    monkeypatch.setenv('PANEL_ADMIN_ENDPOINT', 'foo')

    with run_panel_serve(["--port", "0", "--server", server, py_file.name]) as p:
        port = wait_for_port(p.stdout)
        assert requests.get(f"http://localhost:{port}/foo").status_code == 404

@linux_only
@pytest.mark.parametrize('relative', [True, False])
def test_custom_html_index(relative, server, html_file):
    index = '<html><body>Foo</body></html>'
    write_file(index, html_file.file)
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    app2 = "import panel as pn; pn.Row('# Example 2').servable(title='B')"
    py1 = tempfile.NamedTemporaryFile(mode='w', suffix='.py')
    py2 = tempfile.NamedTemporaryFile(mode='w', suffix='.py')
    write_file(app, py1.file)
    write_file(app2, py2.file)

    if relative:
        index_path = os.path.basename(html_file.name)
        cwd = os.path.dirname(html_file.name)
    else:
        index_path = html_file.name
        cwd = None

    with run_panel_serve(["--port", "0", "--server", server, "--index", index_path, py1.name, py2.name], cwd=cwd) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/")
        assert r.status_code == 200
        assert r.content.decode('utf-8') == index

md_app = """
# My app

```python
import panel as pn
pn.extension(template='fast')
```

A description

```python
pn.Row('# Example').servable()
```
"""

@linux_only
def test_serve_markdown(server):
    md = tempfile.NamedTemporaryFile(mode='w', suffix='.md')
    write_file(md_app, md.file)

    with run_panel_serve(["--port", "0", "--server", server, md.name]) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/")
        assert r.status_code == 200
        assert '<title>My app</title>' in r.content.decode('utf-8')


@unix_only
@pytest.mark.parametrize("arg", ["--warm", "--autoreload"])
def test_serve_num_procs(arg, tmp_path):
    app = "import panel as pn; pn.panel('Hello').servable()"
    py = tmp_path / "app.py"
    py.write_text(app)

    regex = re.compile(r'Starting Bokeh server with process id: (\d+)')
    with run_panel_serve(["--port", "0", py, "--num-procs", 2, arg], cwd=tmp_path) as p:
        pid1, pid2 = wait_for_regex(p.stdout, regex=regex, count=2)
        assert pid1 != pid2


@unix_only
def test_serve_num_procs_setup(tmp_path):
    app = "import panel as pn; pn.panel('Hello').servable()"
    py = tmp_path / "app.py"
    py.write_text(app)

    setup_app = 'import os; print(f"Setup PID {os.getpid()}", flush=True)'
    setup_py = tmp_path / "setup.py"
    setup_py.write_text(setup_app)

    regex = re.compile(r'Setup PID (\d+)')
    with run_panel_serve(["--port", "0", py, "--num-procs", 2, "--setup", setup_py], cwd=tmp_path) as p:
        pid1, pid2 = wait_for_regex(p.stdout, regex=regex, count=2)
        assert pid1 != pid2


def test_serve_setup(server, tmp_path):
    app = "import panel as pn; pn.panel('Hello').servable()"
    py = tmp_path / "app.py"
    py.write_text(app)

    setup_app = 'print(f"Setup running before", flush=True)'
    setup_py = tmp_path / "setup.py"
    setup_py.write_text(setup_app)

    regex = re.compile('(Setup running before)')
    with run_panel_serve(["--port", "0", "--server", server, py, "--setup", setup_py], cwd=tmp_path) as p:
        _, output = wait_for_regex(p.stdout, regex=regex, return_output=True)
        assert output[0].strip() == "Setup running before"


def test_serve_setup_with_non_ascii_source(server, tmp_path):
    app = "import panel as pn; pn.panel('Hello').servable()"
    py = tmp_path / "app.py"
    py.write_text(app)

    text = "안녕하세요 ✅"
    setup_app = f'print("Setup text:", "{text}".encode("utf-8").hex(), flush=True)'
    setup_py = tmp_path / "setup.py"
    setup_py.write_text(setup_app, encoding="utf-8")

    regex = re.compile('(Setup text: [0-9a-f]+)')
    with run_panel_serve(["--port", "0", "--server", server, py, "--setup", setup_py], cwd=tmp_path) as p:
        _, output = wait_for_regex(p.stdout, regex=regex, return_output=True)
        assert output[0].strip() == f"Setup text: {text.encode('utf-8').hex()}"


def test_serve_authorize_callback_exception(server, tmp_path):
    app = "import panel as pn; pn.panel('Hello').servable()"
    py = tmp_path / "app.py"
    py.write_text(app)

    setup_app = """\
        import panel as pn
        def auth(userinfo):
            raise ValueError("This is an error")
        pn.config.authorize_callback = auth"""
    setup_py = tmp_path / "setup.py"
    setup_py.write_text(dedent(setup_app))

    regex = re.compile('(Authorization callback errored)')
    with run_panel_serve(["--port", "0", "--server", server, py, "--setup", setup_py], cwd=tmp_path) as p:
        nsbr = NBSR(p.stdout)
        port = wait_for_port(nsbr)
        resp = requests.get(f"http://localhost:{port}/")
        wait_for_regex(nsbr, regex=regex)
        assert resp.status_code == 403


@linux_only
def test_serve_static_dirs(server, tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "file.txt").write_text("static content")

    args = ["--port", "0", "--server", server, py, "--static-dirs", f"assets={assets}"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/assets/file.txt")
        assert r.status_code == 200
        assert r.content.decode('utf-8') == "static content"


PLUGIN = """\
    from fastapi import APIRouter
    from tornado.web import RequestHandler

    class SumHandler(RequestHandler):
        def get(self):
            values = [self.get_argument(arg) for arg in self.request.arguments]
            self.write(str(sum(int(v) for v in values)))

    ROUTES = [('/sum', SumHandler, {})]

    ROUTER = APIRouter()

    @ROUTER.get('/sum')
    def sum_values(a: int = 0, b: int = 0):
        return a + b
"""


@linux_only
@pytest.mark.parametrize('server', ['tornado', 'fastapi'])
def test_serve_plugin(server, tmp_path):
    pytest.importorskip('fastapi')
    if server == 'fastapi':
        pytest.importorskip('uvicorn')
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)
    (tmp_path / "plugin.py").write_text(dedent(PLUGIN))

    args = ["--port", "0", "--server", server, py, "--plugins", "plugin"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/sum?a=3&b=39")
        assert r.status_code == 200
        assert r.json() == 42
        # The applications are still served alongside the plugin routes
        assert requests.get(f"http://localhost:{port}/app").status_code == 200


@linux_only
def test_serve_tornado_plugin_without_routes(tmp_path):
    pytest.importorskip('fastapi')
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)
    (tmp_path / "plugin.py").write_text(
        "from fastapi import APIRouter\n\nROUTER = APIRouter()\n"
    )

    cmd = [
        sys.executable, "-m", "panel", "serve", "--port", "0", "--plugins",
        "plugin", str(py)
    ]
    proc = subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=180, check=False)
    output = (proc.stdout + proc.stderr).decode('utf-8')
    assert proc.returncode != 0, output
    assert 'does not declare a ROUTES variable' in output
    assert '--server fastapi' in output


@linux_only
def test_serve_liveness_endpoint(server, tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)

    args = ["--port", "0", "--server", server, py, "--liveness"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/liveness")
        assert r.status_code == 200
        assert r.json() == {'/liveness': True}
        r = requests.get(f"http://localhost:{port}/liveness?endpoint=/app")
        assert r.status_code == 200
        assert r.json() == {'/app': True}
        r = requests.get(f"http://localhost:{port}/liveness?endpoint=/other")
        assert r.status_code == 400


@linux_only
def test_serve_session_info_endpoint(server, tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)

    args = ["--port", "0", "--server", server, py, "--rest-session-info", "--session-history", "5"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        assert requests.get(f"http://localhost:{port}/app").status_code == 200
        r = requests.get(f"http://localhost:{port}/session_info")
        assert r.status_code == 200
        assert r.json()['total'] == 1


@linux_only
def test_serve_rest_provider_deprecated(tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)

    regex = re.compile(r"('--rest-provider' is deprecated)")
    with run_panel_serve(["--port", "0", py, "--rest-provider", "param"], cwd=tmp_path) as p:
        wait_for_regex(p.stdout, regex=regex)


@linux_only
def test_serve_prefix(server, tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)

    args = ["--port", "0", "--server", server, py, "--prefix", "sub/path"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/sub/path/app")
        assert r.status_code == 200
        assert "<title>A</title>" in r.content.decode('utf-8')
        assert requests.get(f"http://localhost:{port}/app").status_code == 404


@linux_only
def test_serve_non_ascii_filename(server, tmp_path):
    py = tmp_path / "9_儀表板.py"
    py.write_text("import panel as pn; pn.Row('# Example').servable(title='A')")

    args = ["--port", "0", "--server", server, py, "--prefix", "sub"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/sub/9_%E5%84%80%E8%A1%A8%E6%9D%BF")
        assert r.status_code == 200
        assert "<title>A</title>" in r.content.decode('utf-8')


@pytest.mark.parametrize('server,route', [
    ('tornado', '/%E5%84%80%E8%A1%A8%E6%9D%BF'),
    ('fastapi', '/儀表板'),
    ('asgi', '/儀表板'),
])
def test_serve_customize_applications_non_ascii(server, route):
    import argparse

    from panel.command.serve import Serve

    parser = argparse.ArgumentParser()
    subcommand = Serve(parser=parser)
    args = parser.parse_args(['--server', server])
    app = object()

    applications = subcommand.customize_applications(args, {'/儀表板': app})

    assert applications == {route: app}


@linux_only
def test_serve_basic_auth(server, tmp_path, monkeypatch):
    app = (
        "import panel as pn\n"
        "print(f'USER={pn.state.user}', flush=True)\n"
        "pn.Row('# Example').servable(title='A')\n"
    )
    py = tmp_path / "app.py"
    py.write_text(app)

    # The CLI rejects a secret supplied both on the commandline and the environment
    monkeypatch.delenv('PANEL_COOKIE_SECRET', raising=False)
    monkeypatch.delenv('BOKEH_COOKIE_SECRET', raising=False)

    args = [
        "--port", "0", "--server", server, py, "--basic-auth", "my_password",
        "--cookie-secret", "my_secret"
    ]
    with run_panel_serve(args, cwd=tmp_path) as p:
        nsbr = NBSR(p.stdout)
        port = wait_for_port(nsbr)
        url = f"http://localhost:{port}"
        session = requests.Session()

        r = session.get(f"{url}/app", allow_redirects=False)
        assert r.status_code == 302
        assert r.headers['location'].endswith('login?next=%2Fapp')

        r = session.get(f"{url}/login")
        assert r.status_code == 200
        assert 'name="username"' in r.content.decode('utf-8')

        r = session.post(
            f"{url}/login", data={'username': 'user', 'password': 'my_password'},
            allow_redirects=False
        )
        assert r.status_code == 302

        r = session.get(f"{url}/app")
        assert r.status_code == 200
        assert "<title>A</title>" in r.content.decode('utf-8')
        wait_for_regex(nsbr, regex=re.compile('(USER=user)'))

        r = session.get(f"{url}/logout", allow_redirects=False)
        assert r.status_code in (200, 302)
        assert session.get(f"{url}/app", allow_redirects=False).status_code == 302


@linux_only
def test_serve_page_config(server, tmp_path):
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    (tmp_path / "app.py").write_text(app)
    (tmp_path / "other.py").write_text(app)
    (tmp_path / "page.json").write_text(
        '{"title": "Acme Analytics", "theme_config": {"palette": {"primary": {"main": "#ff5722"}}}}'
    )

    args = ["--port", "0", "--server", server, "app.py", "other.py", "--page-config", "page.json"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        port = wait_for_port(p.stdout)
        r = requests.get(f"http://localhost:{port}/")
        assert r.status_code == 200
        html = r.content.decode('utf-8')
        assert "<title>Acme Analytics</title>" in html
        assert "--pn-primary: #ff5722;" in html


@linux_only
@pytest.mark.parametrize('args', [
    ['--plugins', 'some.module'],
    ['--rest-provider', 'param'],
    ['--enable-xsrf-cookies'],
    ['--websocket-nodelay'],
    ['--num-procs', '2'],
])
def test_serve_asgi_rejects_tornado_only_args(args, tmp_path):
    pytest.importorskip('uvicorn')
    app = "import panel as pn; pn.Row('# Example').servable(title='A')"
    py = tmp_path / "app.py"
    py.write_text(app)

    cmd = [
        sys.executable, "-m", "panel", "serve", "--port", "0", "--server",
        "asgi", *args, str(py)
    ]
    proc = subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=180, check=False)
    output = (proc.stdout + proc.stderr).decode('utf-8')
    assert proc.returncode != 0, output
    assert args[0] in output
    assert '--server tornado' in output or 'not supported' in output


@pytest.mark.parametrize('server,root,app_route', [
    ('tornado', '(?:/(?P<subpath>.*))?', '/hub(?:/(?P<subpath>.*))?'),
    ('fastapi', '/{subpath:path}', '/hub/{subpath:path}'),
])
@pytest.mark.parametrize('cli,selected', [
    ([], {'/', '/hub', '/other'}),
    (['hub'], {'/', '/hub'}),
    (['other'], {'/other'}),
])
def test_serve_customize_applications_subpaths(server, root, app_route, cli, selected):
    import argparse

    from panel.command.serve import Serve

    parser = argparse.ArgumentParser()
    subcommand = Serve(parser=parser)
    args = parser.parse_args(['--server', server, '--index', 'hub', '--subpaths', *cli])
    hub, other = object(), object()

    applications = subcommand.customize_applications(args, {'/hub': hub, '/other': other})

    expected = {
        root if '/' in selected else '/': hub,
        app_route if '/hub' in selected else '/hub': hub,
        '/other/{subpath:path}' if '/other' in selected else '/other': other,
    }
    if server == 'tornado' and '/other' in selected:
        expected['/other(?:/(?P<subpath>.*))?'] = expected.pop('/other/{subpath:path}')
    assert applications == expected


def test_serve_subpaths_logs_display_route(server, tmp_path):
    py = tmp_path / "sales-q4.py"
    py.write_text("import panel as pn; pn.Row('# Example').servable()")

    args = ["--port", "0", "--server", server, py, "--subpaths"]
    with run_panel_serve(args, cwd=tmp_path) as p:
        url = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (\S+)'))[0]
        assert re.fullmatch(r'http://localhost:\d+/sales-q4', url)
        assert requests.get(f"{url}/x/metadata", timeout=10).json()['url'] == '/sales-q4'
        root = requests.get(urljoin(url, '/'), allow_redirects=False, timeout=10)
        assert urljoin(root.url, root.headers['Location']) == url


def test_serve_subpaths_index_links(tmp_path):
    apps = [tmp_path / 'sales-q4.py', tmp_path / 'sales.q4.py']
    for app in apps:
        app.write_text("import panel as pn; pn.Row('# Example').servable()")
    args = ['--port', '0', *apps, '--subpaths', '--index-titles', '/sales.q4=Quarterly sales']
    with run_panel_serve(args, cwd=tmp_path) as p:
        urls = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (\S+)'), count=2)
        base = urljoin(urls[0], '/')
        assert set(urls) == {f'{base}sales-q4', f'{base}sales.q4'}
        response = requests.get(base, timeout=10)
        assert 'href="./sales-q4"' in response.text
        assert 'href="./sales.q4"' in response.text
        assert '<h2 class="pn-card-title">Quarterly sales</h2>' in response.text


@pytest.mark.parametrize('server', ['tornado', 'fastapi'])
def test_serve_subpaths_does_not_swallow_files(server, tmp_path, monkeypatch):
    """--subpaths recovers file and valid directory apps without reclassifying unrelated dirs or named selectors."""
    import argparse

    from panel.command.serve import Serve

    app = tmp_path / 'app.py'
    app.write_text('import panel as pn\npn.panel("x").servable()\n')
    dir_py = tmp_path / 'dirapp'
    dir_py.mkdir()
    (dir_py / 'main.py').write_text('import panel as pn\npn.panel("dir").servable()\n')
    dir_nb = tmp_path / 'nbapp'
    dir_nb.mkdir()
    (dir_nb / 'main.ipynb').write_text('{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}\n')
    plain_dir = tmp_path / 'plain_dir'
    plain_dir.mkdir()
    (plain_dir / 'readme.txt').write_text('not an app\n')

    seen = {}
    monkeypatch.setattr(
        'bokeh.command.subcommands.serve.Serve.invoke', lambda self, args: seen.update(vars(args))
    )
    monkeypatch.setattr(Serve, '_invoke_asgi', lambda self, args: seen.update(vars(args)))

    def invoke(cli_args):
        seen.clear()
        parser = argparse.ArgumentParser()
        subcommand = Serve(parser=parser)
        args = parser.parse_args(['--server', server, *cli_args])
        subcommand.invoke(args)
        return seen['files'], seen['subpaths']

    assert invoke(['--subpaths', str(app), str(dir_py), str(dir_nb), str(plain_dir), 'other']) == (
        [str(app), str(dir_py), str(dir_nb)],
        [str(plain_dir), 'other'],
    )

    monkeypatch.chdir(tmp_path)
    # Bare or trailing-slash directory app after --subpaths is recovered when not already served
    assert invoke(['--subpaths', 'dirapp']) == (['dirapp'], [])
    assert invoke(['--subpaths', 'dirapp/']) == (['dirapp/'], [])
    # Named route selector (with or without slashes) keeps selecting the served directory app
    assert invoke(['dirapp', str(app), '--subpaths', 'dirapp']) == (
        ['dirapp', str(app)],
        ['dirapp'],
    )
    assert invoke(['dirapp', str(app), '--subpaths', 'dirapp/']) == (
        ['dirapp', str(app)],
        ['dirapp/'],
    )
    assert invoke(['dirapp', str(app), '--subpaths', '/dirapp/']) == (
        ['dirapp', str(app)],
        ['/dirapp/'],
    )
    # Named route selector matching an app listed later after --subpaths stays a selector
    assert invoke(['--subpaths', 'dirapp', str(dir_py), str(app)]) == (
        [str(dir_py), str(app)],
        ['dirapp'],
    )
    assert invoke(['--subpaths', 'dirapp/', str(dir_py), str(app)]) == (
        [str(dir_py), str(app)],
        ['dirapp/'],
    )
    # Unrelated directory with the same name as a route stays a selector
    assert invoke([str(app), '--subpaths', 'plain_dir']) == ([str(app)], ['plain_dir'])

    # Serving '.' with a same-named child directory keeps the route selector
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'main.py').write_text('import panel as pn\npn.panel("outer").servable()\n')
    child = project / 'project'
    child.mkdir()
    (child / 'main.py').write_text('import panel as pn\npn.panel("child").servable()\n')
    other = project / 'other.py'
    other.write_text('import panel as pn\npn.panel("other").servable()\n')
    monkeypatch.chdir(project)
    assert invoke(['.', 'other.py', '--subpaths', 'project']) == (
        ['.', 'other.py'],
        ['project'],
    )
    assert invoke(['--subpaths', 'project', '.', 'other.py']) == (
        ['.', 'other.py'],
        ['project'],
    )

    # --glob patterns after --subpaths are recovered while preserving route selectors
    monkeypatch.chdir(tmp_path)
    assert invoke(['--glob', '--subpaths', 'dir*']) == (['dir*'], [])
    assert invoke(['--glob', 'dir*', '--subpaths']) == (['dir*'], [])
    assert invoke(['--glob', '--subpaths', 'dirapp', 'dir*', str(app)]) == (
        ['dir*', str(app)],
        ['dirapp'],
    )
    assert invoke(['--glob', 'dir*', str(app), '--subpaths', 'dirapp']) == (
        ['dir*', str(app)],
        ['dirapp'],
    )
    assert invoke(['--glob', str(app), '--subpaths', 'plain*']) == (
        [str(app)],
        ['plain*'],
    )


def test_serve_subpaths_serves_directory_app_after_flag(server, tmp_path):
    """panel serve --subpaths <dirapp> serves both /dirapp and /dirapp/nested."""
    dirapp = tmp_path / 'dirapp'
    dirapp.mkdir()
    (dirapp / 'main.py').write_text("import panel as pn; pn.pane.Markdown('from dir').servable()\n")

    args = ['--address', '127.0.0.1', '--port', '0', '--server', server, '--subpaths', str(dirapp)]
    with run_panel_serve(args, cwd=tmp_path) as p:
        url = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (\S+)'))[0]
        assert re.fullmatch(r'http://127\.0\.0\.1:\d+/dirapp', url)
        assert requests.get(url, timeout=10).status_code == 200
        assert requests.get(f'{url}/nested', timeout=10).status_code == 200


def test_serve_subpaths_trailing_slash_selector_limits_to_matching_app(server, tmp_path):
    """panel serve dirapp other.py --subpaths dirapp/ enables subpaths only on /dirapp."""
    dirapp = tmp_path / 'dirapp'
    dirapp.mkdir()
    (dirapp / 'main.py').write_text("import panel as pn; pn.pane.Markdown('from dir').servable()\n")
    (tmp_path / 'other.py').write_text("import panel as pn; pn.pane.Markdown('from other').servable()\n")

    args = [
        'dirapp', 'other.py', '--address', '127.0.0.1', '--port', '0',
        '--server', server, '--subpaths', 'dirapp/',
    ]
    with run_panel_serve(args, cwd=tmp_path) as p:
        base = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (http://127\.0\.0\.1:\d+)/'))[0]
        assert requests.get(f'{base}/dirapp', timeout=10).status_code == 200
        assert requests.get(f'{base}/dirapp/nested', timeout=10).status_code == 200
        assert requests.get(f'{base}/other', timeout=10).status_code == 200
        assert requests.get(f'{base}/other/nested', timeout=10).status_code == 404


def test_serve_subpaths_dot_selector_preserves_outer_app(server, tmp_path):
    """panel serve . other.py --subpaths project keeps outer '.' app and limits subpaths to /project."""
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'main.py').write_text(
        "import panel as pn; pn.pane.Markdown('outer').servable(title='Outer Project')\n"
    )
    child = project / 'project'
    child.mkdir()
    (child / 'main.py').write_text(
        "import panel as pn; pn.pane.Markdown('child').servable(title='Child Project')\n"
    )
    (project / 'other.py').write_text(
        "import panel as pn; pn.pane.Markdown('other').servable(title='Other App')\n"
    )

    args = [
        '.', 'other.py', '--address', '127.0.0.1', '--port', '0',
        '--server', server, '--subpaths', 'project',
    ]
    with run_panel_serve(args, cwd=project) as p:
        base = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (http://127\.0\.0\.1:\d+)/'))[0]
        root_resp = requests.get(f'{base}/project', timeout=10)
        assert root_resp.status_code == 200
        assert '<title>Outer Project</title>' in root_resp.text
        assert '<title>Child Project</title>' not in root_resp.text

        nested_resp = requests.get(f'{base}/project/nested', timeout=10)
        assert nested_resp.status_code == 200
        assert '<title>Outer Project</title>' in nested_resp.text

        other_resp = requests.get(f'{base}/other', timeout=10)
        assert other_resp.status_code == 200
        assert '<title>Other App</title>' in other_resp.text
        assert requests.get(f'{base}/other/nested', timeout=10).status_code == 404


@pytest.mark.parametrize(
    ('cli_args', 'has_other'),
    [
        (['--glob', '--subpaths', 'proj*'], False),
        (['--glob', 'proj*', '--subpaths'], False),
        (['--glob', '--subpaths', 'project', 'proj*', 'other.py'], True),
    ],
    ids=['subpaths_before_glob', 'subpaths_after_glob', 'selector_and_glob'],
)
def test_serve_subpaths_glob_directory_app(server, tmp_path, cli_args, has_other):
    """panel serve --glob with --subpaths serves matched directory apps in either argument order."""
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'main.py').write_text(
        "import panel as pn; pn.pane.Markdown('from proj').servable(title='Proj App')\n"
    )
    (tmp_path / 'other.py').write_text(
        "import panel as pn; pn.pane.Markdown('from other').servable(title='Other App')\n"
    )

    args = ['--address', '127.0.0.1', '--port', '0', '--server', server, *cli_args]
    with run_panel_serve(args, cwd=tmp_path) as p:
        base = wait_for_regex(p.stdout, re.compile(r'Bokeh app running at: (http://127\.0\.0\.1:\d+)/'))[0]
        proj_resp = requests.get(f'{base}/project', timeout=10)
        assert proj_resp.status_code == 200
        assert '<title>Proj App</title>' in proj_resp.text
        assert requests.get(f'{base}/project/nested', timeout=10).status_code == 200
        if has_other:
            assert requests.get(f'{base}/other', timeout=10).status_code == 200
            assert requests.get(f'{base}/other/nested', timeout=10).status_code == 404


def test_serve_subpaths_warns_for_unknown_application(monkeypatch):
    import argparse

    from panel.command.serve import Serve

    warnings = []
    monkeypatch.setattr(
        'panel.command.serve.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    parser = argparse.ArgumentParser()
    subcommand = Serve(parser=parser)
    args = parser.parse_args(['--subpaths', 'missing'])
    subcommand.customize_applications(args, {'/hub': object()})
    assert len(warnings) == 1
    assert "'missing'" in warnings[0] and "'hub'" in warnings[0]


@pytest.mark.parametrize('cli,expected', [
    ([], False),
    (['--websocket-nodelay'], True),
])
def test_serve_customize_kwargs_websocket_nodelay(cli, expected):
    import argparse

    from panel.command.serve import Serve

    parser = argparse.ArgumentParser()
    subcommand = Serve(parser=parser)
    args = parser.parse_args(cli)
    kwargs = subcommand.customize_kwargs(args, {})
    assert kwargs['websocket_nodelay'] is expected
