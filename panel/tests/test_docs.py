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
import warnings

from inspect import isclass
from pathlib import Path

import pytest

import panel as pn

from panel.tests.util import global_design, set_global_design

pytestmark = pytest.mark.docs

REF_PATH = Path(__file__).parents[2] / "examples" / "reference"
ref_available = pytest.mark.skipif(not REF_PATH.is_dir(), reason="folder 'examples/reference' not found")

REPO_PATH = Path(__file__).parents[2]
REPO_RAW_URL = "https://raw.githubusercontent.com/holoviz/panel/main/"
DOC_PATH = REPO_PATH / "doc"
IGNORED = ['vtk']
doc_files = [df for df in sorted(DOC_PATH.rglob("*.md")) if not any(ig in str(df).lower() for ig in IGNORED)]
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
def test_ui_reference_plain_page(tmp_path):
    import nbformat
    nb = nbformat.v4.new_notebook(cells=[
        nbformat.v4.new_markdown_cell(
            "See [JSComponent](JSComponent.ipynb#examples), [Viewer](Viewer.md), "
            "[guide](../../how_to/index.ipynb) and ![image](assets/logo.ipynb)."
        ),
        nbformat.v4.new_code_cell("import panel as pn"),
        nbformat.v4.new_code_cell('md = """\n```python\nx = 1\n```\n"""'),
    ])
    notebook = tmp_path / "Example.ipynb"
    nbformat.write(nb, notebook)

    page = _ui_reference()._plain_page(notebook)

    assert "[JSComponent](JSComponent.md#examples)" in page
    assert "[Viewer](Viewer.md)" in page
    assert "[guide](../../how_to/index.ipynb)" in page
    assert "![image](assets/logo.ipynb)" in page
    assert "```{pyodide}\nimport panel as pn\n```" in page
    assert '````{pyodide}\nmd = """\n```python' in page


def _material_notebook(tmp_path, *sources, name="Dialog"):
    import nbformat
    nb = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell(source) for source in sources])
    notebook = tmp_path / "layouts" / f"{name}.ipynb"
    notebook.parent.mkdir(exist_ok=True)
    nbformat.write(nb, notebook)
    return notebook


@doc_available
def test_ui_reference_material_page_pn_ui(panel_ui, tmp_path):
    code = "dialog = pn.ui.Dialog(pn.ui.Button(label='Close'))\npn.ui.Column(dialog)"
    notebook = _material_notebook(tmp_path, "import panel as pn\n\npn.extension()", code)

    page = _ui_reference()._material_page(notebook, tmp_path, panel_ui)

    assert "```{pyodide}\nimport panel as pn\nimport panel.ui\n\npn.extension()\n```" in page
    assert f"```{{pyodide}}\n{code}\n```" in page


@doc_available
def test_ui_reference_material_page_mixed_imports(panel_ui, tmp_path):
    notebook = _material_notebook(
        tmp_path,
        "import panel as pn\nimport panel_material_ui as pmui\nfrom panel_material_ui import Button\n\npn.extension()",
        "pmui.Column(Button(label='Open'), pn.ui.layout.Dialog(pn.ui.widgets.Button(label='Close')))",
    )

    page = _ui_reference()._material_page(notebook, tmp_path, panel_ui)

    assert "import panel_material_ui" not in page
    assert "pn.ui.Column(pn.ui.Button(label='Open'), pn.ui.layout.Dialog(pn.ui.widgets.Button(label='Close')))" in page


@doc_available
@pytest.mark.parametrize("source", [
    "pn.ui.Button(label='Open')",
    "del pn.ui.Dialog",
    "pn.ui.Dialog = None",
    "del pn.ui.layout.Dialog",
    "pn.ui.layout.Dialog = None",
])
def test_ui_reference_material_page_pn_ui_without_demonstration(panel_ui, tmp_path, source):
    notebook = _material_notebook(tmp_path, "import panel as pn", source)

    with pytest.raises(ValueError, match="does not demonstrate pn.ui.Dialog"):
        _ui_reference()._material_page(notebook, tmp_path, panel_ui)


@doc_available
@pytest.mark.parametrize(("source", "error"), [
    ("pn.ui.NotAComponent()", "not exported by panel.ui: NotAComponent"),
    ("pn.ui.widgets.NotAComponent()", "not exported by panel.ui.widgets: NotAComponent"),
    ("pn.ui.nope.Dialog()", "not exported by panel.ui: nope"),
    ("from panel_material_ui import Dialog as D\npn.ui.Dialog()", "Unsupported PMUI import: Dialog"),
    ("import panel_material_ui as mui\npn.ui.Dialog()", "Unsupported PMUI module import"),
])
def test_ui_reference_material_page_unsupported(panel_ui, tmp_path, source, error):
    notebook = _material_notebook(tmp_path, "import panel as pn", source)

    with pytest.raises(ValueError, match=error):
        _ui_reference()._material_page(notebook, tmp_path, panel_ui)


@ref_available
@doc_available
def test_ui_reference_custom_component_links_resolve():
    ui_reference = _ui_reference()
    notebooks = sorted((REF_PATH / ui_reference.CUSTOM_SECTION).glob("*.ipynb"))
    assert notebooks
    page_dir = DOC_PATH / "reference" / ui_reference.CUSTOM_SECTION
    for notebook in notebooks:
        page = ui_reference._plain_page(notebook)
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


@ref_available
@doc_available
def test_ui_reference_covers_classic_gallery(panel_ui, tmp_path):
    ui_reference = _ui_reference()

    # Classic notebooks intentionally absent from the panel.ui gallery.
    omitted = {
        ("panes", "Alert"),          # superseded by layouts/Alert
        ("panes", "VTKJS"),          # internal class behind the VTK factory
        ("widgets", "DataFrame"),    # deprecated in favour of Tabulator
        ("global", "Notifications"), # global section is omitted from the panel.ui gallery
    }
    classic_pages = {
        (section_dir.name, notebook.stem)
        for section_dir in REF_PATH.iterdir()
        if section_dir.is_dir() and section_dir.name != "templates"
        for notebook in section_dir.glob("*.ipynb")
    }
    discovered = {
        (section, name) for section, name, _ in ui_reference.ui_components()
    } | {
        (ui_reference.CUSTOM_SECTION, nb.stem)
        for nb in (REF_PATH / ui_reference.CUSTOM_SECTION).glob("*.ipynb")
    }
    pages = {
        (section, name): classic
        for section, name, _, classic in ui_reference.reference_pages(REF_PATH, tmp_path)
    }

    assert classic_pages - omitted - discovered == set()
    assert classic_pages - omitted - set(pages) == set()
    for name in ("Folium", "WebP"):
        assert pages[("panes", name)] == REF_PATH / "panes" / f"{name}.ipynb"
    for name in ("VTK", "VTKVolume"):
        if hasattr(panel_ui, name):
            assert pages[("panes", name)] == REF_PATH / "panes" / f"{name}.ipynb"
