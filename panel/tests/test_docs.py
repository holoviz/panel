"""
The ref_available tests verify that all of the panes, layouts, and widgets defined by panel are
represented in the reference gallery.

The doc_available tests check that python in markdown files can be run top to bottom.

The tutorial tests check the apps in examples/tutorials that the tutorial pages include:
each app.py builds without errors or warnings, each test_app.py passes, and the code
blocks on the pages agree with the files they include.

"""
import ast
import importlib.util
import logging
import os
import re
import runpy
import subprocess
import sys
import tempfile
import warnings

from inspect import isclass
from pathlib import Path
from types import SimpleNamespace

import pytest

import panel as pn

from panel.tests.util import global_design, import_panel_ui, set_global_design

pytestmark = pytest.mark.docs

REF_PATH = Path(__file__).parents[2] / "examples" / "reference"
ref_available = pytest.mark.skipif(not REF_PATH.is_dir(), reason="folder 'examples/reference' not found")

CLASSIC_PAGES = {
    (path.parent.name, path.stem) for path in REF_PATH.glob("*/*.ipynb") if path.parent.name != "templates"
} - {
    ("panes", "Alert"),          # superseded by layouts/Alert
    ("panes", "VTKJS"),          # internal class behind the VTK factory
    ("widgets", "DataFrame"),    # deprecated in favour of Tabulator
    ("global", "Notifications"), # global section is omitted from the panel.ui gallery
}

REPO_PATH = Path(__file__).parents[2]
REPO_RAW_URL = "https://raw.githubusercontent.com/holoviz/panel/main/"
DOC_PATH = REPO_PATH / "doc"
IGNORED = ['vtk']
doc_files = [
    df for df in sorted(DOC_PATH.rglob("*.md"))
    if not any(ig in str(df.relative_to(DOC_PATH)).lower() for ig in IGNORED)
]
doc_available = pytest.mark.skipif(not DOC_PATH.is_dir(), reason="folder 'doc' not found")

ALLOWED_NO_DOCS_MODULES = ("scipy", ) # TODO(3.15): Until release

TUTORIALS_PATH = REPO_PATH / "examples" / "tutorials"
tutorial_apps = sorted(TUTORIALS_PATH.rglob("app.py"))
tutorial_tests = sorted(TUTORIALS_PATH.rglob("test_app.py"))
tutorials_available = pytest.mark.skipif(
    not TUTORIALS_PATH.is_dir(), reason="folder 'examples/tutorials' not found"
)

FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
LITERALINCLUDE_RE = re.compile(
    r"^(`{3,})\{literalinclude\}\s+(\S+)\s*\n((?::\w[\w-]*:.*\n)*)\1[ \t]*$", re.M
)

@ref_available
def test_layouts_are_in_reference_gallery():
    exceptions = {"ListPanel", "Panel"}
    docs = {f.with_suffix("").name for f in (REF_PATH / "layouts").iterdir()}

    def is_panel_layout(attr):
        layout = getattr(pn.layout, attr)
        return isclass(layout) and issubclass(layout, pn.layout.Panel)

    layouts = set(filter(is_panel_layout, dir(pn.layout)))
    assert layouts - exceptions - docs == set()


@ref_available
def test_widgets_are_in_reference_gallery():
    exceptions = {"Ace", "CompositeWidget", "Widget", "ToggleGroup", "NumberInput", "Spinner"}
    docs = {
        f.with_suffix("").name
        for g in ("indicators", "widgets")
        for f in (REF_PATH / g).iterdir()
    }

    def is_panel_widget(attr):
        widget = getattr(pn.widgets, attr)
        return isclass(widget) and issubclass(widget, pn.widgets.Widget)

    widgets = set(filter(is_panel_widget, dir(pn.widgets)))
    assert widgets - exceptions - docs == set()


@ref_available
def test_panes_are_in_reference_gallery():
    exceptions = {
        "PaneBase", "Pane", "YT", "RGGPlot", "Interactive", "ICO", "Image",
        "IPyLeaflet", "ParamFunction", "ParamMethod", "ParamRef"
    }
    docs = {f.with_suffix("").name for f in (REF_PATH / "panes").iterdir()}

    def is_panel_pane(attr):
        pane = getattr(pn.pane, attr)
        return isclass(pane) and issubclass(pane, pn.pane.PaneBase)

    panes = set(filter(is_panel_pane, dir(pn.pane)))
    assert panes - exceptions - docs == set()


def find_indexed(index):
    indexed = []
    toctree = False
    for line in index.read_text(encoding="utf-8").split('\n'):
        if line == '```{toctree}':
            toctree = True
        elif not toctree:
            continue
        elif line.startswith('```'):
            toctree = False
        elif line and not line.startswith(':'):
            if '<' in line:
                line = line[line.index('<')+1:].rstrip('>')
            indexed.append(line)
    return indexed

@doc_available
@pytest.mark.parametrize(
    "doc_file", doc_files, ids=[str(f.relative_to(DOC_PATH)) for f in doc_files]
)
def test_markdown_indexed(doc_file):
    # Check all non-index and example files are indexed
    if str(doc_file).endswith('index.md') or doc_file.parent.name == 'examples':
        return
    index_page = doc_file.parent / 'index.md'
    filename = doc_file.name[:-3]
    if index_page.is_file():
        indexed = find_indexed(index_page)
        assert filename in indexed
    else:
        parent_name = doc_file.parent.name
        index_page = doc_file.parent.parent / f'{parent_name}.md'
        if not index_page.is_file():
            index_page = doc_file.parent.parent / 'index.md'
        indexed = find_indexed(index_page)
        assert f'{parent_name}/{filename}' in indexed

@doc_available
@pytest.mark.parametrize(
    "file", doc_files, ids=[str(f.relative_to(DOC_PATH)) for f in doc_files]
)
async def test_markdown_codeblocks(file, tmp_path, panel_ui):
    # The docs use pn.ui throughout, which has to be imported without its
    # side effects leaking into the classic suite.
    from markdown_it import MarkdownIt

    exceptions = ("await", "pn.serve", "django", "raise", "display(")

    md_ast = MarkdownIt().parse(file.read_text(encoding="utf-8"))
    lines = ""
    for n in md_ast:
        if n.tag == "code" and n.info is not None:
            if "pyodide" in n.info.lower():
                if ">>>" not in n.content:
                    lines += n.content
    if not lines:
        return

    ast.parse(lines)

    if any(w in lines for w in exceptions):
        return

    # GitHub rate limits the parallel workers of a CI runner
    lines = re.sub(
        re.escape(REPO_RAW_URL) + r'''([^"'\s]+)''',
        lambda m: (REPO_PATH / m[1]).as_posix() if (REPO_PATH / m[1]).is_file() else m[0],
        lines
    )

    mod = tmp_path / f'{file.stem}.py'

    with open(mod, 'w', encoding='utf-8') as f:
        f.writelines(lines)

    # Outside a session pn.state.template applies the template's design
    # globally, which for template='page' is the Material design.
    prior_design = global_design()
    try:
        runpy.run_path(str(mod), run_name="__main__")
    except ModuleNotFoundError as e:
        if e.name not in ALLOWED_NO_DOCS_MODULES:
            raise e
    finally:
        set_global_design(prior_design)


@doc_available
@pytest.mark.parametrize(
    "file", doc_files, ids=[str(f.relative_to(DOC_PATH)) for f in doc_files]
)
def test_colon_blocks_symmetric(file):
    stack = []
    for i, line in enumerate(file.read_text(encoding='utf-8').splitlines(), 1):
        if ':::::' in line:
            # Not checking triple nesting
            stack.clear()
            break
        elif '::::' in line:
            if stack:
                assert stack[-1] == '::::', f'Expected ::: on line {i}, found ::::'
                stack.pop()
            else:
                stack.append('::::')
        elif ':::' in line:
            if not stack or stack[-1] == '::::':
                stack.append(':::')
            else:
                stack.pop()
    assert not stack, 'Colon blocks were not symmetric, ensure all blocks were closed'


@doc_available
@pytest.mark.parametrize(
    "file", doc_files, ids=[str(f.relative_to(DOC_PATH)) for f in doc_files]
)
def test_code_fences_closed(file):
    open_fence = None
    for i, line in enumerate(file.read_text(encoding='utf-8').splitlines(), 1):
        if not (m := FENCE_RE.match(line)):
            continue
        fence, info = m.groups()
        if open_fence is None:
            open_fence = (fence, i)
        elif fence[0] == open_fence[0][0] and len(fence) >= len(open_fence[0]) and not info.strip():
            open_fence = None
    assert open_fence is None, f'Code fence opened on line {open_fence[1]} is never closed'


def _literalincludes(file):
    for m in LITERALINCLUDE_RE.finditer(file.read_text(encoding='utf-8')):
        options = dict(
            re.match(r":([\w-]+):\s*(.*)", line).groups()
            for line in m[3].splitlines()
        )
        yield (file.parent / m[2]).resolve(), options


def _code_blocks(file):
    from markdown_it import MarkdownIt

    for node in MarkdownIt().parse(file.read_text(encoding="utf-8")):
        info = (node.info or '').strip().lower()
        if node.tag == "code" and info in ("python", "{pyodide}"):
            yield node.content


tutorial_pages = [
    f for f in doc_files
    if 'tutorials' in f.parts and '{literalinclude}' in f.read_text(encoding='utf-8')
]


@doc_available
@pytest.mark.parametrize(
    "file", tutorial_pages, ids=[str(f.relative_to(DOC_PATH)) for f in tutorial_pages]
)
def test_tutorial_includes_match_files(file):
    definitions = {}
    for path, options in _literalincludes(file):
        assert path.is_file(), f"{file.name} includes {path}, which does not exist"
        if path.suffix != '.py':
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        nodes = {
            node.name: node for node in tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        if 'pyobject' in options:
            assert options['pyobject'] in nodes, f"{path.name} has no {options['pyobject']}"
        else:
            definitions.update(nodes)

    # Snippets that walk through the included code must not drift from it
    for block in _code_blocks(file):
        try:
            tree = ast.parse(block)
        except SyntaxError:
            continue
        for node in tree.body:
            name = getattr(node, 'name', None)
            if name in definitions:
                assert ast.dump(node) == ast.dump(definitions[name]), (
                    f"The code block defining {name!r} differs from the included file"
                )


def _app_id(path):
    return path.parent.relative_to(TUTORIALS_PATH).as_posix()


@tutorials_available
@pytest.mark.parametrize("app", tutorial_apps, ids=[_app_id(a) for a in tutorial_apps])
def test_tutorial_app_builds(app, panel_ui, caplog, monkeypatch):
    from bokeh.document import Document

    from panel.io.application import build_single_handler_application
    from panel.io.document import MockSessionContext
    from panel.io.state import set_curdoc, state

    monkeypatch.chdir(app.parent)
    monkeypatch.syspath_prepend(str(app.parent))
    modules = set(sys.modules)
    prior_design = global_design()
    application = build_single_handler_application(app)
    handler = application.handlers[0]
    doc = Document()
    # The same mock session that `panel convert` builds apps in
    doc._session_context = lambda: MockSessionContext(document=doc)
    try:
        # Other doc tests may leave a global template behind
        with (
            warnings.catch_warnings(), caplog.at_level(logging.WARNING),
            pn.config.set(template=None), set_curdoc(doc)
        ):
            warnings.simplefilter('error')
            application.initialize_document(doc)
            state._on_load(None)
    finally:
        set_global_design(prior_design)
        # Apps in different folders may have helper modules of the same name
        for name in set(sys.modules) - modules:
            module_file = getattr(sys.modules[name], '__file__', None) or ''
            if module_file.startswith(str(app.parent)):
                del sys.modules[name]

    assert not handler.failed, handler.error_detail
    assert doc.roots, f"{_app_id(app)} did not mark anything as servable"
    # Bokeh's layout validation, e.g. a fixed sizing mode without a height, does not make an app wrong
    messages = [
        r.getMessage() for r in caplog.records
        if r.levelno >= logging.WARNING and not r.name.startswith('bokeh.core.validation')
    ]
    assert not messages, f"{_app_id(app)} logged: {messages}"


@tutorials_available
@pytest.mark.parametrize("test_file", tutorial_tests, ids=[_app_id(t) for t in tutorial_tests])
def test_tutorial_app_tests(test_file):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(REPO_PATH), os.environ.get('PYTHONPATH')])))
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", test_file.name, "-p", "no:cacheprovider",
            "--rootdir", str(test_file.parent), "--confcutdir", str(test_file.parent),
            "-W", "error", "-q", "--color=no",
        ],
        cwd=test_file.parent, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@tutorials_available
@doc_available
def test_tutorial_apps_are_included():
    included = {path for page in doc_files for path, _ in _literalincludes(page)}
    orphans = [_app_id(app) for app in tutorial_apps if app.resolve() not in included]
    assert not orphans, f"No tutorial page includes the app.py of {orphans}"


def _ui_reference():
    path = DOC_PATH / "_ext" / "ui_reference.py"
    spec = importlib.util.spec_from_file_location("_panel_docs_ui_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@doc_available
def test_ui_reference_plain_page(panel_ui, tmp_path):
    import nbformat
    nb = nbformat.v4.new_notebook(cells=[
        nbformat.v4.new_markdown_cell(
            "See [JSComponent](JSComponent.ipynb#examples), [Viewer](Viewer.md), "
            "[guide](../../how_to/index.ipynb) and ![image](assets/logo.ipynb)."
        ),
        nbformat.v4.new_code_cell("import panel as pn"),
        nbformat.v4.new_code_cell('md = """\n```python\nx = 1\n```\n"""'),
    ])
    notebook = tmp_path / "custom_components" / "Example.ipynb"
    notebook.parent.mkdir()
    nbformat.write(nb, notebook)

    page = _ui_reference()._notebook_page(notebook, panel_ui)

    assert "[JSComponent](JSComponent.md#examples)" in page
    assert "[Viewer](Viewer.md)" in page
    assert "[guide](../../how_to/index.ipynb)" in page
    assert "![image](assets/logo.ipynb)" in page
    assert "```{pyodide}\nimport panel as pn\nimport panel.ui\n```" in page
    assert '````{pyodide}\nmd = """\n```python' in page


def _write_notebook(path, *cells):
    import nbformat
    nb = nbformat.v4.new_notebook(cells=[
        nbformat.v4.new_code_cell(cell) if kind == "code" else nbformat.v4.new_markdown_cell(cell)
        for kind, cell in cells
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, path)
    return path


@doc_available
@pytest.mark.parametrize("code, expected", [
    ("import panel as pn\npn.ui.Dialog()", "import panel as pn\nimport panel.ui\npn.ui.Dialog()"),
    ("import panel\npanel.ui.Dialog()", "import panel\nimport panel.ui\npanel.ui.Dialog()"),
    ("import panel.ui\npanel.ui.Dialog()", "import panel.ui\npanel.ui.Dialog()"),
    ("import panel.ui as ui\nui.Dialog()", "import panel.ui as ui\nui.Dialog()"),
    ("from panel.ui import Dialog\nDialog()", "from panel.ui import Dialog\nDialog()"),
    ("from panel.ui import Dialog as D\nD", "from panel.ui import Dialog as D\nD"),
    ("from panel.ui.layout import Dialog\nDialog()", "from panel.ui.layout import Dialog\nDialog()"),
    ("import panel as pn\npn.ui.layout.Dialog()", "import panel as pn\nimport panel.ui\npn.ui.layout.Dialog()"),
])
def test_ui_reference_material_page_uses_panel_ui(panel_ui, tmp_path, code, expected):
    notebook = _write_notebook(
        tmp_path / "layouts" / "Dialog.ipynb",
        ("markdown", "Open it with a [Button](../widgets/Button.ipynb)."),
        ("code", code),
    )
    _write_notebook(tmp_path / "widgets" / "Button.ipynb", ("code", "import panel as pn"))

    page = _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)

    assert f"```{{pyodide}}\n{expected}\n```" in page
    assert "[Button](../widgets/Button)" in page


@doc_available
@pytest.mark.parametrize("code", [
    "pn.ui.Dialog()",
    "import panel\npn.ui.Dialog()",
])
def test_ui_reference_material_page_rejects_unbound_panel(panel_ui, tmp_path, code):
    notebook = _write_notebook(tmp_path / "layouts" / "Dialog.ipynb", ("code", code))

    with pytest.raises(ValueError, match="without importing"):
        _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)


@doc_available
@pytest.mark.parametrize("code", [
    "pn.ui.Dialog = None",
    "del pn.ui.Dialog",
    "from panel.ui import Dialog\nDialog = None",
    "import panel_material_ui as pmui\npmui.Dialog = None",
    "import panel_material_ui as pmui\ndel pmui.widgets.Dialog",
])
def test_ui_reference_material_page_rejects_reassigned_components(panel_ui, tmp_path, code):
    notebook = _write_notebook(
        tmp_path / "layouts" / "Dialog.ipynb",
        ("code", "import panel as pn"),
        ("code", code),
    )

    with pytest.raises(ValueError, match="reassigned"):
        _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)


@doc_available
@pytest.mark.parametrize("imports, child, rewritten", [
    ("", "pn.ui.widgets.Button()", "pn.ui.widgets.Button()"),
    ("from panel.ui import Button as B\n", "B()", "B()"),
    ("from panel.ui import widgets\n", "widgets.Button()", "widgets.Button()"),
])
def test_ui_reference_material_page_mixes_pmui_and_ui_namespaces(panel_ui, tmp_path, imports, child, rewritten):
    notebook = _write_notebook(
        tmp_path / "layouts" / "Dialog.ipynb",
        ("code", f"import panel as pn\nimport panel_material_ui as pmui\n{imports}pn.extension()"),
        ("code", f"pmui.Dialog({child})"),
    )

    page = _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)

    assert f"pn.ui.Dialog({rewritten})" in page


@doc_available
def test_ui_reference_material_page_binds_pn_for_pmui_only_imports(panel_ui, tmp_path):
    notebook = _write_notebook(
        tmp_path / "layouts" / "Dialog.ipynb",
        ("code", "import panel_material_ui as pmui\npmui.Dialog()"),
    )

    page = _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)

    assert "import panel.ui, panel as pn\npn.ui.Dialog()" in page


@doc_available
@pytest.mark.parametrize("cells", [
    (
        "import panel",
        "def example(pn):\n    import panel_material_ui as pmui\n    return pmui.Dialog()\nexample(panel)",
    ),
    (
        "def example():\n    from panel_material_ui import COLORS, Dialog\n    return Dialog()\nexample()",
    ),
    ("import panel_material_ui as pmui", "pmui.Dialog()", "import panel as pn"),
])
def test_ui_reference_notebook_codes_run_in_order(panel_ui, tmp_path, cells):
    notebook = _write_notebook(tmp_path / "Dialog.ipynb", *(("code", cell) for cell in cells))
    module = _ui_reference()

    codes, _ = module._notebook_codes(module._cells(notebook), panel_ui)

    namespace = {}
    for code in codes:
        exec(compile(code, str(notebook), "exec"), namespace)


@doc_available
@pytest.mark.parametrize("statement", ["import panel_material_ui as pmui", "from panel_material_ui import Dialog"])
def test_ui_reference_notebook_codes_keep_global_pn(panel_ui, tmp_path, statement):
    call = "pmui.Dialog()" if "as pmui" in statement else "Dialog()"
    notebook = _write_notebook(
        tmp_path / "Dialog.ipynb",
        ("code", "import panel as pn"),
        ("code", f"def show():\n    pn.extension()\n    {statement}\n    return {call}\nshow()"),
    )
    module = _ui_reference()

    codes, used = module._notebook_codes(module._cells(notebook), panel_ui)

    namespace = {}
    for code in codes:
        exec(compile(code, str(notebook), "exec"), namespace)
    assert used == {"Dialog"}


@doc_available
def test_ui_reference_notebook_codes_provide_pn_at_notebook_scope(panel_ui, tmp_path):
    notebook = _write_notebook(
        tmp_path / "Dialog.ipynb",
        ("code", "def show():\n    pn.extension()\n    from panel_material_ui import Dialog\n    return Dialog()"),
        ("code", "show()\npn.ui.Dialog()"),
    )
    module = _ui_reference()

    codes, _ = module._notebook_codes(module._cells(notebook), panel_ui)

    assert codes[0].startswith("import panel as pn\n")
    namespace = {}
    for code in codes:
        exec(compile(code, str(notebook), "exec"), namespace)


@doc_available
@pytest.mark.parametrize("first, second, used", [
    ("Dialog", "Button", {"Dialog"}),
    ("Button", "Dialog", {"Button"}),
])
def test_ui_reference_notebook_codes_follow_alias_order(panel_ui, tmp_path, first, second, used):
    notebook = _write_notebook(
        tmp_path / "Dialog.ipynb",
        ("code", f"from panel.ui import {first} as D"),
        ("code", "example = D()"),
        ("code", f"from panel.ui import {second} as D"),
    )
    module = _ui_reference()

    assert module._notebook_codes(module._cells(notebook), panel_ui)[1] == used


@doc_available
@pytest.mark.parametrize("cells", [
    ("pn.ui.Dialog()", "import panel as pn"),
    ("def load():\n    import panel as pn", "pn.ui.Dialog()"),
    ("import panel as pn\npn = None", "pn.ui.Dialog()"),
    ("import panel_material_ui as pmui\npn = None\npmui.Dialog()",),
])
def test_ui_reference_material_page_rejects_unavailable_bindings(panel_ui, tmp_path, cells):
    notebook = _write_notebook(tmp_path / "layouts" / "Dialog.ipynb", *(("code", cell) for cell in cells))

    with pytest.raises(ValueError, match="without importing"):
        _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)


@doc_available
@pytest.mark.parametrize("code", [
    "import panel as pn\npn.ui.layout.modal.Dialog()",
    "from panel.ui.layout.modal import Dialog as D\nD()",
])
def test_ui_reference_material_page_ignores_unexported_imports(panel_ui, tmp_path, code):
    notebook = _write_notebook(tmp_path / "layouts" / "Dialog.ipynb", ("code", code))

    with pytest.raises(ValueError, match="does not demonstrate"):
        _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)


@doc_available
def test_ui_reference_material_page_mixes_pmui_and_panel_ui(panel_ui, tmp_path):
    notebook = _write_notebook(
        tmp_path / "widgets" / "Button.ipynb",
        ("code", "import panel as pn\nimport panel_material_ui as pmui\npn.extension()"),
        ("code", "pmui.Row(pmui.Button(label='A'), pn.ui.TextInput(label='B'))"),
    )

    page = _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)

    assert "pmui" not in page
    assert "pn.ui.Row(pn.ui.Button(label='A'), pn.ui.TextInput(label='B'))" in page


@doc_available
@pytest.mark.parametrize("code", [
    "pn.ui.NotAComponent()",
    "pn.ui.widgets.NotAComponent()",
    "from panel.ui import NotAComponent",
    "from panel.ui.widgets import NotAComponent",
])
def test_ui_reference_material_page_rejects_unknown_panel_ui_names(panel_ui, tmp_path, code):
    notebook = _write_notebook(
        tmp_path / "layouts" / "Dialog.ipynb",
        ("code", "import panel as pn"),
        ("code", f"{code}\npn.ui.Dialog()"),
    )

    with pytest.raises(ValueError, match="NotAComponent"):
        _ui_reference()._notebook_page(notebook, panel_ui, notebook.stem)


@ref_available
@doc_available
def test_ui_reference_custom_component_links_resolve(panel_ui):
    ui_reference = _ui_reference()
    notebooks = sorted((REF_PATH / ui_reference.CUSTOM_SECTION).glob("*.ipynb"))
    assert notebooks
    page_dir = DOC_PATH / "reference" / ui_reference.CUSTOM_SECTION
    for notebook in notebooks:
        page = ui_reference._notebook_page(notebook, panel_ui)
        for target in re.findall(r"(?<!!)\]\(([^)#\s]+)(?:#[^)]*)?\)", page):
            if "://" in target or target.startswith("mailto:"):
                continue
            resolved = (page_dir / target).resolve()
            sibling = REF_PATH / ui_reference.CUSTOM_SECTION / Path(target).with_suffix(".ipynb").name
            assert resolved.is_file() or (resolved.parent == page_dir and sibling.is_file()), (
                f"{notebook.name} links to missing page {target}"
            )


@doc_available
def test_ui_reference_is_component(panel_ui):
    ui_reference = _ui_reference()

    class FactoryComponent:
        def __new__(cls, obj):
            return panel_ui.Str(obj)

    class Helper:
        pass

    assert ui_reference._is_component(panel_ui.Folium)
    assert ui_reference._is_component(FactoryComponent)
    assert not ui_reference._is_component(Helper)
    assert not ui_reference._is_component(panel_ui.panel)

    if hasattr(panel_ui, "VTK"):
        assert ui_reference._is_component(panel_ui.VTK)
        components = {(section, name) for section, name, _ in ui_reference.ui_components()}
        assert ("panes", "VTK") in components


@pytest.fixture(scope="module")
def ui_reference_material(tmp_path_factory):
    # conftest.py removes PANEL_* variables before collecting tests.
    if source := os.environ.get("PMUI_REFERENCE_SOURCE"):
        config = SimpleNamespace(ui_reference_pmui_source=source)
        return _ui_reference()._material_examples(SimpleNamespace(config=config))
    # Wheels omit the PMUI examples. Keep the Dialog regression reproducible offline.
    tmp_path = tmp_path_factory.mktemp("pmui")
    _write_notebook(
        tmp_path / "layouts/Dialog.ipynb",
        ("code", "import panel as pn\npn.extension()"),
        ("code", "close = pn.ui.Button(label='Close')\ndialog = pn.ui.Dialog('# This is a dialog', close)\n"
                 "pn.ui.Column(dialog).preview()"),
    )
    return tmp_path


@pytest.fixture(scope="module")
def ui_reference_pages(ui_reference_material):
    import_panel_ui()
    pages = {}
    for section, name, content, classic in _ui_reference().reference_pages(REF_PATH, ui_reference_material):
        assert classic is None, (section, name)
        pages[section, name] = content
    return pages


@ref_available
@doc_available
def test_ui_reference_covers_classic_gallery(panel_ui, ui_reference_pages):
    ui_reference = _ui_reference()
    pages = ui_reference_pages
    discovered = {
        (section, name) for section, name, _ in ui_reference.ui_components()
    } | {
        (ui_reference.CUSTOM_SECTION, nb.stem)
        for nb in (REF_PATH / ui_reference.CUSTOM_SECTION).glob("*.ipynb")
    }
    assert CLASSIC_PAGES <= discovered
    assert CLASSIC_PAGES <= pages.keys()
    for section, name in CLASSIC_PAGES:
        assert "{pyodide}" in pages[section, name], name

    allowed = {
        "HoloViews": {"pn.layout.Panel"}, "Reacton": {"pn.layout.Panel"},
        "Textual": {"pn.template.FastListTemplate"},
    }
    for (section, name), page in pages.items():
        if "{pyodide}" not in page:
            continue
        if section != ui_reference.CUSTOM_SECTION:
            assert re.search(rf"\bpn\.ui\.{name}\b", page), name
        remaining = set(re.findall(r"\bpn\.(?:widgets|pane|layout|indicators|chat|template)\.\w+", page))
        assert remaining <= allowed.get(name, set()), name
        if name == "NestedSelect":
            assert "layout=pn.Row" in page
            page = page.replace("layout=pn.Row", "", 1)
        assert not set(re.findall(r"\bpn\.(\w+)", page)).intersection(panel_ui.__all__), name
        assert "../classic/" not in page

    assert "pn.ui.Markdown.param.code_theme" in pages["panes", "Markdown"]
    assert "[PNG](PNG)" in pages["panes", "Image"]
    assert "pn.ui.Column(" in pages["layouts", "GridStack"]
    assert "debug_info.btns" not in pages["widgets", "Debugger"]
    assert "floppy disk" not in pages["widgets", "Debugger"]


@doc_available
def test_ui_reference_material_page_rewrites_classic_examples_and_links(panel_ui, tmp_path):
    path = _write_notebook(
        tmp_path / "widgets/IconButton.ipynb",
        ("markdown", "Use `pn.Row` with [a page](../page/Page.ipynb#header) and `pmui.IconButton`."),
        ("code", "import panel as pn\nimport panel_material_ui as pmui"),
        ("code", "pn.Row(pmui.IconButton(icon='save'), pn.widgets.TextInput())"),
    )
    page = _ui_reference()._notebook_page(path, panel_ui, "ButtonIcon")
    assert "Use `pn.ui.Row` with [a page](../templates/Page#header) and `pn.ui.ButtonIcon`." in page
    assert "pn.ui.Row(pn.ui.ButtonIcon(icon='save'), pn.ui.TextInput())" in page


@ref_available
@doc_available
def test_ui_reference_banners(panel_ui, tmp_path):
    module = _ui_reference()
    config = {"examples_dir": str(REF_PATH.parent), "galleries": {"reference/classic": {"source": "reference"}}}
    app = SimpleNamespace(
        config=SimpleNamespace(nbsite_gallery_conf=config), builder=SimpleNamespace(srcdir=tmp_path),
        _ui_reference_material=tmp_path,
    )
    module.generate_ui_reference(app)

    reference = tmp_path / "reference"
    markdown = (reference / "panes/Markdown.md").read_text(encoding="utf-8")
    assert "`pn.ui.Markdown` is the same component as `pn.pane.Markdown`" in markdown
    assert "(../classic/panes/Markdown.md)" in markdown
    assert "http-equiv" not in markdown
    modal = (reference / "layouts/Modal.md").read_text(encoding="utf-8")
    assert "`pn.ui.Modal` supersedes `pn.layout.Modal`" in modal
    assert "(../classic/layouts/Modal.md)" in modal
    assert not (reference / "classic").exists()


@ref_available
@doc_available
def test_ui_reference_preserves_classic_sources(panel_ui, ui_reference_material):
    originals = {p: p.read_bytes() for p in REF_PATH.glob("*/*.ipynb")}
    list(_ui_reference().reference_pages(REF_PATH, ui_reference_material))
    for path, contents in originals.items():
        assert path.read_bytes() == contents, path


@ref_available
@doc_available
@pytest.mark.filterwarnings("ignore:.*MystReferenceResolver.app.*:PendingDeprecationWarning")
def test_ui_reference_classic_links_resolve_after_parsing(tmp_path, request):
    pytest.importorskip("myst_parser")
    sphinx_testing = pytest.importorskip("sphinx.testing.util")

    src = tmp_path / "src"
    classic = src / "reference/classic"
    (classic / "panes").mkdir(parents=True)
    (classic / "widgets").mkdir()
    (src / "how_to").mkdir()
    (src / "assets").mkdir()
    (src / "conf.py").write_text(
        'extensions = ["myst_parser"]\nmyst_heading_anchors = 2\nroot_doc = "reference/classic/panes/LaTeX"\n',
        encoding="utf-8",
    )
    (src / "how_to/size.md").write_text("# Size\n\n## Width", encoding="utf-8")
    (classic / "widgets/Tabulator.md").write_text("# Tabulator", encoding="utf-8")
    image = (REF_PATH.parent / "assets/panel-sympy.png").read_bytes()
    (src / "assets/panel-sympy.png").write_bytes(image)
    source = (
        "# LaTeX\n\n[Guide](../../how_to/size.md#width)\n\n[Widget](../widgets/Tabulator.md)\n\n"
        "[Panelite](https://panelite.holoviz.org/lab?path=/reference/panes/LaTeX.ipynb)\n\n"
        "![Sympy](../../assets/panel-sympy.png)\n"
    )
    (classic / "panes/LaTeX.md").write_text(source, encoding="utf-8")

    app = sphinx_testing.SphinxTestApp(srcdir=src)
    request.addfinalizer(app.cleanup)
    out = app.outdir
    # Register after builder-inited so nbsite doesn't generate the entire gallery.
    _ui_reference().setup(app)
    app.build()

    html = (out / "reference/classic/panes/LaTeX.html").read_text(encoding="utf-8")
    assert 'href="../../../how_to/size.html#width"' in html
    assert 'href="../widgets/Tabulator.html"' in html
    assert '?path=/reference/classic/panes/LaTeX.ipynb"' in html
    assert 'src="../../../_images/panel-sympy.png"' in html
    assert (out / "_images/panel-sympy.png").read_bytes() == image
    assert (out / "_sources/reference/classic/panes/LaTeX.md.txt").read_text(encoding="utf-8") == source


@ref_available
@doc_available
@pytest.mark.filterwarnings(
    "default::DeprecationWarning", "default::PendingDeprecationWarning",
    "default:CartoDB tiles now require an API key", "default:Series.values returning an ndarray",
)
@pytest.mark.parametrize("section, name", sorted(CLASSIC_PAGES) + [("layouts", "Dialog")])
def test_ui_reference_examples_execute(ui_reference_pages, section, name, tmp_path, monkeypatch):
    from markdown_it import MarkdownIt

    if not os.environ.get("PMUI_REFERENCE_SOURCE") and name in {
        "CheckButtonGroup", "DateRangeSlider", "DatetimeRangeSlider", "FloatPanel", "MenuButton", "Progress",
        "RadioButtonGroup",
    }:
        pytest.skip(f"{name} needs its PMUI notebook, not the classic API example")

    monkeypatch.chdir(tmp_path)
    if name == "FileDownload":
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        notebook = REF_PATH / "widgets/FileDownload.ipynb"
        (tmp_path / notebook.name).write_bytes(notebook.read_bytes())
    elif name == "Terminal":
        from panel.widgets.terminal import TerminalSubprocess

        # Don't fork the pytest worker or redirect its output.
        monkeypatch.setattr(TerminalSubprocess, "run", lambda *args: None)
        monkeypatch.setattr(sys, "__stdout__", sys.stdout)
        logger = logging.getLogger("terminal")
        monkeypatch.setattr(logger, "handlers", [])
        monkeypatch.setattr(logger, "level", logging.DEBUG)

    page = ui_reference_pages[section, name]
    namespace = {}
    try:
        for block in MarkdownIt().parse(page):
            if block.info == "{pyodide}":
                exec(compile(block.content, name, "exec"), namespace)
        assert namespace["pn"] is pn
    except ModuleNotFoundError as e:
        if not e.name or e.name.split(".")[0] in {"panel", "panel_material_ui"}:
            raise
        pytest.skip(f"Missing optional dependency: {e.name}")
    finally:
        if name == "Tabulator" and "con" in namespace:
            namespace["con"].close()
        if name == "FileDownload" and "tmp" in namespace:
            namespace["tmp"].close()
