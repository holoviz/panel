# Enable Automatic Threading

Using threading in Panel can either be enabled manually, e.g. by managing your own thread pool and dispatching concurrent tasks to it, or it can be managed by Panel itself by setting the `config.nthreads` parameter (or equivalently by setting it with `pn.extension(nthreads=...)`. This will start a `ThreadPoolExecutor` with the specified number of threads (or if set to `0` it will set the number of threads based on your system, i.e. `min(32, os.cpu_count() + 4)`).

Whenever an event is generated or a periodic callback fires Panel will then automatically dispatch the event to the executor. An event in this case refers to any action generated on the frontend such as the manipulation of a widget by a user or the interaction with a plot. If you are launching an application with `panel serve` you should enable this option configure this option on the CLI by setting `--num-threads`.

To demonstrate the effect of enabling threading take this example below:

```python
import panel as pn

pn.extension(nthreads=2)

def button_click(event):
    print(f'Button clicked for the {event.new}th time.')
    time.sleep(2) # Simulate long running operation
    print(f'Finished processing {event.new}th click.')

button = pn.ui.Button(label='Click me!')

button.on_click(button_click)
```

When we click the button twice successively in a single-threaded context we will see the following output:

```
> Button clicked for the 1th time.
... 2 second wait
> Finished processing 1th click.
> Button clicked for the 2th time.
... 2 second wait
> Finished processing 2th click.
```

In a threaded context on the other hand the two clicks will be processed concurrently:

```
> Button clicked for the 1th time.
> Button clicked for the 2th time.
... 2 second wait
> Finished processing 1th click.
> Finished processing 2th click.
```

```{note}
Note that the global ThreadPool is used to dispatch events triggered by changes in parameters, events (such as click events), [`defer_load`](../callbacks/defer_load) callbacks and optionally [`onload` callbacks](../callbacks/load).
```

## Serve sessions on multiple event loops (experimental)

If one Tornado event loop is busy handling messages even after you move blocking callbacks to threads, try running several loops in the same process:

```bash
panel serve app.py --num-loops 4
```

Each loop runs on a separate thread. The server sends a new page to a lightly loaded loop and routes the session's websocket, reconnects and subsequent session requests back to that loop. Setup hooks and the admin dashboard run on the first loop. The default is one loop.

You can add `--num-threads 8` for blocking callbacks. All four loops share those eight threads. Unlike [separate processes](processes), the loops share memory, so protect mutable data shared between sessions even without a callback pool. CPU-bound Python callbacks still contend for the GIL on standard Python builds.

With more than one loop, terminate TLS at a reverse proxy and allow a fresh upstream connection per request. Panel closes HTTP connections after each response except websocket upgrades because it routes connections only once. This mode requires the Tornado server and cannot be combined with `--ssl-certfile`, `--unix-socket`, multiple processes (`--num-procs`), `--reuse-sessions`, `--autoreload` or `--dev`.
