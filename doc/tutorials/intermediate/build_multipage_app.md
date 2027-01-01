# Build a Multi-Page App

Welcome to the "Build a Multi-Page App" tutorial! Together we'll build a *Wind Turbine Explorer* that gives each US state and each wind project its own page and its own URL. Our wind turbine analysts will be able to bookmark the page of a project, send the link to a colleague, reload the page without losing their place, and use the Back and Forward buttons of the browser to retrace their steps, all while the app runs as a single Panel app that switches pages without reloading.

The URL of a page will look like `/app/TX/Amadeus`, where `TX` is the state and `Amadeus` is the wind project. Panel keeps the URL and the app in sync for us with `pn.state.location.sync_path`.

---

## Key Objectives

- **Give Every Page a URL**: Describe the page the app shows with the parameters of a `Viewer` class and sync them with the path of the URL.
- **Link and Navigate Between Pages**: Build a menu of links to the pages that switches pages within the app when clicked.
- **Handle Unknown URLs**: Fall back gracefully when a URL does not match a page.

---

## Implementation

Below is a step-by-step breakdown of the code. Copy the snippets into a file named `app.py` in order as we go, or grab the full code at the end. From step 2 on, the snippets are the members of one class, so paste each of them below the previous one with its indentation intact.

### 1. Import Dependencies and Load the Data

```python
from urllib.parse import quote

import hvplot.pandas
import pandas as pd
import panel as pn
import param

pn.extension(notifications=True, sizing_mode="stretch_width")

TURBINES_URL = "https://assets.holoviz.org/panel/tutorials/turbines.csv.gz"


@pn.cache(ttl=15 * 60)
def get_turbines():
    return pd.read_csv(TURBINES_URL)


turbines = get_turbines()
STATES = sorted(turbines.t_state.unique())
```

We load the wind turbine dataset once and cache it with `pn.cache`, just like in the previous tutorials. `STATES` lists the states that have wind turbines, which are the states our app has pages for.

### 2. Describe the Current Page

```python
class WindTurbineExplorer(pn.viewable.Viewer):
    state = param.Selector(default="TX", objects=STATES, doc="The state to show.")

    project = param.String(default=None, doc="The wind project to show, if any.")

    show_overview = param.Action(
        lambda self: self.param.update(project=None),
        doc="Return to the overview of the state.",
    )
```

We write the app as a `Viewer`, a class that holds the state of the app and returns the component to display from its `__panel__` method. Its parameters hold everything that identifies a page: the `state` and, optionally, the wind `project`. A `Selector` only accepts the states in `STATES`, while the `project` is a free-form `String` that is `None` on the overview page of a state. `show_overview` is a `param.Action`, a parameter that holds a function, which we turn into a button in step 5. Each session gets its own instance of the class, so every user navigates independently.

### 3. Sync the Explorer with the URL

```python
    def __init__(self, **params):
        super().__init__(**params)
        self._location = pn.state.location
        self._location.sync_path(self, "/{state}/{project}", on_error=self._redirect_home)

    def _redirect_home(self, values):
        pn.state.notifications.warning(f"There is no page at {self._location.path}.")
        self._location.navigate("/", replace=True)
```

`sync_path` maps the parameters of the explorer to the segments of the path below the route the app is served on. In the route `/{state}/{project}`, each `{name}` stands for the value of a parameter. Setting `self.project = "Amadeus"` now moves the browser to `/app/TX/Amadeus` and adds an entry to its history, and opening `/app/CA` sets `self.state` to `"CA"`. Since `self.project` is `None` on an overview page, the path simply ends after the state. A path that leaves out a parameter, like `/app`, gives it the value it had when we synced it, so the app starts on the overview of Texas.

If the URL holds a value a parameter rejects, like `/app/ZZ` for a state that does not exist, `sync_path` calls `on_error`. This is the first of the few places where we need a callback, because there is no parameter that could express a failed URL. We show a notification and send the user to the start page with `navigate`. Passing `replace=True` replaces the broken URL in the browser history instead of adding a new entry, so the Back button does not lead back to it.

### 4. Link to the Pages

```python
    def _projects(self, state):
        return sorted(turbines[turbines.t_state == state].p_name.unique())

    def _project_url(self, state, name, absolute=False):
        return self._location.url(f"/{state}/{quote(name, safe='')}", absolute=absolute)

    def _select_project(self, item):
        self.project = item["label"]

    def _project_menu(self, state):
        return pn.ui.MenuList(
            items=[
                {
                    "label": name,
                    "icon": None,
                    "href": self._project_url(state, name),
                    "disable_link": True,
                }
                for name in self._projects(state)
            ],
            highlight=False,
            on_click=self._select_project,
        )
```

`location.url` returns the URL of a page of our app, including the route the app is served on, so `_project_url("TX", "Amadeus")` returns `/app/TX/Amadeus`. With `absolute=True` it also includes the protocol and host, which is handy for a link to share. Some project names contain characters with a special meaning in URLs, e.g. `Indian Mesa / Aeolus` or `DeWind Little Pringle #1`, so we quote the name with `urllib.parse.quote` before putting it in the path.

The `MenuList` lists the wind projects of a state. Every item has an `href`, so it is a real link that can be opened in a new tab. Setting `disable_link` keeps a plain click from loading the page anew, and a click calls `_select_project` instead. This is the second callback, because a click on a menu is an event rather than a parameter value. All it does is set `self.project`, which switches the page within the session and updates the URL.

### 5. Build the Pages

```python
    def _state_page(self, state):
        data = turbines[turbines.t_state == state]
        by_manufacturer = data.groupby("t_manu").size().nlargest(10).sort_values()
        indicators = pn.ui.Row(
            pn.ui.Number(label="Turbines", value=len(data), format="{value:,}", font_size="28pt"),
            pn.ui.Number(label="Projects", value=data.p_name.nunique(), font_size="28pt"),
            pn.ui.Number(
                label="Capacity (MW)", value=round(data.t_cap.sum() / 1000), format="{value:,}",
                font_size="28pt",
            ),
        )
        chart = by_manufacturer.hvplot.barh(
            title="Turbines by manufacturer", xlabel="", ylabel="", height=350, responsive=True
        )
        return pn.ui.Column(
            pn.ui.Typography(f"Wind turbines in {state}", variant="h4"), indicators, chart
        )

    def _project_page(self, state, name):
        data = turbines[(turbines.t_state == state) & (turbines.p_name == name)]
        if data.empty:
            return pn.ui.Alert(
                f"There is no wind project called {name!r} in {state}.",
                title="Project not found",
                severity="warning",
            )
        year = data.p_year.iloc[0]
        back = pn.ui.Button.from_param(
            self.param.show_overview,
            label=f"All projects in {state}",
            icon="arrow_back",
            variant="text",
            align="start",
            sizing_mode=None,
        )
        facts = pn.ui.Markdown(
            f"""
- **County**: {data.t_county.iloc[0]}
- **Online since**: {int(year) if pd.notna(year) else "unknown"}
- **Turbines**: {len(data)}
- **Capacity**: {data.p_cap.iloc[0]} MW
- **Manufacturers**: {", ".join(data.t_manu.dropna().unique()) or "unknown"}

[Link to this page]({self._project_url(state, name, absolute=True)})
"""
        )
        return pn.ui.Column(back, pn.ui.Typography(name, variant="h4"), facts)

    @param.depends("state", "project")
    def _content(self):
        if self.project:
            return self._project_page(self.state, self.project)
        return self._state_page(self.state)
```

The overview page of a state shows a few key numbers and the manufacturers of its turbines, and the page of a project shows its details and a link to share. Since `project` is a free-form `String`, any name in the URL is accepted, so `_project_page` checks that the project exists and otherwise shows a "Project not found" message.

`Button.from_param` renders the `show_overview` action as a button, so we do not need to write a click handler for it. Clicking it runs the action, which sets `project` back to `None` and returns to the overview. `_content` depends on `state` and `project`, so Panel re-renders it whenever one of them changes. Notice that none of these methods know about URLs: they only read and write the parameters.

### 6. Switch States

```python
    def _select_state(self, event):
        if event.new != self.state:
            self.param.update(state=event.new, project=None)
```

When the user picks another state, the page should switch to the overview of that state rather than look for the current project there, so changing one parameter has to change another. We update `state` and `project` together with `param.update`, so the browser history gets a single entry. The handler only reacts to a state the user picked: when the URL changes `state`, for example on a deep link or with the Back button, the selector already shows the new value and `event.new == self.state`, so the project from the URL is left alone. That is why `/app/CA/Alta%20II` opens that project, and `/app/CA/Nowhere` still shows "Project not found". The selector we create in the next step takes its value from `state`, so it follows the Back and Forward buttons too. This is the third and last callback.

### 7. Serve the Application

```python
    def _state_select(self):
        select = pn.ui.Select(label="State", options=STATES, value=self.param.state)
        select.param.watch(self._select_state, "value")
        return select

    def __panel__(self):
        return pn.ui.Page(
            title="Wind Turbine Explorer",
            site_url=self._location.url("/"),
            sidebar=[
                self._state_select(),
                pn.bind(self._project_menu, self.param.state),
            ],
            main=[self._content],
        )


WindTurbineExplorer().servable()
```

`__panel__` builds the page. The `Select` takes its value from `state` and calls `_select_state` when the user picks another one, and `pn.bind` rebuilds the project menu whenever the state changes. Setting `site_url` makes the title of the page link back to the start page of our app.

Now serve the app with the `--subpaths` flag:

```bash
panel serve app.py --subpaths --dev
```

By default `panel serve` only serves `app.py` on `/app`. `--subpaths` also serves it on every path below, e.g. `/app/TX/Amadeus`, which is what makes reloading a page and opening a bookmark work.

Open [http://localhost:5006/app](http://localhost:5006/app) and try it out:

- Click a few wind projects in the menu and watch the URL change.
- Press the Back and Forward buttons of the browser, and notice that the page, the menu and the state selector follow along.
- Reload the page, or copy the "Link to this page" URL into a new tab. The app opens on the same page.
- Open [http://localhost:5006/app/ZZ](http://localhost:5006/app/ZZ) for a state that does not exist, or [http://localhost:5006/app/TX/Nowhere](http://localhost:5006/app/TX/Nowhere) for an unknown project.

---

## Summary

In this tutorial, we built a multi-page app with the following features:

1. **A URL for Every Page**: `pn.state.location.sync_path` keeps the path of the URL in sync with the parameters of a `Viewer` class, so pages can be bookmarked, shared and reloaded.
2. **Links and In-App Navigation**: `location.url` builds the links to our pages, and clicking them switches pages within the session.
3. **Browser History**: The Back and Forward buttons move between the pages we visited, and changes that belong together make a single step.
4. **Graceful Fallbacks**: An unknown state redirects to the start page with a notification, and an unknown project shows a message.

The app uses three callbacks, one for a failed URL, one for a menu click and one to reset the project when the state changes. Everything else is expressed with parameters and `pn.bind`. Because the pages only read and write the parameters of the explorer, adding another page is a matter of adding a parameter or a value and a method that renders it.

---

## References

- [Build a Multi-Page App with URL Routing](../../how_to/state/multipage.md) shows the same techniques in a compact how-to guide, including how to serve the app behind a prefix or proxy.
- [Access and Manipulate the URL](../../how_to/state/url.md#sync-the-path) documents `sync_path`, `navigate`, `url` and the other APIs of `pn.state.location`.

---

## Full Code

Here's the complete code for reference:

```python
from urllib.parse import quote

import hvplot.pandas
import pandas as pd
import panel as pn
import param

pn.extension(notifications=True, sizing_mode="stretch_width")

TURBINES_URL = "https://assets.holoviz.org/panel/tutorials/turbines.csv.gz"


@pn.cache(ttl=15 * 60)
def get_turbines():
    return pd.read_csv(TURBINES_URL)


turbines = get_turbines()
STATES = sorted(turbines.t_state.unique())


class WindTurbineExplorer(pn.viewable.Viewer):
    state = param.Selector(default="TX", objects=STATES, doc="The state to show.")

    project = param.String(default=None, doc="The wind project to show, if any.")

    show_overview = param.Action(
        lambda self: self.param.update(project=None),
        doc="Return to the overview of the state.",
    )

    def __init__(self, **params):
        super().__init__(**params)
        self._location = pn.state.location
        self._location.sync_path(self, "/{state}/{project}", on_error=self._redirect_home)

    def _redirect_home(self, values):
        pn.state.notifications.warning(f"There is no page at {self._location.path}.")
        self._location.navigate("/", replace=True)

    def _projects(self, state):
        return sorted(turbines[turbines.t_state == state].p_name.unique())

    def _project_url(self, state, name, absolute=False):
        return self._location.url(f"/{state}/{quote(name, safe='')}", absolute=absolute)

    def _select_project(self, item):
        self.project = item["label"]

    def _project_menu(self, state):
        return pn.ui.MenuList(
            items=[
                {
                    "label": name,
                    "icon": None,
                    "href": self._project_url(state, name),
                    "disable_link": True,
                }
                for name in self._projects(state)
            ],
            highlight=False,
            on_click=self._select_project,
        )

    def _state_page(self, state):
        data = turbines[turbines.t_state == state]
        by_manufacturer = data.groupby("t_manu").size().nlargest(10).sort_values()
        indicators = pn.ui.Row(
            pn.ui.Number(label="Turbines", value=len(data), format="{value:,}", font_size="28pt"),
            pn.ui.Number(label="Projects", value=data.p_name.nunique(), font_size="28pt"),
            pn.ui.Number(
                label="Capacity (MW)", value=round(data.t_cap.sum() / 1000), format="{value:,}",
                font_size="28pt",
            ),
        )
        chart = by_manufacturer.hvplot.barh(
            title="Turbines by manufacturer", xlabel="", ylabel="", height=350, responsive=True
        )
        return pn.ui.Column(
            pn.ui.Typography(f"Wind turbines in {state}", variant="h4"), indicators, chart
        )

    def _project_page(self, state, name):
        data = turbines[(turbines.t_state == state) & (turbines.p_name == name)]
        if data.empty:
            return pn.ui.Alert(
                f"There is no wind project called {name!r} in {state}.",
                title="Project not found",
                severity="warning",
            )
        year = data.p_year.iloc[0]
        back = pn.ui.Button.from_param(
            self.param.show_overview,
            label=f"All projects in {state}",
            icon="arrow_back",
            variant="text",
            align="start",
            sizing_mode=None,
        )
        facts = pn.ui.Markdown(
            f"""
- **County**: {data.t_county.iloc[0]}
- **Online since**: {int(year) if pd.notna(year) else "unknown"}
- **Turbines**: {len(data)}
- **Capacity**: {data.p_cap.iloc[0]} MW
- **Manufacturers**: {", ".join(data.t_manu.dropna().unique()) or "unknown"}

[Link to this page]({self._project_url(state, name, absolute=True)})
"""
        )
        return pn.ui.Column(back, pn.ui.Typography(name, variant="h4"), facts)

    @param.depends("state", "project")
    def _content(self):
        if self.project:
            return self._project_page(self.state, self.project)
        return self._state_page(self.state)

    def _select_state(self, event):
        if event.new != self.state:
            self.param.update(state=event.new, project=None)

    def _state_select(self):
        select = pn.ui.Select(label="State", options=STATES, value=self.param.state)
        select.param.watch(self._select_state, "value")
        return select

    def __panel__(self):
        return pn.ui.Page(
            title="Wind Turbine Explorer",
            site_url=self._location.url("/"),
            sidebar=[
                self._state_select(),
                pn.bind(self._project_menu, self.param.state),
            ],
            main=[self._content],
        )


WindTurbineExplorer().servable()
```
