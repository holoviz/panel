# Launch multiple processes

Launching a Panel application on multiple processes is effectively a simpler way to scale your application. One major advantage is that it is easy to set up, when deploying your application with `panel serve` simply configure `--num-procs N`, where N is the number of processes. Generally choose an `N` that is no larger than the number of processors on your machine.

Each process has the same overhead and all processes contend for the same memory and compute resources, so this uses significantly more resources than a single process. However if your application is single-threaded and you have sufficient memory this is a simple way to make your application scale.

## Sticky sessions

A Panel session lives in one process: the page request creates it and the websocket the page opens afterwards has to reach the same process. By default (`--num-procs-mode sticky`) `panel serve` therefore starts a small dispatcher process that owns the listening socket. For every new connection it reads the request headers without consuming them, picks a worker and hands the connection itself to that worker, which then serves it as if it had accepted it. No traffic is proxied.

The dispatcher picks the worker as follows:

- A websocket or HTTP request for a known Bokeh session goes to the worker that created it. This includes pages opened with `show_session()`.
- Otherwise, a request carrying the `panel_worker` cookie goes to the worker it names if that worker is responsive. Workers set this cookie (`HttpOnly`, `SameSite=Lax`, scoped to the `--prefix`) on their responses to keep reloads on the same worker.
- Any other request goes to the responsive worker with the fewest sessions.

The dispatcher tracks up to 100,000 sessions. It forgets a session when Bokeh destroys it or its worker exits. If more sessions are live at once, the oldest entries drop out. Reconnects for those sessions then rely on the cookie or, without one, may reach a different worker.

If a worker stops reporting its load or accepting connections for 10 seconds, the dispatcher prefers other workers for new sessions. Requests for existing sessions and connections already handed to a worker wait for it to finish, even during a long callback or a slow `--setup` script. If all workers are busy, new requests can wait too. Each worker's queue holds at most 256 connections. If the owner's queue is full, the dispatcher refuses the connection rather than starting a second copy of the session.

The dispatcher closes connections with incomplete headers after 10 seconds or at the 64 KiB header limit. If more than 1,024 connections are waiting for headers, it closes the oldest incomplete one.

The dispatcher routes whole TCP connections, so every later request on a kept-alive HTTP connection stays with the worker the connection was handed to, whatever cookie it carries. If a worker crashes the dispatcher restarts it in the same slot; the sessions it held are lost, and clients with its cookie are routed to the restarted worker.

`--num-procs` greater than one requires a POSIX system; Bokeh rejects it on Windows. Sticky routing is only available over plain HTTP and TCP. With TLS (`--ssl-certfile`, or `ssl_options` in `http_server_kwargs`) or `--unix-socket` the dispatcher cannot be used, and `panel serve` logs a warning and falls back to the shared mode.

Behind a reverse proxy that terminates TLS, sticky routing works as long as the proxy opens a separate upstream connection per client connection. A proxy that pools upstream connections and reuses one for requests from different clients sends all of them to the worker that connection was handed to, ignoring their cookies. In that case, or when you want the proxy to control affinity, run one single-process `panel serve` per port and let the proxy route to those endpoints with its own sticky sessions. A sticky proxy pointed at a single `--num-procs` port cannot pick the worker, since the worker is chosen by the dispatcher (or, in shared mode, by the operating system) when the connection is accepted.

`--num-procs-mode shared` restores the previous behaviour, where all workers accept connections from one shared socket and the operating system decides which worker gets each connection. The page and its websocket can then end up in different workers, which builds the session twice and loses it when the websocket reconnects to another worker.
