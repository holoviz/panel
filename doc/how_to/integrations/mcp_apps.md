# Show a Panel snapshot in an MCP tool result

Use `pn.io.mcp_app` to show a plot or table in a chat client that supports [MCP Apps](https://github.com/modelcontextprotocol/ext-apps). The client renders the result in the conversation. You don't need to run a Panel server.

A snapshot supports browser interactions such as zooming a plot, sorting a table and updating a widget with `jslink`. Python callbacks won't run when the user interacts with it. For work that needs Python, add a link to the full app.

## Register a tool

Install Panel and [FastMCP](https://gofastmcp.com) in the environment your client will use:

```bash
pip install panel 'fastmcp>=4'
```

Use FastMCP 4 for the examples. Inline results also work with FastMCP 2.14.7 and 3.4.17, but Panel's snapshot tests skip versions before 4.0.0b1. The pixi unit and browser test environments require `fastmcp>=4`.

Save this as `sales.py` and configure your client to run `python /path/to/sales.py` as a local stdio server. Ask it to show sales of at least 30 units.

```python
import pandas as pd
import panel as pn

from bokeh.plotting import figure
from fastmcp import FastMCP

mcp = FastMCP('sales')
sales = pd.DataFrame({'price': [35, 40, 15, 20], 'units': [25, 30, 50, 45]})

@pn.io.mcp_app(mcp, summary=lambda data, view: f'{len(data[1].value)} matching orders.')
def show_sales(min_units: int = 0):
    """Show prices and quantities for orders of at least min_units."""
    data = sales[sales.units >= min_units]
    plot = figure(title='Price vs units', sizing_mode='stretch_width', height=250)
    plot.scatter(data.price, data.units, size=10)
    table = pn.widgets.Tabulator(data, show_index=False, disabled=True)
    return pn.Column(plot, table, sizing_mode='stretch_width')

if __name__ == '__main__':
    mcp.run()
```

The decorator accepts regular and async functions. It keeps the function's arguments and docstring for FastMCP and passes tool options such as `name`, `description` and `annotations` to `mcp.tool`.

- `summary` is the text the model sees. Pass a string or a function of the returned object and the component Panel made from it. By default Panel describes the component and lists table dimensions and column names.
- `link=('Sales', 'https://example.org/sales')` adds an **Open in Sales** button. A URL alone labels it **Open in app**. You can also pass a function of the same two arguments as `summary`. The button asks the host to open the URL with `ui/open-link`. Use a trusted URL and check permissions in the destination app.
- Clients that don't advertise MCP Apps get the summary without a document. Pass `fallback` to add content for those clients, for example a function returning an MCP `ImageContent` with a PNG.

## Return a snapshot from an existing tool

If you register tools yourself, call `register_mcp` once at startup. It registers the shared HTML resource and the `panel_document` tool for large results. The function it returns builds a `ToolResult` for each call.

```python
from panel.io.mcp_static import SHELL_URI, register_mcp

snapshot = register_mcp(mcp, extensions=['tabulator', 'vega'])

@mcp.tool(meta={'ui': {'resourceUri': SHELL_URI}})
def orders():
    """Show the orders table."""
    return snapshot(pn.widgets.Tabulator(sales), summary=f'{len(sales)} orders.')
```

If you provide your own shell and delivery mechanism, `pn.io.mcp_result(obj)` builds an inline result without a server. Use `panel.io.mcp_static.render_shell()` with the same `extensions` and `resources` options. For results over `threshold`, use the registered builder so the client can retrieve the document.

## Choose what to send and store

```{warning}
Everything in the tool result, including `_meta`, reaches the client. A chart can carry unplotted columns, and a table with remote pagination switches to local pagination and sends all rows. Check permissions, select columns and limit rows **before** constructing the object. Only return trusted components: a snapshot can contain executable JavaScript.
```

Build a new Tabulator for each call. Panel temporarily switches remote pagination to local while building the snapshot, so concurrent calls should not share a table.

Panel compresses documents with gzip and base64 when that reduces their size. Set `compress=False` to inspect the JSON. The default `threshold` of 900,000 bytes leaves room for host metadata under Claude Desktop's 1 MB tool result limit. Limits vary by client.

Above the threshold the result carries a random handle that the view exchanges for the document through `panel_document`. Set `threshold=0` to always use handles. Expiration prevents later fetches but cannot remove a copy the client has already saved.

- By default all tools on a server share one memory store. Snapshots expire after one hour or when the process restarts. The store evicts the oldest first to stay within 256 snapshots and 64 MiB, and raises a `ValueError` if a single snapshot exceeds the byte limit. To set your own limits, pass `store=MemoryDocumentStore(expiry=3600, max_items=256, max_bytes=64*1024**2)`.
- Set `store='disk'` to keep snapshots across restarts in a private user cache directory. `DiskDocumentStore(directory, expiry=3600, max_bytes=64*1024**2)` lets you set the directory, lifetime in seconds and byte budget. Use a dedicated directory accessible only to the server user (0700 on POSIX). Files are not encrypted. Expired snapshots are removed on access or the next write, and writes evict the oldest snapshots to stay within the budget.
- Local stdio assumes one trusted user. Over HTTP, handles require FastMCP authentication and the same verified access token on both calls. Use distinct credentials per user. Rotating a token invalidates access to earlier handles. An unauthenticated HTTP server can return inline snapshots only.

## Configure the view

Clients can cache `ui://panel/app.html`, so all tools on a server share one HTML shell. With `resources='inline'` (the default) it includes BokehJS, Panel and Tabulator. Pass `extensions=['tabulator', 'vega']` for tools that often return Vega charts. Panel combines extensions across tools and includes those loaded by `pn.extension` before registration. A missing extension can increase the size of every result because Panel sends its code with the document.

`resources='cdn'` loads published libraries from their CDNs. Development builds keep Panel's own files inline. `pn.ui` components load the Material UI bundle from its CDN even in inline mode. Panel declares the origins in the resource's content security policy (CSP). A host can still block these requests, JavaScript evaluation for Vega or blob modules for bundled components. FastMCP 2.14.7 only reports the CSP when listing resources, so use FastMCP 3.4 or later if your host reads it from `resources/read`.

With `theme='auto'`, plots and widgets follow the client's light or dark theme. A theme change renders the original snapshot again, resetting browser interactions. Use `theme='dark'` or `theme='default'` to choose a fixed theme. To fit the chat column, return a layout with `sizing_mode='stretch_width'` rather than a template. Layouts that stretch vertically default to 500 pixels high; set `height` on the decorator to change that.
