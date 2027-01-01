# Control when resources load

This guide addresses how Panel loads the JavaScript and CSS a component needs, and when you should declare those resources up front with `pn.extension`.

---

Many Panel components are thin wrappers around a JavaScript library: `Tabulator` needs tabulator-tables, and `Plotly` needs plotly.js. Those libraries are not part of Panel itself, they are fetched by the browser.

## The default: load on demand

By default a component ships the list of libraries it needs alongside itself, and the browser fetches whatever is missing the first time the component renders. You do not have to tell Panel in advance:

```python
import pandas as pd
import panel as pn

pn.extension()

df = pd.DataFrame({"value": [1, 2, 3]})
pn.ui.Tabulator(df).servable()
```

The same holds for components created long after the page loaded, e.g. in a callback:

```python
layout = pn.ui.Column()

def show_table(event):
    layout[:] = [pn.ui.Tabulator(df)]

button = pn.ui.Button(label='Show', on_click=show_table)
pn.ui.Column(button, layout).servable()
```

A library is fetched at most once per page no matter how many components ask for it, and components that share a library share the download. If a library cannot be fetched the component renders an error message in place of itself and the rest of the page is unaffected.

## Declaring extensions up front

For libraries such as Tabulator and Plotly, passing the name to `pn.extension` puts the `<script>` and `<link>` tags directly into the page. The browser starts fetching the files while it is still parsing the HTML.

```python
pn.extension('tabulator', 'plotly')
```

For a bundled component such as `VTK`, `pn.extension('vtk')` adds a preload link to a served page instead. The browser can download the bundle early without running it until you display the component. See [`pn.extension`](../../api/cheatsheet.md#pn-extension) for the list of names and what each one does.

Declare your extensions when:

- **Initial render latency matters.** An undeclared library costs one extra round trip after Panel has initialized. On a slow connection that is visible.
- **You are exporting self-contained HTML with external libraries.** `pn.panel(...).save('out.html', resources=INLINE)` and `panel convert` embed the libraries in the output. There is nothing to embed for a component Panel did not know about, so an undeclared component in an `INLINE` export falls back to the CDN, and Panel warns about it.
- **The deployment has no internet access.** In `server` mode the libraries are served from the Panel server either way, but declaring them means the page does not depend on a runtime decision.

Conversely, leave them out when page weight matters: a dashboard that declares eight extensions loads eight libraries whether or not the user ever sees the components that need them.

:::{note}
For libraries that load on demand, declaring the extension is optional. Whether a library was preloaded or fetched on demand, it is registered in the same place on the client, so the two paths never load it twice.
:::

## Components that must be declared

Loading a *library* on demand works because libraries are just files. Loading a *Bokeh model definition* on demand does not, because the model has to exist before the document referencing it can be parsed. The `ipywidgets` extension registers such models, so it still has to be declared:

```python
pn.extension('ipywidgets')
```

## Configuration

Set `pn.config.lazy_resources = False` to disable on-demand loading of external libraries. The default is `True`. With it disabled, a component whose extension was not declared cannot load its libraries and warns, which is the pre-1.10 behaviour.

`pn.config.resource_timeout` (default `15000`, in milliseconds) is how long a component waits for its libraries before it gives up and renders an error. Raise it for large libraries on slow connections, or set it to `0` to wait indefinitely.

```python
pn.extension()

pn.config.resource_timeout = 30000
```

## MathJax

MathJax is by far the largest library a page can load, so Panel only includes it when the page needs it: when `pn.extension('mathjax')` was declared, when a `Markdown` pane, or an `HTML` pane with `disable_math=False`, contains math such as `$$e^{i\pi} + 1 = 0$$`, or when a Bokeh plot uses LaTeX labels. If math only appears in a later update, for example in text streamed into a `Markdown` pane, MathJax is fetched on demand the first time it is needed. Declare `pn.extension('mathjax')` to load it with the page instead.

## Compression and caching

The Tornado server compresses pages, scripts, stylesheets and JSON with gzip for every browser that accepts it. Panel's own static files are compressed once and then served from memory. Resources whose url contains a version, such as Panel's and Bokeh's bundles and the libraries Panel ships for its extensions, are served with long-lived cache headers, so browsers do not request them again on later visits. Files served with `--static-dirs` and the resources of custom components are revalidated on every load, so changes to them are picked up immediately.

If a reverse proxy in front of Panel already compresses responses, you can turn off Panel's compression when serving programmatically:

```python
pn.serve(pn.ui.Tabulator(df), compress=False)
```

## Authoring components

A custom component declares its resources as class attributes and gets on-demand loading for free:

```python
import panel as pn

class Toast(pn.custom.JSComponent):

    __javascript__ = ['https://cdn.jsdelivr.net/npm/notyf@3/notyf.min.js']
    __css__ = ['https://cdn.jsdelivr.net/npm/notyf@3/notyf.min.css']
    __js_skip__ = {'Notyf': __javascript__}

    _esm = """
    export function render() {
      new Notyf().success("Ready!")
    }
    """
```

`__js_skip__` tells Panel which global each script provides so it can skip scripts the page already has.

## Related resources

- [Reuse sessions](reuse_sessions.md)
- [Build custom components](../custom_components/index.md)
