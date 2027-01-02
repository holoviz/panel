import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel import Feed
from panel.custom import JSComponent
from panel.layout.spacer import Spacer
from panel.tests.util import serve_component, wait_until

pytestmark = pytest.mark.ui

ITEMS = 100  # 1000 items make the CI flaky

def test_feed_load_entries(page):
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")

    bbox = feed_el.bounding_box()
    assert bbox["height"] == 250

    expect(feed_el).to_have_class("bk-panel-models-feed-Feed scroll-vertical")

    children_count = feed_el.locator('.bk-panel-models-markup-HTML').count()
    assert 50 <= children_count <= 65

    # Now scroll to somewhere down
    feed_el.evaluate('(el) => el.scrollTo({top: 100})')
    children_count = feed_el.locator('.bk-panel-models-markup-HTML').count()
    assert 50 <= children_count <= 65

    # Now scroll to top
    feed_el.evaluate('(el) => el.scrollTo({top: 0})')
    wait_until(lambda: feed_el.locator('.bk-panel-models-markup-HTML').count() >= 50, page)

def test_feed_scroll_false_reports_visible_subset(page):
    """Regression test for #8661: a Feed embedded in a scrolling page
    (scroll=False) renders all of its objects but must report only the on-screen
    objects in visible_range, instead of expanding it to cover every rendered
    object."""
    feed = Feed(*list(range(ITEMS)), scroll=False)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")
    expect(feed_el).to_be_attached()

    wait_until(lambda: feed.visible_range is not None, page)
    page.wait_for_timeout(500)
    lo, hi = feed.visible_range
    assert hi - lo < ITEMS - 1

def test_feed_view_latest(page):
    feed = Feed(*list(range(ITEMS)), height=250, view_latest=True)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")
    expect(feed_el).to_be_attached()

    bbox = feed_el.bounding_box()
    assert bbox["height"] == 250

    expect(feed_el).to_have_class("bk-panel-models-feed-Feed scroll-vertical")

    # Assert scroll is not at 0 (view_latest)
    wait_until(lambda: feed_el.evaluate('(el) => el.scrollTop') > 0, page)

    def test():
        assert int(page.locator('pre').last.inner_text() or 0) > 0.9 * ITEMS

    wait_until(test, page)


def test_feed_view_scroll_to_latest(page):
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")
    expect(feed_el).to_be_attached()

    bbox = feed_el.bounding_box()
    assert bbox["height"] == 250

    expect(feed_el).to_have_class("bk-panel-models-feed-Feed scroll-vertical")

    # Assert scroll is not at 0 (view_latest)
    wait_until(lambda: feed_el.evaluate('(el) => el.scrollTop') == 0, page)

    feed.scroll_to_latest()

    def test():
        assert int(page.locator('pre').last.inner_text() or 0) > 0.9 * ITEMS

    wait_until(test, page)


def test_feed_scroll_to_latest_disabled_when_limit_zero(page):
    """Test that scroll_to_latest is disabled when scroll_limit = 0"""
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")
    expect(feed_el).to_be_attached()
    page.wait_for_timeout(200)
    initial_scroll = feed_el.evaluate('(el) => el.scrollTop')

    # Try to scroll to latest
    feed.scroll_to_latest(scroll_limit=0)
    # FIXME: Tests fails when we set timeout
    # which is likely a bug
    # page.wait_for_timeout(200)

    # Verify scroll position hasn't changed
    final_scroll = feed_el.evaluate('(el) => el.scrollTop')
    assert initial_scroll == final_scroll, "Scroll position should not change when limit is 0"


def test_feed_scroll_to_latest_always_when_limit_null(page):
    """Test that scroll_to_latest always triggers when scroll_limit is null"""
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    wait_until(lambda: int(page.locator('pre').last.inner_text() or 0) < 0.9 * ITEMS, page)
    feed.scroll_to_latest(scroll_limit=None)
    wait_until(lambda: int(page.locator('pre').last.inner_text() or 0) > 0.9 * ITEMS, page)


def test_feed_scroll_to_latest_while_building_latest_children(page):
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    wait_until(lambda: int(page.locator('pre').last.inner_text() or 0) < 0.9 * ITEMS, page)
    # Delay the build the scroll event races, so it always lands mid-build
    page.evaluate("""() => {
        const view = Object.values(Bokeh.index)[0]
        const build = view.build_child_views.bind(view)
        view.build_child_views = async () => {
            const created = await build()
            view.build_child_views = build
            await new Promise((resolve) => setTimeout(resolve, 500))
            return created
        }
    }""")
    feed.scroll_to_latest(scroll_limit=None)

    feed_el = page.locator(".bk-panel-models-feed-Feed")

    def at_latest():
        assert int(page.locator('pre').last.inner_text() or 0) == pytest.approx(ITEMS - 1, abs=1)
        assert feed_el.evaluate('(el) => el.scrollHeight - el.scrollTop - el.clientHeight') <= 1
    wait_until(at_latest, page)


def test_feed_stays_at_top_while_replacement_loads(page):
    """Removing entries during a replacement can temporarily leave less than a screenful."""
    class SlowReplacement(JSComponent):
        _esm = """
        await new Promise(resolve => { window.finishReplacement = resolve })
        export function render({el}) { el.textContent = 'Replacement' }
        """

    feed = Feed(*range(30), height=250)
    serve_component(page, feed)
    feed_el = page.locator('.bk-panel-models-feed-Feed')
    feed.extend([*range(30, 39), SlowChild()])
    page.wait_for_function("typeof window.finishLoading === 'function'")
    feed.objects = [*feed.objects[25:39], SlowReplacement(), *range(50, 70)]
    page.wait_for_function("typeof window.finishReplacement === 'function'")

    page.evaluate('window.finishLoading()')
    expect(page.locator('pre')).to_have_count(14)
    # A scroll to the end would run on the next frame.
    page.evaluate('() => new Promise(requestAnimationFrame)')
    assert feed_el.evaluate('(el) => el.scrollTop') == 0

    page.evaluate('window.finishReplacement()')
    expect(page.locator('pre')).to_have_count(34)
    page.evaluate('() => new Promise(requestAnimationFrame)')
    assert feed_el.evaluate('(el) => el.scrollTop') == 0


@pytest.mark.parametrize('scroll', [False, True])
def test_feed_replace_child_during_initial_fill(page, scroll):
    """An empty Feed should follow its first entries only on request."""
    feed = Feed(height=250)
    serve_component(page, feed)
    feed_el = page.locator('.bk-panel-models-feed-Feed')
    entries = feed_el.locator('pre')
    feed.objects = [*range(20), SlowChild()]
    page.wait_for_function("typeof window.finishLoading === 'function'")
    feed[-1] = 20
    expect(entries).to_have_text(['20'])
    if scroll:
        feed.scroll_to_latest()
        # One entry fits without scrolling, so wait for the next message instead.
        feed[-1].object = 21
        expect(entries.last).to_have_text('21')

    page.evaluate('window.finishLoading()')
    expect(entries).to_have_count(21)
    page.evaluate('() => new Promise(requestAnimationFrame)')
    if scroll:
        assert feed_el.evaluate('(el) => el.scrollHeight - el.scrollTop - el.clientHeight') <= 1
    else:
        assert feed_el.evaluate('(el) => el.scrollTop') == 0


def test_feed_scroll_to_latest_while_earlier_children_load(page):
    """Replacing a slow child can finish before its siblings are rendered."""
    feed = Feed(*range(30), height=250)
    serve_component(page, feed)
    feed.extend([*range(30, 39), SlowChild()])
    page.wait_for_function("typeof window.finishLoading === 'function'")
    feed[-1] = 39
    entries = page.locator('pre')
    expect(entries.last).to_have_text('39')

    feed.scroll_to_latest()
    wait_until(lambda: feed.visible_range is not None and feed.visible_range[-1] == 39, page)
    page.evaluate('window.finishLoading()')
    expect(entries).to_have_count(40)
    feed_el = page.locator('.bk-panel-models-feed-Feed')
    wait_until(lambda: feed_el.evaluate('(el) => el.scrollHeight - el.scrollTop - el.clientHeight') <= 1, page)


@pytest.mark.parametrize('view_latest', [False, True])
@pytest.mark.parametrize('index', [5, 50, 75])
def test_feed_scroll_to_index(page, view_latest, index):
    feed = Feed(*range(ITEMS), height=250, load_buffer=20, view_latest=view_latest)
    serve_component(page, feed)
    wait_until(lambda: feed.visible_range is not None, page)
    if view_latest:
        wait_until(lambda: feed.visible_range[-1] >= ITEMS - 2, page)

    feed.scroll_to(index)

    feed_el = page.locator('.bk-panel-models-feed-Feed')
    target = feed_el.locator('pre').get_by_text(str(index), exact=True)

    def at_target():
        assert target.count() == 1
        offset = target.bounding_box()['y'] - feed_el.bounding_box()['y']
        assert offset == pytest.approx(0, abs=10)
    wait_until(at_target, page)
    # Loading further objects around the target must not move it
    page.wait_for_timeout(300)
    at_target()


def test_feed_scroll_to_latest_outside_limit_stays(page):
    feed = Feed(*list(range(ITEMS)), height=250)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")
    wait_until(lambda: int(page.locator('pre').last.inner_text() or 0) < 0.9 * ITEMS, page)

    # The latest objects are not loaded, so the server rerenders them, but the
    # distance to them is beyond the limit and the view must stay put
    feed.scroll_to_latest(scroll_limit=50)

    def away_from_latest():
        assert feed_el.evaluate('(el) => el.scrollHeight - el.scrollTop - el.clientHeight') > 100
    wait_until(away_from_latest, page)
    # The scroll would land once the rerendered children arrive
    page.wait_for_timeout(500)
    away_from_latest()


def test_feed_scroll_to_latest_within_limit(page):
    """Test that scroll_to_latest only triggers within the specified limit"""
    feed = Feed(
        Spacer(styles=dict(background='red'), width=200, height=200),
        Spacer(styles=dict(background='green'), width=200, height=200),
        Spacer(styles=dict(background='blue'), width=200, height=200),
        auto_scroll_limit=0, height=420
    )
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")

    expect(feed_el).to_have_js_property('scrollTop', 0)

    feed.scroll_to_latest(scroll_limit=100)
    page.wait_for_timeout(200)

    feed.append(Spacer(styles=dict(background='yellow'), width=200, height=200))
    page.wait_for_timeout(200)

    # assert scroll location is still at top
    expect(feed_el.locator('div')).to_have_count(5)
    expect(feed_el).to_have_js_property('scrollTop', 0)

    # scroll to close to bottom
    feed_el.evaluate('(el) => el.scrollTo({top: 200})')
    expect(feed_el).to_have_js_property('scrollTop', 200)

    # assert auto scroll works; i.e. distance from bottom is 0
    feed.append(Spacer(styles=dict(background='yellow'), width=200, height=200))
    page.wait_for_timeout(200)
    feed.scroll_to_latest(scroll_limit=1000)

    def assert_at_bottom():
        assert feed_el.evaluate(
            '(el) => el.scrollHeight - el.scrollTop - el.clientHeight'
        ) == 0
    wait_until(assert_at_bottom, page)


@pytest.mark.flaky(reruns=3, reruns_delay=5)
def test_feed_view_scroll_button(page):
    feed = Feed(*list(range(ITEMS)), height=250, scroll_button_threshold=50)
    serve_component(page, feed)

    feed_el = page.locator(".bk-panel-models-feed-Feed")

    # assert scroll button is visible on render
    scroll_arrow = page.locator(".scroll-button")
    expect(scroll_arrow).to_have_class('scroll-button visible')
    expect(scroll_arrow).to_be_visible()

    # click on scroll arrow
    scroll_arrow.click()

    # Assert scroll is not at 0 (view_latest)
    wait_until(lambda: feed_el.evaluate('(el) => el.scrollTop') > 0, page)
    wait_until(lambda: int(page.locator('pre').last.inner_text() or 0) > 50, page)

def test_feed_dynamic_objects(page):
    feed = Feed(height=250, load_buffer=10)
    serve_component(page, feed)

    feed.objects = list(range(ITEMS))

    wait_until(lambda: page.locator('pre').count() > 10, page)
    # Filling an empty Feed must not scroll it to the latest object
    expect(page.locator('pre').first).to_have_text('0')
    expect(page.locator('.bk-panel-models-feed-Feed')).to_have_js_property('scrollTop', 0)


def test_feed_reset_visible_range(page):
    feed = Feed(*list(range(ITEMS)), load_buffer=20, height=50, view_latest=True)
    serve_component(page, feed)

    pre = page.locator('pre')
    expect(pre.last).to_be_attached()
    page.wait_for_timeout(500)

    # FIXME: Sometimes the text is 98
    # expect(pre.last).to_have_text("99")
    def test():
        text = pre.last.text_content()
        assert text in ("98", "99")
    wait_until(test, page)

    # set objects to 20
    feed.objects = feed.objects[:20]

    # assert view reset
    page.wait_for_timeout(500)
    expect(pre.last).to_have_text("19")


class SlowChild(JSComponent):
    _esm = """
    await new Promise(resolve => { window.finishLoading = resolve })
    export function render({el}) { el.textContent = 'Loaded' }
    """
