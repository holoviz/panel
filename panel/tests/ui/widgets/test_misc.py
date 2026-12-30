import io
import re
import sys
import tempfile

import param
import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.layout import Column, Row, Tabs
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, FileDownload, TextInput

pytestmark = pytest.mark.ui
not_windows = pytest.mark.skipif(sys.platform=='win32', reason="Does not work on Windows")


@pytest.fixture
def file_download_urls(page):
    page.add_init_script("""
        const create = URL.createObjectURL.bind(URL)
        const revoke = URL.revokeObjectURL.bind(URL)
        window.fileDownloadUrls = {created: [], revoked: [], sizes: {}}
        URL.createObjectURL = blob => {
            const url = create(blob)
            if (blob.type === 'application/zip') {
                fileDownloadUrls.created.push(url)
                fileDownloadUrls.sizes[url] = blob.size
            }
            return url
        }
        URL.revokeObjectURL = url => {
            if (url in fileDownloadUrls.sizes) {
                fileDownloadUrls.revoked.push(url)
            }
            revoke(url)
        }
    """)
    return lambda: page.evaluate('fileDownloadUrls')


def test_file_download_label_updates(page):

    download = FileDownload(filename='f.txt', embed=False, callback=lambda: io.StringIO())

    serve_component(page, download)

    expect(page.locator('.bk-btn a')).to_have_text('Download f.txt')

    download.filename = 'g.txt'

    expect(page.locator('.bk-btn a')).to_have_text('Download g.txt')

@not_windows
def test_file_download_updates_when_navigating_between_dynamic_tabs(page):
    text_input = TextInput(value='abc')

    @param.depends(text_input.param.value)
    def create_file(value):
        return io.StringIO(value)

    download = FileDownload(
        callback=create_file, filename='f.txt', embed=False
    )

    tabs = Tabs(
        ("Download", Column(text_input, download)),
        ("Dummy", "dummy tab"),
        dynamic=True
    )

    serve_component(page, tabs)

    with page.expect_download() as download_info:
        page.click('.bk-btn > a')

    download = download_info.value
    tmp = tempfile.NamedTemporaryFile(suffix='.txt')
    download.save_as(tmp.name)
    try:
        assert tmp.file.read().decode('utf-8') == 'abc'
    finally:
        tmp.close()

    # A late re-render from the server replaces the input while typing
    page.click('.bk-tab:not(.bk-active)')
    expect(page.locator('.bk-input')).to_have_count(0)
    page.click('.bk-tab:not(.bk-active)')
    expect(page.locator('.bk-input')).to_have_count(1)

    page.click('.bk-input')

    page.keyboard.type('def')
    page.keyboard.press('Enter')

    with page.expect_download() as download_info:
        page.click('.bk-btn > a')

    download = download_info.value
    tmp = tempfile.NamedTemporaryFile(suffix='.txt')
    download.save_as(tmp.name)
    try:
        assert tmp.file.read().decode('utf-8') == 'abcdef'
    finally:
        tmp.close()


def test_file_download_revokes_replaced_blob_urls(page, tmp_path, file_download_urls):
    first = tmp_path / 'first.zip'
    second = tmp_path / 'second.zip'
    first.write_bytes(b'\x00\xff\x80')
    second.write_bytes(b'\x01\x02\x03\x04')

    download = FileDownload(file=first, auto=True)
    row = Row(download)
    remove = Button(label='Remove', on_click=lambda event: row.remove(download))
    serve_component(page, Column(remove, row))

    with page.expect_download() as download_info:
        page.get_by_text('Download first.zip', exact=True).click()
    assert download_info.value.path().read_bytes() == b'\x00\xff\x80'
    urls = file_download_urls()
    assert len(urls['created']) == 1
    first_url = urls['created'][0]
    assert urls['revoked'] == []

    download.file = second
    expect(page.locator('.bk-btn a')).to_have_text('Download second.zip')
    with page.expect_download() as download_info:
        page.get_by_text('Download second.zip', exact=True).click()
    assert download_info.value.path().read_bytes() == b'\x01\x02\x03\x04'
    urls = file_download_urls()
    assert len(urls['created']) == 2
    second_url = urls['created'][1]
    assert urls['revoked'] == [first_url]

    page.get_by_role('button', name='Remove').click()
    expect(page.locator('.bk-btn a')).to_have_count(0)
    wait_until(lambda: file_download_urls()['revoked'] == [first_url, second_url], page)


def test_file_download_auto_false_keeps_blob_url_until_removed(page, tmp_path, file_download_urls):
    path = tmp_path / 'example.zip'
    payload = b'\x00\xff\x80'
    path.write_bytes(payload)

    download = FileDownload(file=path, auto=False)
    row = Row(download)
    remove = Button(label='Remove', on_click=lambda event: row.remove(download))
    serve_component(page, Column(remove, row))

    page.get_by_text('Transfer example.zip', exact=True).click()
    expect(page.locator('.bk-btn a')).to_have_text('Download example.zip')
    expect(page.locator('.bk-btn a')).to_have_attribute('href', re.compile(r'^blob:'))
    urls = file_download_urls()
    assert len(urls['created']) == 1
    url = urls['created'][0]
    assert urls['revoked'] == []
    assert urls['sizes'][url] == len(payload)

    with page.expect_download() as download_info:
        page.get_by_text('Download example.zip', exact=True).click()
    assert download_info.value.path().read_bytes() == payload
    assert file_download_urls()['revoked'] == []

    download.disabled = True
    expect(page.locator('.bk-btn a')).to_have_attribute('disabled', re.compile(r'.+'))
    download.disabled = False
    expect(page.locator('.bk-btn a')).not_to_have_attribute('disabled', re.compile(r'.*'))
    expect(page.locator('.bk-btn a')).to_have_attribute('href', url)

    page.get_by_role('button', name='Remove').click()
    expect(page.locator('.bk-btn a')).to_have_count(0)
    wait_until(lambda: file_download_urls()['revoked'] == [url], page)


def test_file_download_icon_updates(page):
    download = FileDownload()
    serve_component(page, download)

    link = page.locator('.bk-btn a')
    expect(link).to_be_visible()
    expect(link.locator('.bk-icon')).to_have_count(0)

    download.icon = 'star'
    expect(link.locator('.ti-star')).to_have_count(1)

    download.icon_size = '26px'
    expect(link.locator('.ti-star')).to_have_css('font-size', '26px')

    download.icon = None
    expect(link.locator('.ti-star')).to_have_count(0)


def test_file_download_icon_set_and_clear_without_waiting(page):
    import panel as pn

    download = FileDownload()
    trigger = Button(label='Flash icon')

    def flash(_):
        with pn.io.hold(policy='collect'):
            download.icon = 'star'
            download.icon = None
        download.label = 'Done'

    trigger.on_click(flash)
    serve_component(page, Column(download, trigger))

    link = page.locator('.bk-btn a')
    expect(link).to_be_visible()
    expect(link.locator('.bk-icon')).to_have_count(0)

    page.get_by_role('button', name='Flash icon').click()
    expect(link).to_have_text('Done')
    expect(link.locator('.ti-star')).to_have_count(0)
    expect(link.locator('.bk-icon')).to_have_count(0)
