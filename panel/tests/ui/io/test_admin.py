import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.config import config
from panel.tests.util import serve_and_wait

# The admin panel renders panel.ui components, whose registration cannot be
# undone, so these tests have to run after the classic suite.
pytestmark = [pytest.mark.ui, pytest.mark.usefixtures('panel_ui')]

PASSWORD = 'admin-secret'

# Rendering the admin dashboard takes up to ~10s on loaded Windows runners
RENDER_TIMEOUT = 20_000


@pytest.fixture(autouse=True)
def admin_config_cleanup():
    values = {name: getattr(config, name) for name in ('_admin', '_admin_password')}
    try:
        yield
    finally:
        config.param.update(**values)


def _serve_admin(page, prefix=''):
    port = serve_and_wait({'app': '# App'}, admin=True, prefix=prefix)
    base = f'http://127.0.0.1:{port}{prefix.rstrip("/")}'
    page.goto(f'{base}/app')
    expect(page.locator('h1')).to_contain_text('App')
    return base


def test_admin_navigation(page):
    base = _serve_admin(page)
    page.goto(f'{base}/admin')

    expect(page.get_by_role('heading', name='Overview')).to_be_visible(timeout=RENDER_TIMEOUT)
    expect(page.get_by_text('Total Sessions')).to_be_visible(timeout=RENDER_TIMEOUT)

    page.get_by_role('button', name='Logs').click()
    expect(page.get_by_role('heading', name='Logs')).to_be_visible(timeout=RENDER_TIMEOUT)
    expect(page.locator('.tabulator-row').first).to_be_visible(timeout=RENDER_TIMEOUT)

    page.get_by_role('button', name='Overview').click()
    expect(page.get_by_text('Total Sessions')).to_be_visible(timeout=RENDER_TIMEOUT)


@pytest.mark.parametrize('prefix', ['', '/prefix'])
def test_admin_password_login_and_logout(page, prefix):
    config.admin_password = PASSWORD
    base = _serve_admin(page, prefix)

    page.goto(f'{base}/admin')
    expect(page).to_have_url(f'{base}/admin/login')

    page.fill('#password', 'wrong')
    page.click('button[type=submit]')
    expect(page.locator('#error-message')).to_have_text('Invalid password!')

    page.fill('#password', PASSWORD)
    page.click('button[type=submit]')
    expect(page).to_have_url(f'{base}/admin')
    expect(page.get_by_role('heading', name='Overview')).to_be_visible(timeout=RENDER_TIMEOUT)

    page.locator('button:has-text("logout")').click()
    expect(page).to_have_url(f'{base}/admin/login')
    page.goto(f'{base}/admin')
    expect(page).to_have_url(f'{base}/admin/login')
