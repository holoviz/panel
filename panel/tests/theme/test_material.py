from bokeh.models import ImportedStyleSheet

from panel.io.resources import CDN_DIST
from panel.theme.base import THEME_CSS
from panel.theme.material import Material
from panel.widgets import Tabulator, TextInput

MATERIAL_CSS = f'{CDN_DIST}bundled/theme/material.css'
TABULATOR_CSS = f'{CDN_DIST}bundled/theme/material_tabulator.css'


def _urls(params):
    return [s.url for s in params['stylesheets'] if isinstance(s, ImportedStyleSheet)]


class TabulatorReplaced(Material):

    modifiers = {
        **Material.modifiers,
        Tabulator: {
            'theme': 'default',
            'stylesheets': [MATERIAL_CSS, 'test.css']
        },
    }


def test_material_tabulator_stylesheet_only_applies_to_tabulator():
    params, _ = Material().params(Tabulator())
    urls = _urls(params)
    assert urls.index(MATERIAL_CSS) < urls.index(TABULATOR_CSS)
    assert params['theme'] == 'materialize'

    params, _ = Material().params(TextInput())
    assert MATERIAL_CSS in _urls(params)
    assert TABULATOR_CSS not in _urls(params)


def test_material_css_has_no_tabulator_rules():
    css = (THEME_CSS / 'material.css').read_text()
    assert '.pnx-tabulator' not in css
    assert '.tabulator' not in css
    assert '.pnx-tabulator' in (THEME_CSS / 'material_tabulator.css').read_text()


def test_material_subclass_replaces_tabulator_stylesheet():
    params, _ = TabulatorReplaced().params(Tabulator())
    urls = _urls(params)
    assert TABULATOR_CSS not in urls
    assert MATERIAL_CSS in urls
    assert params['theme'] == 'default'


def test_material_tabulator_theme_change_keeps_design_stylesheets(document, comm):
    import pandas as pd

    table = Tabulator(pd.DataFrame({'a': [1, 2]}), design=Material)
    model = table.get_root(document, comm)

    table.theme = 'midnight'

    urls = [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]
    assert MATERIAL_CSS in urls
    assert TABULATOR_CSS in urls
    assert any(url.endswith('tabulator_midnight.min.css') for url in urls)
    assert not any(url.endswith('tabulator_materialize.min.css') for url in urls)
