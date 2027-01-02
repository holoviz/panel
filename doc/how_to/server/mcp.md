# Serve a Panel app as an MCP App View

An [MCP Apps](https://github.com/modelcontextprotocol/ext-apps) host can display a live Panel app in a frame, pass it the result of a tool call and call Python functions on the running app. Panel implements the **View** side. You still need a host and, for hosts that discover Views through MCP, a separate MCP server that registers a tool and its `ui://` HTML resource.

## Add a tool to a served app

Save this as `app.py`:

```python
import panel as pn

text = pn.pane.Str('Waiting for a message')

if pn.state.mcp is not None:
    @pn.state.mcp.tool
    def set_text(message: str) -> str:
        """Replace the text in the View."""
        text.object = message
        return 'Updated'

text.servable()
```

Run `panel serve app.py`. The ordinary page at `http://localhost:5006/app` has no host connection. Point a host that can frame a live URL at `http://localhost:5006/app?mcp=1`. The host can list `set_text` and call it with `{"message": "Hello"}`. The pane should now read `Hello`.

To serve Views by default, run `panel serve app.py --mcp` or set `pn.config.mcp = True` before starting the server. Use `?mcp=0` to open the ordinary page, including with `--server fastapi` or `--server asgi`. Opening the View directly in a tab renders the app, but `pn.state.mcp.connected` stays false because there's no parent host.

Panel infers the tool's input schema from its type hints and checks arguments before running the function. Use JSON scalars, lists, dictionaries with string keys, unions (including `Optional`), `Literal` or enums with scalar values. A default makes an argument optional; `str | None` permits JSON `null` but doesn't let the caller omit the argument. An explicit `input_schema` changes what the host sees, but the same argument types are required. For example, accept a date as a `str` and parse it in the function. Check any constraints beyond the type hints there too.

## Choose which host to trust

By default only a parent on the View's own origin can exchange MCP messages with it. For a cross-origin host, set the exact origin of the **immediate parent** in `app.py`, before registering tools:

```python
pn.config.mcp_allowed_origins = ['https://sandbox.example.org']
```

Use a lowercase HTTP or HTTPS origin with no path or trailing slash. Include the port only if it differs from the default. This list replaces the default. A host may use a sandbox on a different origin from its chat page. Wildcards and opaque origins aren't supported. If the sandbox origin changes on each conversation, you'll need a stable parent origin or a different deployment.

Anyone who can reach the app can request `?mcp=1`. Without a parent check, any site framing a public View could read tool results and invoke registered Python functions. The origin list limits the browser bridge; it doesn't authenticate the user or protect a public app from a direct client. Use [authentication](../authentication/index.md) and check the user's permissions inside tools that access private data or change state. Treat host input as untrusted, just like widget input.

Set a `Content-Security-Policy: frame-ancestors ...` response header at your proxy to restrict which sites can frame the page, including every ancestor in a nested sandbox. A restrictive `X-Frame-Options` header may also prevent embedding. `--allow-websocket-origin` controls the page opening the WebSocket, not its parent. A View loaded from the Panel server normally connects back to its own origin.

## Check host compatibility

- The View uses the `2026-01-26` MCP Apps handshake. Hosts differ in whether they call View tools, forward partial tool input or make `ui/update-model-context` visible to the model. Read `pn.state.mcp.host_capabilities` after connection. `tool_input` and `tool_result` are reactive parameters, so you can watch them as you would a widget value.
- Claude Desktop cannot reach a local Panel app over `http://localhost` or `ws://localhost`. A live deployment needs publicly reachable HTTPS and WSS endpoints and a host policy that permits the required connections and resources. The Claude Desktop sandbox tested also blocked nested external frames, so a `ui://` resource containing only an iframe pointing at the server won't work there. HTTPS alone doesn't remove that restriction.
- Use a plain Panel layout. If an app supplies a custom document template such as `pn.template.BootstrapTemplate`, Panel warns and serves the ordinary page instead of replacing its template.
