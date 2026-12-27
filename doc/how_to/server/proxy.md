# Configuring a reverse proxy

If the goal is to serve an web application to the general Internet, it is often desirable to host the application on an internal network, and proxy connections to it through some dedicated HTTP server. For some basic configurations to set up a Bokeh server behind some common reverse proxies, including Nginx and Apache, refer to the [Bokeh documentation](https://docs.bokeh.org/en/latest/docs/user_guide/server/deploy.html#basic-reverse-proxy-setup).

Three things can cause issues when deploying a Panel app behind a reverse proxy: WebSocket connections, large client headers and the path the proxy serves the app on.

## WebSockets

A Panel app talks to the server over a WebSocket, so the proxy has to forward the `Upgrade` and `Connection` headers, and the server has to accept connections that originate from the public host:

```bash
panel serve app.py --allow-websocket-origin example.org
```

## Client Headers

To communicate cookies and headers across processes, Panel may include this information in a JSON web token, sending it via a WebSocket. In certain cases this token can grow very large causing Nginx (or another reverse proxy) to drop the request. You may have to work around this by overriding the default Nginx setting `large_client_header_buffers`:

```
large_client_header_buffers 4 24k;
```

Unless session ids are signed, a client can choose the content of this token, so when a WebSocket reaches a process that has not seen the page request and creates the session itself, Panel takes the headers and cookies from the WebSocket request instead. Behind a load balancer without sticky sessions that means headers your proxy only adds to the page request are missing from `pn.state.headers`. Sign the session ids with a secret shared by all processes (`--session-ids signed` together with `BOKEH_SECRET_KEY`) to carry the page request's headers over.

## Serving on a path prefix

A proxy frequently serves an app on a sub-path of a host, e.g. `https://example.org/myapp/`. The pages Panel renders load their resources and open their WebSocket using URLs relative to the page, so they work on any path without configuration. Redirects are different: to send a user to the login page, back to the app after logging in, or to tell an OAuth provider where to return to, Panel has to know the public URL of the server. There are two ways to set this up.

### The proxy strips the prefix

The proxy removes the prefix before forwarding the request, so that `https://example.org/myapp/app` reaches Panel as `/app`. Panel then has to be told about the prefix, which can be done by the proxy itself or on the command line.

**Let the proxy declare it.** Start Panel with `--use-xheaders` and have the proxy set the standard forwarding headers:

```bash
panel serve app.py --use-xheaders --allow-websocket-origin example.org
```

```nginx
location /myapp/ {
    proxy_pass http://127.0.0.1:5006/;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header X-Forwarded-Prefix /myapp;
    proxy_set_header X-Forwarded-Uri "";
    proxy_buffering off;
}
```

With `--use-xheaders` Panel reads the following headers:

| Header | Used for |
| --- | --- |
| `X-Forwarded-Proto` | The protocol, `http` or `https` |
| `X-Forwarded-Host` | The public host, if the proxy does not pass on the `Host` header |
| `X-Forwarded-Prefix` (or `X-Script-Name`) | The path prefix the proxy stripped |
| `X-Forwarded-Uri` | The original path of a renamed app, only with `--use-forwarded-uri` |
| `X-Forwarded-For` | The address of the client |

Some proxies set these on their own, e.g. the `StripPrefix` middleware of Traefik adds `X-Forwarded-Prefix`. `X-Script-Name` is only read if `X-Forwarded-Prefix` is not set. If several proxies append to a header, Panel uses the first value, except for `X-Forwarded-Uri`, where commas are part of the URI. A value that is not a plain host or a plain absolute path is ignored and logged as a warning.

:::{warning}
Only enable `--use-xheaders` if the server can exclusively be reached through a proxy which sets or removes these headers. Otherwise a client can send them itself. Without the flag the headers are ignored.
:::

**Declare it on the command line.** If you cannot change the headers the proxy sets, provide the prefix with `--root-path`:

```bash
panel serve app.py --root-path /myapp --allow-websocket-origin example.org
```

An explicit `--root-path` takes precedence over the `X-Forwarded-Prefix` header.

### The proxy keeps the prefix

The proxy forwards the request unchanged and Panel serves everything below the prefix itself:

```bash
panel serve app.py --prefix /myapp --allow-websocket-origin example.org
```

```nginx
location /myapp/ {
    proxy_pass http://127.0.0.1:5006;
    ...
}
```

`--prefix` and `--root-path` may be combined if the proxy strips only part of the path.

### The proxy renames an app path

If the proxy maps `/site/report` to `/dashboard`, the prefix alone would send users back to `/site/dashboard` after login. Enable both `--use-xheaders` and `--use-forwarded-uri` to return them to `/site/report` instead. Panel ignores `X-Forwarded-Uri` by default.

On the app route, overwrite the header with the original URI. In Nginx, add these directives alongside the host, protocol and WebSocket headers above:

```nginx
proxy_set_header X-Forwarded-Prefix /site;
proxy_set_header X-Forwarded-Uri $request_uri;
```

Map `/site/report` and its subpaths to `/dashboard` and its subpaths, including the WebSocket. Strip `/site` on the other routes, including `/site/login` and `/site/static/`. Keep setting `X-Forwarded-Prefix: /site` and clear the original URI on every route where you don't set it (`proxy_set_header X-Forwarded-Uri "";`). Otherwise Nginx passes through a client-supplied value.

For OAuth, register `https://example.org/site` with the provider and forward the exact path `/site` to `/` with the query string intact. If you scope the authentication cookie, use the public path (`--cookie-path /site`).

Panel takes the path from the header and the query string from the request it receives. If the path falls outside the public root or contains encoded dots, slashes or backslashes, Panel ignores it and uses the prefix instead.

## OAuth behind a proxy

The redirect URI Panel sends to the OAuth provider is the public URL of the server root, built from the protocol and host of the request, the root path and the prefix. In the examples above it is `https://example.org/myapp`, which is the URL you have to register with the provider. For this to work the protocol and host have to reach Panel, so either let the proxy pass on the `Host` header or set `X-Forwarded-Host`, and set `X-Forwarded-Proto` if the proxy terminates TLS, together with `--use-xheaders`.

If the public URL cannot be derived from the request, e.g. because the proxy listens on a non-standard port it does not report, declare the redirect URI explicitly. It has to point at the server root or at its login endpoint:

```bash
panel serve app.py --root-path /myapp ... --oauth-redirect-uri https://example.org/myapp/login
```

:::{important}
As of Panel 1.11 the default redirect URI includes the `--prefix` and, with `--use-xheaders`, follows the `X-Forwarded-Host` and `X-Forwarded-Prefix` (or `X-Script-Name`) headers of the proxy. If you registered the previous default with your provider, i.e. the URL without the prefix or with the host Panel is reachable on internally, either register the new redirect URI or keep the old one by passing it as `--oauth-redirect-uri`.
:::

`--oauth-redirect-uri` only determines where the provider sends the user. Where Panel sends the user afterwards is determined by the root path, so a proxy which strips a prefix still needs `--root-path` or the `X-Forwarded-Prefix` header.
