"""
Tests that the notification area follows the session's design and is
released when the session expires.
"""
import gc
import weakref

import pytest

from bokeh.client import pull_session

from panel.config import config
from panel.io.document import MockSessionContext
from panel.io.notifications import NotificationArea
from panel.io.state import set_curdoc, state
from panel.pane import Markdown
from panel.tests.util import serve_and_request, wait_until


@pytest.fixture
def session(document):
    document._session_context = lambda: MockSessionContext(document=document)
    with set_curdoc(document), config.set(notifications=True):
        yield document


def test_notification_area_follows_material_design(panel_ui, session):
    with config.set(design=panel_ui.MaterialUIDesign):
        assert isinstance(state.notifications, panel_ui.NotificationArea)


def test_notification_area_classic_without_design(panel_ui, session):
    assert type(state.notifications) is NotificationArea
    assert state._resolve_notifications() is state.notifications


def test_clear_releases_notifications():
    area = NotificationArea()
    handle = area.info('Held', duration=0)
    refs = [weakref.ref(area.info(str(i), duration=0)) for i in range(10)]
    area.clear()
    assert area._clear == 1
    assert not area.notifications
    assert not area._notification_watchers
    gc.collect()
    assert all(ref() is None for ref in refs)
    area.clear()
    handle.destroy()
    assert not area.notifications


@pytest.mark.parametrize('original_first', [False, True])
def test_notification_destroy_after_design_change(panel_ui, session, original_first):
    early = weakref.ref(state.notifications)
    handle = state.notifications.info('Working', duration=0)
    with config.set(design=panel_ui.MaterialUIDesign):
        area = state._resolve_notifications()
        assert state._resolve_notifications() is area
    replacement, = area.notifications
    if original_first:
        handle.destroy()
    else:
        replacement.destroy()
    assert not area.notifications
    handle.destroy()
    replacement.destroy()
    gc.collect()
    assert early() is None


def test_notification_destroy_after_multiple_design_changes(panel_ui, session):
    handle = state.notifications.info('Working', duration=0)
    with config.set(design=panel_ui.MaterialUIDesign):
        middle = weakref.ref(state._resolve_notifications())
    config.design = None
    area = state._resolve_notifications()
    assert type(area) is NotificationArea
    assert len(area.notifications) == 1
    gc.collect()
    assert middle() is None
    handle.destroy()
    assert not area.notifications


def test_original_notification_does_not_retain_session_area(panel_ui, session):
    handle = state.notifications.info('Working', duration=0)
    with config.set(design=panel_ui.MaterialUIDesign):
        area = weakref.ref(state._resolve_notifications())
    del state._notifications[session]
    gc.collect()
    assert area() is None
    handle.destroy()


def test_notification_area_resolved_when_design_selected_later(panel_ui, session):
    early = state.notifications
    assert type(early) is NotificationArea
    early.position = 'center-center'
    early.max_notifications = 3
    early.error('Early')

    with config.set(design=panel_ui.MaterialUIDesign):
        resolved = state._resolve_notifications()
        assert state.notifications is resolved

    assert isinstance(resolved, panel_ui.NotificationArea)
    assert resolved.position == 'center-center'
    assert resolved.max_notifications == 3
    assert resolved.js_events == early.js_events
    assert [(n.message, n.notification_type) for n in resolved.notifications] == [('Early', 'error')]


def test_notification_area_resolution_skips_destroyed(panel_ui, session):
    early = state.notifications
    early.info('Gone').destroy()
    early.info('Kept')

    with config.set(design=panel_ui.MaterialUIDesign):
        resolved = state._resolve_notifications()

    assert [n.message for n in resolved.notifications] == ['Kept']


def test_material_notifications_release_expired_sessions(panel_ui, asyncio_loop):
    refs = []

    def app():
        config.design = panel_ui.MaterialUIDesign
        config.notifications = True
        refs.append(weakref.ref(state.curdoc))
        return Markdown('Hello')

    response = serve_and_request(
        app, check_unused_sessions_milliseconds=200, unused_session_lifetime_milliseconds=200
    )
    with pull_session(url=response.url) as session:
        assert session.document.get_model_by_name('notifications') is not None

    assert len(refs) == 2

    def collected():
        assert not state._views
        gc.collect()
        assert all(ref() is None for ref in refs)

    wait_until(collected, timeout=10000)
