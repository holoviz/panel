# Deploy Your App

Welcome to the "Deploy Your App" tutorial! An app that only runs on your laptop doesn't help anyone else, so in this tutorial we take the wind turbine dashboard from [Add Authentication](add_authentication.md) and get it ready for real users. We start with the `panel serve` settings that matter in production, package the app in a Docker image, publish it on Hugging Face Spaces, turn it into a static site that runs entirely in the browser with Pyodide and finally serve it from a FastAPI application.

You don't have to use all of these. They are alternatives, and the sections below help you pick the one that fits.

---

## Key Objectives

- **Pin the Requirements**: Make the environment reproducible.
- **Serve for Production**: Pick the `panel serve` options that matter once real users show up.
- **Containerize**: Write a Dockerfile with a health check.
- **Publish on Hugging Face Spaces**: Lay out a Space that runs the image.
- **Run Without a Server**: Convert the app to Pyodide and understand the trade-offs.
- **Integrate with FastAPI**: Serve the app next to your own API endpoints.

---

## Prerequisites

We deploy the `app.py` from the [Add Authentication](add_authentication.md) tutorial without any changes. Copy it, together with its `credentials.json`, into a new folder. All files in this tutorial live next to it.

---

## Implementation

### 1. Pin the Requirements

A deployment should install exactly the versions you tested with, otherwise a new release of some package can break your app on the next rebuild. Put the packages the app imports into `requirements.txt` and pin them:

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/requirements.txt
:language: text
```

Panel pulls in its own dependencies such as Bokeh, Param and `panel-material-ui`. If you want to pin those too, install the requirements into a fresh environment and save the output of `pip freeze` as a lock file.

### 2. Configure the Server for Production

During development we used `panel serve app.py --dev`. In production you want a few different settings. Here is a command for an app that runs behind a reverse proxy on `https://turbines.example.com/turbines/app`:

```bash
export PANEL_COOKIE_SECRET="<output of panel secret>"

panel serve app.py \
  --address 0.0.0.0 --port 5006 \
  --prefix /turbines \
  --allow-websocket-origin turbines.example.com \
  --num-procs 2 --warm \
  --keep-alive 30000 \
  --check-unused-sessions 5000 --unused-session-lifetime 30000 \
  --liveness \
  --basic-auth credentials.json
```

Let's go through the options one by one.

`--address 0.0.0.0 --port 5006`
: Listen on all network interfaces, not only on `localhost`, so that a proxy or container runtime can reach the server.

`--prefix /turbines`
: Serve the app, its resources, the login page and every other endpoint below `/turbines`. Use it when a reverse proxy forwards that path to Panel unchanged. If the proxy strips the prefix before forwarding, use `--root-path` instead, see [Configuring a reverse proxy](../../how_to/server/proxy.md).

`--allow-websocket-origin turbines.example.com`
: The public host name of the app. As explained in [Add Authentication](add_authentication.md#keep-the-login-secure), this decides which sites may open a websocket to the server and receive the user's credentials. Don't use `*`. You can also set the `BOKEH_ALLOW_WS_ORIGIN` environment variable instead.

`--num-procs 2`
: Start two server processes that share the port. A Panel server runs the Python code of all sessions in one process, so a slow callback of one user makes everyone else wait. More processes spread the users out. Since each process holds its own sessions and caches, memory use grows with every process, and all of them need the same cookie secret, which the environment variable takes care of. Alternatively `--num-threads` runs callbacks in a thread pool within one process, see [Enable Automatic Threading](../../how_to/concurrency/threading.md).

`--warm`
: Run the app once in each process before the first user arrives, so the imports are done and the turbine data cached with `pn.cache` is already loaded.

`--keep-alive 30000`
: Send a ping over every open websocket every 30 seconds. Many proxies and load balancers close connections that have been idle for 60 seconds, which users would experience as a frozen app.

`--check-unused-sessions 5000 --unused-session-lifetime 30000`
: When a user closes the tab, their session lingers on the server until it has been unused for `--unused-session-lifetime` milliseconds. `--check-unused-sessions` sets how often the server looks for such sessions. Shorter values free memory sooner, longer ones give users on a flaky connection a better chance to reconnect to their session.

`--liveness`
: Add a `/liveness` endpoint (here `/turbines/liveness`) that answers with a small JSON document while the server is up. It does not require a login, so container platforms and load balancers can use it as a health check. Add `?endpoint=/app` to the URL to check that the app itself can be created, which runs the whole script.

`--basic-auth credentials.json`
: The login from the previous tutorial. The cookie secret comes from the `PANEL_COOKIE_SECRET` environment variable. Remember that the proxy in front of Panel has to serve the app over HTTPS.

All of these have equivalents for `pn.serve` and are described in [Launching a server on the commandline](../../how_to/server/commandline.md).

:::{note}
We tested this command with the pinned requirements but without a proxy in front, so the browser connected to port 5006 directly. In that setup the origin includes the port, i.e. `--allow-websocket-origin turbines.example.com:5006`.
:::

### 3. Package the App with Docker

A container image bundles the app with its Python environment, so it runs the same way on your laptop, a cloud platform or a Kubernetes cluster. Save this as `Dockerfile` next to `app.py` and `requirements.txt`:

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/Dockerfile
:language: docker
```

Here's what it does:

- It starts from the slim Python 3.13 image and creates an unprivileged user with the id 1000, so the server doesn't run as root. Hugging Face Spaces, which we look at next, runs containers as this user too.
- It installs the requirements *before* copying `app.py`. Docker caches each step, so changing the app does not reinstall all packages.
- `HEALTHCHECK` asks the `/liveness` endpoint every 30 seconds whether the server still responds and marks the container unhealthy otherwise. The slim image has no `curl`, so we use Python's `urllib`, which exits with an error if the request fails.
- `CMD` starts the server on port 7860 with two processes, warmed up. `--index app` also serves the app on the root URL `/`.

Build the image and run it:

```bash
docker build -t turbines .
docker run --rm -p 7860:7860 -e BOKEH_ALLOW_WS_ORIGIN=localhost:7860 turbines
```

and open `http://localhost:7860`. Since we didn't enable authentication in the image, everybody sees the dashboard as `guest`. To put it behind the login, mount the credentials file and pass the secrets as environment variables rather than baking them into the image:

```bash
docker run --rm -p 7860:7860 \
  -e BOKEH_ALLOW_WS_ORIGIN=localhost:7860 \
  -e PANEL_BASIC_AUTH=/run/secrets/credentials.json \
  -e PANEL_COOKIE_SECRET="<output of panel secret>" \
  -v "$PWD/credentials.json:/run/secrets/credentials.json:ro" \
  turbines
```

:::{note}
We could not build the image while writing this tutorial because no Docker daemon was available. Instead we installed `requirements.txt` into a clean Python 3.13 environment, ran the server with exactly the `CMD` above and ran the `HEALTHCHECK` command against it, which succeeded. The login was tested with the same environment variables.
:::

### 4. Publish on Hugging Face Spaces

[Hugging Face Spaces](https://huggingface.co/spaces) hosts Docker images for free, which makes it a convenient place to share a demo. A Space is a Git repository, and the same `Dockerfile` works there as is. Besides `app.py`, `requirements.txt` and the `Dockerfile`, the Space needs a `README.md` whose header tells Hugging Face to build the Docker image and which port the app listens on:

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/README.md
:language: markdown
```

To publish it, create a new Space at [huggingface.co/new-space](https://huggingface.co/new-space), choose *Docker* as the SDK and the *Blank* template, then add the four files, either by uploading them in the *Files* tab or by cloning the Space's repository and pushing them with Git. Hugging Face builds the image and starts the container, which takes a few minutes the first time.

Your Space is then available at `https://<owner>-<space-name>.hf.space` and is also shown, inside an iframe, on its page on `huggingface.co`. Set the public host name as a *Variable* in the Space's settings, e.g. `BOKEH_ALLOW_WS_ORIGIN=<owner>-<space-name>.hf.space`. Anything secret, such as `PANEL_COOKIE_SECRET`, belongs in the *Secrets* section of the settings, where it is also exposed to the container as an environment variable but hidden from visitors.

If you add a login, share the `*.hf.space` URL rather than the Space's page. Browsers do not send Panel's login cookies to an app embedded in an iframe on another site, here `huggingface.co`, so the login would not stick there.

:::{note}
We did not publish this Space while writing the tutorial, so the steps above are not tested end to end. The image itself is the one from the previous step.
:::

### 5. Run in the Browser with Pyodide

All the options so far need a server running Python. [Pyodide](https://pyodide.org) runs Python in the browser instead, and `panel convert` turns a Panel app into an HTML page that loads Pyodide, installs the app's packages and runs the app on the user's machine. You can then host it anywhere that serves static files, e.g. GitHub Pages.

This comes with real trade-offs:

- **There is no login.** Without a server nothing can keep a secret. The code and all data the app loads are downloaded to the browser, where anyone can read them. Only convert apps whose data is public.
- **The first load is slow.** The browser downloads Pyodide and every package, many megabytes for our app, before the app becomes interactive. Panel shows a pre-rendered version of the app in the meantime, and browsers cache the downloads for the next visit.
- **Not every package works.** Packages with compiled code have to be [built for Pyodide](https://pyodide.org/en/stable/usage/packages-in-pyodide.html). Pandas, NumPy and hvPlot are, but database drivers and many machine learning libraries are not. Network requests are subject to the browser's CORS rules.
- **Local imports are not supported.** The app has to be a single script.
- **It scales for free.** Every user brings their own CPU, so no server has to keep up with them.

Since a converted app cannot authenticate anyone, we create a public variant of the dashboard without the user specific parts. It also loads the data differently. In the browser, Panel routes `pd.read_csv` calls with a URL through a helper that reads the response as text, which garbles a compressed file such as our `turbines.csv.gz`. Downloading the bytes with `requests`, which works in Pyodide too, and decompressing them ourselves avoids that. Save the variant as `browser/app.py`:

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/browser/app.py
:language: python
```

Then convert it:

```bash
cd browser
panel convert app.py --to pyodide-worker --out site
```

The `pyodide-worker` target writes an `app.html` and an `app.js` that runs Python in a Web Worker, which keeps the page responsive while Python is busy. `panel convert` works out the packages to install from the imports, here hvPlot, pandas and requests. Browsers refuse to start Web Workers from local files, so serve the folder with a local web server to try it:

```bash
python -m http.server --directory site 8000
```

and open `http://localhost:8000/app.html`. Once it works, upload the contents of `site` to any static hosting service. See [Converting Panel applications](../../how_to/wasm/convert.md) for the other targets and options of `panel convert`.

### 6. Serve from FastAPI

Sometimes the dashboard is only one part of a larger web application with its own API. Panel can run directly inside a [FastAPI](https://fastapi.tiangolo.com) application, which needs a few extra packages:

```bash
pip install "panel[fastapi]"
```

Save the following as `main.py` next to `app.py`:

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/main.py
:language: python
```

`main.py` defines an ordinary FastAPI endpoint returning the number of turbines per state as JSON, and then mounts our unchanged `app.py` on `/app` with `add_applications`. The keyword arguments are the same options `panel serve` accepts, here the `/liveness` endpoint and the login. Unlike `panel serve`, `add_applications` does not read `PANEL_BASIC_AUTH`, so we pass it explicitly. Start the server with

```bash
export PANEL_BASIC_AUTH=credentials.json
export PANEL_COOKIE_SECRET="<output of panel secret>"

uvicorn main:app --port 8000
```

The dashboard is at `http://localhost:8000/app`, behind the same login as before, and the API at `http://localhost:8000/api/states`. Note that Panel only protects the routes it serves itself. `/api/states` is served by FastAPI, so it stays public unless you secure it with FastAPI's own tools.

If you don't need your own endpoints but would like to run Panel on an ASGI server such as Uvicorn, for example to deploy it like your other ASGI services, `panel serve` can do that for you:

```bash
panel serve app.py --server asgi --port 5006 --liveness --basic-auth credentials.json
```

The app, the login and the liveness endpoint behave exactly as with the default Tornado server.

---

## Summary

In this tutorial we deployed the wind turbine dashboard in several ways:

1. **Production settings**: We served it with multiple warm processes, a prefix, keep-alive pings, a liveness endpoint and an explicit websocket origin.
2. **Docker**: We packaged it in a small image that runs as an unprivileged user and reports its health.
3. **Hugging Face Spaces**: We saw how the same image becomes a Space and where its settings and secrets go.
4. **Pyodide**: We converted a public variant into a static site and learned why it can't have a login.
5. **FastAPI**: We mounted the app next to a JSON API and ran Panel on Uvicorn.

---

## References

### How-To Guides

- [Launching a Server on the Commandline](../../how_to/server/commandline.md)
- [Configuring a Reverse Proxy](../../how_to/server/proxy.md)
- [Deploy Panel Applications](../../how_to/deployment/index.md)
- [Hugging Face Spaces](../../how_to/deployment/huggingface.md)
- [Converting Panel Applications](../../how_to/wasm/convert.md)
- [Running Panel Apps in FastAPI](../../how_to/integrations/FastAPI.md)
- [Enable Automatic Threading](../../how_to/concurrency/threading.md)

---

## Full Code

`app.py`

```{literalinclude} ../../../examples/tutorials/intermediate/deploy_your_app/app.py
:language: python
```
