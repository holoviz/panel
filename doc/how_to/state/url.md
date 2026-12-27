# Access and Manipulate the URL

This guide addresses how to access and manipulate the URL.

This powerful technique enables you to save the state of your app via the url. You can bookmark the URL or share the URL with friends or colleagues to open the app in the exact same state later.

## Access

When starting a server session Panel will attach a `Location` component which can be accessed using `pn.state.location`. The `Location` component serves a number of functions:

- Navigation between pages via ``pathname``
- Sharing (parts of) the page state in the url as ``search`` parameters for bookmarking and sharing.
- Navigating to subsections of the page via the ``hash_`` parameter.

### Core

* **``pathname``** (string): pathname part of the url, e.g. '/how_to/layout/spacing.html'.
* **``search``** (string): search part of the url e.g. '?color=blue'.
* **``hash_``** (string): hash part of the url e.g. '#margin-parameter'.
* **``reload``** (bool): Whether or not to reload the page when the url is updated.
    - For independent apps this should be set to True.
    - For integrated or single page apps this should be set to False.

### Readonly

* **``href``** (string): The full url, e.g. 'https://panel.holoviz.org:443/how_to/layout/spacing.html?color=blue#margin-parameter'.
* **``protocol``** (string): protocol part of the url, e.g. 'http:' or 'https:'
* **``port``** (string): port number, e.g. '80'

```{note}
In a notebook environment `pn.state.location` is not initialized until the first plot has been displayed
```

## Manipulate

By default the current [query parameters](https://en.wikipedia.org/wiki/Query_string) in the URL (specified as a URL suffix such as `?color=blue`) are made available on `pn.state.location.query_params`.

## Sync and Unsync

To make working with query parameters straightforward the `Location` object provides a `sync` method which allows syncing query parameters with the parameters on a `Parameterized` object.

We will start by defining a `Parameterized` class:

```python
import panel as pn
import param

class Settings(param.Parameterized):
    integer = param.Integer(default=1, bounds=(0, 10))
    string = param.String(default='A string')

    dont_sync = param.String(default='A string')
```

Now we will use the `pn.state.location` object to sync it with the URL query string. The sync method takes the **`Parameterized` class or instance** to sync with as the first argument and a list or dictionary of the parameters as the second argument. If a dictionary is provided it should map from the Parameterized object's parameters to the query parameter name in the URL:

```python
settings = Settings()

pn.state.location.sync(settings, {'integer': 'int', 'string': 'str'})
```

Now the Parameterized object is bi-directionally linked to the URL query parameter.

Lets try to serve it as an app

```Python
pn.Param(settings).servable()
```

<video muted controls loop poster="../../_static/images/location_example_app.png" style="max-height: 400px; max-width: 100%;">
    <source src="https://assets.holoviz.org/panel/how_to/state/sync_url.mp4" type="video/mp4">
    Your browser does not support the video tag.
</video>

Note to *unsync* the Parameterized object you can simply call `pn.state.location.unsync(query_example)`.

### Sync a list of Parameterized objects

URL query parameters can only contain serializable values. To synchronize a
list of `Parameterized` objects, define how the list parameter converts its
items to and from plain Python values:

```python
class Curve(param.Parameterized):
    product = param.String()

class CurveList(param.List):

    @classmethod
    def serialize(cls, value):
        return [{"product": curve.product} for curve in value]

    @classmethod
    def deserialize(cls, value):
        return [Curve(**curve) for curve in value]

class CurveCollection(param.Parameterized):
    curves = CurveList(default=[], item_type=Curve)

collection = CurveCollection(curves=[Curve(product="A")])
pn.state.location.sync(collection, ["curves"])

pn.Param(collection).servable()
```

Changing `collection.curves` now updates the URL with a JSON representation,
and loading that URL reconstructs the `Curve` objects. Keep synchronized data
small and non-sensitive because query strings have practical length limits and
are commonly retained in browser history and server logs.

### Browser history

Every change to a synced parameter adds an entry to the browser history, so the Back and Forward buttons step through the states of the app and the synced parameters follow them. Settings that should not be stepped through, such as a theme, can instead replace the current entry:

```python
pn.state.location.sync(settings, ['theme'], replace=True)
```

State an app writes to the URL while the page loads replaces the entry of the page that was loaded rather than adding a new one.

## Sync the path

An app with several pages usually reflects the page it shows in the path of the URL rather than in the query string, e.g. `/app/projects/alpha/tasks`. `sync_path` maps parameters to the segments of the path below the path the app is served on:

```python
class Navigation(param.Parameterized):
    project = param.String(default='alpha')
    view = param.Selector(default='overview', objects=['overview', 'tasks', 'board'])

nav = Navigation()

pn.state.location.sync_path(nav, '/projects/{project}/{view}')
```

Setting `nav.view = 'tasks'` now navigates to `/app/projects/alpha/tasks`, Back returns to the previous page and loading `/app/projects/beta/board` opens that page. Segments in braces stand for the value of a parameter, other segments are literal and a final `{name:path}` segment takes the remainder of the path, slashes included. The path ends before the first parameter that is `None` or empty, and literal segments after the last parameter, such as `settings` in `/user/{user}/settings`, are only included when every parameter is set. Parameters a path omits take the values they had when they were synced, so `/app` shows the page the app starts on. Browsers remove `.` and `..` segments from a path, so a value that would produce one, such as `..` or `a/../b` for a `{name:path}` segment, is not written to the URL and `sync_path` logs a warning. A loaded path whose values have such a segment, including an encoded one like `%2e%2e` or `..%2F`, is not applied and is treated like a value the parameters do not accept, described below. Leading slashes of a `{name:path}` value, e.g. a file path like `/home/user`, are written encoded as `%2F` so that the path cannot start with `//`, which a browser reads as another host, and they are decoded to the same value when the page is loaded. When a watcher changes synced parameters in response to a path or query loaded from the URL, e.g. to reset the view when the project changes, the URL is updated to match, replacing the current history entry.

For a reload or a bookmarked link to find the app again the server has to serve it on the paths below its route as well:

```bash
panel serve app.py --subpaths
```

or `pn.serve(app, subpaths=True)`. `--subpaths` takes the names of the apps that should handle their subpaths, e.g. `--subpaths app`, and combined with `--index app` the app also handles every path of the server that nothing else does. An app only ever handles the paths below its own route, static files and the other endpoints of the server take precedence, and where routes overlap the longer one wins. Equivalently, serve the app on a route ending in a `{name:path}` segment, e.g. `pn.serve({'/app/{subpath:path}': app})`, which also matches `/app` itself. `pn.state.location.root` is the path the app is served on, which the synced path is relative to, and `unsync_path()` stops syncing it. When `--subpaths` is given after the files to serve, as in `panel serve app.py --subpaths`, it applies to every app; `--subpaths app.py` also serves the file, and `--subpaths` logs a warning for a name that matches no app. With `pn.config.reuse_sessions` only the session of the root of such an app is reused, since each path below it renders a different page. An `authorize_callback` that takes the path as its second argument receives the full path of the request, e.g. `/app/projects/beta` rather than `/app`, so check it with a prefix match on the route of the app, as described in [Authorization callbacks](../authentication/authorization.md). In Pyodide, without a Panel server, the path is appended to the URL of the page and cannot be reloaded, so sync the state with the query there instead.

A path the route does not match, such as `/app/projects/alpha/tasks/extra`, or one with a value the parameters do not accept, such as `/app/projects/alpha/unknown` for a `Selector` without that project, is answered with the status 404 while the app is still rendered, so it can show its own not-found page, for example from the `on_error` callback of `sync_path`. Without `on_error` the parameters keep their values and a warning is logged. The status only has an effect while the page is being served, so it applies to a reloaded or bookmarked URL and not to navigation within the session. An app can set the status itself with `pn.state.set_response_status(404)` while it loads; since the response carries the page, statuses that do not allow a body (1xx, 204, 205 and 304) raise a `ValueError`. Without `sync_path`, an app served on its subpaths answers every path below its route with 200, so it has to set the status itself if it wants to reject some of them.

The server handles a few paths below an app itself, so a page whose path ends in `ws`, `metadata` or `autoload.js`, or starts with `static`, cannot be reloaded and `sync_path` logs a warning when it writes one. Avoid parameter values that produce them.

For a complete app with a menu, a page per path and a fallback for unknown paths, see [Build a Multi-Page App with URL Routing](multipage.md).

### Navigate and link

`pn.state.location.path` is the path relative to the root, `pn.state.location.url(path, query=None, hash='', absolute=False)` builds the URL of a page of the app, including any prefix the app is served under, e.g. for links or a link to share, and `navigate` moves to a page in a single step of the browser history and updates everything synced with the path and query. A path may not contain `.` or `..` segments, backslashes, control characters, `?` or `#`, so it cannot leave the root of the app; pass the query and fragment as `query` and `hash`:

```python
location = pn.state.location
location.navigate('/projects/beta/board', query={'edit': 'true'})
location.navigate('/projects/beta', replace=True)  # e.g. a redirect
share = location.url('/projects/beta', absolute=True)
```

While the browser applies a Back or Forward navigation `location.navigating` is True, as it is for a click on a link to an anchor on the page, which the browser reports the same way, so a watcher of a synced parameter can tell it apart from a change the app made. Browsers do not let an app cancel such a navigation, but it can move back, e.g. to keep the user on a page with unsaved changes:

```python
def guard(event):
    if location.navigating and has_unsaved_changes():
        location.navigate(f'/projects/{nav.project}/{event.old}')

nav.param.watch(guard, 'view')
```

## Related Resources
