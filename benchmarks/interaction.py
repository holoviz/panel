from contextlib import nullcontext

from bokeh.core.serialization import Serializer
from bokeh.document.events import DocumentPatchedEvent
from bokeh.protocol import Protocol

import panel as pn

from panel.io.document import hold
from panel.models.chatarea_input import ChatAreaInput

from ._util import SingleRun, cleanup, render
from .tabulator import data


def change(model, attr, new):
    return dict(kind='ModelChanged', model=model.ref, attr=attr, new=new)


def event(model, name, **kwargs):
    values = Serializer(references={model}).encode(dict(model=model, **kwargs))
    message = dict(type='event', name=name, values=values)
    return dict(kind='MessageSent', msg_type='bokeh_event', msg_data=message)


class Browser(SingleRun):
    params = ['slider', 'click', 'edit', 'select', 'page', 'send']
    param_names = ['action']

    def setup(self, action):
        output = pn.pane.Str('')
        if action == 'slider':
            widget = pn.widgets.IntSlider()
            widget.link(output, value='object')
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
        self.doc = render(pn.Column(widget, output))
        model = self.doc.roots[0].children[0]
        if action == 'slider':
            events = [change(model, 'value', 1)]
        elif action == 'click':
            events = [event(model, 'button_click')]
        elif action == 'send':
            area = self.doc.select_one({'type': ChatAreaInput})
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
        self.doc.models.flush_synced()
        self.changes = []
        self.doc.on_change(self.collect)
        self.protocol = Protocol()

    def collect(self, event):
        if isinstance(event, DocumentPatchedEvent) and event.setter is not self:
            self.changes.append(event)

    def dispatch(self):
        self.doc.apply_json_patch(self.patch, setter=self)
        return self.protocol.create('PATCH-DOC', self.changes)

    def time_roundtrip(self, action):
        return self.dispatch().content_json

    def track_patch_bytes(self, action):
        message = self.dispatch()
        return len(message.content_json.encode()) + sum(len(b.to_bytes()) for b in message.buffers)

    def teardown(self, action):
        assert self.changes
        if action == 'send':
            assert len(self.widget.objects) == 1
        elif action == 'edit':
            assert self.widget.value.a[0] == 123
        elif action == 'select':
            assert self.widget.selection == [1, 2]
        cleanup(self.doc)


class FanOut(SingleRun):
    params = ([1, 50], ['watch', 'link', 'hold', 'batch'])
    param_names = ['targets', 'mode']

    def setup(self, targets, mode):
        self.source = pn.widgets.IntSlider()
        sliders = [pn.widgets.IntSlider() for _ in range(targets)]
        for slider in sliders:
            if mode == 'watch':
                self.source.param.watch(
                    lambda e, s=slider: s.param.update(**{e.name: e.new}), ['value', 'disabled'],
                )
            else:
                self.source.link(slider, value='value', disabled='disabled')
        self.doc = render(pn.Column(self.source, *sliders))

    def time_update(self, targets, mode):
        with hold(self.doc) if mode == 'hold' else nullcontext():
            if mode == 'batch':
                self.source.param.update(value=1, disabled=True)
            else:
                self.source.value = 1
                self.source.disabled = True

    def teardown(self, targets, mode):
        cleanup(self.doc)
