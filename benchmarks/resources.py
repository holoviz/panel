from pathlib import Path
from tempfile import TemporaryDirectory

from bokeh.core.json_encoder import serialize_json
from bokeh.resources import CDN

import panel as pn

from panel.custom import JSComponent
from panel.io.resources import bundle_resources

from ._util import SingleRun, cleanup, render
from .components import Javascript


class Resources(SingleRun):
    params = [1, 50]
    param_names = ['components']

    def setup(self, components):
        self.doc = render(pn.Column(*(Javascript() for _ in range(components))))

    def time_bundle(self, components):
        bundle_resources(self.doc.roots, CDN)

    def teardown(self, components):
        cleanup(self.doc)


class InlineESM(SingleRun):
    params = [1, 50]
    param_names = ['components']

    def setup(self, components):
        self.directory = TemporaryDirectory()
        bundle = Path(self.directory.name) / 'shared.js'
        bundle.write_text('export function render() {}')

        class Bundled(JSComponent):
            _bundle = bundle

        self.view = pn.Row(*(Bundled() for _ in range(components)))

    def time_inline(self, components):
        with pn.config.set(inline=True):
            self.doc = render(self.view)

    def track_json_bytes(self, components):
        self.time_inline(components)
        return len(serialize_json(self.doc.to_json()).encode())

    def teardown(self, components):
        cleanup(self.doc)
        self.directory.cleanup()
