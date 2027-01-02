"""Smoke tests for an environment installed using only Panel[tests]."""
import asyncio

import pytest

from bokeh.document import Document

import panel as pn

_attempts = 0


def test_configured_plugins(pytestconfig):
    for name in ['asyncio', 'timeout', 'rerunfailures', 'xdist']:
        assert pytestconfig.pluginmanager.hasplugin(name), name


@pytest.mark.timeout(5)
async def test_async_plugin():
    await asyncio.sleep(0)


@pytest.mark.flaky(reruns=1)
def test_rerun_plugin():
    global _attempts
    _attempts += 1
    assert _attempts == 2


def test_panel_binding_and_model():
    slider = pn.widgets.IntSlider(value=2, start=0, end=10)
    doubled = pn.bind(lambda value: value * 2, slider)
    assert doubled() == 4
    slider.value = 3
    assert doubled() == 6
    layout = pn.Column(slider, pn.pane.Markdown('Smoke test'))
    model = layout.get_root(Document())
    assert len(model.children) == 2
