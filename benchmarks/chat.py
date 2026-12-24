from unittest.mock import patch

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    DocumentRun, SingleRun, chat_message, document_cleanup, mock_document,
    queued_chat, render, require,
)


def count_constructions(cls, operation, param):
    count = 0
    init = cls.__init__

    def counted(instance, *args, **kwargs):
        nonlocal count
        # Each queued row ends with its remove button.
        if cls is not pn.Row or (args and isinstance(args[-1], pn.widgets.ButtonIcon)):
            count += 1
        init(instance, *args, **kwargs)

    with patch.object(cls, '__init__', counted):
        operation(param)
    return count


class Queue(SingleRun):
    params = [10, 40]
    param_names = ['messages']

    def setup(self, messages):
        self.chat = queued_chat()

    def time_append(self, messages):
        for i in range(messages):
            self.chat.queue(str(i))

    def track_rows(self, messages):
        rows = count_constructions(pn.Row, self.time_append, messages)
        assert rows > 0
        return rows


class EditQueue(SingleRun):
    params = Queue.params
    param_names = Queue.param_names

    def setup(self, messages):
        self.chat = queued_chat()
        require(self.chat, 'update_queued')
        # Edits can reuse all rows, so check the counter on an insertion.
        rows = count_constructions(pn.Row, self.chat.queue, '0')
        assert rows > 0
        for i in range(1, messages):
            self.chat.queue(str(i))
        self.last = self.chat.queued[-1].id

    def time_edit_last(self, messages):
        self.chat.update_queued(self.last, 'edited')

    def track_rows(self, messages):
        return count_constructions(pn.Row, self.time_edit_last, messages)


class Streaming(SingleRun):
    params = ['default', 'explicit']
    param_names = ['renderer']

    def setup(self, renderer):
        self.message = chat_message(renderer)

    def time_stream_200_tokens(self, renderer):
        for _ in range(200):
            self.message.stream('x')

    def track_markdown_panes(self, renderer):
        return count_constructions(pn.pane.Markdown, self.time_stream_200_tokens, renderer)


class Feed(DocumentRun):
    def setup(self):
        self.cleanup = document_cleanup()
        self.feed = pn.chat.ChatFeed()
        self.message = self.feed.send('start', respond=False)
        self.doc = render(self.feed, mock_document())

    def time_stream(self):
        with set_curdoc(self.doc):
            self.feed.stream(' more', message=self.message)

    def time_stream_200_tokens(self):
        with set_curdoc(self.doc):
            for _ in range(200):
                self.feed.stream('x', message=self.message)
