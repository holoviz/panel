import json
import os
import pathlib
import sys
import typing as t

import param

from packaging.version import Version

sys.path.insert(0, str(pathlib.Path(__file__).parent / '_ext'))

param.parameterized.docstring_signature = False
param.parameterized.docstring_describe_params = False

from nbsite.shared_conf import *

project = 'Panel'
authors = 'Panel contributors'
copyright_years['start_year'] = '2019'
copyright = copyright_fmt.format(**copyright_years)
description = 'High-level dashboarding for python visualization libraries'

import panel

from panel.io.convert import (
    BOKEH_VERSION, MINIMUM_VERSIONS, PY_VERSION, PYODIDE_MODULE_URL,
    PYODIDE_VERSION, PYSCRIPT_VERSION,
)
from panel.io.resources import CDN_ROOT

PANEL_ROOT = pathlib.Path(panel.__file__).parent

version = release = base_version(panel.__version__)
js_version = json.loads((PANEL_ROOT / 'package.json').read_text())['version']

is_dev = any(ext in version for ext in ('a', 'b', 'rc'))

# Staging builds for panel-dev.holoviz.org override this, so the switcher, canonical
# links and pyodide apps resolve on the site the build is deployed to.
DOCS_ORIGIN = os.getenv('PANEL_DOCS_ORIGIN', 'https://panel.holoviz.org').rstrip('/')
CANONICAL_ORIGIN = 'https://panel.holoviz.org'

html_baseurl = f'{DOCS_ORIGIN}/en/docs/latest/'

switcher_version = os.getenv('VERSION') or ('dev' if is_dev else version)

# For the interactivity warning box created by nbsite to point to the right
# git tag instead of the default i.e. main.
os.environ['BRANCH'] = f"v{release}"

html_static_path += ['_static']

html_css_files += [
    'css/custom.css',
]

html_theme = "pydata_sphinx_theme"
html_favicon = "_static/icons/favicon.ico"

current_release = panel.__version__  # Current release version variable

announcement_text = f"Panel {current_release} has just been released! Check out the <a href='{DOCS_ORIGIN}/en/docs/latest/about/releases.html'>release notes</a> and support Panel by giving it a 🌟 on <a href='https://github.com/holoviz/panel'>Github</a>."


html_theme_options = {
    "logo": {
        "image_light": "_static/logo_horizontal_light_theme.png",
        "image_dark": "_static/logo_horizontal_dark_theme.png",
        # The unversioned homepage, not this version's docs root.
        "link": f"{DOCS_ORIGIN}/",
    },
    "navbar_start": ["navbar-logo", "version-switcher"],
    "switcher": {
        "json_url": f"{DOCS_ORIGIN}/switcher.json",
        "version_match": switcher_version,
    },
    "show_version_warning_banner": True,
    "github_url": "https://github.com/holoviz/panel",
    "use_edit_page_button": True,
    "icon_links": [
        {
            "name": "Twitter",
            "url": "https://twitter.com/Panel_Org",
            "icon": "fa-brands fa-twitter-square",
        },
        {
            "name": "Discourse",
            "url": "https://discourse.holoviz.org/c/panel/5",
            "icon": "fa-brands fa-discourse",
        },
        {
            "name": "Discord",
            "url": "https://discord.gg/UXdtYyGVQX",
            "icon": "fa-brands fa-discord",
        },
    ],
    "pygments_light_style": "material",
    "pygments_dark_style": "material",
    "header_links_before_dropdown": 6,
    'secondary_sidebar_items': [
        "github-stars-button",
        "panelitelink",
        "page-toc",
    ],
    # A dev build would announce its own dev version as a release.
    "announcement": "" if is_dev else announcement_text,
}


extensions = [
    'numpydoc',
    'bokeh.sphinxext.bokeh_plot',
    'myst_parser',
    'sphinx_design',
    'sphinx.ext.autodoc',
    'sphinx.ext.doctest',
    'sphinx.ext.intersphinx',
    'sphinx.ext.coverage',
    'sphinx.ext.mathjax',
    'sphinx.ext.ifconfig',
    'sphinx.ext.linkcode',
    'sphinx.ext.inheritance_diagram',
    'sphinx_copybutton',
    'sphinxext.rediraffe',
    'nbsite.gallery',
    'ui_reference',
    'nbsite.pyodide',
    'nbsite.analytics',
    'material_reference',
    # Assigning `extensions` drops the nbsite.shared_conf list, which is where this
    # one would otherwise come from; docs-publish needs its sitemap, robots and 404.
    'nbsite.validate_versioned',
]

# Resolves the cross-links material_reference adds from a classic reference page
# to its Material counterpart. The 'external+' form is required because Sphinx
# disables implicit intersphinx resolution of :doc: references by default.
intersphinx_mapping = {
    'panel_material_ui': ('https://panel-material-ui.holoviz.org', None),
}

numpydoc_show_inherited_class_members = False
numpydoc_class_members_toctree = False
napoleon_numpy_docstring = True

autodoc_mock_imports = ["panel.pane.vtk"]

myst_enable_extensions = ["colon_fence", "deflist"]

gallery_endpoint = 'panel-gallery-dev' if is_dev else 'panel-gallery'
gallery_url = f'https://{gallery_endpoint}.holoviz-demo.anaconda.com'
jlite_url = 'https://holoviz-dev.github.io/panelite-dev/lab' if is_dev else 'https://panelite.holoviz.org/lab'

CUSTOM_COMPONENTS = pathlib.Path(__file__).parent.parent / 'examples' / 'reference' / 'custom_components'

rediraffe_redirects = {
    # The custom component reference moved from the classic gallery to the pn.ui gallery
    **{
        f'reference/classic/custom_components/{name}': f'reference/custom_components/{name}'
        for name in ['index', *sorted(nb.stem for nb in CUSTOM_COMPONENTS.glob('*.ipynb'))]
    },
    # Removal of the developer testing page
    'developer_guide/testing': 'developer_guide/index',
    'user_guide/APIs': 'explanation/api/index',
    'user_guide/Pipelines': 'how_to/pipeline/index',
    'user_guide/Templates': 'how_to/templates/index',
    'user_guide/Server_Configuration': 'how_to/server/index',
    # The JSComponent and AnyWidgetComponent tutorials were merged
    'tutorials/expert/custom_js_components': 'tutorials/expert/custom_components',
    'tutorials/expert/custom_anywidget_components': 'tutorials/expert/custom_components',
}

nbsite_analytics = {
    'goatcounter_holoviz': True,
}

# nbsite looks up thumbnails of linked items by their title with underscores,
# but these assets are named with hyphens.
EXTENSION_THUMBNAILS = 'https://assets.holoviz.org/panel/thumbnails/reference/extensions'

nbsite_gallery_conf = {
    'github_org': 'holoviz',
    'github_project': 'panel',
    'galleries': {
        'reference/classic': {
            'title': 'Classic Component Reference',
            'source': 'reference',
            'thumbnail_source': 'reference',
            'extensions': ['*.ipynb', '*.py', '*.md'],
            'sections': [
                'panes',
                'widgets',
                'layouts',
                # 3 most important by expected usage. Rest alphabetically
                'chat',
                'global',
                'indicators',
                'templates',
                {
                    'path': 'extensions',
                    'title': 'Extensions',
                    'items': [
                        {
                            'title': 'panel-graphic-walker',
                            'url': 'https://github.com/panel-extensions/panel-graphic-walker',
                            'thumbnail': f'{EXTENSION_THUMBNAILS}/panel-graphic-walker.png',
                        },
                        {
                            'title': 'panel-agents',
                            'url': 'https://github.com/panel-extensions/panel-agents',
                        },
                        {
                            'title': 'panel-reactflow',
                            'url': 'https://panel-extensions.github.io/panel-reactflow/',
                            'thumbnail': f'{EXTENSION_THUMBNAILS}/panel-reactflow.png',
                        },
                        {
                            'title': 'panel-mde',
                            'url': 'https://github.com/panel-extensions/panel-mde',
                        },
                        {
                            'title': 'panel-splitjs',
                            'url': 'https://github.com/panel-extensions/panel-splitjs',
                            'thumbnail': f'{EXTENSION_THUMBNAILS}/panel-splitjs.png',
                        },
                        {
                            'title': 'panel-tiles',
                            'url': 'https://panel-extensions.github.io/panel-tiles/',
                        },
                        {
                            'title': 'panel-web-llm',
                            'url': 'https://panel-extensions.github.io/panel-web-llm/',
                        },
                        {
                            'title': 'panel-live-server',
                            'url': 'https://github.com/panel-extensions/panel-live-server',
                        },
                    ]
                },
            ],
            'titles': {
                'Vega': 'Altair & Vega',
                'DeckGL': 'PyDeck & Deck.gl',
                'ECharts': 'PyEcharts & ECharts',
                'IPyWidget': 'ipywidgets',
            },
            'as_pyodide': True,
            'normalize_titles': False,
        },
        'reference': {
            'title': 'Component Gallery',
            'sections': [],
        },
    },
    'thumbnail_url': 'https://assets.holoviz.org/panel/thumbnails',
    'deployment_url': gallery_url,
    'jupyterlite_url': jlite_url,
    'only_use_existing': True,
}

WHEELS_DIR = PANEL_ROOT / 'dist' / 'wheels'
py_version = panel.__version__.replace("-dirty", "")

if panel.__version__ != version and (WHEELS_DIR / f'panel-{py_version}-py3-none-any.whl').is_file():
    panel_req = f'./wheels/panel-{py_version}-py3-none-any.whl'
    bokeh_req = (
        f'./wheels/bokeh-{BOKEH_VERSION}-py3-none-any.whl'
        if (WHEELS_DIR / f'bokeh-{BOKEH_VERSION}-py3-none-any.whl').is_file()
        else f'bokeh=={BOKEH_VERSION}'
    )
else:
    panel_req = f'{CDN_ROOT}wheels/panel-{PY_VERSION}-py3-none-any.whl'
    bokeh_req = (
        f'bokeh=={BOKEH_VERSION}' if Version(BOKEH_VERSION).is_prerelease
        else f'{CDN_ROOT}wheels/bokeh-{BOKEH_VERSION}-py3-none-any.whl'
    )

def get_requirements():
    with open('pyodide_dependencies.json') as deps:
        dependencies = json.load(deps)
    requirements = {}
    for src, deps in dependencies.items():
        if deps is None:
            continue
        src = src.replace('.ipynb', '').replace('.md', '')
        for name, min_version in MINIMUM_VERSIONS.items():
            if any(name in req for req in deps):
                deps = [f'{name}>={min_version}' if name in req else req for req in deps]
        requirements[src] = deps
    return requirements


html_js_files = [
    (None, {'body': '{"shimMode": true}', 'type': 'esms-options'}),
    f'https://cdn.holoviz.org/panel/{js_version}/dist/bundled/reactiveesm/es-module-shims@^1.10.0/dist/es-module-shims.min.js',
]

nbsite_pyodide_conf = {
    'PYODIDE_URL': PYODIDE_MODULE_URL,
    'lockfile': True,
    'requirements': [bokeh_req, panel_req],
    'requires': get_requirements(),
    # Every version is published side by side on one origin (holoviz-dev/nbsite#373).
    'pwa_scope_caches': True,
    'pwa_fetch_cache': 'no-cache',
    'pwa_manifest_scope': './',
    # Re-publishing a version must still replace the worker returning visitors have.
    'pwa_cache_version': f"{version}+{os.environ['GITHUB_RUN_ID']}" if 'GITHUB_RUN_ID' in os.environ else None,
}

templates_path += [
    '_templates'
]

html_context.update({
    "last_release": f"v{release}",
    "github_user": "holoviz",
    "github_repo": "panel",
    "github_version": "main",
    "doc_path": "doc",
    "default_mode": "light",
    "panelite_endpoint": jlite_url,
    "gallery_url": gallery_url,
})

nbbuild_patterns_to_take_along = ["simple.html", "*.json", "json_*"]

# Override the Sphinx default title that appends `documentation`
html_title = f'{project} v{version}'

# Ensure the global version string includes the SHA to ensure the service
# worker is invalidated on builds between tags
if is_dev:
    version = panel.__version__

# Patching GridItemCardDirective to be able to substitute the domain name
# in the link option.
from sphinx_design.cards import CardDirective
from sphinx_design.grids import GridItemCardDirective

orig_grid_run = GridItemCardDirective.run

def patched_grid_run(self):
    app = self.state.document.settings.env.app
    existing_link = self.options.get('link')
    domain = getattr(app.config, 'grid_item_link_domain', None)
    if self.has_content:
        self.content.replace('|gallery-endpoint|', domain)
    if existing_link and domain:
        new_link = existing_link.replace('|gallery-endpoint|', domain)
        self.options['link'] = new_link
    return list(orig_grid_run(self))

GridItemCardDirective.run = patched_grid_run

orig_card_run = CardDirective.run

def patched_card_run(self):
    app = self.state.document.settings.env.app
    existing_link = self.options.get('link')
    domain = getattr(app.config, 'grid_item_link_domain', None)
    if existing_link and domain:
        new_link = existing_link.replace('|gallery-endpoint|', domain)
        self.options['link'] = new_link
    return orig_card_run(self)

CardDirective.run = patched_card_run

def _get_pyodide_version():
    if PYODIDE_VERSION.startswith("v"):
        return PYODIDE_VERSION[1:]
    raise NotImplementedError(F"{PYODIDE_VERSION=} is not valid")

def update_versions(app, docname, source):
    from panel._extensions.echarts.echarts import ECHARTS_VERSION
    from panel._extensions.vtk.panes import VTK_JS_VERSION
    from panel.models.deckgl import DECKGL_VERSION
    from panel.models.katex import KATEX_VERSION
    from panel.models.plotly import PLOTLY_VERSION
    from panel.models.tabulator import TABULATOR_VERSION
    from panel.models.vega import VEGA_LITE_VERSION, VEGA_VERSION
    from panel.pane.perspective import PERSPECTIVE_VERSION
    from panel.pane.vizzu import VIZZU_VERSION

    # Inspired by: https://stackoverflow.com/questions/8821511
    version_replace = {
        "{{PANEL_VERSION}}": PY_VERSION,
        "{{BOKEH_VERSION}}": BOKEH_VERSION,
        "{{PYSCRIPT_VERSION}}": PYSCRIPT_VERSION,
        "{{PYODIDE_VERSION}}": _get_pyodide_version(),
        "{{DECKGL_VERSION}}": DECKGL_VERSION,
        "{{ECHARTS_VERSION}}": ECHARTS_VERSION,
        "{{KATEX_VERSION}}": KATEX_VERSION,
        "{{PERSPECTIVE_VERSION}}": PERSPECTIVE_VERSION,
        "{{PLOTLY_VERSION}}": PLOTLY_VERSION,
        "{{TABULATOR_VERSION}}": TABULATOR_VERSION,
        "{{TABULATOR_VERSION_WWW}}" : ".".join(TABULATOR_VERSION.split(".")[:2]),
        "{{VEGA_VERSION}}": VEGA_VERSION,
        "{{VEGA_LITE_VERSION}}": VEGA_LITE_VERSION,
        "{{VIZZU_VERSION}}": VIZZU_VERSION,
        "{{VTK_VERSION}}": VTK_JS_VERSION,
    }

    for old, new in version_replace.items():
        source[0] = source[0].replace(old, new)


def setup_mystnb(app):
    from myst_nb.core.config import NbParserConfig
    from myst_nb.sphinx_ import (
        HideCodeCellNode, HideInputCells, SelectMimeType,
    )
    from myst_nb.sphinx_ext import create_mystnb_config

    _UNSET = "--unset--"
    for name, default, field in NbParserConfig().as_triple():
        if not field.metadata.get("sphinx_exclude"):
            # TODO add types?
            app.add_config_value(f"nb_{name}", default, "env", t.Any)  # type: ignore[arg-type]
            if "legacy_name" in field.metadata:
                app.add_config_value(
                    f"{field.metadata['legacy_name']}",
                    _UNSET,
                    "env",
                    t.Any,  # type: ignore[arg-type]
                )
    app.add_config_value("nb_render_priority", _UNSET, "env", t.Any)  # type: ignore[arg-type]
    create_mystnb_config(app)

    # add post-transform for selecting mime type from a bundle
    app.add_post_transform(SelectMimeType)

    # setup collapsible content
    app.add_post_transform(HideInputCells)
    HideCodeCellNode.add_to_app(app)



def retarget_switcher(app, exc):
    """Point the published switcher.json at the staging origin.

    The source file keeps canonical URLs because nbsite builds the sitemap from it.
    """
    switcher = pathlib.Path(app.outdir, '_static', 'switcher.json')
    if exc or DOCS_ORIGIN == CANONICAL_ORIGIN or not switcher.is_file():
        return
    switcher.write_text(switcher.read_text().replace(CANONICAL_ORIGIN, DOCS_ORIGIN))


def setup(app) -> None:
    try:
        from nbsite.paramdoc import param_formatter, param_skip
        app.connect('autodoc-process-docstring', param_formatter)
        app.connect('autodoc-skip-member', param_skip)
    except ImportError:
        print('no param_formatter (no param?)')

    app.connect('builder-inited', setup_mystnb)

    app.connect('source-read', update_versions)
    app.connect('build-finished', retarget_switcher)
    nbbuild.setup(app)
    app.add_config_value('grid_item_link_domain', '', 'html')

    # hv_sidebar_dropdown
    app.add_config_value('nbsite_hv_sidebar_dropdown', {}, 'html')
    app.connect("html-page-context", add_hv_sidebar_dropdown_context)


grid_item_link_domain = gallery_endpoint
