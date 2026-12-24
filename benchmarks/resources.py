from pathlib import Path
from tempfile import TemporaryDirectory

from bokeh.core.json_encoder import serialize_json
from bokeh.resources import CDN

import panel as pn

from panel.custom import JSComponent

from ._util import (
    DocumentRun, SingleRun, document_cleanup, render, require,
)
from .components import Javascript


class Resources(DocumentRun):
    params = [1, 50]
    param_names = ['components']

    def setup(self, components):
        self.cleanup = document_cleanup()
        self.bundle = require('panel.io.resources', 'bundle_resources')
        self.doc = render(pn.Column(*(Javascript() for _ in range(components))))

    def time_bundle(self, components):
        self.bundle(self.doc.roots, CDN)


class InlineESM(SingleRun):
    params = [1, 50]
    param_names = ['components']

    def setup(self, components):
        self.cleanup = document_cleanup()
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
        if hasattr(self, 'directory'):
            self.cleanup(self.doc)
            self.directory.cleanup()
