from unittest.mock import patch

import panel as pn

from ._util import (
    SingleRun, chat_message, cleanup, render,
)


def count_constructions(cls, operation, param):
    count = 0
    init = cls.__init__

    def counted(instance, *args, **kwargs):
        nonlocal count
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
        self.chat = pn.chat.ChatInterface(when_busy='queue')

    def time_append(self, messages):
        for i in range(messages):
            self.chat.queue(str(i))

    def track_rows(self, messages):
        return count_constructions(pn.Row, self.time_append, messages)


class EditQueue(SingleRun):
    params = Queue.params
    param_names = Queue.param_names

    def setup(self, messages):
        self.chat = pn.chat.ChatInterface(when_busy='queue')
        for i in range(messages):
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


class Feed(SingleRun):
    def setup(self):
        self.feed = pn.chat.ChatFeed()
        self.message = self.feed.send('start', respond=False)
        self.doc = render(self.feed)

    def time_stream(self):
        self.feed.stream(' more', message=self.message)

    def teardown(self):
        cleanup(self.doc)
