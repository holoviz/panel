# Build a Multi-Page App with URL Routing

This guide shows how to build an app with several pages where every page has its own URL, e.g. `/app/projects/beta/board`. Users can bookmark and share a page, reload it, and move between the pages they visited with the Back and Forward buttons of the browser, while the app runs in a single session and switches pages without reloading.

The app below manages a few projects. A menu in the sidebar picks the project, a toggle picks one of three views of it, and a path that does not match a page shows a "Page not found" message.

```python
import param
import panel as pn

pn.extension()

PROJECTS = {
    'alpha': {
        'title': 'Alpha',
        'summary': 'Migrate the reporting pipeline to the new warehouse.',
        'tasks': {'Design schema': 'done', 'Backfill history': 'doing', 'Switch dashboards': 'todo'},
    },
    'beta': {
        'title': 'Beta',
        'summary': 'Launch the self-service onboarding flow.',
        'tasks': {'Write copy': 'done', 'Build signup form': 'doing', 'Email campaign': 'todo'},
    },
    'gamma': {
        'title': 'Gamma',
        'summary': 'Replace the legacy billing integration.',
        'tasks': {'Audit invoices': 'todo', 'Pick a provider': 'todo'},
    },
}
VIEWS = ['overview', 'tasks', 'board']


class Navigation(param.Parameterized):

    project = param.Selector(default='alpha', objects=list(PROJECTS))

    view = param.Selector(default='overview', objects=VIEWS)

    missing = param.String(default=None, doc="""
        The path the user requested if it does not match a page.""")


location = pn.state.location
nav = Navigation()


def mark_missing(values):
    nav.missing = location.path


def clear_missing(event):
    if location.path != nav.missing:
        nav.missing = None


location.sync_path(nav, '/projects/{project}/{view}', on_error=mark_missing)
location.param.watch(clear_missing, 'pathname')

menu = pn.ui.MenuList(
    items=[
        {
            'label': project['title'],
            'icon': 'folder',
            'href': location.url(f'/projects/{slug}'),
            'disable_link': True,
            'slug': slug,
        }
        for slug, project in PROJECTS.items()
    ],
    active=list(PROJECTS).index(nav.project),
    sizing_mode='stretch_width',
)
menu.on_click(lambda item: location.navigate(f"/projects/{item['slug']}"))


@param.depends(nav.param.project, watch=True)
def highlight_project(project):
    menu.active = list(PROJECTS).index(project)


tabs = pn.ui.RadioButtonGroup.from_param(nav.param.view)


def overview(slug):
    project = PROJECTS[slug]
    links = ', '.join(
        f"[{view}]({location.url(f'/projects/{slug}/{view}')})" for view in VIEWS[1:]
    )
    return pn.ui.Markdown(
        f"## {project['title']}\n\n{project['summary']}\n\nJump to the {links}."
    )


def tasks(slug):
    project = PROJECTS[slug]
    rows = '\n'.join(f'| {task} | {status} |' for task, status in project['tasks'].items())
    return pn.ui.Markdown(f"## {project['title']} tasks\n\n| Task | Status |\n| --- | --- |\n{rows}")


def board(slug):
    project = PROJECTS[slug]
    columns = []
    for status in ('todo', 'doing', 'done'):
        cards = [
            pn.ui.Card(task, collapsible=False)
            for task, task_status in project['tasks'].items() if task_status == status
        ]
        columns.append(pn.ui.Column(pn.ui.Typography(status.title(), variant='h6'), *cards))
    return pn.ui.Row(*columns)


def not_found_page(path):
    return pn.ui.Alert(
        pn.ui.Markdown(
            f"There is no page at `{path}`. Pick a project from the menu or "
            f"[go to the start page]({location.url('/')})."
        ),
        title='Page not found',
        severity='warning',
    )


PAGES = {'overview': overview, 'tasks': tasks, 'board': board}


@param.depends(nav.param.project, nav.param.view, nav.param.missing)
def content(project, view, missing):
    if missing is not None:
        return not_found_page(missing)
    return PAGES[view](project)


pn.ui.Page(
    title='Projects',
    site_url=location.url('/'),
    sidebar=[menu],
    main=[tabs, content],
).servable()
```

Save the code as `app.py` and serve it with `--subpaths`:

```bash
panel serve app.py --subpaths
```

Open [http://localhost:5006/app](http://localhost:5006/app) and click through the projects and views. The URL follows along, `/app/projects/beta` for the overview of the Beta project and `/app/projects/beta/board` for its board. Reloading the page or opening a bookmarked URL shows the same page again, Back and Forward step through the pages you visited, and the menu and the view toggle follow them. Try [http://localhost:5006/app/projects/delta/board](http://localhost:5006/app/projects/delta/board) to see the fallback for a project that does not exist.

## How it works

`pn.state.location.sync_path(nav, '/projects/{project}/{view}')` maps the `project` and `view` parameters of `nav` to the segments of the URL path below the route the app is served on, `/app`. When a parameter changes, the app writes the new path to the URL and adds an entry to the browser history. When the URL changes, because the page was loaded on a deep link or the user pressed Back or Forward, the parameters are set from the path. A path that stops early, like `/app` or `/app/projects/beta`, leaves out parameters, which then take the values they had when they were synced, so `/app/projects/beta` shows the overview.

Everything else in the app depends only on `nav`. The `content` function picks the page from `nav.project` and `nav.view`, the view toggle is linked to `nav.view` with `from_param`, and a watcher keeps the highlighted menu item in sync with `nav.project`. Since the browser history drives `nav` and `nav` drives the app, nothing in the app has to know whether a change came from a click or from the Back button.

The menu items are real links: `location.url('/projects/gamma')` returns the URL of that page including the route of the app (and any prefix it is served under), so the links can be opened in a new tab or copied. `disable_link` stops a plain click from loading the page anew and calls the `on_click` handler instead, which uses `location.navigate` to move to the page within the session. The links in the overview are plain Markdown links built with `location.url`. Clicking one of those loads the page from scratch, which also works because the server handles every path below `/app`.

When the path holds a value a parameter rejects, here a project that is not one of the `objects` of the `Selector`, `sync_path` calls `on_error` with the values it tried to apply. The app records the path in `nav.missing` and shows the "Page not found" message until the path changes again, which is why `clear_missing` watches the `pathname` of the location rather than `nav`. A parameter without a fixed set of values, such as a `param.String`, accepts any path segment, so in that case check the value where you use it, as the [tutorial](../../tutorials/intermediate/build_multipage_app.md) does for unknown wind projects.

## Serving on subpaths

By default `panel serve` only serves `app.py` on `/app` itself, so reloading `/app/projects/beta/board` would return a 404, and `sync_path` logs a warning about it when the app starts. `--subpaths` serves the app on every path below its route as well. With several apps you can give the names of the apps that should handle their subpaths, e.g. `panel serve app.py admin.py --subpaths app`. Since `--subpaths` takes the names that follow it, put it after the files you want to serve. Files that follow it are still recognized and served, so `panel serve --subpaths app.py` works too. In Python, `pn.serve(app, subpaths=True)` does the same thing, and so does serving the app on a route that ends in a `{name:path}` segment, as described in [Serving applications on wildcard routes](../server/wildcard_routes.md).

## Behind a prefix or a proxy

`location.url` and `location.root` include the prefix the app is served under, so the links and the synced path keep working when the app moves. If a reverse proxy forwards `https://example.org/myapp/app` to Panel unchanged, serve the app under the same prefix:

```bash
panel serve app.py --subpaths --prefix /myapp
```

The app is then available on `/myapp/app`, and `location.url('/projects/beta')` returns `/myapp/app/projects/beta`. That is also why the example sets `site_url=location.url('/')` on the `Page`, so the title in the header links back to the start page of the app rather than the root of the host. If the proxy strips the prefix before forwarding the request, tell Panel about it with `--root-path` or `--use-xheaders` as described in [Configuring a reverse proxy](../server/proxy.md).

## Pitfalls

A few paths below an app are handled by the server itself, so a page whose path ends in `ws` or `autoload.js`, or starts with `static`, cannot be reloaded. `sync_path` logs a warning when it writes such a path. Avoid parameter values, and literal segments in the route, that produce them.

Paths passed to `location.url` and `location.navigate` may not contain `.` or `..` segments, backslashes, control characters, `?` or `#`, so that they cannot leave the root of the app. Pass a query and fragment with the `query` and `hash` arguments instead, and quote values that may contain a `/`, `?` or `#`, such as names typed by users, with `urllib.parse.quote(value, safe='')` before putting them in a path. The values `sync_path` writes for synced parameters are quoted for you.

## Related Resources

- [Sync the path](url.md#sync-the-path) and [Navigate and link](url.md#navigate-and-link) describe `sync_path`, `navigate`, `url` and the other `Location` APIs in detail.
- [Serving applications on wildcard routes](../server/wildcard_routes.md) explains how to serve an app on a route with path parameters.
- The [Build a Multi-Page App](../../tutorials/intermediate/build_multipage_app.md) tutorial builds a multi-page app on the wind turbine data step by step.
