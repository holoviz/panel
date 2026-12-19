from pathlib import Path

import pytest

from numpy.testing import assert_allclose

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui

from panel.layout import Row
from panel.pane import PDF, PNG, SVG
from panel.tests.util import serve_component, wait_for_server, wait_until

PDF_FILE = 'https://assets.holoviz.org/panel/samples/pdf_sample.pdf'
PNG_FILE = 'https://assets.holoviz.org/panel/samples/png_sample.png'
SVG_FILE = 'https://assets.holoviz.org/panel/samples/svg_sample.svg'

def get_bbox(page, obj):
    _, port = serve_component(page, obj)
    if isinstance(obj, Row):
        obj = obj[0]

    wait_for_server(port)

    if obj.embed:
        page.goto(f"http://127.0.0.1:{port}")
    else:
        with page.expect_response(obj.object):
            page.goto(f"http://127.0.0.1:{port}")
    wait_until(lambda: page.locator("img") is not None, page)
    for _ in range(5):
        bbox = page.locator("img").bounding_box()
        if bbox["width"] and bbox["height"]:
            return bbox
        page.wait_for_timeout(100)

    raise TimeoutError("Image has not been loaded")

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_native_size(embed, page):
    png = PNG(PNG_FILE, embed=embed)
    bbox = get_bbox(page, png)
    assert bbox['width'] == 800
    assert bbox['height'] == 600

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_native_size_with_width(embed, page):
    png = PNG(PNG_FILE, embed=embed, width=200)
    bbox = get_bbox(page, png)
    assert bbox['width'] == 200
    assert bbox['height'] == 150

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_native_size_with_height(embed, page):
    png = PNG(PNG_FILE, embed=embed, height=200)
    bbox = get_bbox(page, png)
    assert int(bbox['width']) == 266
    assert bbox['height'] == 200

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_scaled_fixed_size(embed, page):
    png = PNG(PNG_FILE, width=400, embed=embed)
    bbox = get_bbox(page, png)
    assert bbox['width'] == 400
    assert bbox['height'] == 300

@pytest.mark.parametrize('sizing_mode', ['scale_width', 'stretch_width'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_scale_width(sizing_mode, embed, page):
    png = PNG(PNG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(png, width=800)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 585

@pytest.mark.parametrize('sizing_mode', ['scale_height', 'stretch_height'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_scale_height(sizing_mode, embed, page):
    png = PNG(PNG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(png, height=500)
    bbox = get_bbox(page, row)
    assert int(bbox['width']) == 653
    assert bbox['height'] == 490

@pytest.mark.parametrize('sizing_mode', ['stretch_both', 'scale_both'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_scale_both(sizing_mode, embed, page):
    png = PNG(PNG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(png, width=800, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 490

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_stretch_width(embed, page):
    png = PNG(PNG_FILE, sizing_mode='stretch_width', fixed_aspect=False, embed=embed, height=500)
    row = Row(png, width=1000)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 980
    assert bbox['height'] == 500

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_stretch_height(embed, page):
    png = PNG(PNG_FILE, sizing_mode='stretch_height', fixed_aspect=False, width=500, embed=embed)
    row = Row(png, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 500
    assert bbox['height'] == 490

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_png_stretch_both(embed, page):
    png = PNG(PNG_FILE, sizing_mode='stretch_both', fixed_aspect=False, embed=embed)
    row = Row(png, width=800, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 490

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_native_size(embed, page):
    svg = SVG(SVG_FILE, embed=embed)
    bbox = get_bbox(page, svg)
    assert_allclose(bbox['width'], 507.21, atol=0.05)
    assert int(bbox['height']) == 427

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_scaled_fixed_size(embed, page):
    svg = SVG(SVG_FILE, width=250, embed=embed)
    bbox = get_bbox(page, svg)
    assert bbox['width'] == 250
    assert int(bbox['height']) == 210

@pytest.mark.parametrize('sizing_mode', ['scale_width', 'stretch_width'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_scale_width(sizing_mode, embed, page):
    svg = SVG(SVG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(svg, width=800)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 657.921875

@pytest.mark.parametrize('sizing_mode', ['scale_height', 'stretch_height'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_scale_height(sizing_mode, embed, page):
    svg = SVG(SVG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(svg, height=500)
    bbox = get_bbox(page, row)
    assert int(bbox['width']) == 580
    assert bbox['height'] == 490

@pytest.mark.parametrize('sizing_mode', ['stretch_both', 'scale_both'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_scale_both(sizing_mode, embed, page):
    svg = SVG(SVG_FILE, sizing_mode=sizing_mode, fixed_aspect=True, embed=embed)
    row = Row(svg, width=800, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 490

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_stretch_width(embed, page):
    svg = SVG(SVG_FILE, sizing_mode='stretch_width', fixed_aspect=False, embed=embed, height=500)
    row = Row(svg, width=1000)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 980
    assert bbox['height'] == 500

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_stretch_height(embed, page):
    svg = SVG(SVG_FILE, sizing_mode='stretch_height', fixed_aspect=False, width=500, embed=embed)
    row = Row(svg, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 500
    assert bbox['height'] == 490

@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.internet
def test_svg_stretch_both(embed, page):
    svg = SVG(SVG_FILE, sizing_mode='stretch_both', fixed_aspect=False, embed=embed)
    row = Row(svg, width=800, height=500)
    bbox = get_bbox(page, row)
    assert bbox['width'] == 780
    assert bbox['height'] == 490

@pytest.mark.internet
def test_pdf_embed(page):
    pdf_pane = PDF(PDF_FILE, embed=True)

    _, port = serve_component(page, pdf_pane)

    src = page.locator("embed").get_attribute('src')

    assert src.startswith(f"blob:http://127.0.0.1:{port}")
    assert src.endswith("#page=1")

@pytest.mark.internet
def test_pdf_embed_start_page(page):
    # The pdf does not have 2 pages just to verify #page is set
    pdf_pane = PDF(PDF_FILE, start_page=22, embed=True)

    _, port = serve_component(page, pdf_pane)

    src = page.locator("embed").get_attribute('src')

    assert src.startswith(f"blob:http://127.0.0.1:{port}")
    assert src.endswith("#page=22")

@pytest.mark.internet
def test_pdf_no_embed_start_page(page):
    # The pdf does not have 2 pages just to verify #page is set
    pdf_pane = PDF(PDF_FILE, start_page=22, embed=False)

    serve_component(page, pdf_pane)

    src = page.locator("embed").get_attribute('src')
    assert src == PDF_FILE + "#page=22"

def test_pdf_local_bytes_no_embed_uses_blob_url(page):
    path = Path(__file__).parent.parent.parent / "test_data" / "sample.pdf"
    pdf_pane = PDF(path.read_bytes(), embed=False)

    _, port = serve_component(page, pdf_pane)

    src = page.locator("embed").get_attribute('src')

    assert src.startswith(f"blob:http://127.0.0.1:{port}")
    assert src.endswith("#page=1")

@pytest.fixture
def assert_pdf_urls(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(error))
    page.add_init_script("""
        const create = URL.createObjectURL.bind(URL)
        const revoke = URL.revokeObjectURL.bind(URL)
        window.pdfUrls = {created: [], revoked: [], attached: []}
        window.pdfEmbeds = new Map()
        URL.createObjectURL = blob => {
            const url = create(blob)
            if (blob.type === 'application/pdf') pdfUrls.created.push(url)
            return url
        }
        URL.revokeObjectURL = url => {
            const src = url.split('#')[0]
            if (pdfEmbeds.get(src)?.isConnected) pdfUrls.attached.push(url)
            if (pdfUrls.created.includes(src) || src.endsWith('.pdf')) pdfUrls.revoked.push(url)
            revoke(url)
        }
    """)

    def check(*embeds):
        live = [embed.evaluate("""el => {
            const url = el.src.split('#')[0]
            pdfEmbeds.set(url, el)
            return url
        }""") for embed in embeds]
        urls = page.evaluate('pdfUrls')
        assert not errors
        assert not urls['attached']
        assert sorted(urls['created']) == sorted(urls['revoked'] + live)

    return check


def test_pdf_defers_blob_until_render(page, panel_ui, assert_pdf_urls):
    pdf = panel_ui.PDF(Path(__file__).parents[2] / 'test_data' / 'sample.pdf')
    serve_component(page, pdf)
    embed = page.locator('embed[type="application/pdf"]')
    assert_pdf_urls(embed)

    model, _ = next(iter(pdf._models.values()))
    created, src = page.evaluate("""async id => {
        const {build_view} = Bokeh.require('core/build_views')
        const view = await build_view(Bokeh.index.find_one_by_id(id).model.clone())
        const before = pdfUrls.created.length
        view.model.start_page = 2
        const created = pdfUrls.created.length - before
        view.render()
        const src = view.shadow_el.querySelector('embed').src
        view.remove()
        return [created, src]
    }""", model.id)
    assert created == 0
    assert src.endswith('#page=2')
    assert_pdf_urls(embed)


def test_pdf_releases_replaced_urls(page, panel_ui, assert_pdf_urls):
    data = (Path(__file__).parents[2] / 'test_data' / 'sample.pdf').read_bytes()
    pdf = panel_ui.PDF(data, embed=False, width=400, height=500)
    url = 'http://127.0.0.1/sample.pdf'
    page.route(url, lambda route: route.fulfill(body=data, content_type='application/pdf'))

    def button(label, **params):
        return panel_ui.Button(label=label, on_click=lambda event: pdf.param.update(**params))

    serve_component(page, panel_ui.Column(
        panel_ui.Row(
            button('Next', start_page=2), button('Resize', width=500),
            button('Replace', object=data + b'\n'), button('Link', object=url),
            button('Reload', object=data, embed=True), button('Clear', object=None),
        ),
        pdf,
    ))
    embed = page.locator('embed[type="application/pdf"]')
    expect(embed).to_be_visible()
    assert_pdf_urls(embed)

    page.get_by_role('button', name='Next').click()
    expect(page.locator('embed[src$="#page=2"]')).to_be_visible()
    assert_pdf_urls(embed)

    page.get_by_role('button', name='Resize').click()
    expect(embed).to_have_css('width', '500px')
    assert_pdf_urls(embed)

    previous = embed.get_attribute('src')
    page.get_by_role('button', name='Replace').click()
    expect(embed).not_to_have_attribute('src', previous)
    assert embed.evaluate('async el => (await (await fetch(el.src)).blob()).size') == len(data) + 1
    assert_pdf_urls(embed)

    page.get_by_role('button', name='Link').click()
    expect(embed).to_have_attribute('src', f'{url}#page=2')
    assert_pdf_urls()

    page.get_by_role('button', name='Reload').click()
    expect(page.locator('embed[src^="blob:"][src$="#page=2"]')).to_be_visible()
    assert embed.evaluate('async el => (await (await fetch(el.src)).blob()).size') == len(data)
    assert_pdf_urls(embed)

    page.get_by_role('button', name='Clear').click()
    expect(embed).to_have_count(0)
    assert_pdf_urls()


def test_pdf_removal_only_releases_own_url(page, panel_ui, assert_pdf_urls):
    path = Path(__file__).parents[2] / 'test_data' / 'sample.pdf'
    first, second = panel_ui.PDF(path), panel_ui.PDF(path, start_page=2)
    row = panel_ui.Row(first, second)
    remove = panel_ui.Button(label='Remove first', on_click=lambda event: row.remove(first))
    serve_component(page, panel_ui.Column(remove, row))
    embeds = page.locator('embed[type="application/pdf"]')
    expect(embeds).to_have_count(2)
    assert_pdf_urls(embeds.first, embeds.last)

    page.get_by_role('button', name='Remove first').click()
    expect(embeds).to_have_count(1)
    assert_pdf_urls(embeds)
    assert embeds.get_attribute('src').endswith('#page=2')
    assert embeds.evaluate('async el => (await fetch(el.src)).ok')

    model, _ = next(iter(second._models.values()))
    page.evaluate("""id => {
        const view = Bokeh.index.find_one_by_id(id)
        view.remove()
        view.remove()
    }""", model.id)
    expect(embeds).to_have_count(0)
    assert_pdf_urls()
