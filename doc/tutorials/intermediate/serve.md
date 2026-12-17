# Serve Apps

In this tutorial you will learn more advanced techniques to serve Panel apps:

- serve a multi page app by providing a list of files or [*globs*](https://en.wikipedia.org/wiki/Glob_(programming)).
- list the configuration options of `panel serve` by adding the flag `--help`.

:::{note}
This guide builds upon the [Serve Panel Apps (beginner)](../basic/serve.md) tutorial.
:::

## Serve a multi-page app

You can serve an app with multiple pages just by providing the file paths to `panel serve`.

Copy the code below into a file named `app.py` and save the file

```python
import panel as pn

pn.extension()

pn.panel("Hello World").servable()
```

Copy the 2 code cells below into a clean notebook named `app2.ipynb`.

```python
import panel as pn

pn.extension()
```

```python
pn.panel("Hello Notebook World").servable()
```

Run the cells and save the notebook if you have not already done it.

Run `panel serve app.py app2.ipynb --dev`.

It should look like

```bash
$ panel serve app.py app2.ipynb --dev
2026-12-07 02:13:22,302 Starting Bokeh server version 3.10.0 (running on Tornado 6.5.5)
2026-12-07 02:13:22,307 Bokeh app running at: http://localhost:5006/app
2026-12-07 02:13:22,307 Bokeh app running at: http://localhost:5006/app2
2026-12-07 02:13:22,307 Starting Bokeh server with process id: 35653
```

Open [http://localhost:5006](http://localhost:5006), [http://localhost:5006/app](http://localhost:5006/app) and [http://localhost:5006/app2](http://localhost:5006/app2).

It will look something like

![Panel serve multi page app](../../_static/images/panel-serve-multipage-app.png)

Besides that, a couple of useful flags to further configure a multi-page deployment are:

* `--index`: Set as site index the application page of your preference. For example, to leave
  the *app* application page as index you can pass `--index=app`

  ```bash
  panel serve app.py app2.ipynb --dev --index=app
  ```

  The `--index` flag also supports a path to a custom Jinja template to be used as index.
  For this template, the following variables will be available:

  * `PANEL_CDN`: URL to the Holoviz Panel CDN.
  * `prefix`: The base URL from where applications are being served.
  * `items`: List of tuples with the application page slug and title to display.

* `--index-titles`: Set the titles for the application items shown in the default index page as cards.
  By default, the titles shown are the applications page slug as a title (without slash and first
  letter to uppercase). You can use this flag to, for example, show instead of `App` and `App2`
  different titles like `Application 1` and `Application 2`

  ```bash
  panel serve app.py app2.ipynb --dev --index-titles /app="Application 1" /app2="Application 2"
  ```

:::{note}
You can also use one or more [*globs*](https://en.wikipedia.org/wiki/Glob_(programming)) to serve a long or dynamic list of apps. For example `apps/*`, `pages/*.py`, `examples/*.ipynb` or `docs/*.md`.
:::

## Configure `panel serve`

The command `panel serve` is highly configurable. Run `panel serve --help` in a terminal to list all the options. These are the ones you will reach for most often:

```bash
  --dev                 Reload the app whenever you save a file
  --show                Open the app(s) in a browser
  --port PORT           Port to listen on
  --index INDEX         Serve this app on the root path, or render this template as the index
  --index-titles KEY=VALUE [KEY=VALUE ...]
                        Titles of the apps on the index page, keyed by slug
  --num-procs N         Number of worker processes, 0 uses one per core
  --num-threads N       Run callbacks on a pool of N threads
  --setup SETUP         Script to run before the server starts
  --page-config JSON    Theme, logo and title of the index, login, logout and error pages
  --server {tornado,fastapi,asgi}
                        The server implementation to serve the app(s) with
```

The [Launch a server on the commandline](../../how_to/server/commandline.md) guide explains every option.

## Recap

You can

- serve a multi page app by providing a list of files or [*globs*](https://en.wikipedia.org/wiki/Glob_(programming)).
- list the configuration options of `panel serve` by adding the flag `--help`.

## Additional Resources

### Tutorials

- [Serve Apps (beginner)](../basic/serve.md)

### How-to

- [Launch a server dynamically with `pn.serve` or `pn.show`](../../how_to/server/programmatic.md)
- [Launch a server on the commandline](../../how_to/server/commandline.md)
- [Serve multiple applications with `pn.serve`](../../how_to/server/multiple.md)
- [Serve static files with `--static-dirs`](../../how_to/server/static_files.md)
- [Serve with Django](../../how_to/integrations/Django.md)
- [Serve with FastAPI](../../how_to/integrations/FastAPI.md)
- [Serve with Flask](../../how_to/integrations/flask.md)
- [Write and serve apps in Markdown](../../how_to/editor/markdown.md)
