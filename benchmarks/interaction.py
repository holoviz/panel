import gc

from contextlib import nullcontext
from weakref import WeakSet

import param

from bokeh.core.serialization import Serializer
from bokeh.document.events import DocumentPatchedEvent
from bokeh.protocol import Protocol

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    DocumentRun, document_cleanup, locked_session, mock_document, render,
    require, runner, synced,
)
from .components import (
    PANES, AnyWidget, Javascript, Markup, React, factory, pane_input,
)
from .tabulator import data

SLIDER_ACTIONS = ('slider', 'bind', 'depends', 'rx', 'pmui:IntSlider', *PANES)


def change(model, attr, new):
    return dict(kind='ModelChanged', model=model.ref, attr=attr, new=new)


def event(model, name, **kwargs):
    values = Serializer(references={model}).encode(dict(model=model, **kwargs))
    message = dict(type='event', name=name, values=values)
    return dict(kind='MessageSent', msg_type='bokeh_event', msg_data=message)


class Label(param.Parameterized):
    slider = param.Parameter(allow_refs=False)

    @param.depends('slider.value')
    def render(self):
        return pn.Spacer() if self.slider.value else 'empty'


class Browser(DocumentRun):
    params = [
        'slider', 'click', 'edit', 'select', 'page', 'send', 'bind', 'depends', 'rx',
        'javascript', 'react', 'anywidget', 'reactive_html', 'pmui:IntSlider', *PANES,
    ]
    param_names = ['action']

    def setup(self, action):
        self.cleanup = document_cleanup()
        output = pn.pane.Str('')
        if action in SLIDER_ACTIONS:
            widget = factory(action)() if action == 'pmui:IntSlider' else pn.widgets.IntSlider()
            if action in PANES:
                output = factory(action)()
                _, replacement = pane_input(action, offset=1)
                widget.param.watch(lambda e: output.param.update(object=replacement), 'value')
            elif action == 'bind':
                output = pn.bind(lambda v: pn.Spacer() if v else 'empty', widget)
            elif action == 'depends':
                output = Label(slider=widget).render
            elif action == 'rx':
                output = pn.rx(widget) + 1
            else:
                widget.link(output, value='object')
        elif action == 'reactive_html':
            widget = Markup()
            widget.on_event('label', 'click', lambda e: output.param.update(object=e.data['type']))
        elif action in ('javascript', 'react', 'anywidget'):
            widget = {'javascript': Javascript, 'react': React, 'anywidget': AnyWidget}[action]()
            if action == 'anywidget':
                widget.on_msg(lambda e: widget.send({'reply': e.data}))
            else:
                widget.on_msg(lambda e: output.param.update(object=e.data))
        elif action == 'click':
            widget = pn.widgets.Button()
            widget.link(output, clicks='object')
        elif action == 'send':
            widget = pn.chat.ChatInterface()
        else:
            widget = pn.widgets.Tabulator(data(1000), pagination='remote', page_size=20)
            widget.link(output, selection='object')
            widget.on_edit(lambda e: output.param.update(object=e.value))
        self.widget = widget
        self.runner = runner()
        self.doc = mock_document()
        self.session = locked_session(self.doc)
        with set_curdoc(self.doc):
            render(pn.Column(widget, output), self.doc)
        model = self.doc.roots[0].children[0]
        if action in SLIDER_ACTIONS:
            events = [change(model.data if action == 'pmui:IntSlider' else model, 'value', 1)]
        elif action == 'reactive_html':
            events = [event(model, 'dom_event', node='label', data={'type': 'click'})]
        elif action in ('javascript', 'react', 'anywidget'):
            events = [event(model, 'data_event', data='hello')]
        elif action == 'click':
            events = [event(model, 'button_click')]
        elif action == 'send':
            area = self.doc.select_one({'type': require('panel.models.chatarea_input', 'ChatAreaInput')})
            events = [event(area, 'chat_message_event', value='hello')]
        elif action == 'edit':
            patches = Serializer().encode({'a': [[0, 123]]})
            events = [
                dict(kind='ColumnsPatched', model=model.source.ref, attr='data', patches=patches),
                event(model, 'table-edit', column='a', row=0, old=int(widget.value.a[0]), value=123),
            ]
        elif action == 'select':
            events = [event(model, 'selection-change', indices=[1, 2], selected=True, flush=True)]
        else:
            events = [change(model, 'page', 2)]
        self.patch = {'events': events}
        synced(self.doc)
        self.changes = []
        self.doc.on_change(self.collect)
        self.protocol = Protocol()

    def collect(self, event):
        if isinstance(event, DocumentPatchedEvent) and event.setter is not self:
            self.changes.append(event)

    async def apply(self):
        with set_curdoc(self.doc):
            await self.session.with_document_locked(self.doc.apply_json_patch, self.patch, setter=self)
            for _ in range(100):
                if not self.doc.session_callbacks:
                    return
                await self.session.with_document_locked(self.doc.session_callbacks[0].callback)
            assert not self.doc.session_callbacks

    def dispatch(self):
        self.runner.run(self.apply())
        return self.protocol.create('PATCH-DOC', self.changes)

    def time_roundtrip(self, action):
        return self.dispatch().content_json

    def track_patch_bytes(self, action):
        message = self.dispatch()
        return len(message.content_json.encode()) + sum(len(b.to_bytes()) for b in message.buffers)

    def teardown(self, action):
        if hasattr(self, 'runner'):
            self.runner.close()
        super().teardown(action)
        if not hasattr(self, 'changes'):
            return
        assert self.changes
        if action in SLIDER_ACTIONS:
            assert self.widget.value == 1
        elif action == 'send':
            assert len(self.widget.objects) == 1
        elif action == 'edit':
            assert self.widget.value.a[0] == 123
        elif action == 'select':
            assert self.widget.selection == [1, 2]


class Updates(DocumentRun):
    def setup(self):
        self.cleanup = document_cleanup()
        self.widget = pn.widgets.IntSlider(end=100)
        output = pn.bind(lambda v: pn.Spacer() if v % 2 else str(v), self.widget)
        self.doc = render(pn.Column(self.widget, output), mock_document())

    def track_retained_models(self):
        models = WeakSet(self.doc.models)
        initial = len(models)
        with set_curdoc(self.doc):
            for i in range(1, 101):
                # Bokeh retains new models until the client has received them.
                synced(self.doc)
                self.widget.value = i
                assert any(model not in models for model in self.doc.models)
                models.update(self.doc.models)
        gc.collect()
        return len(models) - initial


class FanOut(DocumentRun):
    params = ([1, 50], ['watch', 'link', 'hold', 'batch'])
    param_names = ['targets', 'mode']

    def setup(self, targets, mode):
        self.cleanup = document_cleanup()
        self.source = pn.widgets.IntSlider()
        sliders = [pn.widgets.IntSlider() for _ in range(targets)]
        for slider in sliders:
            if mode == 'watch':
                self.source.param.watch(
                    lambda e, s=slider: s.param.update(**{e.name: e.new}), ['value', 'disabled'],
                )
            else:
                self.source.link(slider, value='value', disabled='disabled')
        self.hold = require('panel.io.document', 'hold') if mode == 'hold' else None
        self.doc = render(pn.Column(self.source, *sliders), mock_document())

    def time_update(self, targets, mode):
        with set_curdoc(self.doc), self.hold(self.doc) if self.hold else nullcontext():
            for i in range(100 if targets == 1 else 10):
                value = 1 - i % 2
                if mode == 'batch':
                    self.source.param.update(value=value, disabled=bool(value))
                else:
                    self.source.value = value
                    self.source.disabled = bool(value)
