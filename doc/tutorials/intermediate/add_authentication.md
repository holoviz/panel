# Add Authentication to an App

Welcome to the "Add Authentication" tutorial! So far every app we have built is open to anyone who can reach the server. In this tutorial we put the wind turbine dashboard behind a login, find out who is using it, show each user only what they are allowed to see and let them log out again. Everything runs locally with Panel's built-in username and password login, so you don't need an account anywhere. Once that works, we look at what changes when you switch to an OAuth provider such as GitHub or Azure, and at the settings that keep the login secure in production.

---

## Key Objectives

- **Require a Login**: Serve the app with basic authentication and a file of users.
- **Know the User**: Read `pn.state.user` and `pn.state.user_info` inside the app.
- **Restrict Content per User**: Filter the data for some users and add a tab only administrators see.
- **Log Out**: Send users to the logout page and back to the login form.
- **Plan for Production**: Learn how OAuth providers plug in and which settings matter for security.

---

## Install the Dependencies

::::{tab-set}

:::{tab-item} pip
:sync: pip

```bash
pip install hvplot pandas panel
```

:::

:::{tab-item} conda
:sync: conda

```bash
conda install -y -c conda-forge hvplot pandas panel
```

:::

::::

---

## Implementation

The app consists of a few small files in one folder. We start with the list of users, then write `app.py` step by step, and finally serve it behind a login.

### 1. Create the Users

Basic authentication checks the username and password a user types against either a single shared password or a JSON file mapping usernames to passwords. We want to know *who* logged in, so we use a file. Save it as `credentials.json`:

```{literalinclude} ../../../examples/tutorials/intermediate/add_authentication/credentials.json
:language: json
```

Alice is an administrator who may see and download the raw data. Bob is a regional analyst who only looks after four states in the Great Plains.

:::{warning}
The passwords in this file are stored in plain text and compared as is. That's fine for a demo, a small team or an internal tool behind a VPN, but never commit a real credentials file to version control. For anything larger, use an [OAuth provider](#switch-to-an-oauth-provider) instead.
:::

### 2. Load the Data for the Current User

Every time someone opens the app, Panel runs `app.py` in a new session for that user. Inside that session `pn.state.user` holds the name of the logged-in user, so we can decide what to load before building any component:

```python
import io

import hvplot.pandas
import pandas as pd

import panel as pn

pn.extension("tabulator", sizing_mode="stretch_width")

ACCENT = "#008080"
ADMINS = {"alice"}
REGIONS = {"bob": ["IA", "KS", "OK", "TX"]}


@pn.cache
def get_data():
    return pd.read_csv("https://assets.holoviz.org/panel/tutorials/turbines.csv.gz")


def turbines_for(user):
    data = get_data()
    if user in REGIONS:
        return data[data.t_state.isin(REGIONS[user])]
    return data


user = pn.state.user or "guest"
data = turbines_for(user)
```

`get_data` downloads the dataset once and shares it between all sessions thanks to `pn.cache`. `turbines_for` then narrows it down to the rows the user is allowed to see. Users without a region, like Alice, see every state.

When the app is served without authentication, for example with `panel serve app.py --dev` while you work on it, `pn.state.user` is `None`. Falling back to `"guest"` keeps the app usable in that case, which will come in handy when we [deploy it](deploy_your_app.md).

### 3. Build the Dashboard

The rest of the dashboard only ever touches `data`, so it automatically respects the restriction from the previous step:

```python
state = pn.ui.Select(label="State", options=sorted(data.t_state.unique()), value="TX")


def filter_state(state):
    return data[data.t_state == state]


turbines = pn.rx(filter_state)(state)

capacity = (turbines.groupby("p_year").t_cap.sum() / 1e3).hvplot.bar(
    title="Installed capacity per year", xlabel="Year", ylabel="Capacity (MW)",
    color=ACCENT, rot=90, responsive=True, height=400,
)

indicators = pn.ui.Row(
    pn.ui.Number(value=turbines.rx.len(), label="Turbines", format="{value:,.0f}", font_size="28pt"),
    pn.ui.Number(
        value=turbines.t_cap.sum() / 1e3, label="Capacity (MW)", format="{value:,.0f}", font_size="28pt"
    ),
)

tabs = pn.ui.Tabs(("Capacity", pn.ui.HoloViews(capacity)))
```

Bob's state selector only lists Iowa, Kansas, Oklahoma and Texas, while Alice can pick from all 45 states in the dataset.

### 4. Add a Tab for Administrators

Administrators also get a table of the individual turbines and a button to download them as CSV:

```python
if user in ADMINS:
    def to_csv():
        return io.StringIO(turbines.rx.value.to_csv(index=False))

    tabs.append((
        "Data",
        pn.ui.Column(
            pn.ui.Tabulator(turbines, pagination="remote", page_size=15),
            pn.ui.FileDownload(callback=to_csv, filename="turbines.csv", label="Download CSV"),
        ),
    ))
```

Notice that we only *create* the table for administrators. It may be tempting to build it for everyone and hide it with `visible=False`, but a hidden component is still sent to the browser along with its data, and anyone can read it in the developer tools. Whatever a user must not see should never be put into their session in the first place.

### 5. Show the User and Let Them Log Out

Finally we show who is logged in, add a logout button and lay everything out in a `pn.ui.Page`:

```python
user_menu = pn.ui.Row(
    pn.ui.Chip(label=user, icon="account_circle", align="center"),
    pn.ui.Button(label="Log out", href="./logout", variant="outlined", visible=pn.state.user is not None),
    width=220,
)

pn.ui.Page(
    title="Wind Turbines",
    header=[pn.ui.HSpacer(), user_menu],
    sidebar=[state, "### Your session", pn.ui.JSON(pn.state.user_info or {}, depth=-1)],
    main=[indicators, tabs],
    theme_config={"palette": {"primary": {"main": ACCENT}}},
).servable()
```

The server adds a `/logout` page next to the app as soon as authentication is enabled. The button links to it with the relative URL `./logout`, so it keeps working when the app is served under a prefix or behind a proxy. We only show the button when someone is actually logged in.

The sidebar displays `pn.state.user_info`, the information the authentication provider knows about the user. With basic authentication that's only `{"user": "alice"}`, but OAuth providers fill it with the user's name, email address, groups and more.

### 6. Serve the App Behind a Login

Panel remembers logged-in users with a signed cookie, so it needs a secret to sign it with. Generate one with

```bash
panel secret
```

and keep it out of your code. The simplest way is an environment variable, which Panel reads automatically:

```bash
export PANEL_COOKIE_SECRET="<the secret printed by panel secret>"
```

Without a cookie secret the server still starts, but every login attempt fails with an internal server error.

To make the login page match the app, create a `page_config.json` with the same title and color. Panel uses it for its login, logout and error pages:

```{literalinclude} ../../../examples/tutorials/intermediate/add_authentication/page_config.json
:language: json
```

Now serve the app:

```bash
panel serve app.py --basic-auth credentials.json --page-config page_config.json --show
```

Instead of the dashboard you now see a login form. Try a wrong password first and the form tells you *Invalid username or password!* Log in as `alice` with `alice-demo-password` and you get the full dashboard including the *Data* tab, and the sidebar shows `{"user": "alice"}`. Click *Log out* and Panel clears the cookies and shows a page confirming you are signed out. If you open the app again you are back at the login form. Now log in as `bob` with `bob-demo-password`: the *Data* tab is gone and the state selector only offers his four states.

:::{note}
If you pass a single password instead of a file, e.g. `--basic-auth my_password`, the username field is not checked at all. Anyone who knows the password can type `alice` and becomes Alice as far as `pn.state.user` is concerned. Only base decisions on the username when the users come from a credentials file or an OAuth provider.
:::

If the built-in form doesn't fit your needs, `--basic-login-template` accepts your own Jinja2 template, which has to post `username` and `password` to the login endpoint. See [Configuring Basic Authentication](../../how_to/authentication/basic.md) for details.

---

## Switch to an OAuth Provider

A credentials file doesn't scale beyond a handful of people, and you don't want to manage passwords yourself. That's what OAuth is for: users log in with an account they already have, for example at GitHub, Google, Okta or Azure Entra ID, and the provider tells Panel who they are. Panel ships with support for all of these and a generic provider for others.

The app itself does not change at all. `pn.state.user` now holds the user's name at the provider (for GitHub the login, for Google the email address) and `pn.state.user_info` holds everything the provider shares about them. What changes is how you start the server.

First you register an OAuth app with the provider. You give it a *callback* or *redirect* URL, the public URL of your app, and receive a client ID and a client secret. Then you pass them to Panel, ideally as environment variables so they never appear in your shell history, a Dockerfile or a repository:

```bash
export PANEL_OAUTH_PROVIDER=github
export PANEL_OAUTH_KEY="<client id>"
export PANEL_OAUTH_SECRET="<client secret>"
export PANEL_COOKIE_SECRET="<output of panel secret>"
export PANEL_OAUTH_ENCRYPTION="<output of panel oauth-secret>"
export PANEL_OAUTH_REDIRECT_URI=https://turbines.example.com

panel serve app.py --setup authorize.py
```

Each variable has a command line equivalent, such as `--oauth-provider`, `--oauth-key`, `--oauth-secret`, `--cookie-secret`, `--oauth-encryption-key` and `--oauth-redirect-uri`. The encryption key, which requires the `cryptography` package, makes Panel encrypt the tokens it receives from the provider before it stores them in cookies. The redirect URI must match the one you registered exactly. By default Panel derives it from the URL the app is served on, including any `--prefix`, so you only need to set it when the two differ, for example behind a proxy that doesn't forward the original host.

There is one more thing to take care of: with GitHub as the provider, *anyone* with a GitHub account can log in. Our app shows unknown users everything except the *Data* tab, which may be too generous. An authorization callback lets you reject users before their session is even created. Put it in `authorize.py`:

```{literalinclude} ../../../examples/tutorials/intermediate/add_authentication/authorize.py
:language: python
```

and load it with `--setup authorize.py` as shown above. The setup script runs once when the server starts, so the callback applies to every request. A user who is not in `ALLOWED_USERS` gets an *Authorization Error* page instead of the app. The callback works the same way with basic authentication, which is how we tested it here. Inside the callback `pn.state.user` holds the name in the same format as in the app, whereas `user_info` is whatever the provider sent, so its keys differ between providers.

:::{note}
This tutorial does not log in to a real provider. We checked that the server starts with the settings above and sends the browser to GitHub's login page with the configured client ID and redirect URI. The provider specific steps are described in the [OAuth providers](../../how_to/authentication/providers/index.md) guide.
:::

---

## Keep the Login Secure

Authentication only protects your app if the pieces around it are configured with care. Here's a short checklist for production.

**Keep the cookie secret secret and stable.** Anyone who knows it can forge a cookie and log in as any user. Load it from an environment variable or your platform's secret store. If you run several server processes or instances behind a load balancer, give them all the same secret, otherwise a user logged in on one is a stranger to the others. Changing the secret logs everybody out.

**Serve over HTTPS.** Passwords, cookies and OAuth tokens travel with every request, so the connection has to be encrypted. Panel marks its cookies as `Secure` when the request arrives over HTTPS. If a reverse proxy terminates TLS in front of Panel, start Panel with `--use-xheaders` so that it sees the original protocol and host, see [Configuring a reverse proxy](../../how_to/server/proxy.md).

**List your origins in `--allow-websocket-origin`.** Every Panel app talks to the server over a websocket. This flag decides which sites may open that connection, in particular sites that embed your app. List the public host names of your app, e.g. `--allow-websocket-origin turbines.example.com`, or a pattern like `*.example.com`. Avoid `*`. Since Panel 1.11.2 (and 1.10.2 and 1.9.6), a page on an origin that is not listed explicitly no longer receives the user's cookies and identity headers, and `*` counts as not listed. The cookies Panel sets are also `SameSite=Lax` now, so an authenticated app embedded in an iframe on *another* site won't receive them at all.

**Don't rely on hiding things.** As we saw in step 4, restrict data in Python before it reaches a component, and check permissions in every callback that changes or reveals data.

---

## Summary

In this tutorial we put the wind turbine dashboard behind a login:

1. **Basic Authentication**: We served the app with `--basic-auth credentials.json` and a cookie secret from the `PANEL_COOKIE_SECRET` environment variable.
2. **Per-User Content**: We read `pn.state.user` to filter the data for regional analysts and to build a *Data* tab only for administrators.
3. **Logout**: We linked to the `./logout` page that Panel adds for us.
4. **Branding**: We matched the login and logout pages to the app with `--page-config`.
5. **OAuth and Authorization**: We saw that switching to an OAuth provider only changes the server configuration, and how an authorization callback restricts who may log in.

The next step is to get the app onto a server. Head over to [Deploy Your App](deploy_your_app.md).

---

## References

### How-To Guides

- [Configuring Basic Authentication](../../how_to/authentication/basic.md)
- [Configuring OAuth](../../how_to/authentication/configuration.md)
- [OAuth Providers](../../how_to/authentication/providers/index.md)
- [Authorization Callbacks](../../how_to/authentication/authorization.md)
- [Accessing User Information](../../how_to/authentication/user_info.md)
- [Brand the Index, Login and Error Pages](../../how_to/server/page_config.md)
- [Configuring a Reverse Proxy](../../how_to/server/proxy.md)

---

## Full Code

`app.py`

```{literalinclude} ../../../examples/tutorials/intermediate/add_authentication/app.py
:language: python
```
