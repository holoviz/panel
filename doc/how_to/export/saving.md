# Save App to File

This guide addresses how to export an app to a HTML or PNG file.

---

In case you don't need an actual server or simply want to export a static snapshot of a panel app, you can use the ``save`` method, which allows exporting the app to a standalone HTML or PNG file.

By default, the HTML file generated will depend on loading JavaScript code for BokehJS from the online ``CDN`` repository, to reduce the file size. If you need to work in an air-gapped or no-network environment, you can declare that ``INLINE`` resources should be used instead of ``CDN``:

```python
import panel as pn
from bokeh.resources import INLINE

pane = pn.ui.Markdown('# My report')
pane.save('test.html', resources=INLINE)
```

Additionally the save method also allows enabling the `embed` option, which, as explained above, will embed the apps state in the app or save the state to json files which you can ship alongside the exported HTML.

Finally, if a 'png' file extension is specified, the exported plot will be rendered as a PNG. Taking the screenshot requires a browser automation library, either [Selenium](https://www.selenium.dev/) with a browser and its driver, or [Playwright](https://playwright.dev/python/) with a browser installed through `playwright install chromium`:

```python
pane.save('test.png')
```

By default Panel uses the backend Bokeh would choose, i.e. the one set with the `BOKEH_EXPORT_BACKEND` environment variable, otherwise Selenium if it is installed and Playwright if it is not. Pass `backend` to pick one explicitly:

```python
pane.save('test.png', backend='playwright')
```

## Customize the favicon

For standalone HTML exported from a regular layout such as `pn.Row` or `pn.Column`, pass the `favicon` argument to `.save()`. This also works with `embed=True`, without using a Panel template or editing the generated HTML:

```python
import panel as pn

layout = pn.Column("# My report")
layout.save(
    "report.html",
    title="My report",
    embed=True,
    favicon="favicon.ico",
)
```

`favicon` accepts a local file path (which Panel automatically embeds as a base64 data URI), a URL, or a pre-encoded data URI. If you pass a relative URL that does not exist as a local file, it is resolved relative to the exported HTML, so place the icon file alongside `report.html`.

You can also pass `app_favicon` via `template_variables` (for example, `template_variables={"app_favicon": "favicon.ico"}`) when you do not want Panel to read or embed a local file automatically. These examples use the default HTML export template; a custom Jinja2 `template` must render `favicon` or `app_favicon` itself.

## Related Resources
