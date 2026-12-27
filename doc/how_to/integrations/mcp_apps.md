# Render Panel objects in AI chat clients (MCP Apps)

[MCP Apps](https://github.com/modelcontextprotocol/ext-apps) let an [MCP](https://modelcontextprotocol.io) server return an interactive view that chat clients such as Claude render inline in the conversation. Panel can turn the objects your [FastMCP](https://gofastmcp.com) tools return into such views without running a Panel server: the object is serialized into a Bokeh document, sent to the client with the tool result and rendered entirely in the browser.

This guide shows how to use the `pn.io.mcp_app` decorator, how documents reach the client and what the limits are.

## Setup

You need FastMCP 3 or later in addition to Panel:

```bash
pip install panel fastmcp
```

## Decorate a tool

Write a function that returns any object Panel can display and decorate it with `pn.io.mcp_app`, passing the FastMCP server:

```python
import numpy as np
import pandas as pd
import panel as pn

from bokeh.plotting import figure
from fastmcp import FastMCP

mcp = FastMCP('sales')

df = pd.DataFrame({
    'price': np.random.gamma(2, 20, 500),
    'units': np.random.randint(1, 200, 500),
})

@pn.io.mcp_app(mcp)
def explore_sales(min_units: int = 0):
    """Plots price against units sold and lists the matching sales."""
    data = df[df.units >= min_units]
    plot = figure(title='Price vs units', sizing_mode='stretch_width', height=300)
    plot.scatter(data.price, data.units)
    size = pn.ui.IntSlider(label='Marker size', start=2, end=20, value=6)
    size.jslink(plot.renderers[0].glyph, value='size')
    return pn.ui.Column(size, plot, pn.ui.Tabulator(data, page_size=10))

if __name__ == '__main__':
    mcp.run()
```

The decorator registers `explore_sales` as a tool, keeping the function's signature and docstring so FastMCP derives the same input schema and description it would for a plain tool. It works with both regular and `async` functions.

The first decorated tool on a server also registers two things all Panel tools share:

- a `ui://panel/app.html` resource, the *shell* that contains BokehJS, Panel's JavaScript and a small renderer
- an app-only `panel_document` tool the shell uses to fetch documents that are too large to send with the result

Since the result is rendered without a Python process behind it, interactivity is limited to what runs in the browser: `jslink`, `jscallback`, Bokeh `CustomJS` callbacks and the built-in behaviour of the components (zooming and hovering in plots, sorting and paging in tables, and so on). Python callbacks such as `pn.bind` or `.param.watch` run once, when the tool builds the object, and not when the user interacts with it.

## How documents reach the client

Chat clients fetch every `ui://` resource a server declares once per connection and cache it, so the shell is the same for every call and never contains a document. The document travels with each tool result instead, in the result's `_meta` field, which clients pass to the view but not to the model:

- If the result fits under `threshold` (900 KB by default) the document is inlined. Documents are gzipped and base64 encoded when that is smaller (`compress=True`). Inlined views keep working when a conversation is reopened later because the client re-renders them from the stored result.
- Larger documents are written to a document store and the result carries a handle that the view exchanges for the document by calling `panel_document`. Calls made by the view are not subject to the size limit that applies to results of calls the model makes (1 MB including `_meta` on Claude).

Because clients re-render old views from the conversation history, stored documents should outlive the server process. The default `DiskDocumentStore` keeps them in the user cache directory for 30 days. Use `store=DiskDocumentStore(directory, expiry=...)` to change that or `store='memory'` to keep them in memory only. When a handle is no longer available the view shows "This view has expired, re-run the tool to see it again."

The model only sees the text content of the result. By default this is a short description of what was rendered (for tables, the number of rows and the column names). Pass `summary` with a string or a function `summary(obj, viewable)` to provide your own.

## Options

```python
@pn.io.mcp_app(
    mcp,
    name='explore',            # tool name, defaults to the function name
    description='...',         # defaults to the docstring
    summary=None,              # text the model sees
    threshold=900_000,         # max inline result size in bytes
    store=None,                # DiskDocumentStore() by default
    resources='inline',        # or 'cdn'
    extensions=('tabulator',), # Panel extensions included in the shell
    theme='auto',              # or 'default' / 'dark'
    height=None,               # inline height for layouts that stretch in height
    fallback=None,             # content for clients without MCP Apps support
)
def explore(...): ...
```

Any other keyword arguments are passed to `mcp.tool`.

### Resources and extensions

With `resources='inline'` (the default) the shell contains BokehJS, Panel's JavaScript and stylesheets and the extensions it includes, so rendering a view does not depend on any CDN and the shell always matches the Panel version of the server. It weighs about 4 MB, but clients fetch it once per connection. With `resources='cdn'` the shell loads the same files from their CDNs and declares those origins in the resource's CSP, which makes it tiny but depends on the client honouring the declaration. Development builds of Panel (versions with a `+` local part) are not published on the CDN, so their own files stay inline in either mode.

The Material UI (`pn.ui`) components are the exception: their bundle (about 1.4 MB) is never inlined, neither in the shell nor in documents, and always loads from the panel-material-ui CDN, which the shell declares in its CSP (both `resourceDomains` and `connectDomains`, since the bundle is fetched as an ES module). Browsers cache it, so it is downloaded once rather than with every view. Set the `PANEL_MATERIAL_UI_CDN_ROOT` environment variable to serve it from elsewhere.

All Panel tools on a server share one shell, so it includes the union of the `extensions` passed to the decorators and any extension loaded with `pn.extension(...)` before the shell is first fetched. When a document uses an extension the shell lacks, its JavaScript is sent with every result instead and Panel warns, so add frequently used extensions such as `'plotly'` or `'vega'` to `extensions`. Other components built on `JSComponent` or `ReactComponent` are supported but carry their compiled code in every document.

### Theming and sizing

The server does not know the client's theme when the tool runs, so with `theme='auto'` the view styles itself from the client's theme and style variables in the browser, so that it reads as part of the conversation rather than an embedded dashboard:

- Bokeh plots get transparent backgrounds, subtle grid lines and axes, labels and titles in the client's text colors and font, no outline and no logo, and their toolbar moves inside the plot and only appears on hover.
- Material UI (`pn.ui`) components switch to dark or light mode and take their background, text and divider colors, font and corner radius from the client.
- Classic Panel components switch between the light and dark variants of their stylesheets, with backgrounds following the client's.

Anything you set explicitly in Python, such as a plot's `background_fill_color` or a `theme_config` on a Material UI component, is kept. A theme change in the client re-renders the view. Pass `theme='dark'` or `theme='default'` to fix the theme instead, in which case Panel's own light or dark styling applies.

Views are as wide as the chat column and as tall as their content, and the outermost component has no margin so it lines up with the conversation. Use `sizing_mode='stretch_width'` so plots fill the width. Layouts that stretch in height have no natural height inline, so they get `height` pixels (500 by default). When the client supports it, a button in the bottom right corner of the view switches it to fullscreen, where layouts that stretch in height fill the screen.

### Clients without MCP Apps support

Clients that do not advertise the MCP Apps extension only receive the text summary. Pass `fallback=callable` to add content for them, for example an `ImageContent` with a PNG you rendered yourself.

## Limitations

- Templates cannot be returned; return their components instead.
- Tabulator's `pagination='remote'` needs a server, so it is rendered with local pagination.
- A view re-rendered from history uses the shell of the server version the client is connected to now. Documents created with a different Panel or Bokeh version may fail to render.
- Client behaviour varies: the size limits and caching described here were measured with Claude Desktop, and other clients may differ.
