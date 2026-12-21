# Releases

## Version 1.12.0

<!-- TODO: Add the release date. -->
<!-- TODO: Add #9356 if it merges. -->

Panel 1.12.0 lets you bookmark a page within an app and use the browser's Back and Forward buttons to return to it. For example, opening `/app/projects/alpha` can set the app's `project` parameter to `'alpha'`. On POSIX, `panel serve --num-procs N` now defaults to sticky routing.

`CodeEditor` can suggest completions from a Python function and apply edits that users can undo. In a chat app, users can queue follow-up messages while a response is still streaming. Panel also fixes race conditions in apps that run callbacks on several threads or share components between sessions.

If you're upgrading, `Perspective` grids are now editable by default. `Tabulator` headers follow the alignment of the cells below them and boolean columns show ticks for true values. `pn.state.block_expiration()` now keeps only the current session alive. Panel requires `param>=2.5.0,<3.0` and supports panel-material-ui 0.18.

Many thanks to @philippjfr, @hoxbro, @AaryanRS, @Adithya6721, @chetansoni1569, @chiruu12, @JoeyTan21 and @TheoMathurin and @Web4everyone32, and a warm welcome to our first-time contributors @abdullahbukhari006, @ankit-sahoo-10, @dineshjingar2001, @Evaloric-ZA, @FrustratedBoy420, @goul4rt, @khushalx, @Krish260653, @LearnerX16, @MahnoorAhmed999, @manavredhu, @mehzaayesh-alt, @MohamedO6, @riturajthakur1, @ruchiwange, @seagrady22, @SilentVotarry, @sparshk13, @SRIVISHNU-SNS, @varun1006, @Vishaltripathi1603 and @wonderg.

### 🚀 Features

* Map parameters to the URL path with `pn.state.location.sync_path(obj, '/projects/{project}')`. Serve the app with `panel serve app.py --subpaths` or `pn.serve(app, subpaths=True)` so a bookmarked path also works on reload. Use `location.url()` to build links relative to the app and `location.navigate()` to change the path, query and fragment in one history entry ([#9209](https://github.com/holoviz/panel/pull/9209), [#9267](https://github.com/holoviz/panel/pull/9267), [#9270](https://github.com/holoviz/panel/pull/9270))
  * With `--subpaths`, `authorize_callback` receives the full request path. Check both the protected route and its subpaths, e.g. `path == '/admin' or path.startswith('/admin/')`
  * To return HTTP 404 with your own page for a missing route, call `pn.state.set_response_status(404)` before Panel serves the page
* Add `focus()`, `goto()`, a two-way `cursor` and undoable `replace()` edits to `CodeEditor`. Supply `completions` as a list or a Python function of the prefix, and set `run_key` and `format_key` to trigger the `run` and `format` events ([#9323](https://github.com/holoviz/panel/pull/9323), [#9332](https://github.com/holoviz/panel/pull/9332), [#9333](https://github.com/holoviz/panel/pull/9333))
* Set `when_busy='queue'` on `ChatFeed` or `ChatInterface` to hold new messages until the current callback finishes. The default is still `'block'`, and `'interrupt'` is equivalent to `adaptive=True` ([#9288](https://github.com/holoviz/panel/pull/9288))
* Add WebGL charts to `Perspective`, including box plots, density plots and maps. Existing `d3_*` plugin names select the corresponding new charts ([#9251](https://github.com/holoviz/panel/pull/9251))

### ⚠️ Behaviour changes

* On POSIX, `panel serve --num-procs N` now uses sticky routing so a reconnect can return to the worker that owns the session. Pass `--num-procs-mode shared` to keep the previous behaviour. Panel warns and falls back to shared mode with TLS or `--unix-socket` ([#9329](https://github.com/holoviz/panel/pull/9329))
* A route such as `/files/{name:path}` now also matches `/files`. Tornado checks static files and other server endpoints first. Among equally specific app routes, it tries routes ending in `{name:path}` last. Unmatched optional groups no longer appear as `"None"` in `pn.state.route_params` ([#9209](https://github.com/holoviz/panel/pull/9209))
* Back and Forward now update parameters synced with the path or query string. `pn.state.location.query_params` reflects the current query, but `pn.state.rel_path` no longer changes with the pathname. Use `navigate(query=...)` to replace the entire query or `update_query()` to change individual keys. Pass `replace=True` to `sync()`, `sync_path()` or `navigate()` to avoid adding a history entry. Changing the theme in a Fast template no longer adds one ([#9209](https://github.com/holoviz/panel/pull/9209), [#9214](https://github.com/holoviz/panel/pull/9214))
* `Perspective` now honours `editable=True`, the default, so users can edit datagrid cells. Edits stay in the browser and do not update the Python data. For a read-only grid, set `editable=False` and use `selectable` to control row selection. Unless you set `theme`, the pane follows `pn.config.theme` ([#9251](https://github.com/holoviz/panel/pull/9251))
* `Tabulator` headers now follow their column's alignment. Set `header_align='left'` for the old alignment. Boolean columns now show a tick for true and a blank for false unless you supply a formatter. Users can no longer sort by the generated expand or button columns ([#9232](https://github.com/holoviz/panel/pull/9232), [#9233](https://github.com/holoviz/panel/pull/9233))
* `Tabulator` and the `DataFrame` widget now validate `value` before assignment. Pass an eager DataFrame supported by Narwhals or `None`. A Series, dictionary or lazy frame raises `ValueError` and leaves the previous value in place ([#9216](https://github.com/holoviz/panel/pull/9216))
* Sliders, numeric inputs and `Player` now reject `step <= 0` with a `ValueError`. Assigning to `GridSpec` with a negative index, an empty or reversed slice or a slice step other than 1 raises `IndexError` ([#9265](https://github.com/holoviz/panel/pull/9265), [#9264](https://github.com/holoviz/panel/pull/9264))
* Image, PDF, audio and video panes now validate changes to `object` just as they do on construction and keep the previous object if the new one is invalid ([#9293](https://github.com/holoviz/panel/pull/9293))
* `pn.state.block_expiration()` and `pn.state.unblock_expiration()` now affect only the current session. Call them in each session you want to keep alive ([#9347](https://github.com/holoviz/panel/pull/9347))
* From a worker thread without an event loop, `pn.state.schedule_task()` now uses the event loop of a running Panel server. Start the server first or the call raises `RuntimeError` ([#9345](https://github.com/holoviz/panel/pull/9345))
* `location.sync(obj)` now skips parameters that cannot be represented safely in the URL. Explicitly syncing a file-backed pane's `object` or a `FileDownload` widget's `file` or `data` raises `ValueError` ([#9292](https://github.com/holoviz/panel/pull/9292))
* Chat now renders typed or edited messages and uploaded `text/*` files as Markdown by default, so typing an image URL leaves it as text. Only text panes and text inputs show the edit icon ([#9294](https://github.com/holoviz/panel/pull/9294))
* For generators, the loading indicator now clears after the first yield instead of waiting for the generator to finish ([#9245](https://github.com/holoviz/panel/pull/9245))
* `panel serve` imports only the REST provider requested with `--rest-provider`. If your app relies on import side effects from another provider, import it explicitly ([#9261](https://github.com/holoviz/panel/pull/9261))

* `location.sync(obj)` now skips constant and read-only parameters and, while an app is being built, no longer adds missing defaults to `location.search` or `location.query_params`. A query parameter in the link wins over a reset made by a path watcher on load and on Back or Forward, and if the link omits it the reset stands. With `reload=True`, the browser's initial query wins. Single-page apps keep query edits made during setup or `pn.state.onload` ([#9416](https://github.com/holoviz/panel/pull/9416), [#9428](https://github.com/holoviz/panel/pull/9428))
* With `--subpaths`, index links, titles, redirects and startup URLs keep the app's route as you wrote it instead of Tornado's escaped form, e.g. `./sales-q4` rather than `./sales\-q4`. If two routes resolve to the same subpath route, Panel raises a `ValueError` naming both ([#9423](https://github.com/holoviz/panel/pull/9423))
* If an app factory passed to `pn.serve` raises during startup, the browser shows a generic message and the server logs the traceback. Set `pn.config.autoreload = True` to show the traceback in the browser during development ([#9410](https://github.com/holoviz/panel/pull/9410))

### ✨ Enhancements

* Extend `pn.ui` with `Folium` and `WebP`, and with `NavigationRail`, `Table`, `Traceback` and `CommandPalette` when the installed version of panel-material-ui provides them ([#9296](https://github.com/holoviz/panel/pull/9296), [#9211](https://github.com/holoviz/panel/pull/9211), [#9241](https://github.com/holoviz/panel/pull/9241), [#9262](https://github.com/holoviz/panel/pull/9262), [#9295](https://github.com/holoviz/panel/pull/9295))
* Set `code_theme` on `Markdown` and `CodeEditor` to use the same syntax highlighting in both. Choose a preset such as `'github'` that follows the page's light or dark mode, a Pygments style or a pair of styles. `panel.theme.code.code_theme_palettes()` returns the resolved colours ([#9255](https://github.com/holoviz/panel/pull/9255), [#9269](https://github.com/holoviz/panel/pull/9269), [#9268](https://github.com/holoviz/panel/pull/9268))
* Show the visible row range and total row count on paginated `Tabulator` tables. Set `page_size_options` to let users choose the number of rows per page and `placeholder` to show plain text when the table is empty ([#9233](https://github.com/holoviz/panel/pull/9233), [#9313](https://github.com/holoviz/panel/pull/9313), [#9270](https://github.com/holoviz/panel/pull/9270))
* Read the labels of `Tabs` and `Accordion` in order with `labels`, and inspect the pane currently displayed by a bound function or reference with `current_pane` ([#9212](https://github.com/holoviz/panel/pull/9212), [#9222](https://github.com/holoviz/panel/pull/9222))
* Let designs supply components by role through `Design.component_roles` and `Design.resolve_role()`. Panel uses the `'traceback'` role to display errors ([#9254](https://github.com/holoviz/panel/pull/9254))
* Declare imports in `ReactiveESM._esm_externals` to let the browser resolve them from the import map instead of bundling a second copy with `panel compile`. Recompile shared bundles to include mappings from all components ([#9230](https://github.com/holoviz/panel/pull/9230), [#9363](https://github.com/holoviz/panel/pull/9363))

### ⚡ Performance

* Once Param 2.6 is released, Panel will watch reactive expressions directly in function and method panes and in `refs=` instead of watching every input ([#9326](https://github.com/holoviz/panel/pull/9326))
* Detach removed models without walking the entire Bokeh document and apply design styles only to newly added children ([#9224](https://github.com/holoviz/panel/pull/9224), [#9225](https://github.com/holoviz/panel/pull/9225))
* Share columns with Bokeh instead of keeping extra copies when streaming and patching `Perspective` data ([#9218](https://github.com/holoviz/panel/pull/9218))
* Avoid recording duplicate extensions on repeated calls to `pn.extension()` ([#9319](https://github.com/holoviz/panel/pull/9319))
* On the Tornado server, opt in to `TCP_NODELAY` with `pn.serve(app, websocket_nodelay=True)` or `panel serve app.py --websocket-nodelay`. This can reduce latency for small WebSocket messages at the cost of sending more TCP segments during bulk transfers ([#9384](https://github.com/holoviz/panel/pull/9384))
* Serve gzip-compressed BokehJS and other static assets from the ASGI server when the browser accepts them, caching the compressed result. This reduces the transfer for `bokeh.min.js` from 1.39 MB to 0.39 MB ([#9433](https://github.com/holoviz/panel/pull/9433))
* Register JS links up to 23 times faster on a slider with many targets, select children of `ReactiveESM` components about 8 times faster and skip unchanged model counts and repeated notebook comm lookups when layouts change ([#9434](https://github.com/holoviz/panel/pull/9434), [#9432](https://github.com/holoviz/panel/pull/9432))
* Watch each parameter once per `Tabulator` when several filters share it, and index previous titles when replacing the contents of `Tabs` and `Accordion` ([#9430](https://github.com/holoviz/panel/pull/9430), [#9431](https://github.com/holoviz/panel/pull/9431))
* Reuse queued rows in `ChatInterface` and the `Markdown` pane in `ChatMessage` while a response streams. Appending 40 queued messages builds 40 rows instead of 820 ([#9429](https://github.com/holoviz/panel/pull/9429))
* Apply a `Location` query only to the newly registered object in `location.sync()` and detach watchers on session teardown without rewriting the URL ([#9428](https://github.com/holoviz/panel/pull/9428))
* Stream the disk-cache LRU scan instead of loading every cached payload at once, which lowered peak memory about 30 times in a 64-entry benchmark. Thanks to @Web4everyone32 ([#9400](https://github.com/holoviz/panel/pull/9400))

### 🔒 Security

* In apps that synced a `FileDownload` widget or a file-backed pane with the URL, users could change the query string to choose which server file Panel sent to the browser or which URL a pane loaded. This was possible even when the app called `location.sync(widget)` without a parameter list. Panel now blocks URL sync for the widget's `file` and the pane's `object` ([#9292](https://github.com/holoviz/panel/pull/9292))
* With `oauth_refresh_tokens`, Panel accepted an opaque access token when its expiry cookie was missing or unreadable. It now refreshes the token or asks the user to sign in again when it cannot establish a deadline, and the signed cookie binds the deadline to the access token. Users with an opaque token and an old expiry cookie may need one refresh or a new login ([#9439](https://github.com/holoviz/panel/pull/9439))
* Keep `PasswordInput` values out of debug logs. Exception handlers now receive a `RuntimeError` for failed password updates that names the original exception type but omits its message and traceback ([#9438](https://github.com/holoviz/panel/pull/9438))

### 🐛 Bug Fixes

#### Threaded and free-threaded apps

* Initialise each session and run its `onload` callbacks only once, even when several requests arrive for the same reusable session ([#9343](https://github.com/holoviz/panel/pull/9343), [#9347](https://github.com/holoviz/panel/pull/9347))
* Keep overlapping document holds until the last worker exits, preserve all changes if any hold requests `collect` and avoid echoing Python updates back as browser events ([#9347](https://github.com/holoviz/panel/pull/9347), [#9282](https://github.com/holoviz/panel/pull/9282), [#9366](https://github.com/holoviz/panel/pull/9366))
* Prevent workers and scheduled tasks from inheriting another session's document and schedule each task name only once across threads ([#9345](https://github.com/holoviz/panel/pull/9345))
* Process edits to shared widgets in the session that made them ([#9348](https://github.com/holoviz/panel/pull/9348))
* Keep template designs local to each document and apply updates that arrive while a shared component renders ([#9349](https://github.com/holoviz/panel/pull/9349))
* Discard stale callback results and prevent concurrent layout appends from overwriting one another ([#9350](https://github.com/holoviz/panel/pull/9350))
* Avoid deadlocks when callable children or `objects` watchers update another layout ([#9362](https://github.com/holoviz/panel/pull/9362))
* Process `CodeEditor` edits and shortcuts in order so `run` and `format` use the latest text ([#9363](https://github.com/holoviz/panel/pull/9363))
* Scope custom `pn.cache` hash functions to the call that supplied them and synchronise cache creation and eviction ([#9344](https://github.com/holoviz/panel/pull/9344))
* Keep cache keys distinct for nested functions with custom hashers. With `pn.cache(per_session=True)`, calling `.clear()` now clears only the current session's results ([#9360](https://github.com/holoviz/panel/pull/9360))
* Give concurrent notebook runs separate Matplotlib figures and cell output buffers, limit `safe_embed` to the current embed and serialise PNG exports that share a browser. Run `snakeviz` and `memray` profiles one session at a time ([#9351](https://github.com/holoviz/panel/pull/9351), [#9359](https://github.com/holoviz/panel/pull/9359))
* Keep views of a shared component updating when one of them closes, and stop reactive updates from outliving their inputs. Queued streams, patches and pane updates skip closed views, relabelling `Tabs` or `Accordion` keeps the binding to `objects` and a synchronous `ParamRef` function that returns `Skip` keeps the previous result ([#9418](https://github.com/holoviz/panel/pull/9418))
* Keep linked `DataModel` and `ReactiveESM` components in sync with Python by ignoring their own echoed writes and superseded edits, and keep frozen documents and notebook comms consistent when document holds overlap ([#9417](https://github.com/holoviz/panel/pull/9417), [#9414](https://github.com/holoviz/panel/pull/9414))
* Tie periodic callbacks, `onload` callbacks and scheduled tasks to their own run and session. A restarted periodic callback no longer inherits the previous run's counter, and `onload` runs every callback before it reports errors ([#9415](https://github.com/holoviz/panel/pull/9415))
* Keep `pn.cache(per_session=True)` results from outliving their session and stop lookups started before `.clear()` from writing stale entries back ([#9413](https://github.com/holoviz/panel/pull/9413))
* Make OAuth active-user tracking thread-safe with `--num-loops` and share one token refresh between concurrent requests ([#9427](https://github.com/holoviz/panel/pull/9427))
* Disconnect removed `Tabs` models and give each theme its own stylesheet cache ([#9422](https://github.com/holoviz/panel/pull/9422))

#### Server and authentication

* When a reverse proxy remaps an app, enable both `--use-xheaders` and `--use-forwarded-uri` to use the original path in `X-Forwarded-Uri` for login redirects. With `PanelASGI`, set `use_xheaders=True` and `use_forwarded_uri=True`. Configure the proxy to overwrite or clear this header on every route ([#9338](https://github.com/holoviz/panel/pull/9338))
* Route HTTP and WebSocket requests for a sticky session to the same worker, even when `pull_session()` opens the session first. Read the `panel_worker` cookie with Tornado's parser so unrelated cookies cannot hide it, and keep a session's route until the last app using its ID releases it ([#9364](https://github.com/holoviz/panel/pull/9364), [#9425](https://github.com/holoviz/panel/pull/9425))
* Send `ETag` and `Last-Modified` for ASGI static and component resources so conditional requests return `304`. Only URLs with `?v=` or an exact package version in the path get a long cache lifetime ([#9391](https://github.com/holoviz/panel/pull/9391))
* Serve static files of a directory app at `/` with `subpaths=True` on ASGI and keep the trailing slash so `/p/sales/` resolves relative resources like `/p/sales` ([#9424](https://github.com/holoviz/panel/pull/9424))
* Keep Panel's `Location`, the URL and the browser history in sync: Back returns to the previous page after corrections and redirects, reloads no longer add duplicate history entries and links keep named selector values, arrays and bracketed IPv6 hosts ([#9416](https://github.com/holoviz/panel/pull/9416))
* Keep float-like query values such as `nan`, `inf`, `1_000` and `' 1 '` as strings in `parse_query`. Thanks to @ankit-sahoo-10 ([#9441](https://github.com/holoviz/panel/pull/9441))
* Restore notebook run globals, `show` and `MPLBACKEND` when overlapping runs exit and apply a notebook's saved cell order once ([#9426](https://github.com/holoviz/panel/pull/9426))
* Keep Bokeh data callbacks working in Panel notebooks after `pn.io.push_notebook`. Thanks to @khushalx ([#9408](https://github.com/holoviz/panel/pull/9408))
* Wait for the initial `BrowserInfo` values and URL fragment before running `pn.state.onload` callbacks ([#9365](https://github.com/holoviz/panel/pull/9365))
* Restore empty text fields from the URL on Back, Forward and reload, and keep the initial query string from overwriting changes made in `onload` ([#9361](https://github.com/holoviz/panel/pull/9361), [#9370](https://github.com/holoviz/panel/pull/9370))
* Finish closing sockets before a threaded server shuts down its event loop ([#9371](https://github.com/holoviz/panel/pull/9371))
* Stop refreshing OAuth tokens when the user's last session ends, even after WebSocket reconnects ([#9217](https://github.com/holoviz/panel/pull/9217))
* Load resources relative to the original page after navigation and on URLs ending in a slash ([#9209](https://github.com/holoviz/panel/pull/9209), [#9317](https://github.com/holoviz/panel/pull/9317))
* Preserve index page titles and links when the URL has a prefix or query string ([#9312](https://github.com/holoviz/panel/pull/9312))
* Match start and end counters in periodic callback logs and handle missing entries in the admin timeline ([#9291](https://github.com/holoviz/panel/pull/9291))
* Handle a missing kernel spec manager in Jupyter preview ([0d4bebf](https://github.com/holoviz/panel/commit/0d4bebf4ae413cd3feea9ff1b6ea2609f4fe0f1d))
* Avoid the deprecated `datetime.utcnow()` when checking token expiry ([#9205](https://github.com/holoviz/panel/pull/9205))

#### Tables and widgets

* Apply `Tabulator.add_filter()` to index levels, stop watching filters when removed and leave masks returned by custom filters intact. Keep fractional filter values on integer columns and interpret `'false'` correctly on boolean columns ([#9199](https://github.com/holoviz/panel/pull/9199), [#9227](https://github.com/holoviz/panel/pull/9227), [#9274](https://github.com/holoviz/panel/pull/9274), [#9257](https://github.com/holoviz/panel/pull/9257))
* Return the same rows for `Tabulator` header filters in pandas, Polars and PyArrow, ignore null entries in numeric and boolean list filters and show the last available page when a remote page disappears ([#9420](https://github.com/holoviz/panel/pull/9420))
* Accept `datetime.date`, `datetime.datetime` and `pd.Timestamp` as `Tabulator` filter values, including date ranges from a `DateRangePicker`. Thanks to @mehzaayesh-alt ([#9308](https://github.com/holoviz/panel/pull/9308))
* Keep earlier rows selected in a remotely paginated `Tabulator` until the integer `selectable` limit is reached. Thanks to @SRIVISHNU-SNS ([#9386](https://github.com/holoviz/panel/pull/9386))
* Sort the `colors` thresholds of `Number` and `Dial` before picking a color so their order no longer matters. Thanks to @MohamedO6 ([#9395](https://github.com/holoviz/panel/pull/9395))
* Stop `Tqdm` from leaving a file open on every call and keep a `file` passed by the user. Thanks to @ruchiwange ([#9445](https://github.com/holoviz/panel/pull/9445))
* Show mixed-type hierarchical index labels as text and apply pandas `Styler` cell styles to hierarchical `Tabulator` rows ([#9284](https://github.com/holoviz/panel/pull/9284), [#9279](https://github.com/holoviz/panel/pull/9279))
* Keep `Tabulator` design stylesheets when switching themes, redraw on `theme_classes` changes and let panel-material-ui 0.18 supply its own table styles ([#9232](https://github.com/holoviz/panel/pull/9232), [#9233](https://github.com/holoviz/panel/pull/9233), [#9241](https://github.com/holoviz/panel/pull/9241))
* Apply data and configuration changes made while `Perspective` loads and free the new table if the view is removed during a reload ([#9277](https://github.com/holoviz/panel/pull/9277), [#9271](https://github.com/holoviz/panel/pull/9271))
* Avoid duplicating rows when replacing `Perspective.object` ([#9370](https://github.com/holoviz/panel/pull/9370))
* Keep `Perspective.stream()` from adding an `index` column to the pandas DataFrame in `object`. Start the index at zero for an empty DataFrame and honour `rollover` and `reset_index` when streaming a dictionary ([#9218](https://github.com/holoviz/panel/pull/9218))
* Apply `rollover` when streaming scalar dictionaries and Series to `Perspective`, and tie queued updates and event listeners to the viewer that created them so a failed schema change restores the previous table ([#9421](https://github.com/holoviz/panel/pull/9421))
* Validate a `DatetimeRangePicker` selection against the new bounds when both change together, and respect explicit input heights in the Material and Fast designs ([#9215](https://github.com/holoviz/panel/pull/9215), [#9280](https://github.com/holoviz/panel/pull/9280))
* Accept `pn.ui.Row` and `pn.ui.Column` as the `layout` of a `NestedSelect` ([#9336](https://github.com/holoviz/panel/pull/9336))
* Make the `Tqdm` progress bar respect its initial value and maximum and follow the session's design and theme ([#9331](https://github.com/holoviz/panel/pull/9331), [#9253](https://github.com/holoviz/panel/pull/9253))
* Let `Debugger` filter log records when used directly in a template without a parent layout ([#9318](https://github.com/holoviz/panel/pull/9318))

#### Panes, layouts and templates

* Preserve callbacks on Bokeh models moved between layouts and update shared plot ranges when a hidden tab becomes visible ([#9192](https://github.com/holoviz/panel/pull/9192), [#9266](https://github.com/holoviz/panel/pull/9266))
* Draw interactive Matplotlib plots at the browser's device pixel ratio and redraw container-sized Vega charts when their parent resizes in the same frame ([#9309](https://github.com/holoviz/panel/pull/9309), [#9283](https://github.com/holoviz/panel/pull/9283))
* Keep `DeckGL` layers paired with the right data sources and show a message when WebGL is unavailable ([#9200](https://github.com/holoviz/panel/pull/9200), [#9161](https://github.com/holoviz/panel/pull/9161))
* Render pandas Series in the `HTML` pane and honour `justify` for column headings in the `DataFrame` pane ([#9116](https://github.com/holoviz/panel/pull/9116), [#9206](https://github.com/holoviz/panel/pull/9206))
* Prevent bound functions and `interact` from overwriting panes returned explicitly or through `__panel__` ([#9327](https://github.com/holoviz/panel/pull/9327), [#9358](https://github.com/holoviz/panel/pull/9358))
* Release dependency watchers when bound panes are garbage collected and stop watching a nested input when its observed owner is cleared ([#9324](https://github.com/holoviz/panel/pull/9324), [#9418](https://github.com/holoviz/panel/pull/9418))
* Mount replacement React children before the browser paints, yield between nested mounts and apply child changes received during rendering. Discard views that finish building after their parent is removed ([#9314](https://github.com/holoviz/panel/pull/9314), [#9322](https://github.com/holoviz/panel/pull/9322), [#9281](https://github.com/holoviz/panel/pull/9281), [#9333](https://github.com/holoviz/panel/pull/9333))
* Keep the other entries in an import map when one specifier conflicts, and resolve stylesheets inherited from a parent design's modifiers ([#9290](https://github.com/holoviz/panel/pull/9290), [#9304](https://github.com/holoviz/panel/pull/9304))
* Select the notification area for each session's design, keep it from taking up layout space in stretch mode and release built-in and Material notification views when the session expires ([#9204](https://github.com/holoviz/panel/pull/9204), [#9258](https://github.com/holoviz/panel/pull/9258), [#9223](https://github.com/holoviz/panel/pull/9223), [#9325](https://github.com/holoviz/panel/pull/9325))
* Respect `WidgetBox(horizontal=True)`, size the main area of `MaterialTemplate` correctly and draw the `Pipeline` progress diagram on a transparent background ([#9276](https://github.com/holoviz/panel/pull/9276), [#9278](https://github.com/holoviz/panel/pull/9278), [#9297](https://github.com/holoviz/panel/pull/9297))
* Keep unsent `ChatFeed` messages when one is invalid or a post-hook raises, send once on Enter after the input controls are rebuilt and render captions on queued uploads ([#9419](https://github.com/holoviz/panel/pull/9419))
* Stop treating `ReactiveHTML` children as references and match `loading` exactly rather than as a substring when collecting linkable parameters. Thanks to @SRIVISHNU-SNS and @seagrady22 ([#9409](https://github.com/holoviz/panel/pull/9409), [#9392](https://github.com/holoviz/panel/pull/9392))
* Stop `stream_to` from looping forever when a chat message ends in two or more images, and raise a `ValueError` when a message has nothing to stream text into. Thanks to @sparshk13 ([#9446](https://github.com/holoviz/panel/pull/9446))
* Open links in the `JSON` pane in a new tab so following one cannot disconnect the app in Firefox ([#9435](https://github.com/holoviz/panel/pull/9435))
* Revoke obsolete Blob URLs in the native `PDF` pane when the page changes, the pane is cleared or it is removed ([#9403](https://github.com/holoviz/panel/pull/9403))
* Reject empty slices with an omitted start in `GridSpec`, keep a pane's inline SVG in the encoding that passed validation and skip destroyed documents when preprocessing ([#9418](https://github.com/holoviz/panel/pull/9418))

### ⚙️ Compatibility

* Raise the minimum Param version from 2.1 to 2.5 for `param.DataFrameLike` and support `panel-material-ui>=0.16.6,<0.19` ([#9216](https://github.com/holoviz/panel/pull/9216), [#9211](https://github.com/holoviz/panel/pull/9211))
* Update Tabulator to 6.7.1 and Perspective to 5.12.0 ([#9235](https://github.com/holoviz/panel/pull/9235), [#9251](https://github.com/holoviz/panel/pull/9251))
* Update DOMPurify to 3.5.1 ([#9220](https://github.com/holoviz/panel/pull/9220))
* Update `ws` in the JupyterLite build ([#9213](https://github.com/holoviz/panel/pull/9213))
* Update `cross-spawn` in Panel's development dependencies ([#9203](https://github.com/holoviz/panel/pull/9203))
* Update Vite on the homepage ([#9346](https://github.com/holoviz/panel/pull/9346))

### 📚 Documentation

* Show `pn.ui` examples in the main reference gallery and link to the classic notebooks. Include custom components, extensions and the missing VTK, Folium and WebP pages, and support examples that import helpers from panel-material-ui submodules ([#9334](https://github.com/holoviz/panel/pull/9334), [#9248](https://github.com/holoviz/panel/pull/9248), [#9286](https://github.com/holoviz/panel/pull/9286), [#9296](https://github.com/holoviz/panel/pull/9296), [#9243](https://github.com/holoviz/panel/pull/9243))
* Add a guide to multi-page apps with URL routing and tutorials on authentication and deployment. Fix the tutorial apps and test them against the examples in the docs ([#9249](https://github.com/holoviz/panel/pull/9249), [#9247](https://github.com/holoviz/panel/pull/9247), [#9237](https://github.com/holoviz/panel/pull/9237))
* Place the `DynamicMap` controls below the plots in the introductory HoloViews examples and use `widget_box` to access the controls in the custom layouts ([#9368](https://github.com/holoviz/panel/pull/9368), [#9372](https://github.com/holoviz/panel/pull/9372))
* Show bundled library versions in the `LaTeX` and `VTKVolume` references, use `label` instead of the deprecated `name` in the reference notebooks, explain how `pn.bind` and `pn.depends` handle fixed arguments, call `button.controls()` in the `Button` example and document how startup errors appear. Thanks to @SilentVotarry, @ruchiwange, @LearnerX16 and @Krish260653 ([#9310](https://github.com/holoviz/panel/pull/9310), [#9437](https://github.com/holoviz/panel/pull/9437), [#9178](https://github.com/holoviz/panel/pull/9178), [#9405](https://github.com/holoviz/panel/pull/9405), [#9410](https://github.com/holoviz/panel/pull/9410))
* Document `show_value` in the slider references and fix links in the README and the WebSocket configuration guide ([#9181](https://github.com/holoviz/panel/pull/9181), [#9289](https://github.com/holoviz/panel/pull/9289), [#9239](https://github.com/holoviz/panel/pull/9239))

### 🧪 Testing

* Wait for Perspective configuration updates, reduce the data sent in Plotly update tests and accept the DeckGL fallback on browsers without WebGL. Release temporary pane subclasses after URL sync tests ([#9259](https://github.com/holoviz/panel/pull/9259), [#9272](https://github.com/holoviz/panel/pull/9272), [#9263](https://github.com/holoviz/panel/pull/9263), [#9219](https://github.com/holoviz/panel/pull/9219), [#9299](https://github.com/holoviz/panel/pull/9299))
* Bound the shutdown time for threaded FastAPI test servers and return booleans from UI test wait callbacks ([#9340](https://github.com/holoviz/panel/pull/9340), [#9337](https://github.com/holoviz/panel/pull/9337))

## Version 1.11.2

Panel 1.11.2 is a security release that fixes nine issues in Panel, and we recommend that all users upgrade. If you cannot update right away to 1.9.6, 1.10.2 or 1.11.2 it is advised to disable the Jupyter panel preview extension with `jupyter server extension disable panel.io.jupyter_server_extension`. The release also tightens how the server hands out credentials: auth cookies now carry `SameSite`, `autoload.js` only includes cookies and identity headers for pages allowed to embed the app, and WSGI apps can no longer be mounted on a server with authentication enabled. It also contains a few bug fixes and a performance improvement for pages with many `ReactComponent`s.

Many thanks to Claude and Anthropic Research (ANT-2026-KNCF6HP1), Bin Luo (UESTC), @NotAFlightRisk and @gistrec for reporting these issues responsibly, and to our internal security audit for the rest. Thanks also to the contributors to this release: @philippjfr, @Adithya6721 and @chetansoni1569.

### 🔒 Security

* Harden the Jupyter preview server extension (`panel.io.jupyter_server_extension`) against code injection and cross-site requests ([GHSA-4jp4-79rh-q63h](https://github.com/holoviz/panel/security/advisories/GHSA-4jp4-79rh-q63h))
* Escape the `Str` pane's text before rendering it as HTML ([GHSA-fwj9-wv8q-h7x9](https://github.com/holoviz/panel/security/advisories/GHSA-fwj9-wv8q-h7x9))
* Reject OAuth logins with an empty `state` parameter ([GHSA-3349-j265-r4mf](https://github.com/holoviz/panel/security/advisories/GHSA-3349-j265-r4mf))
* Confine `FileSelector` to its `root_directory` ([GHSA-44cr-qc94-4g5q](https://github.com/holoviz/panel/security/advisories/GHSA-44cr-qc94-4g5q))
* Stop `pn.state.location.sync` from loading server files named in the URL into DataFrame and Array parameters ([GHSA-f4hp-c7jm-p858](https://github.com/holoviz/panel/security/advisories/GHSA-f4hp-c7jm-p858))
* Stop the `is_guest` cookie from replacing the logged-in identity ([GHSA-gfgq-cv3v-p4wc](https://github.com/holoviz/panel/security/advisories/GHSA-gfgq-cv3v-p4wc))
* Bind OAuth tokens in `user_data` to the user they were issued for ([GHSA-8w8m-vpcr-jfr7](https://github.com/holoviz/panel/security/advisories/GHSA-8w8m-vpcr-jfr7))
* Escape the error message shown when a function-served app fails ([GHSA-2qjx-pj4r-pgfg](https://github.com/holoviz/panel/security/advisories/GHSA-2qjx-pj4r-pgfg))
* Require authentication for `/session_info`, bind sessions to the user that created them and stop client-built session tokens from setting a session's headers and cookies ([GHSA-4v47-xr5g-phqc](https://github.com/holoviz/panel/security/advisories/GHSA-4v47-xr5g-phqc))
* Set `SameSite=Lax` and `HttpOnly` on the cookies Panel sets during authentication, and `Secure` over https, and only include cookies and credential-bearing headers in the `autoload.js` session token when the including page is same-origin or allowed by `--allow-websocket-origin` ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* Refuse to mount WSGI apps on a server with authentication enabled, since they bypass Panel's authentication ([#9194](https://github.com/holoviz/panel/pull/9194))
* Stop the bundler from silently retrying failed downloads without TLS certificate verification ([#9176](https://github.com/holoviz/panel/pull/9176))
* Only accept http(s) URLs and local paths in `VTKJS`, and check the `.vtkjs` extension on the URL path instead of the whole string ([#9175](https://github.com/holoviz/panel/pull/9175))
* **Behaviour change:** A preview link opened from outside the Jupyter page, such as a link on another site, a bookmark or a typed URL, now shows a confirmation page before a kernel is started
* **Behaviour change:** Preview paths must point to an existing file under the Jupyter server root; absolute paths and paths outside the root are rejected
* **Behaviour change:** Only Python kernels can be selected with the `kernel` argument
* **Behaviour change:** The WebSocket, static and component routes of the extension require Jupyter authentication
* **Behaviour change:** Remove the unused single-notebook mode of the extension, configured with the `notebook_path` handler argument
* **Behaviour change:** The `is_guest` cookie is now signed and only honoured on paths that allow guest access, and an unsigned one is ignored; check `pn.state.user == 'guest'` instead of reading the cookie
* **Behaviour change:** Error messages in the server error page are rendered as plain text, `ChatFeed` and `ChatStep` show exceptions as plain-text alerts (a `ChatStep` error is added as its own pane instead of being appended to the last message), and `Alert` gains an `escape` option to render its text this way, without Markdown or math rendering
* **Behaviour change:** `Markdown(disable_math=True)` now also stops math from being typeset in the browser
* **Behaviour change:** `/session_info` keys sessions by a digest of the session id and, when authentication is configured, requires it and applies the `--admin-users` and `--admin-password` restrictions
* **Behaviour change:** When authentication is configured, connecting to an existing session as a different user is rejected
* **Behaviour change:** With unsigned session ids, a session created by the WebSocket takes its headers and cookies from the WebSocket request, so behind a load balancer without sticky sessions headers a proxy only adds to the page request are missing; use `--session-ids signed` with a shared `BOKEH_SECRET_KEY` to keep them
* **Behaviour change:** An authenticated app embedded in an iframe on another site no longer receives its cookies, and a page not covered by `--allow-websocket-origin` gets an `autoload.js` token without the user's cookies and headers. `--allow-websocket-origin=*` no longer grants credentials; list the origins or use a pattern such as `*.example.com` ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* **Behaviour change:** With `use_xheaders`, ASGI apps behind a TLS-terminating proxy now honour `X-Forwarded-Proto`, which affects `Secure` cookies and OAuth redirect URIs ([#9197](https://github.com/holoviz/panel/pull/9197))
* **Behaviour change:** `get_server` and `pn.serve` raise a `ValueError` when a WSGI app is mounted and authentication is configured ([#9194](https://github.com/holoviz/panel/pull/9194))
* **Behaviour change:** `panel bundle` fails on certificate errors, for example behind a TLS-inspecting proxy, unless a CA bundle is configured with `REQUESTS_CA_BUNDLE` or `SSL_CERT_FILE` or `PANEL_BUNDLE_INSECURE=1` is set ([#9176](https://github.com/holoviz/panel/pull/9176))
* **Behaviour change:** `VTKJS` rejects strings with a scheme other than http or https, and a local path to a missing file raises `FileNotFoundError` instead of being treated as a URL ([#9175](https://github.com/holoviz/panel/pull/9175))

### ⚡ Performance

* Mount `ReactComponent` roots in batches, so many roots mounting at once, such as `panel-material-ui` buttons in 1000 React Flow node views, finish in 8.0 s instead of 11.1 s ([#9187](https://github.com/holoviz/panel/pull/9187))

### 🐛 Bug Fixes

* Reset `Vega` point selections to an empty list instead of `None` when the spec changes, which raised a `ValueError` whenever a chart with a point selection was updated ([#9191](https://github.com/holoviz/panel/pull/9191))
* Restore the full `Terminal` history when switching back to a terminal in dynamic `Tabs` ([#9124](https://github.com/holoviz/panel/pull/9124))

### 📚 Documentation

* Add tenant and identity guidance to the Azure AD authentication guide ([#9193](https://github.com/holoviz/panel/pull/9193))
* Fix a broken Datashader dashboard link ([#9185](https://github.com/holoviz/panel/pull/9185))

## Version 1.11.1

Panel 1.11.1 is a patch release that restores compatibility with `panel-material-ui` versions older than 0.17, where every session of an app using `pn.ui.Page` raised a `TypeError` as soon as the app became busy. It also fixes images returned from Pyodide and PyScript cells.

Many thanks to @TheoMathurin for reporting the regression, and to the contributors to this release: @philippjfr and @JoeyTan21.

### 🐛 Bug Fixes

* Keep parameters linked to a reference writable after `edit_readonly`, which fixes `TypeError: Read-only parameter 'busy' cannot be modified` raised by `pn.ui.Page` with `panel-material-ui` < 0.17 ([#9170](https://github.com/holoviz/panel/pull/9170))
* Base64 encode the raw bytes returned by `_repr_png_` and `_repr_jpeg_` in `format_mime`, so a Pyodide or PyScript cell ending in a PIL image renders the image ([#9169](https://github.com/holoviz/panel/pull/9169))

## Version 1.11.0

Panel 1.11.0 is a release about speed and about working with any DataFrame library. `Tabulator`, the `DataFrame` widget, `Perspective` and `Vizzu` now accept Polars, PyArrow and any other eager DataFrame supported by Narwhals without converting it to pandas, and pandas is no longer a required dependency of Panel.

Served apps are noticeably faster. Pages load far less JavaScript and CSS (a `FastListTemplate` page drops from 5.8 MB to about 3 MB of resources, or 0.8 MB on the wire now that responses are gzipped) and Panel's static files are cached by the browser. Building a session, constructing components, rendering `panel-material-ui` components, mutating large layouts and processing browser events all cost substantially less, and the browser to Python to browser round trip is roughly half what it was. `Tabulator` now updates the table in the browser incrementally on `stream`, `patch` and selection changes instead of rebuilding it, `pn.cache` hits are more than ten times cheaper, and Documents that are cleaned up without a session no longer leak.

The release also contains a large number of bug fixes, many of them for long-standing issues. It restores live updates from long running synchronous callbacks, fixes races on the document lock in threaded apps, makes notebooks sync every change of a message and stop echoing Python changes back, makes OAuth and login redirects work behind a reverse proxy or with `--prefix`, and contains fixes for `Tabulator`, `Plotly`, `FloatPanel`, `Tabs`, `ReactiveHTML`, the `Param` pane, the classic templates and serving apps with non-ASCII names. It also fixes `pn.serve(threaded=True)` scripts that stopped working in 1.10.0, adds compatibility with Bokeh 3.10.2 and Tornado 6.7 and closes an open redirect in the login flow.

A few changes may affect you after upgrading. `pip install panel` no longer installs pandas; install `panel[recommended]` or pandas itself if your app or the admin dashboard needs it. Frontend changes are now debounced for 20 ms instead of 50 ms, and served responses are gzipped by default (`pn.serve(..., compress=False)` turns this off). The default OAuth redirect URI now includes `--prefix` and, with `--use-xheaders`, follows the `X-Forwarded-Host` and `X-Forwarded-Prefix` headers, so you may have to register the new URI with your provider or pass the old one with `--oauth-redirect-uri`. With `resources='server'`, a lazily loaded file that fails to load from Panel's `static/extensions/` routes is now retried from the CDN. Hierarchical `Tabulator` group rows for index levels without an entry in `aggregators` are now left blank instead of showing a sum; pass `aggregators` explicitly (e.g. `aggregators={'col': 'sum'}`) to keep the sums. `ReactiveHTML` children declared as `'literal'` in `_child_config` are now rendered as (sanitized) HTML markup, where previously only their text content was shown. `pn.serve(..., start=False)` and `get_server(start=False)` no longer install Panel's SIGINT handler. Smaller changes are marked as behaviour changes in the entries below.

Many thanks to @fizzbeom and @morgan-coded for responsibly reporting the security issues fixed in this release, and to the contributors to this release: @philippjfr, @hoxbro, @maximlt, @aarab-malik, @AaryanRS, @benjibunbun, @Cherith1222, @chiruu12, @Jojoussef, @SAMARTHJAISWAL, @Web4everyone32, @YashAnand69, @Adithya6721, @Adititodekar, @ahuang11, @Alpenj, @compiler-segfault, @danishkumar26, @JoeyTan21, @Kkkakania, @MarcSkovMadsen, @mmporong, @mvanhorn, @nightcityblade, @nojaf, @prabhushreyas, @ryandesign, @SuMayaBee, @sushan5140 and @tmichela.

### 🚀 Features

* Accept Polars, PyArrow and any other eager DataFrame supported by Narwhals in `Tabulator`, the `DataFrame` widget, `Perspective` and `Vizzu` without converting it to pandas. Filtering, sorting, remote pagination, selection, edits, `stream()` and `patch()` all work on these frames, with rows addressed by position since they have no index, and PyArrow tables keep `large_string` and other large column types when they are edited, patched or streamed into ([#8841](https://github.com/holoviz/panel/pull/8841), [#9086](https://github.com/holoviz/panel/pull/9086))

### ✨ Enhancements

* Accept positional arguments to the cached function in `pn.state.as_cached` ([#9123](https://github.com/holoviz/panel/pull/9123))
* Show a default `Filter by <column>...` placeholder in `Tabulator` header filters ([#8452](https://github.com/holoviz/panel/pull/8452))
* Add a `widget_placeholder` parameter to `ChatInterface` that sets, and later updates, the placeholder of its default input widget ([#9040](https://github.com/holoviz/panel/pull/9040))
* Add `max_completions` to `AutocompleteInput` to limit the number of suggestions shown ([#9031](https://github.com/holoviz/panel/pull/9031))
* Let `save` export PNGs with Bokeh's Playwright backend, selected with the new `backend` argument (e.g. `.save('x.png', backend='playwright')`) or `BOKEH_EXPORT_BACKEND`, and apply Panel's page template and idle wait to screenshots again on Bokeh 3.10 ([#8918](https://github.com/holoviz/panel/pull/8918))
* Add a `compress` option to `pn.serve` and `get_server` (default `True`) to turn off response compression, for example behind a proxy that already compresses ([#9058](https://github.com/holoviz/panel/pull/9058))
* Let `--oauth-guest-endpoints` entries ending in `/*` or `/` cover the paths below them, so e.g. a branded login page can load its logo from `--static-dirs`; plain entries now match the path without the query string but still do not cover sub-paths ([#9033](https://github.com/holoviz/panel/pull/9033))
* Log a one-time warning per app when the Bokeh session token approaches the 8 KB request header limit of common proxies, which otherwise fails with an unexplained "Could not open websocket" ([#8638](https://github.com/holoviz/panel/pull/8638))
* Load the `TextEditor` (Quill) resources from the CDN configured with `PANEL_NPM_CDN` instead of always from jsDelivr ([#7826](https://github.com/holoviz/panel/pull/7826))
* Add `keyboard_accessible` and `soft_wrap` parameters to `CodeEditor`, so keyboard users can move focus out of the editor and long lines can wrap ([#9120](https://github.com/holoviz/panel/pull/9120))
* Add a `markers` parameter to `CodeEditor` to highlight lines, and style its read-only tooltip ([#9139](https://github.com/holoviz/panel/pull/9139))

### ⚡ Performance

This release removes much of the fixed cost of serving a Panel app, from the bytes a page loads to the work done per session, per component and per event. The numbers below are the ones measured in each pull request.

* Load fewer resources per page and serve them compressed and cached. MathJax is only loaded on pages that contain math, template resources are no longer loaded twice, responses are gzipped, static files are compressed once and versioned resources get long-lived cache headers. A `FastListTemplate` page went from 5831 KB to 3143 KB of local resources, 830 KB on the wire ([#9058](https://github.com/holoviz/panel/pull/9058))
* Cache the per-request resource bookkeeping, apply a template's design once and stop streaming log records into the admin dashboard when nobody is looking; generating the page for a 200-widget app went from 16.1 ms to 1.3 ms ([#9068](https://github.com/holoviz/panel/pull/9068))
* Speed up Bokeh model creation in `server_doc`; a `Column` of 200 widgets went from 173 ms to 104 ms ([#9064](https://github.com/holoviz/panel/pull/9064))
* Cut the cost of constructing Panel components and of `pn.panel` dispatch; a `Column` of 20 sliders is 47% cheaper to create and `pn.panel('text')` 42% cheaper ([#9069](https://github.com/holoviz/panel/pull/9069))
* Make `JSComponent` and `ReactComponent`, and with them every `panel-material-ui` component, cheap to render and update; `server_doc` of a `ui.Column` of 200 widgets went from 534 ms to 335 ms and appending to a `ui.Column(2000)` from 167 ms to 13.7 ms ([#9067](https://github.com/holoviz/panel/pull/9067), [#9099](https://github.com/holoviz/panel/pull/9099))
* Further reduce the cost of creating `ReactiveESM` models, such as those of `panel-material-ui` components, by dropping default-valued properties when constructing the model and its DataModel, narrowing the reference scan of DataModel properties, registering event callbacks without a per-callback signature inspection and reusing the Document's shared stylesheets instead of building a throwaway per component; `server_doc` of a `ui.Column` of 200 components went from 124 ms to 86 ms with an unchanged serialized Document ([#9095](https://github.com/holoviz/panel/pull/9095))
* Send a compiled inline ESM bundle once per document instead of once per component, so ten `panel-material-ui` buttons in a notebook or exported HTML file go from 15 MB to 1.7 MB ([#9104](https://github.com/holoviz/panel/pull/9104))
* Make mutations of large layouts cheap; appending to a `Column` with 2000 children went from 89.1 ms to 10.9 ms ([#9057](https://github.com/holoviz/panel/pull/9057))
* Share the loading indicator CSS across all models on a Document instead of sending a copy per model, shrinking the initial document of a `Column` of 200 widgets from 126.7 KB to 74.5 KB (-41%) ([#9056](https://github.com/holoviz/panel/pull/9056))
* **Behaviour change:** Cut the per-event overhead in the server and notebook update paths and lower the default debounce of frontend changes from 50 ms to 20 ms; the browser to Python to browser round trip on the benchmark app dropped from a median of ~64 ms to ~34 ms. `pn.reactive.Syncable._debounce` can still be raised globally or per component ([#9066](https://github.com/holoviz/panel/pull/9066))
* Batch model updates scheduled from worker threads into one message and combine held events in linear time; a 1 ms periodic callback with `PANEL_NUM_THREADS=4` went from 299–390 to 603–682 ticks/s, and setting `TextInput.value` sends one message instead of two ([#9070](https://github.com/holoviz/panel/pull/9070))
* Process events that arrive while changes are still pending on a worker thread with the document lock, so a synchronous callback no longer blocks the event loop and its updates reach the browser while it runs ([#9075](https://github.com/holoviz/panel/pull/9075))
* Avoid redundant work on `Vega`, `HTML`, `Markdown` and `Plotly` pane updates: Vega data updates no longer re-embed the chart (mean latency 46.5 ms -> 22 ms), streaming 200 chunks containing math into `Markdown` went from 3665 ms to 465 ms of JS time, and a Plotly layout change made in the browser from 269 ms to 6 ms ([#9061](https://github.com/holoviz/panel/pull/9061))
* Update `Tabulator` incrementally in the browser on `stream`, `patch` and selection instead of rebuilding the table; a one-cell `patch` on 10k rows went from 15.3 ms to 0.4 ms of JS handler time ([#9065](https://github.com/holoviz/panel/pull/9065))
* Cut the Python-side cost of `Tabulator` updates on large tables; on 200k rows a remote pagination page change went from 13.9 ms to 1.2 ms and a one-cell `patch()` with a sorter active from 27.6 ms and a 6.3 MB message to 2.1 ms and a 1 KB message. Also fixes `patch()` with remote pagination ([#9071](https://github.com/holoviz/panel/pull/9071))
* Stop rebuilding every `Tabulator` column on each edit when column names are not strings (e.g. years after a pivot), which also closed the editor when tabbing to the next cell ([#9054](https://github.com/holoviz/panel/pull/9054))
* **Behaviour change:** Reduce `pn.cache` per-call overhead (a hit on `f(1)` went from 22.5 µs to 1.4 µs), give decorations with different settings separate caches and let an exact type in `hash_funcs` take precedence over the defaults. Hashes of flat containers change, so existing `to_disk=True` caches are recomputed once ([#9063](https://github.com/holoviz/panel/pull/9063))
* Release Documents cleaned up without a session (liveness checks, warm-up, the ASGI server) and cut references from models to their Document when it is destroyed, so they no longer stay alive forever ([#9059](https://github.com/holoviz/panel/pull/9059))
* Only unlock the parameters that are actually readonly or constant when syncing a widget value, instead of toggling every parameter of the widget; setting a value from Python is 2.9× faster for a classic `IntSlider` and 1.7× for `pn.ui.IntSlider`, and a value change from the browser about 1.9× faster. Also stops a constant parameter from staying writable on an instance after it was set inside `edit_readonly` ([#9158](https://github.com/holoviz/panel/pull/9158))
* Read the sizing properties of a layout's children without Bokeh's theme lookup, making the sizing inference on each layout change about 2.7× cheaper ([#9160](https://github.com/holoviz/panel/pull/9160))
* Skip the full-tree preprocessing walks on layout changes that do not add the components they handle (HoloViews, ECharts, param methods); appending to a `Column` of 500 items is 13 to 14% faster ([#9162](https://github.com/holoviz/panel/pull/9162))

### 🔒 Security

* Reject `next_url` values such as `///evil.com` or ones containing control characters, which browsers resolve to another site, in the basic auth and OAuth login redirects ([#8938](https://github.com/holoviz/panel/pull/8938))
* Stop importing the module named in `/components/` resource URLs, which let any client, including when authentication is enabled, make the server import installed modules and shut it down with a single request ([GHSA-wfhv-r23p-8x9w](https://github.com/holoviz/panel/security/advisories/GHSA-wfhv-r23p-8x9w))
* Apply `authorize_callback` to `autoload.js` and websocket connections, which previously let a logged-in user open a session of an app they were denied access to ([GHSA-9cgh-cwhr-4rhg](https://github.com/holoviz/panel/security/advisories/GHSA-9cgh-cwhr-4rhg), [#9152](https://github.com/holoviz/panel/pull/9152))
* Stop `FileSelector` from navigating into sibling directories whose name starts with the name of `root_directory`, such as `/app/data2` for a root of `/app/data` ([#9149](https://github.com/holoviz/panel/pull/9149))

### 🐛 Bug Fixes

* Send updates made inside a long running synchronous callback to the browser while it runs instead of only once it returns, so e.g. a loading spinner toggled in the callback shows again, on Tornado as well as the ASGI servers ([#8937](https://github.com/holoviz/panel/pull/8937), [#9082](https://github.com/holoviz/panel/pull/9082))
* Only treat the document lock as held by the thread that acquired it, fixing `RuntimeError: _pending_writes should be non-None` and concurrent document writes in threaded apps (`--num-threads`), including on free-threaded Python 3.14, and only let the lock owner write updates directly from a worker thread ([#9008](https://github.com/holoviz/panel/pull/9008), [#9009](https://github.com/holoviz/panel/pull/9009), [#9024](https://github.com/holoviz/panel/pull/9024))
* Keep a script that ends right after `pn.serve(..., threaded=True)` serving, which since 1.10.0 answered every request with a 500 error ([#9073](https://github.com/holoviz/panel/pull/9073))
* Fix several timing issues: Plotly clicks and hovers right after render being dropped, quick `Tabs` switches leaving broken views, timers scheduled from worker threads firing late, a `Tabulator` scroll right after render being reset, `PeriodicCallback.start()` busy looping, and threaded servers leaking sockets on Windows ([#8869](https://github.com/holoviz/panel/pull/8869))
* Sync every property change of a message sent from the browser in notebooks, where only the first one reached Python, so e.g. `pn.state.browser_info` and `FileInput` `filename` and `mime_type` are populated ([#9045](https://github.com/holoviz/panel/pull/9045))
* Stop notebooks from echoing changes made in Python back to Python, which caused `BokehUserWarning: reference already known` warnings ([#9055](https://github.com/holoviz/panel/pull/9055))
* Stop sending a change made in the browser back to that browser when it arrives while the Document is held, e.g. by a callback running on a worker thread, which on high-latency deployments reset text inputs to stale text and lost the characters typed since ([#9101](https://github.com/holoviz/panel/pull/9101))
* Write changes from unlocked callbacks, such as an async task streaming into a chat message, after the changes of a callback holding the document lock when they refer to models that callback has not sent yet, instead of writing them first so the browser dropped them with `reference ... isn't known`; unrelated changes are still written immediately ([#9105](https://github.com/holoviz/panel/pull/9105), [#9107](https://github.com/holoviz/panel/pull/9107))
* Write the changes of a locked callback that are handed to Bokeh, e.g. when a `hold()` block exits while the socket is busy, as one message instead of one per change, so the browser no longer renders them in steps ([#9106](https://github.com/holoviz/panel/pull/9106))
* Keep every view of a notebook output responsive when the output is shown more than once, e.g. with JupyterLab's "Create New View for Cell Output" ([#9062](https://github.com/holoviz/panel/pull/9062))
* Fix `MultipleInstanceError` from `Kernel.instance()` (e.g. in ipyleaflet) after loading the `ipywidgets` extension, while still resolving the per-session kernel when serving ipywidgets from a notebook or the Jupyter preview, and render the first ipywidget of a served app reliably ([#8949](https://github.com/holoviz/panel/pull/8949), [#9025](https://github.com/holoviz/panel/pull/9025), [#9074](https://github.com/holoviz/panel/pull/9074))
* **Behaviour change:** Make OAuth and login redirects work behind a reverse proxy or with `--prefix` without `--oauth-redirect-uri`, honouring `X-Forwarded-Host` and `X-Forwarded-Prefix` with `--use-xheaders`. The default OAuth redirect URI now includes `--prefix` and follows those headers, so re-register it with your provider or pass `--oauth-redirect-uri` ([#9072](https://github.com/holoviz/panel/pull/9072), building on [#8211](https://github.com/holoviz/panel/pull/8211) by @TheoMathurin)
* **Behaviour change:** Leave hierarchical `Tabulator` group rows blank for index levels without an aggregator instead of summing every column (and concatenating strings). Pass `aggregators` explicitly, e.g. `aggregators={'grp': 'sum'}`, to keep the previous sums ([#9004](https://github.com/holoviz/panel/pull/9004), [#9011](https://github.com/holoviz/panel/pull/9011))
* Fix `Tabulator.stream` on a table whose index is a `DatetimeIndex` or another non-numeric index, preserving the streamed index labels so repeated streams and subsequent patches work ([#8858](https://github.com/holoviz/panel/pull/8858), [#9023](https://github.com/holoviz/panel/pull/9023))
* Convert `datetime`, `pd.Timestamp` and `np.datetime64` values in `Tabulator.patch`, which previously raised or wrote the wrong value ([#9000](https://github.com/holoviz/panel/pull/9000))
* Support clearing a cell in a nullable integer (`Int64`) `Tabulator` column, which now stores `<NA>` and keeps the dtype ([#8994](https://github.com/holoviz/panel/pull/8994))
* Re-fit `Tabulator` columns with a `fit_data` layout after a cell edit or a new `value`, so longer content no longer clips; columns the user resized keep their width ([#8968](https://github.com/holoviz/panel/pull/8968))
* Let a `Tabulator` date header filter with `func='like'` match the timestamp text instead of raising, with remote pagination and in `current_view` ([#8857](https://github.com/holoviz/panel/pull/8857))
* Apply `Tabulator.style` cell styles to the right column when `groups` are set ([#8966](https://github.com/holoviz/panel/pull/8966))
* **Behaviour change:** Ignore the `width` that a pandas `Styler` (e.g. `Styler.bar`) sets on `Tabulator` cells, which made the column wider than its header; use `Tabulator.widths` to size columns ([#8988](https://github.com/holoviz/panel/pull/8988))
* Stop highlighting rows on hover when `Tabulator` has `selectable=False` ([#8955](https://github.com/holoviz/panel/pull/8955))
* Support `Tabulator.jscallback(selection=...)` and raise a clear error when a `jscallback` targets a parameter that only exists in Python ([#8953](https://github.com/holoviz/panel/pull/8953))
* Stop a `Tabulator` in an inactive tab from keeping the browser's main thread busy ([#8936](https://github.com/holoviz/panel/pull/8936))
* Fix `Perspective.stream()` duplicating rows in the browser, make dict patches to `Perspective` update `.object`, and stop truncating edited Polars string values ([#8841](https://github.com/holoviz/panel/pull/8841))
* Keep datetime axes of a `Plotly` pane as dates after `update_traces` or `batch_update` ([#8952](https://github.com/holoviz/panel/pull/8952))
* Fix the serialization error that dropped `Plotly` updates made inside `fig.batch_update()` ([#8943](https://github.com/holoviz/panel/pull/8943))
* Include multicategory `x` values and heatmap and image `pointNumber`/`pointIndex` in `Plotly` click, hover and selection data ([#8954](https://github.com/holoviz/panel/pull/8954))
* Play animated `Plotly` figures by keeping their frames, also when the figure is given as a dict ([#9043](https://github.com/holoviz/panel/pull/9043))
* **Behaviour change:** Render `Matplotlib` PNGs at twice the `dpi` when `high_dpi=True` (the default), as before Panel 1.0, so they are sharp on high-DPI screens at the same displayed size; PNGs are about 2-3x larger and `high_dpi=False` restores the previous output ([#9047](https://github.com/holoviz/panel/pull/9047))
* Render Matplotlib plots in a `HoloViews` pane, e.g. of a `HoloMap` or `DynamicMap`, at the DPI of the HoloViews renderer, so they are no longer twice the size of the same plot rendered by HoloViews directly ([#9049](https://github.com/holoviz/panel/pull/9049))
* **Behaviour change:** Apply the `theme` of a `Bokeh` pane in served apps, notebooks and saved files by setting it on the document, as `HoloViews.theme` does, so it now applies to the whole document ([#8996](https://github.com/holoviz/panel/pull/8996))
* Style `Segment` glyphs, such as box plot whiskers, in the dark Bokeh themes so they are visible ([#8980](https://github.com/holoviz/panel/pull/8980))
* Load the full KaTeX stylesheet and bundle its fonts for the `LaTeX` pane, so constructs such as `\hline` render correctly ([#8965](https://github.com/holoviz/panel/pull/8965))
* Stop the `Markdown` pane from parsing `*` inside `$$...$$` math as emphasis, including while streaming ([#8970](https://github.com/holoviz/panel/pull/8970), [#9014](https://github.com/holoviz/panel/pull/9014))
* Stop an `HTML` or `Markdown` pane from throwing when its visibility changes before it is rendered, e.g. inside a collapsed `panel-material-ui` `Card` ([#9051](https://github.com/holoviz/panel/pull/9051))
* Support Altair's `vegafusion` data transformer in the `Vega` pane ([#8939](https://github.com/holoviz/panel/pull/8939))
* Render local PDF data in the `PDF` pane with `embed=False` in Chromium ([#8995](https://github.com/holoviz/panel/pull/8995))
* Keep the per-row structure of nested columns, such as `PathLayer` paths, in `DeckGL` data ([#8982](https://github.com/holoviz/panel/pull/8982))
* Generate Material UI widgets in `pn.ui.HoloViews`, and design-specific widgets in `pn.pane.HoloViews`, as intended ([#8976](https://github.com/holoviz/panel/pull/8976))
* Keep one `HoloViews` slider option per `HoloMap` key when formatted labels collide, so every frame can be selected ([#8984](https://github.com/holoviz/panel/pull/8984))
* Accept `pn.ui` layouts for `HoloViews.widget_layout` and `ChatReactionIcons.default_layout` ([#8932](https://github.com/holoviz/panel/pull/8932))
* Allow non-string values in `AutocompleteInput` with `restrict=False` ([#8909](https://github.com/holoviz/panel/pull/8909))
* Allow setting the `value` of `TextInput`, `TextAreaInput` and `PasswordInput` to `None` ([#8917](https://github.com/holoviz/panel/pull/8917))
* Show the default colour (`#000000`) when the `value` of a `ColorPicker` is set to `None`, instead of raising a validation error ([#9098](https://github.com/holoviz/panel/pull/9098))
* Allow `fixed_start` or `fixed_end` to be `None` on editable sliders, e.g. when generated by `pn.Param` for a parameter with one open bound, instead of raising a `TypeError` ([#9103](https://github.com/holoviz/panel/pull/9103))
* Select the right option in a `Select` with `groups` when the same label appears in several groups ([#8956](https://github.com/holoviz/panel/pull/8956))
* Select the right option when a `Select` synced to the URL has numeric-looking options such as `'02'` ([#8960](https://github.com/holoviz/panel/pull/8960))
* Fix validation of `DatetimeInput` when only `start` or `end` is set ([#8910](https://github.com/holoviz/panel/pull/8910))
* Show a rounded value (e.g. `0.1` instead of `0.10000000001`) in the `EditableFloatSlider` textbox when no `format` is given, and apply later `format` and `step` changes to it ([#8990](https://github.com/holoviz/panel/pull/8990))
* **Behaviour change:** Round `interact` slider defaults that fall between steps to the nearest step instead of flooring them, so `(0, 4, 0.5, 1.3)` now starts at `1.5` ([#8947](https://github.com/holoviz/panel/pull/8947), [#9013](https://github.com/holoviz/panel/pull/9013))
* Render a `None` value in `LinearGauge` like `nan` instead of raising a `TypeError` ([#9039](https://github.com/holoviz/panel/pull/9039))
* Size the animated stripes of an active `Progress` bar to its height ([#8981](https://github.com/holoviz/panel/pull/8981))
* Respect `max_width` and `max_height` when sizing the `Dial` ([#8958](https://github.com/holoviz/panel/pull/8958))
* Accept any `os.PathLike`, such as an `os.DirEntry` from `os.scandir`, as the `file` of a `FileDownload` ([#9090](https://github.com/holoviz/panel/pull/9090))
* Render bounded `param.DateRange` and `param.CalendarDateRange` parameters without a default in `Param` instead of failing to load the page ([#8859](https://github.com/holoviz/panel/pull/8859))
* Use an input widget for bounded `param.Number` and `param.Integer` parameters whose value is `None`, which previously failed to render ([#8983](https://github.com/holoviz/panel/pull/8983))
* Fix updating the `objects` of a `param.Selector` holding `Parameterized` instances in `Param` ([#8985](https://github.com/holoviz/panel/pull/8985))
* **Behaviour change:** `Widget.from_param` no longer wraps selectors of `Parameterized` objects in a `Row` with an expand toggle; pass `expand_button=True` to opt back in ([#8991](https://github.com/holoviz/panel/pull/8991))
* Hide a single unpacked `Param` widget when its parameter's `precedence` drops below the display threshold ([#8992](https://github.com/holoviz/panel/pull/8992))
* Update the tab title when a `Tabs` entry is renamed but keeps the same pane ([#8944](https://github.com/holoviz/panel/pull/8944))
* Support param references for `objects` in `Tabs`, `Accordion` and `FloatPanel` ([#8997](https://github.com/holoviz/panel/pull/8997))
* Retain parameters such as `closable` and `tabs_location` when cloning `Tabs` and `Accordion`, clamping `active` to the new objects ([#8999](https://github.com/holoviz/panel/pull/8999), [#9012](https://github.com/holoviz/panel/pull/9012))
* Fix `clone` for components whose read-only parameters were edited with `param.edit_constant` ([#8948](https://github.com/holoviz/panel/pull/8948))
* Size a `FloatPanel` with `contained=False` to its content, while respecting a height set through `config={'panelSize': ...}` ([#8987](https://github.com/holoviz/panel/pull/8987), [#9015](https://github.com/holoviz/panel/pull/9015))
* Make `FloatPanel` children with stretching sizing modes fill the panel height ([#9001](https://github.com/holoviz/panel/pull/9001))
* Let a `pn.ui.Modal` grow to fit wide content and apply an explicit `width` to the dialog ([#9030](https://github.com/holoviz/panel/pull/9030))
* Let `VSpacer` fill the sidebar height in the Fast, Vanilla, React and Bootstrap templates ([#8971](https://github.com/holoviz/panel/pull/8971))
* Paint plots placed in the modal of the Fast templates in Chromium ([#8972](https://github.com/holoviz/panel/pull/8972))
* Size `scale_both` and `scale_height` content, such as responsive HoloViews plots with an `aspect`, in the Fast template ([#8993](https://github.com/holoviz/panel/pull/8993))
* Use the accent colour for the active Bokeh toolbar tool in the Fast templates ([#9002](https://github.com/holoviz/panel/pull/9002))
* Show the slides when `SlidesTemplate` has `main_max_width` set ([#8978](https://github.com/holoviz/panel/pull/8978))
* Show the configured disconnect and ready notifications for templates built outside a session, e.g. before `template.show()` ([#8942](https://github.com/holoviz/panel/pull/8942))
* **Behaviour change:** Fix `ReactiveHTML` components with `'literal'` children failing to render the page, and render literal children as (sanitized) HTML markup rather than only their text content ([#8989](https://github.com/holoviz/panel/pull/8989))
* Detect `++` and `--` assignments to `data.*` in `ReactiveHTML` scripts and no longer mistake comparisons for assignments ([#8998](https://github.com/holoviz/panel/pull/8998))
* Report the correct `event.node` for `ReactiveHTML` callbacks shared between several nodes ([#8962](https://github.com/holoviz/panel/pull/8962))
* Stop a child from disappearing from `pn.ui` layouts when children are swapped in `ReactComponent` ([#8935](https://github.com/holoviz/panel/pull/8935))
* **Behaviour change:** Stop `model.useState` in `ReactComponent` from writing a stale value back over a newer model change, which could e.g. leave a widget stuck loading after `loading = True` followed by `loading = False`. `setValue` now writes to the model synchronously, so a value set through it reaches the server before a `send_msg` sent in the same handler ([#9100](https://github.com/holoviz/panel/pull/9100))
* Set up `jslink` and `jscallback` links on children added to a `JSComponent` or `ReactComponent` layout, e.g. with `pn.ui.Column.extend` ([#9028](https://github.com/holoviz/panel/pull/9028))
* Fix `JSComponent` and `ReactComponent` views that are re-rendered or removed before they mount, which could abort the layout of the whole page (e.g. with `Cannot read properties of undefined (reading 'top_panel')` for a Bokeh figure) or leave every component rendered afterwards blank ([#9081](https://github.com/holoviz/panel/pull/9081))
* Warn instead of raising when `.controls()` cannot link a parameter to a missing model property ([#8979](https://github.com/holoviz/panel/pull/8979))
* **Behaviour change:** Keep the loading indicator of an async `ParamFunction` or `ParamMethod` on until the function completes ([#8946](https://github.com/holoviz/panel/pull/8946))
* **Behaviour change:** Only inherit `Pipeline` stage values from stages on the current route, so values from abandoned branches no longer leak into a stage ([#8986](https://github.com/holoviz/panel/pull/8986))
* Serve applications whose name or route contains non-ASCII characters, and show their decoded names on the index page ([#8950](https://github.com/holoviz/panel/pull/8950), [#9017](https://github.com/holoviz/panel/pull/9017))
* Honor `pn.config.admin_endpoint` and `PANEL_ADMIN_ENDPOINT` ([#8945](https://github.com/holoviz/panel/pull/8945))
* Open a single browser tab when serving with `num_procs > 1` and `show=True` ([#8963](https://github.com/holoviz/panel/pull/8963))
* Mount WSGI apps such as Flask at their route and `prefix` so their routes resolve ([#8967](https://github.com/holoviz/panel/pull/8967))
* Change the ETag of a file served with `--static-dirs` when the file is rewritten, so browsers no longer keep a stale copy until a hard reload ([#8961](https://github.com/holoviz/panel/pull/8961))
* Read and write user files such as `--setup` scripts, auth templates, `panel convert` output and `panel compile` projects as UTF-8, fixing non-ASCII text on Windows ([#9036](https://github.com/holoviz/panel/pull/9036))
* **Behaviour change:** Only install Panel's SIGINT handler in `get_server` and `pn.serve` when `start=True`; applications that start the event loop themselves should handle SIGINT ([#9003](https://github.com/holoviz/panel/pull/9003))
* Reload the page when `pn.state.location.reload = True` is set while building the app, and no longer reload when it is set to `False` ([#8964](https://github.com/holoviz/panel/pull/8964))
* Give `pn.state.session_info` watchers distinct old and new values and make concurrent updates safe ([#8957](https://github.com/holoviz/panel/pull/8957), [#9016](https://github.com/holoviz/panel/pull/9016))
* Run `Terminal` subprocesses with `exec` so the server's exit handlers no longer run in the forked child ([#8940](https://github.com/holoviz/panel/pull/8940))
* Inline component stylesheets, e.g. for `Tabulator`, when saving with `resources='inline'` ([#8969](https://github.com/holoviz/panel/pull/8969))
* **Behaviour change:** Load lazily loaded component resources on hosts that rewrite or do not serve Panel's `static/extensions/` routes, such as Shiny. A library the host already loaded under a rewritten URL is recognised instead of fetched again, a failed resource request is retried once from the CDN instead of hanging, and ESM components always carry the es-module-shims URL. With `resources='server'`, a page now makes a request to the configured CDN when a `static/extensions/` request fails; a working server never does, and an air-gapped one sees that request fail as well ([#9020](https://github.com/holoviz/panel/pull/9020))
* Only merge embedded widgets that share a label when their type and options also match ([#8974](https://github.com/holoviz/panel/pull/8974))
* Fix `pn.cache` returning the result for a different float with the same hash, such as `-1.0` for `-2.0` ([#8922](https://github.com/holoviz/panel/pull/8922))
* Avoid a `RecursionError` when passing self-referential containers to a `pn.cache` function ([#8923](https://github.com/holoviz/panel/pull/8923))
* Fix typos in `panel compile` messages ([#8880](https://github.com/holoviz/panel/pull/8880))
* Drop held changes to models the client has not been sent yet, which made the browser reject the whole patch with `reference ... isn't known` ([#8906](https://github.com/holoviz/panel/pull/8906), [#9155](https://github.com/holoviz/panel/pull/9155))
* Resize the container of ESM components, including the `panel-material-ui` ones, when their size changes after they rendered ([#9108](https://github.com/holoviz/panel/pull/9108))
* Resolve relative stylesheet urls against the route a session is on, so apps on nested routes load all their stylesheets ([#9109](https://github.com/holoviz/panel/pull/9109))
* Fix serving a Bokeh figure under a global template, which failed with `unexpected attribute 'design' to figure` ([#9110](https://github.com/holoviz/panel/pull/9110))
* Stream into a paginated `Tabulator` without "Scroll Error - Row not visible" errors or stale pages ([#9111](https://github.com/holoviz/panel/pull/9111))
* Stop a `hold()` running on the event loop from leaving the Document in `collect` mode when a callback on a worker thread released the same hold ([#9117](https://github.com/holoviz/panel/pull/9117))
* Stop a `hold()` released before the session loaded from writing the held Python changes back into their parameters ([#9126](https://github.com/holoviz/panel/pull/9126))
* Render Bokeh figures with a `SizeBar` annotation inside React based layouts such as the `panel-material-ui` ones ([#9119](https://github.com/holoviz/panel/pull/9119))
* Keep apps converted with `panel convert` working when the CDN does not have the wheel of the locally installed Bokeh version ([#9121](https://github.com/holoviz/panel/pull/9121))
* Keep the basemap of a `DeckGL` pane with a Carto `mapStyle` aligned with the deck.gl layers when the pane is created and when its `initialViewState` changes ([#9122](https://github.com/holoviz/panel/pull/9122), [#9129](https://github.com/holoviz/panel/pull/9129))
* Fix a race in `CodeEditor` with `on_keyup=True` where a stale `value_input` could overwrite a newer one ([#9127](https://github.com/holoviz/panel/pull/9127))
* Fire `Tabulator.on_edit` callbacks when the edit event arrives after the data patch ([#9128](https://github.com/holoviz/panel/pull/9128))
* Allow creating a `DatetimeRangeInput` without a `value` and without both `start` and `end` ([#9132](https://github.com/holoviz/panel/pull/9132))
* Keep an explicitly set `min_width` or `min_height` on a layout instead of replacing it with one inferred from its children ([#9133](https://github.com/holoviz/panel/pull/9133))
* Hash `datetime.time` and `datetime.timedelta` arguments by value in `pn.cache`, which could return the result for a different argument ([#9137](https://github.com/holoviz/panel/pull/9137))
* Resize a container-sized `Vega` chart whenever its container changes size ([#9138](https://github.com/holoviz/panel/pull/9138))
* Keep other query parameters unchanged when updating the URL query, so e.g. `02134` no longer becomes `2134` ([#9141](https://github.com/holoviz/panel/pull/9141))
* Select the matching option when a `Select` is created with a `None` value ([#9143](https://github.com/holoviz/panel/pull/9143))
* Keep tuple values when editing the value input generated for a range parameter, e.g. by `RangeSlider.controls(jslink=True)`, which raised a `ValueError` ([#9135](https://github.com/holoviz/panel/pull/9135))
* Apply changes that reach a view before it has rendered, e.g. the child of a React component that is not mounted, instead of aborting the rest of the patch, and apply Plotly relayouts and restyles sent before the plot rendered once it does ([#9154](https://github.com/holoviz/panel/pull/9154), [#9156](https://github.com/holoviz/panel/pull/9156))
* Allow defining a custom component with a pandas `param.DataFrame` default without polars installed ([#9157](https://github.com/holoviz/panel/pull/9157))
* Apply `disabled_options` to options inside groups of a `Select` ([#9165](https://github.com/holoviz/panel/pull/9165))

### ⚙️ Compatibility

* **Behaviour change:** `pn.state.as_cached` now requires `ttl` to be passed by keyword ([#9123](https://github.com/holoviz/panel/pull/9123))
* **Behaviour change:** pandas is no longer a required dependency and moves to the `recommended` extra, as announced in the 1.9.0 release notes. `Tabulator`, the `DataFrame` widget, `Perspective`, `Vizzu` and `ChatMessage` work without it; the admin dashboard still requires pandas and raises a clear error without it ([#8841](https://github.com/holoviz/panel/pull/8841))
* Add compatibility with Bokeh 3.10.2, which clamps slider values to their range; editable sliders now widen their range in Python, and changing `fixed_start` or `fixed_end` clamps the value into the new bounds ([#8927](https://github.com/holoviz/panel/pull/8927))
* Stop passing the `HTTPServerRequest` arguments that Tornado 6.7 removed ([#9046](https://github.com/holoviz/panel/pull/9046))
* Bump `dompurify` to 3.4.17 ([#8908](https://github.com/holoviz/panel/pull/8908))
* Export the `Fullscreen` wrapper added in `panel-material-ui` 0.17 from `panel.ui` ([#9144](https://github.com/holoviz/panel/pull/9144))

### ⚠️ Deprecations and Removals

* `TerminalSubprocess.run` keyword arguments other than `shell`, `cwd`, `env` and `executable` (e.g. `timeout` or `check`) are now ignored with a deprecation warning and will be removed in Panel 2.0 ([#8940](https://github.com/holoviz/panel/pull/8940))

### 📚 Documentation

* Add a Version 1.11 section to the upgrade guide, including the CDN fallback for server resources, and document the `compress` option of `pn.serve`, `PANEL_ADMIN_ENDPOINT` and the admin dashboard's pandas requirement, PNG export with Playwright, when MathJax is loaded, and that pandas is no longer installed with Panel ([#9078](https://github.com/holoviz/panel/pull/9078), [#9091](https://github.com/holoviz/panel/pull/9091))
* Cover the 1.11 changes in the reference gallery, including Polars and PyArrow data in the `DataFrame` widget, `Perspective` and `Vizzu`, `Tabulator` header filter placeholders, `Matplotlib.high_dpi` and automatic MathJax loading in `Markdown` ([#9079](https://github.com/holoviz/panel/pull/9079))
* Add a how-to guide for serving a REST API next to an app with a `--plugins` module, and record what the deprecated REST providers still do ([#9041](https://github.com/holoviz/panel/pull/9041))
* Add an "Other DataFrame libraries" section with a Polars example to the `Tabulator` reference ([#8841](https://github.com/holoviz/panel/pull/8841))
* Point the "Using Panel with an AI assistant" guide at the `llms.txt` and Markdown URLs that resolve, and remove the leftover reference notebook for the LangChain `PanelCallbackHandler` removed in 1.10, mapping `StreamlitCallbackHandler` to `ChatStep` in the Streamlit chat migration guide instead ([#9080](https://github.com/holoviz/panel/pull/9080))
* Document how to sync a list of `Parameterized` objects with the URL ([#8705](https://github.com/holoviz/panel/pull/8705))
* Document setting a favicon on standalone exports ([#9005](https://github.com/holoviz/panel/pull/9005))
* Add an introductory article and video to the Getting Started resources ([#8785](https://github.com/holoviz/panel/pull/8785))
* Correct the `Tabulator` reference, which stated that hierarchical index levels default to the `sum` aggregator ([#9011](https://github.com/holoviz/panel/pull/9011))
* Restore the Architecture and Styling sections in the Explanation navigation ([#8977](https://github.com/holoviz/panel/pull/8977))
* Remove nonexistent parameters from the `on_msg` and `show_server` docstrings ([#8926](https://github.com/holoviz/panel/pull/8926))
* Show which library version Panel loads in the reference pages of JavaScript-backed panes ([#9134](https://github.com/holoviz/panel/pull/9134))
* Note that templates are trusted code that runs on the server and that values passed with `Template.add_variable` are not escaped ([#9148](https://github.com/holoviz/panel/pull/9148))

## Version 1.10.2

Panel 1.10.2 is a security release that backports the fixes for the nine issues fixed in 1.11.2. It also includes the hardening of credential handling, WSGI mounts, the bundler and `VTKJS` from 1.11.2. We recommend that all users upgrade. If you cannot update right away to 1.9.6, 1.10.2 or 1.11.2 it is advised to disable the Jupyter panel preview extension with `jupyter server extension disable panel.io.jupyter_server_extension`. Many thanks to Claude and Anthropic Research (ANT-2026-KNCF6HP1), Bin Luo (UESTC), @NotAFlightRisk and @gistrec for reporting these issues responsibly, and to our internal security audit for the rest.

### 🔒 Security

* Harden the Jupyter preview server extension (`panel.io.jupyter_server_extension`) against code injection and cross-site requests ([GHSA-4jp4-79rh-q63h](https://github.com/holoviz/panel/security/advisories/GHSA-4jp4-79rh-q63h))
* Escape the `Str` pane's text before rendering it as HTML ([GHSA-fwj9-wv8q-h7x9](https://github.com/holoviz/panel/security/advisories/GHSA-fwj9-wv8q-h7x9))
* Reject OAuth logins with an empty `state` parameter ([GHSA-3349-j265-r4mf](https://github.com/holoviz/panel/security/advisories/GHSA-3349-j265-r4mf))
* Confine `FileSelector` to its `root_directory` ([GHSA-44cr-qc94-4g5q](https://github.com/holoviz/panel/security/advisories/GHSA-44cr-qc94-4g5q))
* Stop `pn.state.location.sync` from loading server files named in the URL into DataFrame and Array parameters ([GHSA-f4hp-c7jm-p858](https://github.com/holoviz/panel/security/advisories/GHSA-f4hp-c7jm-p858))
* Stop the `is_guest` cookie from replacing the logged-in identity ([GHSA-gfgq-cv3v-p4wc](https://github.com/holoviz/panel/security/advisories/GHSA-gfgq-cv3v-p4wc))
* Bind OAuth tokens in `user_data` to the user they were issued for ([GHSA-8w8m-vpcr-jfr7](https://github.com/holoviz/panel/security/advisories/GHSA-8w8m-vpcr-jfr7))
* Escape the error message shown when a function-served app fails ([GHSA-2qjx-pj4r-pgfg](https://github.com/holoviz/panel/security/advisories/GHSA-2qjx-pj4r-pgfg))
* Require authentication for `/session_info`, bind sessions to the user that created them and stop client-built session tokens from setting a session's headers and cookies ([GHSA-4v47-xr5g-phqc](https://github.com/holoviz/panel/security/advisories/GHSA-4v47-xr5g-phqc))
* Set `SameSite=Lax` and `HttpOnly` on the cookies Panel sets during authentication, and `Secure` over https, and only include cookies and credential-bearing headers in the `autoload.js` session token when the including page is same-origin or allowed by `--allow-websocket-origin` ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* Refuse to mount WSGI apps on a server with authentication enabled, since they bypass Panel's authentication ([#9194](https://github.com/holoviz/panel/pull/9194))
* Stop the bundler from silently retrying failed downloads without TLS certificate verification ([#9176](https://github.com/holoviz/panel/pull/9176))
* Only accept http(s) URLs and local paths in `VTKJS`, and check the `.vtkjs` extension on the URL path instead of the whole string ([#9175](https://github.com/holoviz/panel/pull/9175))
* **Behaviour change:** A preview link opened from outside the Jupyter page, such as a link on another site, a bookmark or a typed URL, now shows a confirmation page before a kernel is started
* **Behaviour change:** Preview paths must point to an existing file under the Jupyter server root; absolute paths and paths outside the root are rejected
* **Behaviour change:** Only Python kernels can be selected with the `kernel` argument
* **Behaviour change:** The WebSocket, static and component routes of the extension require Jupyter authentication
* **Behaviour change:** Remove the unused single-notebook mode of the extension, configured with the `notebook_path` handler argument
* **Behaviour change:** The `is_guest` cookie is now signed and only honoured on paths that allow guest access, and an unsigned one is ignored; check `pn.state.user == 'guest'` instead of reading the cookie
* **Behaviour change:** Error messages in the server error page are rendered as plain text, `ChatFeed` and `ChatStep` show exceptions as plain-text alerts (a `ChatStep` error is added as its own pane instead of being appended to the last message), and `Alert` gains an `escape` option to render its text this way, without Markdown or math rendering
* **Behaviour change:** `Markdown(disable_math=True)` now also stops math from being typeset in the browser
* **Behaviour change:** `/session_info` keys sessions by a digest of the session id and, when authentication is configured, requires it and applies the `--admin-users` and `--admin-password` restrictions
* **Behaviour change:** When authentication is configured, connecting to an existing session as a different user is rejected
* **Behaviour change:** With unsigned session ids, a session created by the WebSocket takes its headers and cookies from the WebSocket request, so behind a load balancer without sticky sessions headers a proxy only adds to the page request are missing; use `--session-ids signed` with a shared `BOKEH_SECRET_KEY` to keep them
* **Behaviour change:** An authenticated app embedded in an iframe on another site no longer receives its cookies, and a page not covered by `--allow-websocket-origin` gets an `autoload.js` token without the user's cookies and headers. `--allow-websocket-origin=*` no longer grants credentials; list the origins or use a pattern such as `*.example.com` ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* **Behaviour change:** `get_server` and `pn.serve` raise a `ValueError` when a WSGI app is mounted and authentication is configured ([#9194](https://github.com/holoviz/panel/pull/9194))
* **Behaviour change:** `panel bundle` fails on certificate errors, for example behind a TLS-inspecting proxy, unless a CA bundle is configured with `REQUESTS_CA_BUNDLE` or `SSL_CERT_FILE` or `PANEL_BUNDLE_INSECURE=1` is set ([#9176](https://github.com/holoviz/panel/pull/9176))
* **Behaviour change:** `VTKJS` rejects strings with a scheme other than http or https, and a local path to a missing file raises `FileNotFoundError` instead of being treated as a URL ([#9175](https://github.com/holoviz/panel/pull/9175))

## Version 1.10.1

Panel 1.10.1 is a security release that fixes two vulnerabilities in the Panel server, and we recommend that everyone running `panel serve` or the ASGI server upgrades. Many thanks to @fizzbeom and @morgan-coded for reporting these issues responsibly.

### 🔒 Security

* Stop importing the module named in `/components/` resource URLs, which let any client, including when authentication is enabled, make the server import installed modules and shut it down with a single request ([GHSA-wfhv-r23p-8x9w](https://github.com/holoviz/panel/security/advisories/GHSA-wfhv-r23p-8x9w))
* Apply `authorize_callback` to `autoload.js` and websocket connections, which previously let a logged-in user open a session of an app they were denied access to ([GHSA-9cgh-cwhr-4rhg](https://github.com/holoviz/panel/security/advisories/GHSA-9cgh-cwhr-4rhg))

## Version 1.10.0

Panel 1.10.0 is a major step towards Panel 2.0. The headline is `panel.ui`, a single namespace that combines the Material UI components from `panel-material-ui` with the classic Panel components that have no Material equivalent, together with a `panel migrate` codemod that rewrites existing apps to use it. Panel now also ships its own native ASGI server, replacing `bokeh-fastapi` and `bokeh-django`, so `panel serve --server fastapi|asgi` works out of the box and OAuth behaves identically across transports.

Components no longer have to be declared up front: a component that wraps a JavaScript library now loads its resources on demand the first time it renders, so forgetting `pn.extension('tabulator')` no longer results in a blank component. The server pages (index, login, logout and error pages) and the `/admin` dashboard have been restyled to match `panel-material-ui` and can be branded with the new `pn.config.page_config`, and the admin dashboard can now be secured independently of the apps it monitors.

The release also contains significant performance improvements: rendering of `JSComponent` and `ReactComponent` (and therefore all of `panel-material-ui`) no longer scales quadratically with the number of components, streaming into `Markdown` and `HTML` panes has a roughly constant rendering cost per token so long responses stream at a steady rate, and `Tabulator` no longer pulls in the 500 KB bokeh-tables bundle. It also includes a long list of robustness fixes, including for `Tabulator` edits, busy state tracking, notebook resource loading under RequireJS, caching and periodic callbacks.

This release requires Bokeh 3.10 and drops support for Python 3.10 and 3.11, while adding support for Python 3.15. It also deprecates the REST providers, `pn.state.publish` and `pn.widgets.DataFrame`, and removes the long-deprecated LangChain callback handler.

Many thanks to the contributors to this release: @philippjfr, @hoxbro, @chiruu12, @MohammadHijjawi97, @ebarkhordar, @Kayvan-Zahiri, @ghostiee-11, @Azaya89, @rimsha152007-dotcom, @EltonChang1, @Bortlesboat, @ATL2001, @ZainnQureshii, @vignesh-chaturvedi, @IDavinciCode, @mvanhorn, @SatvikMishra08, @YashAnand69, @Cherith1222, @anshurajbisoyi98-ctrl, @Coderambling, @Jojoussef and @wolfgang-aura.

### 🚀 Features

* Add the `panel.ui` namespace, which exports every Material component from `panel-material-ui` and the classic components without a Material equivalent (e.g. `Tabulator`, `CodeEditor`, `Terminal`), both at the top level (`pn.ui.Button`) and through `widgets`, `layout`, `pane`, `chat`, `indicators`, `template` and `wrappers` submodules. The namespace is loaded lazily so `import panel` stays as light-weight as before, and using it selects the `MaterialUIDesign` for the current session unless a design was chosen explicitly ([#8752](https://github.com/holoviz/panel/pull/8752), [#8877](https://github.com/holoviz/panel/pull/8877))
* Add Material implementations of `Modal`, `WidgetBox` and `Debugger` that retain the classic API ([#8752](https://github.com/holoviz/panel/pull/8752))
* Add `pn.ui.Param`, `pn.ui.HoloViews` and `pn.ui.panel`, which always generate Material UI widgets regardless of the active design, while `pn.Param` and `pn.pane.HoloViews` keep generating widgets for the active design ([#8883](https://github.com/holoviz/panel/pull/8883))
* Add the `panel migrate` command (installed with the `panel[migrate]` extra), which rewrites classic imports to `pn.ui`, `name=` to `label=`, `button_type`/`button_style` to `color`/`variant`, `MenuButton(split=True)` to `SplitButton` and compatible templates to `pn.ui.Page`, and reports anything it cannot rewrite safely. `--check` and `--diff` preview the changes without writing them ([#8752](https://github.com/holoviz/panel/pull/8752))
* Add native ASGI server implementations for FastAPI and Django built on Bokeh 3.10's transport-neutral server layer, dropping the `bokeh-fastapi` and `bokeh-django` dependencies. `panel serve` gains a `--server` option accepting `tornado` (the default), `fastapi` and `asgi`, and wildcard routes, `pn.state.route_params`, static directories and OAuth work the same on every server ([#8722](https://github.com/holoviz/panel/pull/8722))
* Load component resources on demand, so components such as `Tabulator`, `ECharts` or `Perspective` render without first being declared via `pn.extension(...)`, including when they are created in a callback after the page has loaded. Declaring an extension is now only a preloading and bundling hint ([#8745](https://github.com/holoviz/panel/pull/8745))
* Support `template="page"` in `pn.extension` and `pn.config.template`, resolving to `pn.ui.Page`, with `.servable(target=...)` routing into its `main`, `sidebar`, `header` and `contextbar` areas ([#8808](https://github.com/holoviz/panel/pull/8808))
* Add `pn.config.page_config` (also settable with `panel serve --page-config` and the `PANEL_PAGE_CONFIG` environment variable) to enable branding of the server index, login, logout and error pages with the same theme, logo, favicon and title options as `pn.ui.Page`. Pages also fall back to the class defaults of `Page`, so a brand module passed to `--setup` themes apps and server pages at once ([#8802](https://github.com/holoviz/panel/pull/8802))
* Add access control for the admin dashboard with `--admin-password` (`PANEL_ADMIN_PASSWORD`), which secures only the admin endpoint behind a login page, and `--admin-users` (`PANEL_ADMIN_USERS`), which restricts it to specific users of `--basic-auth` or `--oauth-provider` ([#8805](https://github.com/holoviz/panel/pull/8805))
* Render any DataFrame-like object supported by Narwhals (polars, pyarrow, modin, cuDF, ...) in the `DataFrame` pane ([#8744](https://github.com/holoviz/panel/pull/8744))
* Add a Jupyter server extension resource endpoint so notebooks running a plain kernel can load Panel and component resources without access to a public CDN, falling back to the CDN with a visible warning if the endpoint is unreachable ([#8762](https://github.com/holoviz/panel/pull/8762))
* Allow configuring the CDN that converted apps load Pyodide from with `pn.config.pyodide_cdn_root` and the `PANEL_PYODIDE_CDN_ROOT` environment variable, enabling `panel convert` apps in air-gapped environments ([#8784](https://github.com/holoviz/panel/pull/8784))
* Add an `approximate` argument to `pn.cache`; setting `approximate=False` hashes all of a large DataFrame or array instead of a sample of 100,000 rows ([#8759](https://github.com/holoviz/panel/pull/8759))

### ✨ Enhancements

* Rebuild the `/admin` dashboard with `panel.ui` as a `Page` with sidebar navigation, lazily built pages, per-session log filters, literal case-insensitive text filtering, Clear filters and Download log buttons, and `page_config` theming ([#8805](https://github.com/holoviz/panel/pull/8805))
* Add `Design.component_mapping` and `Design.widget_mapping` so designs can substitute the widgets Panel generates in `Param`, `interact` and `HoloViews` widgets ([#8752](https://github.com/holoviz/panel/pull/8752))
* Route the loading indicator through the `Design`, allowing designs to declare their own spinner, and add a `material` spinner whose overlay follows the theme so dark themes no longer flash white ([#8752](https://github.com/holoviz/panel/pull/8752))
* Add `config.set_if_unset()`, `panel.theme.resolve_design()` and string values for `config.design` (e.g. `config.design = 'material-ui'`) ([#8752](https://github.com/holoviz/panel/pull/8752))
* Select the `MaterialUIDesign` per session when an app uses `panel.ui`, so classic apps served from the same process keep their design, and resolve the design and theme of components without an explicit design when they render rather than when they are created ([#8877](https://github.com/holoviz/panel/pull/8877))
* Expose the `generate_palette` and `linear_gradient` palette helpers in `panel.ui.theme` ([#8868](https://github.com/holoviz/panel/pull/8868))
* Rename `size` to `icon_size` on `ToggleIcon` and `ButtonIcon` in `panel migrate`, flagging calls that size the icon through `width` or `height` for review ([#8854](https://github.com/holoviz/panel/pull/8854))
* Theme classic components such as `Tabulator`, `CodeEditor`, `JSONEditor`, `Markdown`, `Terminal`, `Dial`, `Gauge` and `LinearGauge` from the MUI palette under the `MaterialUIDesign` ([#8752](https://github.com/holoviz/panel/pull/8752))
* Share and reference count a single model per root when the same component is rendered in several places, so every view keeps receiving updates and removing it from one parent no longer breaks the others ([#8830](https://github.com/holoviz/panel/pull/8830))
* Serve session info from a built-in `/session_info` endpoint on every server implementation instead of via the `param` REST provider ([#8828](https://github.com/holoviz/panel/pull/8828))
* Update `value_throttled` when a slider value is set from Python ([#8712](https://github.com/holoviz/panel/pull/8712))
* Yield to the event loop when a periodic callback overruns its period ([#8755](https://github.com/holoviz/panel/pull/8755))
* Keep the `count` and `timeout` budgets of a periodic callback across a period change ([#8757](https://github.com/holoviz/panel/pull/8757))
* Converted Pyodide apps no longer install and patch `pyodide-http`, since current Pyodide supports `requests` and `urllib3` natively; the `--disable-http-patch` option was removed ([#8777](https://github.com/holoviz/panel/pull/8777))

### ⚡ Performance

* Speed up `ReactiveESM` and `ReactComponent` rendering, eliminating layout work that scaled with the square of the number of components and React subtree remounts on re-render; this benefits every `panel-material-ui` app ([#8795](https://github.com/holoviz/panel/pull/8795))
* Make streaming into `Markdown` and `HTML` panes roughly constant in rendering cost per token by coalescing updates, re-rendering only the trailing Markdown block and sending HTML splices rather than re-sending the tail ([#8800](https://github.com/holoviz/panel/pull/8800))
* Render `Tabulator` without the bokeh-tables bundle (507 KB minified), which is now only loaded when a `DataTable` or `DataCube` is rendered, in notebooks or when requested with `pn.extension('bokeh-tables')` ([#8837](https://github.com/holoviz/panel/pull/8837))
* Lay out ESM children once per mount instead of once per child ([#8786](https://github.com/holoviz/panel/pull/8786))
* Replace the `gl-matrix` dependency in the VTK axes with two small helpers ([#8835](https://github.com/holoviz/panel/pull/8835))

### 🎨 UI Improvements

* Restyle the server index, `panel convert` index, error, kernel error, login and logout pages to match `panel-material-ui`, so they share one stylesheet that follows the operating system's dark mode. Search on the index page now also matches paths and `?search=` is applied on load ([#8802](https://github.com/holoviz/panel/pull/8802))
* Restyle the `DataFrame` pane following Material Design table conventions with theme-aware hover and divider colors ([#8744](https://github.com/holoviz/panel/pull/8744))
* Improve `Dial` rendering and theming ([#8796](https://github.com/holoviz/panel/pull/8796))
* Keep `Tabulator` hidden until it is built and styled to avoid a flash of unstyled content ([#8799](https://github.com/holoviz/panel/pull/8799))
* Use a single loading indicator in converted apps ([#8827](https://github.com/holoviz/panel/pull/8827))

### 🐛 Bug Fixes

* Make `Tabulator` edits robust by sending the edited value and old value with the edit event, fixing `on_edit` callbacks that reported stale values and edits under remote pagination that could corrupt a sibling row ([#8731](https://github.com/holoviz/panel/pull/8731))
* Ignore stale `Tabulator` data and server-side stream echoes ([#8797](https://github.com/holoviz/panel/pull/8797))
* Prevent `Tabulator` page reset when clicking Last on a shrunk container ([#8738](https://github.com/holoviz/panel/pull/8738))
* Fix the `Tabulator` keywords header filter raising an error when `header_filters=True` ([#8726](https://github.com/holoviz/panel/pull/8726))
* Honor `matchAll` in `Tabulator` keywords header filters when pagination is not remote ([#8842](https://github.com/holoviz/panel/pull/8842))
* Show the `Tabulator` loading spinner when the table has no columns ([#8807](https://github.com/holoviz/panel/pull/8807))
* Re-measure `Tabulator` columns once web fonts have loaded, so headers are no longer truncated in apps with a custom font, and stop the `container_popup` spacer column from showing a sort arrow ([#8896](https://github.com/holoviz/panel/pull/8896))
* Fix component libraries (Tabulator, ECharts, Vega, KaTeX, DeckGL, JSONEditor) failing to load in notebooks with RequireJS, i.e. classic Jupyter notebook and VS Code, including on networks that block the public CDNs, where the bundled copies of the libraries are now loaded instead ([#8762](https://github.com/holoviz/panel/pull/8762), [#8848](https://github.com/holoviz/panel/pull/8848))
* Stop busy state from echoing between server and client and from leaking across threads, which left busy indicators such as the `Page` progress bar visible while the server was idle ([#8780](https://github.com/holoviz/panel/pull/8780))
* Make busy state cleanup robust to state resets, missing event loops and failed submits ([#8838](https://github.com/holoviz/panel/pull/8838))
* Fix several cache hashing collisions: reordered DataFrame rows, frames differing only in dtypes, same-named closures and scalars of different types (e.g. `0` and `False`) no longer share cache entries ([#8759](https://github.com/holoviz/panel/pull/8759))
* Hash value-type arguments such as `UUID`, `Decimal`, `Fraction`, IP addresses, enums and dataclasses by value in `pn.cache` instead of by `id()`, which could return another call's result ([#8821](https://github.com/holoviz/panel/pull/8821), [#8843](https://github.com/holoviz/panel/pull/8843))
* Cache functions that have no module file ([#8770](https://github.com/holoviz/panel/pull/8770))
* Ensure stylesheet models are not reused across sessions ([#8740](https://github.com/holoviz/panel/pull/8740))
* Scope reactive stylesheets to their document ([#8769](https://github.com/holoviz/panel/pull/8769))
* Keep notebook stylesheets inline after updates ([#8787](https://github.com/holoviz/panel/pull/8787))
* Stop shared ESM watchers when they are no longer used ([#8775](https://github.com/holoviz/panel/pull/8775))
* Stop the reset of a `param.Event` on a `ReactiveESM` component from re-triggering watchers, which made functions bound to a `pn.ui.Button` run a second time with `False` ([#8890](https://github.com/holoviz/panel/pull/8890))
* Freeze `ReactiveHTML` `_scripts` at class creation so instances no longer share and overwrite each other's scripts ([#8861](https://github.com/holoviz/panel/pull/8861))
* Skip JS callbacks on properties the rendered model does not have ([#8825](https://github.com/holoviz/panel/pull/8825))
* Ignore click events on disabled buttons ([#8823](https://github.com/holoviz/panel/pull/8823))
* Notify `MenuButton` callbacks when the same item is selected repeatedly ([#8810](https://github.com/holoviz/panel/pull/8810))
* Keep `TextInput` `value_input` in sync when `value` is set from Python, so pressing Enter no longer reverts the value ([#8782](https://github.com/holoviz/panel/pull/8782))
* Fix `DatetimeSlider` when `start` and `end` fall on the same day ([#8743](https://github.com/holoviz/panel/pull/8743))
* Allow setting `DateRangeSlider` and `DatetimeRangeSlider` `value` to `None` ([#8901](https://github.com/holoviz/panel/pull/8901))
* Serialize string values of `LiteralInput` as JSON when `serializer='json'` ([#8894](https://github.com/holoviz/panel/pull/8894))
* Restore rejected boundary values on repeated throttled `Param` slider changes ([#8851](https://github.com/holoviz/panel/pull/8851))
* Fix nested Plotly arrays being lost when syncing across clients ([#8758](https://github.com/holoviz/panel/pull/8758))
* Clean up `GridSpec` children when deleting cells ([#8736](https://github.com/holoviz/panel/pull/8736))
* Parse negative integers in URL query parameters as integers ([#8790](https://github.com/holoviz/panel/pull/8790))
* Keep URL query values as strings when syncing `String` parameters ([#8814](https://github.com/holoviz/panel/pull/8814))
* Raise a `ValueError` when `pn.state.location.sync` is asked to sync a constant parameter such as `value_throttled`, instead of silently ignoring the URL value ([#8902](https://github.com/holoviz/panel/pull/8902))
* Abbreviate `Parameterized` objects inside lists in reprs ([#8792](https://github.com/holoviz/panel/pull/8792))
* Reject unparsable `schedule_task` periods instead of looping ([#8812](https://github.com/holoviz/panel/pull/8812))
* Strip IPython line magics when serving notebooks ([#8781](https://github.com/holoviz/panel/pull/8781))
* Use CDN resources in exported notebooks ([#8776](https://github.com/holoviz/panel/pull/8776))
* Treat converted Pyodide apps as served ([#8833](https://github.com/holoviz/panel/pull/8833))
* Deliver every message, including binary data, to Python in apps converted with `--to pyodide-worker` ([#8844](https://github.com/holoviz/panel/pull/8844))
* Handle the Windows `ProactorEventLoop` ([#8815](https://github.com/holoviz/panel/pull/8815))
* Ensure the server thread shuts down fully before exiting ([#8741](https://github.com/holoviz/panel/pull/8741))
* Resolve the design from the document each model was rendered into when a parameter changes, so a component shown in sessions with different designs no longer receives another session's stylesheets ([#8879](https://github.com/holoviz/panel/pull/8879))
* Only load resources from the Jupyter server extension endpoint when Panel's server extension launched the kernel, fixing 404s for Panel's JS and component resources in other notebook frontends such as nteract ([#8863](https://github.com/holoviz/panel/pull/8863))
* Dispatch changes made inside `hold()` to subscribers of a sessionless Document, so embedders that sync the Document over their own transport receive updates to `ReactiveESM` components and layout children ([#8862](https://github.com/holoviz/panel/pull/8862))
* Detect the format of raw image bytes from the file signature, so JPEG, GIF and WebP bytes passed to `pn.pane.Image` are no longer encoded as PNG with nonsensical dimensions, and fix the dimensions of lossy WebP images ([#8875](https://github.com/holoviz/panel/pull/8875))
* Detect local media files with uppercase extensions, e.g. `pn.pane.Video('CLIP.MP4')` ([#8867](https://github.com/holoviz/panel/pull/8867))
* Fix an off-by-one error in `Player` in notebooks ([#8860](https://github.com/holoviz/panel/pull/8860))
* Fix the inverted `apple_icon` condition in the base template that emitted an empty `apple-touch-icon` link ([#8752](https://github.com/holoviz/panel/pull/8752))

### ⚙️ Compatibility

* Add compatibility with Bokeh 3.10, which is now the minimum supported version, and drop support for Python 3.10 and 3.11 ([#8716](https://github.com/holoviz/panel/pull/8716))
* Add compatibility with the upcoming Bokeh 3.10.2 ([#8898](https://github.com/holoviz/panel/pull/8898))
* Require `panel-material-ui` 0.16.6 or later ([#8899](https://github.com/holoviz/panel/pull/8899))
* Add support for Python 3.15 ([#8767](https://github.com/holoviz/panel/pull/8767), [#8850](https://github.com/holoviz/panel/pull/8850))
* Upgrade to the latest JupyterLite and Pyodide (v314.0.7) ([#8763](https://github.com/holoviz/panel/pull/8763))
* Ignore the NumPy 2.5 `ndarray.shape` deprecation warning raised by VTK ([#8729](https://github.com/holoviz/panel/pull/8729))
* Annotate subclasses in `_descendents` for mypy with Param 2.4 ([#8801](https://github.com/holoviz/panel/pull/8801))

### ⚠️ Deprecations and Removals

* `--rest-provider`, `--rest-endpoint`, `pn.state.publish` and the `panel.io.rest` module are deprecated and will be removed in Panel 2.0; use `--plugins` to add custom endpoints instead. `/rest/session_info` is kept as a deprecated alias of `/session_info`, and `--rest-provider` is not supported on the ASGI servers ([#8828](https://github.com/holoviz/panel/pull/8828))
* `pn.widgets.DataFrame` is deprecated in favor of `Tabulator` and will be removed in Panel 2.0; `Param` now always maps `param.DataFrame` parameters to `Tabulator` ([#8752](https://github.com/holoviz/panel/pull/8752))
* The LangChain callback handler, deprecated since 1.8.0, has been removed ([#8689](https://github.com/holoviz/panel/pull/8689))
* The `bokeh-fastapi` and `bokeh-django` dependencies have been dropped; see the upgrade guide for migrating Django integrations ([#8722](https://github.com/holoviz/panel/pull/8722))
* The `--disable-http-patch` option of `panel convert` has been removed ([#8777](https://github.com/holoviz/panel/pull/8777))
* `PercentEditor` and `TimeEditor` on `Tabulator` now use Tabulator's native input editor, and in served apps a `DataFrame` widget or `hv.Table` that first appears after the page has loaded requires `pn.extension('bokeh-tables')` ([#8837](https://github.com/holoviz/panel/pull/8837))
* Components without an explicit design now have `design=None` and use the configured design when they render, so a design configured after a component is created but before it is rendered applies to it ([#8877](https://github.com/holoviz/panel/pull/8877))
* Calling `.servable()` with an unknown `target` on the `page` template now raises a `ValueError` instead of being silently dropped ([#8808](https://github.com/holoviz/panel/pull/8808))

### 📚 Documentation

* Add a new homepage and versioned documentation ([#8753](https://github.com/holoviz/panel/pull/8753))
* Use `pn.ui` throughout the docs and gallery, generate the Component Gallery from the `panel-material-ui` reference notebooks and move the classic reference to `reference/classic/` ([#8752](https://github.com/holoviz/panel/pull/8752))
* Move the narrative docs to `pn.ui.Page` and rewrite the getting started, core concepts and templates guides around it ([#8808](https://github.com/holoviz/panel/pull/8808))
* Migrate the tutorials to `pn.ui` and fix broken examples ([#8891](https://github.com/holoviz/panel/pull/8891))
* Add `pn.ui` how-to guides for theming, palettes, typography, dark mode, branding, icons and building Material UI components ([#8892](https://github.com/holoviz/panel/pull/8892))
* Modernize the gallery examples and add new apps, including a Gaia million star atlas, a model serving monitor and a storm surge studio ([#8798](https://github.com/holoviz/panel/pull/8798))
* Add a how-to guide for theming server pages with `page_config` ([#8802](https://github.com/holoviz/panel/pull/8802))
* Document the admin dashboard pages, plugins and access control ([#8805](https://github.com/holoviz/panel/pull/8805))
* Document the `--server` option and per-server differences for endpoints, wildcard routes and static files ([#8722](https://github.com/holoviz/panel/pull/8722))
* Document approximate hashing of large inputs in the caching guide ([#8759](https://github.com/holoviz/panel/pull/8759))
* Document the Markdown docs and `llms.txt` ([#8715](https://github.com/holoviz/panel/pull/8715), [#8730](https://github.com/holoviz/panel/pull/8730))
* Add a note on configuring the Param mypy plugin ([#8734](https://github.com/holoviz/panel/pull/8734))
* Surface the guide on using Panel with an AI assistant in the How-to section ([#8846](https://github.com/holoviz/panel/pull/8846))
* Explain running UI tests with Firefox and WebKit in the developer guide ([#8809](https://github.com/holoviz/panel/pull/8809))
* Note that cell editing takes precedence over row-click selection in the `Tabulator` reference ([#8817](https://github.com/holoviz/panel/pull/8817))
* Bring the parameter lists of the pane and layout reference notebooks in line with the code and add examples for many undocumented features ([#8882](https://github.com/holoviz/panel/pull/8882))
* Only show the Material version banner on classic reference pages ([#8845](https://github.com/holoviz/panel/pull/8845))
* Fix links to the Tabler icons site ([#8765](https://github.com/holoviz/panel/pull/8765))
* Fix dead Extensions links in the gallery and use `label=` in the README example ([#8855](https://github.com/holoviz/panel/pull/8855))
* Fix broken relative links in how-to guides ([#8773](https://github.com/holoviz/panel/pull/8773))
* Fix unresolved cross-page anchor links ([#8836](https://github.com/holoviz/panel/pull/8836))
* Fix the broken Troubleshooting card icon ([#8865](https://github.com/holoviz/panel/pull/8865))

## Version 1.9.6

Panel 1.9.6 is a security release for Python 3.10 and 3.11 that backports the fixes for the nine issues fixed in 1.11.2 and 1.10.2. It also includes the credential-handling, WSGI, bundler and `VTKJS` hardening from 1.11.2 for the Tornado server. We recommend that all users upgrade, and that users who can move to 1.11.2. If you cannot update right away to 1.9.6, 1.10.2 or 1.11.2 it is advised to disable the Jupyter panel preview extension with `jupyter server extension disable panel.io.jupyter_server_extension`. Many thanks to Claude and Anthropic Research (ANT-2026-KNCF6HP1), Bin Luo (UESTC), @NotAFlightRisk and @gistrec for reporting these issues responsibly, and to our internal security audit for the rest.

### 🔒 Security

* Harden the Jupyter preview server extension (`panel.io.jupyter_server_extension`) against code injection and cross-site requests ([GHSA-4jp4-79rh-q63h](https://github.com/holoviz/panel/security/advisories/GHSA-4jp4-79rh-q63h))
* Escape the `Str` pane's text before rendering it as HTML ([GHSA-fwj9-wv8q-h7x9](https://github.com/holoviz/panel/security/advisories/GHSA-fwj9-wv8q-h7x9))
* Reject OAuth logins with an empty `state` parameter ([GHSA-3349-j265-r4mf](https://github.com/holoviz/panel/security/advisories/GHSA-3349-j265-r4mf))
* Confine `FileSelector` to its `root_directory` ([GHSA-44cr-qc94-4g5q](https://github.com/holoviz/panel/security/advisories/GHSA-44cr-qc94-4g5q))
* Stop `pn.state.location.sync` from loading server files named in the URL into DataFrame and Array parameters ([GHSA-f4hp-c7jm-p858](https://github.com/holoviz/panel/security/advisories/GHSA-f4hp-c7jm-p858))
* Stop the `is_guest` cookie from replacing the logged-in identity ([GHSA-gfgq-cv3v-p4wc](https://github.com/holoviz/panel/security/advisories/GHSA-gfgq-cv3v-p4wc))
* Bind OAuth tokens in `user_data` to the user they were issued for ([GHSA-8w8m-vpcr-jfr7](https://github.com/holoviz/panel/security/advisories/GHSA-8w8m-vpcr-jfr7))
* Escape the error message shown when a function-served app fails, using a new `escape` option on the `Alert` pane ([GHSA-2qjx-pj4r-pgfg](https://github.com/holoviz/panel/security/advisories/GHSA-2qjx-pj4r-pgfg))
* Require authentication for `/rest/session_info`, bind sessions to the user that created them and stop client-built session tokens from setting a session's headers and cookies ([GHSA-4v47-xr5g-phqc](https://github.com/holoviz/panel/security/advisories/GHSA-4v47-xr5g-phqc)). On 1.9.6, `/rest/session_info` requires a login but not admin rights, and the FastAPI server's session info endpoint is not authenticated; both only return session digests. Session binding and the session token checks only apply to `panel serve` and `pn.serve`, not to the FastAPI server. Upgrade to 1.10.2 or 1.11.2 for the full fix.
* Set `SameSite=Lax` and `HttpOnly` on the cookies Panel sets during authentication, and `Secure` over https, and only include cookies and credential-bearing headers in the `autoload.js` session token, and in sessions created from client-built tokens, when the including page is same-origin or allowed by `--allow-websocket-origin`. On 1.9.6 this applies to `panel serve` and `pn.serve`, not to the FastAPI server ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* Refuse to mount WSGI apps on a server with authentication enabled, since they bypass Panel's authentication ([#9194](https://github.com/holoviz/panel/pull/9194))
* Stop the bundler from silently retrying failed downloads without TLS certificate verification ([#9176](https://github.com/holoviz/panel/pull/9176))
* Only accept http(s) URLs and local paths in `VTKJS`, and check the `.vtkjs` extension on the URL path instead of the whole string ([#9175](https://github.com/holoviz/panel/pull/9175))
* **Behaviour change:** A preview link opened from outside the Jupyter page, such as a link on another site, a bookmark or a typed URL, now shows a confirmation page before a kernel is started
* **Behaviour change:** Preview paths must point to an existing file under the Jupyter server root; absolute paths and paths outside the root are rejected
* **Behaviour change:** Only Python kernels can be selected with the `kernel` argument
* **Behaviour change:** The WebSocket, static and component routes of the extension require Jupyter authentication
* **Behaviour change:** Remove the unused single-notebook mode of the extension, configured with the `notebook_path` handler argument
* **Behaviour change:** `/rest/session_info` and the FastAPI `/session_info` endpoint key sessions by a digest of the session id instead of the id itself
* **Behaviour change:** The `is_guest` cookie is now signed and only honoured on paths that allow guest access, and an unsigned one is ignored; check `pn.state.user == 'guest'` instead of reading the cookie
* **Behaviour change:** Exceptions shown by `ChatFeed` and `ChatStep` are rendered as plain-text alerts, and a `ChatStep` error is added as its own pane instead of being appended to the last message
* **Behaviour change:** `Markdown(disable_math=True)` now also stops math from being typeset in the browser
* **Behaviour change:** With unsigned session ids, a session created by the WebSocket takes its headers and cookies from the WebSocket request, so behind a load balancer without sticky sessions headers a proxy only adds to the page request are missing; use `--session-ids signed` with a shared `BOKEH_SECRET_KEY` to keep them
* **Behaviour change:** An authenticated app embedded in an iframe on another site no longer receives its cookies, and a page not covered by `--allow-websocket-origin` gets an `autoload.js` token without the user's cookies and headers. `--allow-websocket-origin=*` no longer grants credentials; list the origins or use a pattern such as `*.example.com` ([#9195](https://github.com/holoviz/panel/pull/9195), [#9197](https://github.com/holoviz/panel/pull/9197))
* **Behaviour change:** `get_server` and `pn.serve` raise a `ValueError` when a WSGI app is mounted and authentication is configured ([#9194](https://github.com/holoviz/panel/pull/9194))
* **Behaviour change:** `panel bundle` fails on certificate errors, for example behind a TLS-inspecting proxy, unless a CA bundle is configured with `REQUESTS_CA_BUNDLE` or `SSL_CERT_FILE` or `PANEL_BUNDLE_INSECURE=1` is set ([#9176](https://github.com/holoviz/panel/pull/9176))
* **Behaviour change:** `VTKJS` rejects strings with a scheme other than http or https, and a local path to a missing file raises `FileNotFoundError` instead of being treated as a URL ([#9175](https://github.com/holoviz/panel/pull/9175))

## Version 1.9.5

Panel 1.9.5 is a security release that fixes two vulnerabilities in the Panel server, and we recommend that everyone running `panel serve` or the ASGI server upgrades. Many thanks to @fizzbeom and @morgan-coded for reporting these issues responsibly.

### 🔒 Security

* Stop importing the module named in `/components/` resource URLs, which let any client, including when authentication is enabled, make the server import installed modules and shut it down with a single request ([GHSA-wfhv-r23p-8x9w](https://github.com/holoviz/panel/security/advisories/GHSA-wfhv-r23p-8x9w))
* Apply `authorize_callback` to `autoload.js` and websocket connections, which previously let a logged-in user open a session of an app they were denied access to ([GHSA-9cgh-cwhr-4rhg](https://github.com/holoviz/panel/security/advisories/GHSA-9cgh-cwhr-4rhg))

## Version 1.9.4

Panel 1.9.4 is a patch release focused on rendering robustness for ESM/React components, several `Tabulator` and `Pipeline` fixes, OAuth hardening, and stylesheet/loading reliability improvements. It also adds support for movable `Tabulator` columns. Many thanks to @TheoMathurin, @rimsha152007-dotcom, @ebarkhordar, @SimonHeybrock, @ahuang11, @Kkkakania, @EltonChang1, @hoxbro, @MarcSkovMadsen, @Coderambling, @SuMayaBee, @youdie006, @kyo5uke, @ghostiee-11 and @philippjfr for contributing to this release.

### 🚀 Features

* Support movable `Tabulator` columns ([#8685](https://github.com/holoviz/panel/pull/8685))

### 🎨 UI Improvements

* Align loading spinner with `panel-material-ui` ([#8686](https://github.com/holoviz/panel/pull/8686))

### 🐛 Bug Fixes

* Report the pre-edit value on `Tabulator` value events ([#8714](https://github.com/holoviz/panel/pull/8714))
* Raise a clear type error for unsupported `Perspective` objects ([#8720](https://github.com/holoviz/panel/pull/8720))
* Fix `Tabulator` `starts` and `ends` header filters ([#8719](https://github.com/holoviz/panel/pull/8719))
* Ensure ESM component child views aren't created concurrently ([#8713](https://github.com/holoviz/panel/pull/8713))
* Inline versioned stylesheets on the notebook update path ([#8708](https://github.com/holoviz/panel/pull/8708))
* Resolve invisible slider title font color in Fast theme's light mode ([#8704](https://github.com/holoviz/panel/pull/8704))
* Various ESM component robustness fixes ([#8702](https://github.com/holoviz/panel/pull/8702))
* Reveal markup panes when their stylesheets fail to load or are replaced ([#8700](https://github.com/holoviz/panel/pull/8700))
* Drain held events once connected ([#8698](https://github.com/holoviz/panel/pull/8698))
* Fix `Tabulator` `row_content` in `panel-material-ui` dynamic `Tabs` ([#8697](https://github.com/holoviz/panel/pull/8697))
* Claim the Document thread before running app code ([#8693](https://github.com/holoviz/panel/pull/8693))
* Ensure explicitly set sizing options are respected ([#8687](https://github.com/holoviz/panel/pull/8687))
* Fix `Feed` rendering all objects at once ([#8667](https://github.com/holoviz/panel/pull/8667))
* Fix repeated `Location` sync mappings ([#8660](https://github.com/holoviz/panel/pull/8660))
* Fix `Tabulator` page size handling ([#8657](https://github.com/holoviz/panel/pull/8657))
* Fix Fast theme `Progress` indicator height ([#8652](https://github.com/holoviz/panel/pull/8652))
* Return a clean 403 for unauthenticated WebSocket connections ([#8639](https://github.com/holoviz/panel/pull/8639))
* Set `Cache-Control: no-store` on the Bokeh document page ([#8636](https://github.com/holoviz/panel/pull/8636))
* Forward additional `oauth_extra_params` to the OAuth authorization endpoint ([#8635](https://github.com/holoviz/panel/pull/8635))
* Ensure `Pipeline` `ready` parameter and next button stay in sync after using the previous button ([#8633](https://github.com/holoviz/panel/pull/8633))
* Ensure `Pipeline` previous button sets the correct stage in the graph ([#8630](https://github.com/holoviz/panel/pull/8630))

### 📚 Documentation

* Add `panel-live-server` to docs Extensions gallery ([#8703](https://github.com/holoviz/panel/pull/8703))
* Clarify `FileDropper` upload progress indicator documentation ([#8684](https://github.com/holoviz/panel/pull/8684))
* Fix reactive row count in interactivity tutorial ([#8683](https://github.com/holoviz/panel/pull/8683))
* Expand layout sizing controls documentation ([#8682](https://github.com/holoviz/panel/pull/8682))
* Add `Spacer` reference notebook ([#8681](https://github.com/holoviz/panel/pull/8681))
* Add ESM components card to explanation Components section ([#8673](https://github.com/holoviz/panel/pull/8673))
* Fix typo and optimize phrasing ([#8665](https://github.com/holoviz/panel/pull/8665))
* Fix the "Could not open websocket" / multiple-accounts OAuth troubleshooting guide ([#8637](https://github.com/holoviz/panel/pull/8637))
* Document that JSON embed files must be served over HTTP ([#8632](https://github.com/holoviz/panel/pull/8632))

## Version 1.9.3

Panel 1.9.3 is a patch release addressing several bug fixes for ReactiveESM components, OAuth handling, and dev mode document cleanup. Many thanks to @CodeRambling, @Hoxbro and @philippjfr for contributing to this release.

### 🐛 Bug Fixes

* Ensure property changes do not boomerang on `ReactiveESM` ([#8617](https://github.com/holoviz/panel/pull/8617))
* Fix regression when cleaning up documents in dev mode ([#8616](https://github.com/holoviz/panel/pull/8616))
* Ensure OAuth expiry value is cast to number ([#8611](https://github.com/holoviz/panel/pull/8611))
* Ensure ESM components only check rendered children for readiness ([#8609](https://github.com/holoviz/panel/pull/8609))
* Fix `hold` context manager in threaded mode ([#8619](https://github.com/holoviz/panel/pull/8619))
* Ensure pyodide `pyrender` function does not use `globals()` as context potentially breaking itself during execution ([#8620](https://github.com/holoviz/panel/pull/8620))
* Clean up dangling write tasks on session destroy ([#8621](https://github.com/holoviz/panel/issues/8621))

### 📚 Documentation

* Add links to related API docs and include `pn.rx` in Functions vs. Classes guide ([#8592](https://github.com/holoviz/panel/pull/8592))
* Enable edit button in docs ([#8612](https://github.com/holoviz/panel/pull/8612))

## Version 1.9.2

A patch release addressing a small regression on `ReactComponent` causing the Document never to register as idle. Also fixes a memory leak related to tracking components in non-server contexts. Thank you to @philippjfr for his contributions to this release.

### 🐛 Bug Fixes

* Ensure ESM components mark view as finished ([#8606](https://github.com/holoviz/panel/pull/8606))
* Ensure state._views does not leak memory ([#8607](https://github.com/holoviz/panel/pull/8607))


## Version 1.9.1

A quick patch release addressing regressions in 1.9.0, fixing `Button` color styling and resolves several issues with ESM and React component lifecycle handling. Many thanks to @philippjfr and @hoxbro for their contributions to this release.

### 🐛 Bug Fixes

* Fix `Button` color not being respected ([#8600](https://github.com/holoviz/panel/pull/8600))
* Fix ESM component `ready` and `has_finished` compliance ([#8602](https://github.com/holoviz/panel/pull/8602))
* Improve `ReactComponent` ready promise handling ([#8603](https://github.com/holoviz/panel/pull/8603))
* Avoid hacky `IconMixin` rename override ([#8604](https://github.com/holoviz/panel/pull/8604))

### 📚 Documentation

* Update gallery environment ([#8601](https://github.com/holoviz/panel/pull/8601))


## Version 1.9.0

Panel 1.9.0 delivers full typing compatibility with Param 2.4.0, finally ensuring that all parameters are fully typed. Additionally this release makes it possible to provide wildcard routes to `pn.serve` making it possible to support dynamic routing. It also includes a significant modernization of the widget API, introducing `Widget.label` as the canonical display label parameter and renaming `button_type`/`button_style` to `color`/`variant` for better alignment with `panel-material-ui`, which will be integrated within Panel in upcoming releases. The release also includes a range of `Tabulator` improvements, chat enhancements, security updates, and numerous bug fixes. Lastly, this release drops support for Bokeh 3.7.

Many thanks to the contributors to this release including: @philippjfr, @hoxbro, @ghostiee-11, @ahuang11, @AtharvaJaiswal005, @SKlerk, @TheoMathurin, @chucklay, @zhangdomi, @mvanhorn, @SuMayaBee, @forman, and @omyaaa1.

### 🚀 Features

* Add type compatibility for param 2.4.0 ([#8573](https://github.com/holoviz/panel/pull/8573))
* Add support for wildcard route handling ([#8588](https://github.com/holoviz/panel/pull/8588))

### ✨ Enhancements

* Introduce `Widget.label` parameter and treat `name` as an alias ([#8328](https://github.com/holoviz/panel/pull/8328))
* Rename `button_type` -> `color` and `button_style` -> `variant` ([#8577](https://github.com/holoviz/panel/pull/8577))
* Make `Feed` type configurable on `ChatFeed` ([#8582](https://github.com/holoviz/panel/pull/8582))
* Add `selection` and `value_input` to `TextEditor` widget ([#8560](https://github.com/holoviz/panel/pull/8560))
* Add dark theme support for `JSONEditor` widget ([#8444](https://github.com/holoviz/panel/pull/8444))

### 🐛 Bug Fixes

* Fix `widget.disabled` getting stuck after rapid toggling ([#8507](https://github.com/holoviz/panel/pull/8507))
* Fix `Trend` indicator not working with `date_range` x-axis ([#8509](https://github.com/holoviz/panel/pull/8509))
* Fix `ReactComponent` initialization issues ([#8552](https://github.com/holoviz/panel/pull/8552))
* Fix `DataFrame` comparison in `Tabulator.from_param` ([#8539](https://github.com/holoviz/panel/pull/8539))
* Fix `Tabulator` scroll reset when filtering on patch ([#8531](https://github.com/holoviz/panel/pull/8531))
* Prevent `Tabulator` from overwriting scroll position on style update ([#8420](https://github.com/holoviz/panel/pull/8420))
* Fix `Gauge`/`ECharts` crash when the ECharts library is not yet loaded ([#8515](https://github.com/holoviz/panel/pull/8515))
* Make OAuth token refreshes more robust ([#8518](https://github.com/holoviz/panel/pull/8518))
* Sanitize JavaScript string replacement tokens in Python code ([#8566](https://github.com/holoviz/panel/pull/8566))
* Fix string formatting in `NotImplementedError` message ([#8536](https://github.com/holoviz/panel/pull/8536))

### 🎨 UI Improvements

* Update Tabulator to version 6.4 ([#8568](https://github.com/holoviz/panel/pull/8568))
* Optimize `Tabulator` resize events ([#8528](https://github.com/holoviz/panel/pull/8528))
* Improve Pyodide badge appearance ([#8519](https://github.com/holoviz/panel/pull/8519))
* General rendering and performance optimizations ([#8547](https://github.com/holoviz/panel/pull/8547))

### ⚠️ Deprecations

* `Widget.name` was renamed to `Widget.label`
* `Button.button_type` was renamed to `Button.color`
* `Button.button_style` was renamed to `Button.variant`
* Dropped support for Bokeh 3.7

### 📚 Documentation
* Update reference gallery to use `panel-material-ui` ([#8596](https://github.com/holoviz/panel/pull/8596))
* Add Outerbounds deployment guide ([#8587](https://github.com/holoviz/panel/pull/8587))
* Add Functions vs Classes explanation ([#8581](https://github.com/holoviz/panel/pull/8581))
* Add Panel extensions documentation page ([#8529](https://github.com/holoviz/panel/pull/8529))
* Document `pn.state.sync_busy` in the busy indicator how-to guide ([#8564](https://github.com/holoviz/panel/pull/8564))

### 🔒 Security

* Switch HTML sanitization from `bleach` to `nh3` ([#8503](https://github.com/holoviz/panel/pull/8503))
* Add `zizmor` for GitHub Actions security scanning ([#8584](https://github.com/holoviz/panel/pull/8584))
* Validate `next_url` for basic auth and raise an error if invalid ([#8575](https://github.com/holoviz/panel/pull/8575))


## Version 1.8.10

Panel 1.8.10 focuses on stability improvements across widgets, plotting integrations, and server behavior. It includes fixes for Tabulator serialization, Param widget updates, Plotly and Vega regressions, and several UI issues. This release also improves compatibility with **Bokeh 3.9**, enhances error reporting when serving apps, and addresses a security issue in `panel.js`.

Many thanks to the contributors to this release including:
@philippjfr, @SuMayaBee, @AtharvaJaiswal005, @hoxbro, @ghostiee-11, and @tmoulignier.

### ✨ Enhancements

- Improve Python error messages displayed when serving apps ([#8478](https://github.com/holoviz/panel/pull/8478))
- Improve `state.busy` logic to avoid mismatches in busy state tracking ([#8498](https://github.com/holoviz/panel/pull/8498))
- Allow configuring the Panel CDN with the PANEL_CDN_ROOT environment variable or `pn.config.cdn_root` ([#8512](https://github.com/holoviz/panel/pull/8512))

### 🐛 Bug Fixes

- Prevent spacebar in `Card` header inputs from toggling collapse ([#8442](https://github.com/holoviz/panel/pull/8442))
- Fix `DateRangeSlider` incorrectly modifying both values with timezone-aware timestamps ([#8455](https://github.com/holoviz/panel/pull/8455))
- Preserve slider bar color when `Accordion` panels are collapsed or expanded ([#8460](https://github.com/holoviz/panel/pull/8460))
- Fix datetime axis type mismatch in `link_axes` after scroll and plot update ([#8468](https://github.com/holoviz/panel/pull/8468))
- Fix JSON serialization errors in `Tabulator` when using mixed `NaT` datetime columns ([#8491](https://github.com/holoviz/panel/pull/8491))
- Fix Param widget values not updating when changed inside their own callback ([#8492](https://github.com/holoviz/panel/pull/8492))
- Fix missing validation in `_imgshape` for image panes ([#8485](https://github.com/holoviz/panel/pull/8485))
- Fix Vega pane not updating when using inline data ([#8495](https://github.com/holoviz/panel/pull/8495))
- Fix Plotly regressions introduced in earlier 1.8 releases ([#8471](https://github.com/holoviz/panel/pull/8471), [#8476](https://github.com/holoviz/panel/pull/8476))
- Ensure all `ReactiveESM` children render correctly ([#8473](https://github.com/holoviz/panel/pull/8473))
- Ensure `CodeEditor` annotations are not overridden ([#8505](https://github.com/holoviz/panel/pull/8505))
- Fix Modal objects update rendering inline instead of in dialog ([#8508](https://github.com/holoviz/panel/pull/8508))
- Prevent ValueError when `EditableFloatSlider` input is cleared ([#8511](https://github.com/holoviz/panel/pull/8511))

### 🔒 Security

- Address XSS and prototype overwrite issues in `panel.js` ([#8501](https://github.com/holoviz/panel/pull/8501))

### 📦 Compatibility & Dependency Updates

- Add compatibility with **Bokeh 3.9** ([#8475](https://github.com/holoviz/panel/pull/8475))

### 📚 Documentation

- Recommend using bound function references instead of `watch=True` in the `bind_component` guide ([#8479](https://github.com/holoviz/panel/pull/8479))

### 🧪 Tests & Maintenance

- Improve test robustness ([#8502](https://github.com/holoviz/panel/pull/8502))
- Fix JupyterLite CI workflow ([#8494](https://github.com/holoviz/panel/pull/8494), [#8496](https://github.com/holoviz/panel/pull/8496))


## Version 1.8.9

Many thanks to [@philippjfr](https://github.com/philippjfr) and [@hoxbro](https://github.com/hoxbro) for their contributions.

### 🐛 Bug Fixes
- Only serialize ESM model definition if session is already loaded ([#8462](https://github.com/holoviz/panel/pull/8462))

### ⚙️ Compatibility
- Compatibility with VTK 9.6.0 ([#8464](https://github.com/holoviz/panel/pull/8464))


## Version 1.8.8

Panel 1.8.8 focuses on stability, event handling correctness, Pyodide improvements, ESM robustness, and multiple UI fixes. It also introduces a new experimental `freeze` option for `hold()` to improve performance during batch updates.
Many thanks to [@AR21SM](https://github.com/AR21SM) (first contribution), [@AtharvaJaiswal005](https://github.com/AtharvaJaiswal005) (first contribution), [@danielalanbates](https://github.com/danielalanbates) (first contribution), [@DevilSpecial](https://github.com/DevilSpecial) (first contribution), [@emunsing](https://github.com/emunsing) (first contribution), [@nojaf](https://github.com/nojaf) (first contribution), [@SimonHeybrock](https://github.com/SimonHeybrock) (first contribution), [@SuMayaBee](https://github.com/SuMayaBee) (first contribution), [@ahuang11](https://github.com/ahuang11), [@Coderambling](https://github.com/Coderambling), [@philippjfr](https://github.com/philippjfr), and [@hoxbro](https://github.com/hoxbro) for their contributions.

### ✨ Enhancements

* Allow list handling improvements ([#8405](https://github.com/holoviz/panel/pull/8405))
* Add additional safety guards to custom models ([#8410](https://github.com/holoviz/panel/pull/8410))
* **Experimental `freeze` support in `hold()`**
  Add a `freeze=True` option to defer expensive Bokeh model graph recomputation until the hold context exits. This can significantly improve performance when batch-updating many models.
  *(Marked experimental.)* ([#8417](https://github.com/holoviz/panel/pull/8417))
* Add missing `Callback.unwatch()` method with tests ([#8453](https://github.com/holoviz/panel/pull/8453))
* Ensure ESM model definitions can be loaded dynamically ([#8432](https://github.com/holoviz/panel/pull/8432))
* Improve `widget.link()` to properly support HoloViews streams ([#8450](https://github.com/holoviz/panel/pull/8450))

### 🐛 Bug Fixes

* Ensure `ReactComponent` children render even when view initialization is slow ([#8406](https://github.com/holoviz/panel/pull/8406))
* Fix CDN resolution issues in server mode for `loading.css` and `es-module-shims` ([#8408](https://github.com/holoviz/panel/pull/8408))
* Fix `LaTeX` rendering in `Markdown` pane under Pyodide ([#8424](https://github.com/holoviz/panel/pull/8424))
* Fix resource resolution when `pathname` changes ([#8433](https://github.com/holoviz/panel/pull/8433))
* Ensure only param *value* events are deduplicated ([#8436](https://github.com/holoviz/panel/pull/8436))
* Fix OAuth user data being overwritten during updates ([#8447](https://github.com/holoviz/panel/pull/8447))
* Fix pipeline "Next" button disabled state when navigating back ([#8443](https://github.com/holoviz/panel/pull/8443))
* Fix `Video` pane rejecting URLs with query parameters ([#8440](https://github.com/holoviz/panel/pull/8440))
* Fix `Number` and `String` indicators defaulting to black in dark theme ([#8441](https://github.com/holoviz/panel/pull/8441))
* Ensure embedding works correctly with `.from_param()` ([#8445](https://github.com/holoviz/panel/pull/8445))

### 📦 Dependency Updates

* Bump `pyodide` to 0.29.3 ([#8446](https://github.com/holoviz/panel/pull/8446))

### 📚 Documentation

* Update ChatFeed OpenAI examples to SDK v1.0+ format ([#8426](https://github.com/holoviz/panel/pull/8426))
* Documentation link updates (croniter README) ([#8401](https://github.com/holoviz/panel/pull/8401))

### 🧪 Tests & Maintenance

* Use direct `html.escape` import for clarity ([#8409](https://github.com/holoviz/panel/pull/8409))
* Add tests for Button `on_click` parameter ([#8435](https://github.com/holoviz/panel/pull/8435))

## Version 1.8.7

This patch release reverts two changes that were made in 1.8.6 that turned out to be more disruptive than expected. Additionally it ensures that Tabulator automatically recalculates page sizes on resize and resolves issues with patched versions of Plotly.

### 🐛 Bug fixes

- Rerun Tabulator page size calculation on resize ([#8395](https://github.com/holoviz/panel/pull/8395))
- Fix issues with monkey-patched versions of Plotly ([#8397]](https://github.com/holoviz/panel/pull/8397))

### ⏪ Reverted

- Ensure `edit_readonly` resets both class- and instance-level parameters ([#8371](https://github.com/holoviz/panel/pull/8371))
- Validate ReactiveHTML missing id errors ([#8382](https://github.com/holoviz/panel/pull/8382))

## Version 1.8.6

This patch release includes several ESM and React-related fixes, UI behavior improvements, and enhanced robustness in form inputs and file handling. It also bumps key dependencies and improves support for custom deployments. Thanks to @philippjfr, @maximlt, @emunsing, @TheoMathurin, @dalthviz and @hoxbro for their contributions to this release!

### ✨ Enhancements

- Add `placeholder` parameter on `FloatInput` and `IntInput` ([#8360](https://github.com/holoviz/panel/pull/8360))
- Support for file extensions in `FileDropper.accepted_filetypes` ([#8380](https://github.com/holoviz/panel/pull/8380))
- Accept 2D arrays for stereo `Audio` ([#8381](https://github.com/holoviz/panel/pull/8381))

### 🐛 Bug Fixes

- Ensure collapsed `Card` still renders components to avoid child render issues ([#8274](https://github.com/holoviz/panel/pull/8274))
- **ESM & React Components**:
  - Fix errors when renamed parameters are linked on ESM components ([#8357](https://github.com/holoviz/panel/pull/8357))
  - Fix `rel_path` resolution in ESM components ([#8375](https://github.com/holoviz/panel/pull/8375))
  - Fix `autoreload` watcher setup for ESM apps ([#8361](https://github.com/holoviz/panel/pull/8361))
  - Delay removal of `ReactComponent` children until new ones are mounted ([#8358](https://github.com/holoviz/panel/pull/8358))
- Ensure `PathLike` is accepted for `requirements` in pyodide conversion calls ([#8366](https://github.com/holoviz/panel/pull/8366))
- Ensure `edit_readonly` resets both class- and instance-level parameters ([#8371](https://github.com/holoviz/panel/pull/8371))
- Fix `guest` endpoint validation at root path ([#8370](https://github.com/holoviz/panel/pull/8370))
- Don't attempt to refresh access token if there is no active user session ([#8384](https://github.com/holoviz/panel/pull/8384))
- Ensure OAuth state for user is reset after failing to refresh access token ([#8389](https://github.com/holoviz/panel/pull/8389))
- Ensure `config.design` value is respected by `Template` ([#8388](https://github.com/holoviz/panel/pull/8388))
- Improve robustness of `Tabulator.page_size` inference ([#8390](https://github.com/holoviz/panel/pull/8390))

### ⚠️ Compatibility & Deprecations

- Added compatibility for pandas 3.0 ([#8385](https://github.com/holoviz/panel/pull/8385))

### 📚 Documentation

- Update `Plotly` example to prevent flicker on load ([#8362](https://github.com/holoviz/panel/pull/8362))

### 🧪 Maintenance

- Bump `bokeh` to 3.8.2 in Django example app ([#8376](https://github.com/holoviz/panel/pull/8376))
- Bump `preact` to 10.26.10 ([#8367](https://github.com/holoviz/panel/pull/8367))
- Update pre-commit hooks ([#8363](https://github.com/holoviz/panel/pull/8363))

## Version 1.8.5

This release includes several fixes and enhancements for notebook stability, Tabulator behavior, ESM/ReactiveComponent handling, and Markdown rendering. It also adds documentation updates for FastAPI integration, app conversion guides, and the Panel roadmap.

### 🐛 Bug Fixes

- Fix error in notebook environments causing failure to run apps ([#8334](https://github.com/holoviz/panel/pull/8334))
- Prevent `Tabulator` from unintentionally reverting `show_index=False` back to `True` ([#8333](https://github.com/holoviz/panel/pull/8333))
- Ensure transformed param values are inherited by ESM components ([#8338](https://github.com/holoviz/panel/pull/8338))
- Ensure DataFrame objects can be referenced in Vega `datasets` ([#8330](https://github.com/holoviz/panel/pull/8330))
- Improve handling of code highlighting in `Markdown` pane ([#8331](https://github.com/holoviz/panel/pull/8331))
- Allow replacing child models inside `ReactiveESM` components ([#8348](https://github.com/holoviz/panel/pull/8348))

### 📚 Documentation

* Add **how-to guides** for converting Panel apps to **desktop and mobile apps** ([#8349](https://github.com/holoviz/panel/pull/8349))
* Update **FastAPI integration instructions** ([#8337](https://github.com/holoviz/panel/pull/8337))
* Publish updated **Roadmap for Panel v2 and beyond** ([#8339](https://github.com/holoviz/panel/pull/8339))

### 🧪 Maintenance & Build

* Use **trusted publisher** setup for NPM release
* Bump Node.js version used in build

## Version 1.8.4

Panel 1.8.4 includes key bug fixes and behavior improvements around event ordering, Tabulator interop, and Jupyter/Notebook usage. It also improves support for async usage, validation, and app routing—plus quality-of-life enhancements for both developers and users. Thanks to @philippjfr, @hoxbro, @maximlt, @ahuang11, @MarcSkovMadsen, @TheoMathurin, @ruoyu0088, and @dieterweber for your contributions to this release!

### ✨ Enhancements

- Add config toggle to disable Bokeh validation ([#8294](https://github.com/holoviz/panel/pull/8294))
- Allow `Tabulator.row_content` to be an async function ([#8309](https://github.com/holoviz/panel/pull/8309))
- Improve documentation and validation of `patch_value` ([#8312](https://github.com/holoviz/panel/pull/8312))
- Propagate layout-related parameters to `NestedSelect` ([#8317](https://github.com/holoviz/panel/pull/8317))

### 🐛 Bug Fixes

- Fix crash when emptying a `DataFrame` ([#8256](https://github.com/holoviz/panel/pull/8256))
- Ensure new Panel instance is always loaded ([#8293](https://github.com/holoviz/panel/pull/8293))
- Improve robustness of Bokeh/Panel notebook integration ([#8289](https://github.com/holoviz/panel/pull/8289))
- Fix notebook reading errors by explicitly using UTF-8 encoding ([#8304](https://github.com/holoviz/panel/pull/8304))
- Ensure `param.Action` only triggers one event ([#8305](https://github.com/holoviz/panel/pull/8305))
- Fix conflict when using both `ipywidgets` and `Tabulator` extensions ([#8308](https://github.com/holoviz/panel/pull/8308))
- Ensure discrete events (e.g. button clicks) are scheduled after change events ([#8311](https://github.com/holoviz/panel/pull/8311), [#8319](https://github.com/holoviz/panel/pull/8319))
- Reinstate application name as default index page title ([#8313](https://github.com/holoviz/panel/pull/8313))
- Redirect requests to the prefixed root when `--prefix` is set ([#8321](https://github.com/holoviz/panel/pull/8321))
- Ensure non-active `Tabs` are not clickable ([#8324](https://github.com/holoviz/panel/pull/8324))

### 🧪 Maintenance & Infrastructure

- Update Python/JS dependencies ([#8318](https://github.com/holoviz/panel/pull/8318))
- Fix type checking errors ([#8314](https://github.com/holoviz/panel/pull/8314))
- Pin `jupyterlite-core` temporarily ([#8315](https://github.com/holoviz/panel/pull/8315))
- Clean up `pixi.toml` project config ([#8303](https://github.com/holoviz/panel/pull/8303))

### ⚠️ Compatibility & Deprecations

- Heads up: Starting with Panel 1.9.0, pandas will no longer be installed by default. If your code depends on pandas and you were relying on Panel to install it implicitly, you’ll need to add it as an explicit dependency in your environment or project configuration.

## Version 1.8.3

This patch release brings targeted UI fixes, improves Python and Django compatibility, and enhances the developer and contributor experience. It also includes fixes for Tabulator, Pyodide, templates, and app interactivity, along with several documentation and robustness improvements. Many thanks to @ahuang11, @hoxbro, @maximlt, @MarcSkovMadsen, @Coderambling and  @philippjfr for their contributions to this release.

### ✨ Enhancements

- Align CSS variables between default and dark themes ([#8248](https://github.com/holoviz/panel/pull/8248))
- Ensure behavior of dynamically served apps is aligned with file based apps ([#8249](https://github.com/holoviz/panel/pull/8249))
- Add `export()` method to `Vega` pane ([#8266](https://github.com/holoviz/panel/pull/8266))
- Add official support for **Python 3.14** ([#8241](https://github.com/holoviz/panel/pull/8241))
- Add `render_policy="manual"` option for `JSComponent` ([#8285](https://github.com/holoviz/panel/pull/8285))
- Disable text selection when editing in `EditableTemplate` ([#8286](https://github.com/holoviz/panel/pull/8286))
- Prevent full text selection when replacing input values on `CodeEditor` ([#8262](https://github.com/holoviz/panel/pull/8262))

### 🐛 Bug Fixes

- Fix FastAPI bug where `pn.state.location` wasn’t retained ([#8283](https://github.com/holoviz/panel/pull/8283))
- Fix Tabulator popup container rendering issues ([#8247](https://github.com/holoviz/panel/pull/8247))
- Resolve issues with pipeline `next/previous` buttons ([#8273](https://github.com/holoviz/panel/pull/8273))
- Ensure ESM compilation uses `_esm` path ([#8245](https://github.com/holoviz/panel/pull/8245))
- Fix CORS issue with `turbine` data URL in Pyodide ([#8272](https://github.com/holoviz/panel/pull/8272))
- Ensure `ParamRef`, `ParamFunction`, and `ParamMethod` do not override styling ([#8264](https://github.com/holoviz/panel/pull/8264))
- Fix toggle behavior in `BootstrapTemplate` sidebar ([#8268](https://github.com/holoviz/panel/pull/8268))
- Minor robustness improvements for Bokeh model interop ([#8270](https://github.com/holoviz/panel/pull/8270))

### 📚 Documentation

- Minor enhancements to the [Panel Gallery](https://panel.holoviz.org/gallery/) deployment ([#8240](https://github.com/holoviz/panel/pull/8240))
- Update Django integration docs ([#8252](https://github.com/holoviz/panel/pull/8252))
- Clarify setup instructions ([#8255](https://github.com/holoviz/panel/pull/8255))
- Fix typo and layout issue in `README.md` ([#8287](https://github.com/holoviz/panel/pull/8287))
- Fix unclosed code block in `convert.md` ([#8280](https://github.com/holoviz/panel/pull/8280))

### 🧪 Infrastructure & Developer Experience

- Remove Bokeh metadata workaround related to Tornado ([#8243](https://github.com/holoviz/panel/pull/8243))
- Bump Django versions in example apps:

  - `4.2.22` → `4.2.25` ([#8226](https://github.com/holoviz/panel/pull/8226))
  - `4.2.22` → `4.2.26` in multi-apps example ([#8282](https://github.com/holoviz/panel/pull/8282))
- Add `setup-dev` command for easier local development ([#8277](https://github.com/holoviz/panel/pull/8277))
- Improve internal `_descendents` resolution for parameterized classes ([#8284](https://github.com/holoviz/panel/pull/8284))
- Add `__panel__` stub method to `PyComponent` ([#8271](https://github.com/holoviz/panel/pull/8271))

## Version 1.8.2

This patch release focuses on polishing the user experience, fixing regressions, and improving documentation, particularly around app deployment and Tabulator interactivity. It includes several frontend and CSS tweaks, pyodide compatibility fixes, and two new deployment guides for **Anaconda Notebooks** and **PythonAnywhere**. Thanks to @philippjfr, @maximlt, @etihwo, @MarcSkovMadsen, and @Coderambling for their contributions to this release.

### ✨ Enhancements

- Allow custom control over Tabulator editable rows using `JSCode` ([#8204](https://github.com/holoviz/panel/pull/8204))
- Improve UI discoverability on `EditableTemplate` ([#8206](https://github.com/holoviz/panel/pull/8206))
- Set pointer cursor on "Connection Lost" toast notification ([#8209](https://github.com/holoviz/panel/pull/8209))
- Serve `index.html` automatically when serving a static directory ([#8222](https://github.com/holoviz/panel/pull/8222))

### 🐛 Bug Fixes

- Ensure Tabulator does not break if other components don't correctly initialize ([#8212](https://github.com/holoviz/panel/pull/8212))
- Fix Pyodide `jsnull` value conversion in Bokeh JSON patches ([#8217](https://github.com/holoviz/panel/pull/8217))
- Fix regression causing column headers not to stretch properly across layout ([#8219](https://github.com/holoviz/panel/pull/8219))
- Ensure `config.npm_cdn` is respected ([#8233](https://github.com/holoviz/panel/issues/8233))
- Ensure bundled pyodide resources use correct path separator ([#8230](https://github.com/holoviz/panel/pull/8230))
- Ensure pyodide resource bundle is only generated if necessary ([#8234](https://github.com/holoviz/panel/pull/8234))
- Ensure pyodide session is registered as loaded ([#8235](https://github.com/holoviz/panel/pull/8234))

### 📚 Documentation

- Add how-to guide on deploying Panel apps on [**Anaconda Notebooks**](https://notebooks.anaconda.cloud) ([#8207](https://github.com/holoviz/panel/pull/8207))
- Add how-to guide on deploying Panel apps on [**PythonAnywhere**](https://www.pythonanywhere.com/) ([#8216](https://github.com/holoviz/panel/pull/8216))
-  Update `Plotly.ipynb` to reflect current Plotly version and correct doc URLs ([#8214](https://github.com/holoviz/panel/pull/8214), [#8203](https://github.com/holoviz/panel/pull/8203))
- Add missing Anaconda logo to documentation ([#8208](https://github.com/holoviz/panel/pull/8208))
- Add how-to guide on using `uv` to distribute Panel apps and dependencies ([#8205](https://github.com/holoviz/panel/pull/8205))

## Version 1.8.1

Many thanks to [@ATL2001](https://github.com/ATL2001) (first contribution), [@Coderambling](https://github.com/Coderambling), [@philippjfr](https://github.com/philippjfr), and [@hoxbro](https://github.com/hoxbro) for their contributions.

### Enhancements

- Add configuration to disable container popup ([#8200](https://github.com/holoviz/panel/pull/8200))

### Bug Fixes

- Ensure Tabulator empty column has no width ([#8193](https://github.com/holoviz/panel/pull/8193))
- Add UTC timezone to default time for croniter ([#8199](https://github.com/holoviz/panel/pull/8199))

### Documentation

- Update indicators_performance.md to fix typo ([#8192](https://github.com/holoviz/panel/pull/8192))

## Version 1.8.0

This release brings a wide range of new features, enhancements, and compatibility improvements. Highlights include support for `JSCode` in ECharts and Tabulator, reworked WebSocket reconnection, and the ability to bundle resources into WASM apps, and numerous bug fixes to improve stability across components and templates. It also includes compatibility updates for **Bokeh 3.8** and several improvements for use in **Pyodide**, **JupyterLite**, and **authentication-based deployments**. Many thanks to our returning contributors @dalthviz and @etihwo, a very warm welcome to our new contributors @c-meier and @flxmr and as usual many thanks to our core team including @maximlt, @hoxbro, @ahuang11, @MarcSkovMadsen and @philippjfr.

### 🚀 Features

- Support for inline JavaScript functions in `ECharts` and `Tabulator` via `JSCode` wrapper ([#8162](https://github.com/holoviz/panel/pull/8162))
- Add support for reconnecting to a session after network disruption ([#8120](https://github.com/holoviz/panel/pull/8120))
- Add support for `AVIF` images ([#8164](https://github.com/holoviz/panel/pull/8164))
- Add support for bundling local resources into WASM apps ([#8181](https://github.com/holoviz/panel/pull/8181))

### ✨ Enhancements

- Improve `.from_param()` behavior and error messages ([#8047](https://github.com/holoviz/panel/pull/8047), [#8079](https://github.com/holoviz/panel/pull/8079))
- Add `--reuse-sessions warm` option to reduce session cold starts ([#8087](https://github.com/holoviz/panel/pull/8087))
- Enable event dispatch immediately after WebSocket connect ([#8101](https://github.com/holoviz/panel/pull/8101))
- Improve error message display in `LiteralInput` ([#8102](https://github.com/holoviz/panel/pull/8102))
- Allow `hold` usage from a thread ([#8113](https://github.com/holoviz/panel/pull/8113))
- Improve uniformity and consistency in `Tabulator` column configuration ([#8127](https://github.com/holoviz/panel/pull/8127))
- Trigger `param.Event` correctly on value change ([#8148](https://github.com/holoviz/panel/pull/8148))
- Allow registering external `extension_cdn` for JS resources ([#8175](https://github.com/holoviz/panel/pull/8175))
- Allow overriding the `default_widgets` on `HoloViews` pane ([#8186](https://github.com/holoviz/panel/pull/8186))

### 🐛 Bug Fixes

- Ensure `Terminal` resizes correctly ([#8109](https://github.com/holoviz/panel/pull/8109))
- Bundle correct `AceEditor` version ([#8111](https://github.com/holoviz/panel/pull/8111))
- Remove `bokeh-sampledata` dependency from Pyodide builds ([#8138](https://github.com/holoviz/panel/pull/8138))
- Correct resource handling when resources are symlinked ([#8143](https://github.com/holoviz/panel/pull/8143))
- Correct behavior when `FileDownload` resets cursor before reading ([#8154](https://github.com/holoviz/panel/pull/8154))
- Fix handling of `NaT` values ([#8156](https://github.com/holoviz/panel/pull/8156))
- Apply template design after rendering template ([#8155](https://github.com/holoviz/panel/pull/8155))
- Prevent `select-all` checkbox from being hidden in Material theme ([#8147](https://github.com/holoviz/panel/pull/8147))
- Fix handling of exclusive bounds in `Param` widgets ([#8165](https://github.com/holoviz/panel/pull/8165))
- Fix layout of `Card` headers with `row` flex mode ([#8166](https://github.com/holoviz/panel/pull/8166))
- Uncap height of children in scrollable `Column` layouts ([#8167](https://github.com/holoviz/panel/pull/8167))
- Fix errors in `ECharts` when chart has already been destroyed ([#8168](https://github.com/holoviz/panel/pull/8168))
- Fix `Tabulator` filter behavior with list-based filters ([#8169](https://github.com/holoviz/panel/pull/8169))
- Allow `Card` to overflow container ([#8170](https://github.com/holoviz/panel/pull/8170))
- Fix `pyodide` model syncing ([#8174](https://github.com/holoviz/panel/pull/8174))

### ⚠️ Deprecations

- Removed `panel.io.model.hold` (was moved to `panel.io.document.hold` in 1.6.0) ([#8188](https://github.com/holoviz/panel/pull/8188))
- Deprecated `panel.chat.langchain.PanelCallbackHandler` (to be removed in 1.9.0) ([#8188](https://github.com/holoviz/panel/pull/8188))

### 📦 Compatibility & Infrastructure

- Update component versions ([#7447](https://github.com/holoviz/panel/pull/7447))
  - `DeckGL` version from 9.0.20 to 9.1.14
  - `ECharts` version from 5.6.0 to 6.0.0
  - `KaTeX` version from 0.6.0 to 0.16.22
  - `Perspective` version from 3.6.1 to 3.8.0
  - `Plotly` version from 3.0.1 to 3.1.0
  - `Vega` version from 5 to 6.1.2 and vega-lite dependency from 5 to 6.3.0
  - `Vizzu` version from 0.15 to 0.17.1
- Drop support for Bokeh 3.5 and 3.6 ([#8116](https://github.com/holoviz/panel/pull/8116))
- Full compatibility with **Bokeh 3.8** ([#8160](https://github.com/holoviz/panel/pull/8160))

### 📚 Documentation

- Add guide for using WebSocket comms ([#7952](https://github.com/holoviz/panel/pull/7952))
- Update links for Tabulator ([#8126](https://github.com/holoviz/panel/pull/8126))
- Align component parameter reference documentation ([#8152](https://github.com/holoviz/panel/pull/8152))

## Version 1.7.5

This patch release brings a number of important bug fixes and refinements, including improved modal behavior, Param integration fixes for ESM, and security hardening of authentication templates. Thanks to @harmvanderheijden, @marcskovmadsen, @maximlt, and @philippjfr for their contributions.

### Enhancements

- Improve `.from_param()` error messages ([#8047](https://github.com/holoviz/panel/pull/8047))
- Add `--reuse-sessions warm` option to preload and cache apps before first use ([#8087](https://github.com/holoviz/panel/pull/8087))

### Security

- Fix XSS vulnerabilities in login and OAuth error templates by escaping user-controlled input ([#8049](https://github.com/holoviz/panel/pull/8049))

### Bug Fixes

- Fix `value_throttled` handling in Param panes ([#8057](https://github.com/holoviz/panel/pull/8057))
- Prevent `AutocompleteInput` from resetting when `restrict=False` ([#8056](https://github.com/holoviz/panel/pull/8056))
- Fix callback cleanup for `--reuse_sessions` mode ([#8052](https://github.com/holoviz/panel/pull/8052))
- Reset `param.Event` state on ESM components ([#8054](https://github.com/holoviz/panel/pull/8054))
- Allow `Player` components to start upon initialization ([#8058](https://github.com/holoviz/panel/pull/8058))
- Fix modal dialog stacking and focus behavior in VanillaTemplate ([#8059](https://github.com/holoviz/panel/pull/8059), [#8060](https://github.com/holoviz/panel/pull/8060))
- Avoid errors in `Tabulator` when editing DataFrames with `pd.NA` values ([#8068](https://github.com/holoviz/panel/pull/8068))
- Add guard for undefined `url` in `ImportedStyleSheet` ([#8071](https://github.com/holoviz/panel/pull/8071))
- Ensure session token payload is correctly updated when reusing sessions ([#8072](https://github.com/holoviz/panel/pull/8072))
- Ensure `--reuse-sessions` caches the `--index` app correctly ([#8073](https://github.com/holoviz/panel/pull/8073))
- Add debounce logic to `ModelChanged` events in Pyodide to improve performance and prevent redundant updates ([#8077](https://github.com/holoviz/panel/pull/8077))
- Ensure `Layoutable` params propagate to HoloViews plots ([#8078](https://github.com/holoviz/panel/pull/8078))
- Fix regression in handling `param.Action` in `.from_param()` utility ([#8079](https://github.com/holoviz/panel/pull/8079))
- Ensure `LoadingSpinner.visible` correctly hides the component ([#8081](https://github.com/holoviz/panel/pull/8081))
- Ensure `JSONEditor` triggers on re-ordering of nodes ([#8086](https://github.com/holoviz/panel/pull/8086))
- Fix `JSONEditor` menu option to improve usability ([#8085](https://github.com/holoviz/panel/pull/8085))

### Documentation

- Add **websocket communication how-to guide** to documentation ([#7952](https://github.com/holoviz/panel/pull/7952))
- Add note about increasing proxy buffer size for OAuth behind reverse proxies ([#8084](https://github.com/holoviz/panel/pull/8084))

### Maintenance

- Fix gallery deployment automation ([#8055](https://github.com/holoviz/panel/pull/8055))

## Version 1.7.4

This patch release introduces small but impactful security, compatibility, and usability improvements. It enhances OAuth behavior, adds byte support for the PDF pane, and fixes several rendering and import issues across backends and components. Thanks to @ahuang11, @dalthviz, @MarcSkovMadsen, and @philippjfr for their contributions.

### Enhancements

- Add support for `bytes` input to the `PDF` pane ([#8044](https://github.com/holoviz/panel/pull/8044))
- Add `logout_url` for Auth0 to OAuth error page template ([#8036](https://github.com/holoviz/panel/pull/8036))

### Security

- Add authentication to files served from `--static-dirs` ([#8042](https://github.com/holoviz/panel/pull/8042))
- Escape error messages shown on the OAuth error page fixing XSS vulnerability ([#8043](https://github.com/holoviz/panel/pull/8043))

### Bug Fixes

- Ensure `ReactComponent` forces a re-render after render step ([#8037](https://github.com/holoviz/panel/pull/8037))
- Fix `this.mouse` bug in `ECharts` implementation ([#8041](https://github.com/holoviz/panel/pull/8041))
- Fix incorrect import path in Django integration docs (`bokehjsdir` → `bokehjs_path`) ([#8040](https://github.com/holoviz/panel/pull/8040))
- Update Bokeh/FastAPI extra dependency pin to ensure compatibility ([#8039](https://github.com/holoviz/panel/pull/8039))

## Version 1.7.3

This patch release includes several critical stability improvements, JavaScript race condition fixes, and developer experience enhancements. It also introduces small but helpful UI features such as exception copying and better error feedback in CLI and ESM workflows. Many thanks to contributors @etihwo, @bsdz, @Coderambling, @hoxbro, @philippjfr, and @MarcSkovMadsen.

### Enhancements

- Add “Copy to Clipboard” button for exceptions in the UI ([#8034](https://github.com/holoviz/panel/pull/8034))
- Enable MathJax rendering if the extension is available ([#8004](https://github.com/holoviz/panel/pull/8004))
- Allow setting a custom title for `Tabulator` multi-index columns ([#8008](https://github.com/holoviz/panel/pull/8008))
- Improve feedback in `panel compile` and reactive ESM workflows ([#8012](https://github.com/holoviz/panel/pull/8012), [#8010](https://github.com/holoviz/panel/pull/8010))
- Ensure exceptions are printed to the command line in development mode ([#8022](https://github.com/holoviz/panel/pull/8022))

### Bug Fixes

- Guard against race conditions in `DeckGL` during resize ([#8031](https://github.com/holoviz/panel/pull/8031))
- Prevent errors when `client_comm` is undefined in some JS execution contexts ([#8030](https://github.com/holoviz/panel/pull/8030), [#8033](https://github.com/holoviz/panel/pull/8033))
- Fix dark theme background issue in `MultiChoice` widget ([#8014](https://github.com/holoviz/panel/pull/8014))
- Avoid rendering Plotly components if container is not yet defined and prevent layout boomeranging ([#8021](https://github.com/holoviz/panel/pull/8021))
- Ensure React `useState` callbacks are registered only once ([#8023](https://github.com/holoviz/panel/pull/8023))
- Support `Path` objects in stylesheet definition ([#8026](https://github.com/holoviz/panel/pull/8026))

## Version 1.7.2

This patch release includes a number of important bug fixes, optimizations, and compatibility updates, particularly for React and ESM-based components. It also includes enhancements to the Tabulator table and more robust support for Audio/Video panes. Many thanks to @etihwo for his continued contributions and the maintainer team @hoxbro and @philippjfr.

### Enhancements

- Support for passing `bytes` and `BytesIO` objects to `Audio` and `Video` panes ([#7963](https://github.com/holoviz/panel/pull/7963))
- Add header tooltips to `Tabulator` ([#7988](https://github.com/holoviz/panel/pull/7988))
- Optimize layout calculations for ESM components ([#7989](https://github.com/holoviz/panel/pull/7989))
- Allow nested `ReactComponent`s to bypass Shadow DOM ([#7991](https://github.com/holoviz/panel/pull/7991))
- Support `--ico-path` CLI option to support explicit .ico path specification ([#7992](https://github.com/holoviz/panel/pull/7992))
- Loosen parameter type for `ReactiveExpr.widget_layout` ([#7964](https://github.com/holoviz/panel/pull/7964))
- Automatically unblock Comm on WebSocket re-connect ([#7986](https://github.com/holoviz/panel/pull/7986))

### Bug Fixes

- Fix `Tabulator` fast design and fix styling issues ([#7956](https://github.com/holoviz/panel/pull/7956))
- Keep reference state consistent after Pyodide syncing ([#7966](https://github.com/holoviz/panel/pull/7966))
- Ensure correct model is used when determining if a link is set up ([#7968](https://github.com/holoviz/panel/pull/7968))
- Do not dispatch events on hold/unhold when the document is uninitialized ([#7972](https://github.com/holoviz/panel/pull/7972))
- Ensure theming does not error on `PyComponent` ([#7975](https://github.com/holoviz/panel/pull/7975))
- Prevent stylesheet patch from dispatching during initial load ([#7978](https://github.com/holoviz/panel/pull/7978))
- Fix caching issue for ESM render modules ([#7990](https://github.com/holoviz/panel/pull/7990))
- Correct initialization behavior of `ReactComponent` ([#7996](https://github.com/holoviz/panel/pull/7996))
- Fix threading race condition when applying consecutive updates to `Param` widgets ([#8003](https://github.com/holoviz/panel/issues/8003))

## Version 1.7.1

This patch release adds a new option to disable `FileDropper` previews and fixes a regression when updating `Column` children in Bokeh<3.7. Additionally it includes a number of documentation improvements. Many thanks to our returning contributors @dalthviz, @emmanuel-ferdman, @MarcSkovMadsen, and @hoxbro

### Enhancements

-  Add option to disable FileDropper previews ([#7944](https://github.com/holoviz/panel/pull/7944))
- `--index-titles` help string typo fix and don't call `title` on user input ([#7935](https://github.com/holoviz/panel/pull/7935))

### Bug fixes

- Migrate to correct logger interface ([#7931](https://github.com/holoviz/panel/pull/7931))
- Column updates not working for Bokeh<3.7 ([#7948](https://github.com/holoviz/panel/pull/7948))

### Documentation

- Fix image links in Azure documentation ([#7938](https://github.com/holoviz/panel/pull/7938))


## Version 1.7.0

This minor release is not as jam-packed as previous minor releases but adds a number of quality of life improvements, bug fixes and features along with version and compatibility updates for a number of JS dependencies. Many thanks to some of our more frequent contributors @dalthviz, @etihwo, our new contributor @emmanuel-ferdman and our maintainers @Hoxbro, @MarcSkovMadsen and @philippjfr.

### Features

- Add a secondary (right) sidebar to the `FastListTemplate` ([#7774](https://github.com/holoviz/panel/pull/7774))
- Add `Date(Time)Picker.allowInput` option ([#7886](https://github.com/holoviz/panel/pull/7886))
- Add `Markdown.disable_anchors` option ([#7902](https://github.com/holoviz/panel/pull/7902))
- Add `config.cache_path` variable to configure default location for diskcache ([#7903](https://github.com/holoviz/panel/pull/7903))
- Support custom cookie path ([#7911](https://github.com/holoviz/panel/pull/7911))
- Allow customizing index page titles with `--index-titles` CLI option ([#7916](https://github.com/holoviz/panel/pull/7916))
- Add `Image.target` option to configure where to open `link_url` ([#7924](https://github.com/holoviz/panel/pull/7924))

### Enhancements

- Display parameter name in error messages ([#7879](https://github.com/holoviz/panel/pull/7879))
- Improve Material design styling ([#7891](https://github.com/holoviz/panel/pull/7891), [#7917](https://github.com/holoviz/panel/pull/7917))
- Improve logic for computing Tabulator page size automatically ([#7915](https://github.com/holoviz/panel/pull/7915))

### Versions and Compatibility

- Bump Ace `CodeEditor` version 1.40.1 and add themes ([#7874](https://github.com/holoviz/panel/pull/7874))
- Bump pyodide version to 0.27.5 ([#7905](https://github.com/holoviz/panel/pull/7905))
- Bump `ECharts` version to 5.6.0 ([#7905](https://github.com/holoviz/panel/pull/7905))
- Bump `JSONEditor` version to 10.2.0 ([#7905](https://github.com/holoviz/panel/pull/7905))
- Bump `Perspective` version to 3.6.1 ([#7919](https://github.com/holoviz/panel/pull/7919))

### Bug fixes

- Deduplicate components before compiling ([#7887](https://github.com/holoviz/panel/pull/7887))
- Avoid boomeranging of events after `hold` is applied ([#7892](https://github.com/holoviz/panel/pull/7892))
- Handle .ico image base64 mime-type correctly ([#7894](https://github.com/holoviz/panel/pull/7894))
- Ensure `FileDropper` height is not limited ([#7898](https://github.com/holoviz/panel/pull/7898))
- Ensure correct stylesheet cache is used by theme hooks when component is shared between sessions ([#7896](https://github.com/holoviz/panel/pull/7896))
- Reset `BaseTemplate._documents` correctly on autoreload ([#7897](https://github.com/holoviz/panel/pull/7897))
- Ensure widget CSS is loaded correctly when server path is prefixed ([#7900](https://github.com/holoviz/panel/pull/7900))
- Correct display `Tabulator` with multi index and multi index column ([#7907](https://github.com/holoviz/panel/pull/7907))
- Ensure stretch and scale sizing_mode does not cause overflow in container ([#7928](https://github.com/holoviz/panel/pull/7928))

### Documentation

- Document caching of dependencies by combining `cache` with `depends` ([#7876](https://github.com/holoviz/panel/pull/7876))
- Remove deprecated keyword in doc for `DateRangeSlider` and `DateTimeRangSlider` ([#7893](https://github.com/holoviz/panel/pull/7893))
- Add guidance on troubleshooting OAuth issues ([#7921](https://github.com/holoviz/panel/pull/7921))

## Version 1.6.3

This release introduces a number of performance improvements related to rendering of children in layouts and ESM components, a number of bug fixes and a number of documentation improvements. We are pleased to welcome @malemburg as a new contributor and want to thank @s-alexey, @Coderambling, @etihwo and our core maintainer team including @hoxbro, @ahuang11, @MarcSkovMadsen and @philippjfr for their contributions to this release.

### Enhancements

- Implement smarter `Column` child rendering [#7846](https://github.com/holoviz/panel/pull/7846)
- Optimize `ReactComponent` child renders [#7828](https://github.com/holoviz/panel/pull/7828)
- Add `indent` and `soft_tabs` options to `CodeEditor` [#7831](https://github.com/holoviz/panel/pull/7831)
- Allow creating `Param.widget` without instantiating object, speeding up `Widget.from_param` [#7867](https://github.com/holoviz/panel/pull/7867)

### Bug fixes

- Fix handling of React based `AnyWidgetComponent` types [#7820](https://github.com/holoviz/panel/pull/7820)
- Cache ESM render modules [#7827](https://github.com/holoviz/panel/pull/7827)
- Check for `None` in `select` function for `PyComponent` [#7837](https://github.com/holoviz/panel/pull/7837)
- Fix for `AttributeError` in `auth.py:CodeChallenge` OAuth login [#7844](https://github.com/holoviz/panel/pull/7844)
- Fix error when `old_objects` is empty in `_get_objects()` [#7842](https://github.com/holoviz/panel/pull/7842)
- Ensure `ReactiveESM` renders elements [#7853](https://github.com/holoviz/panel/pull/7853)
- Ensure ESM shared resources are watched properly [#7856](https://github.com/holoviz/panel/pull/7856)
- Fix Material design `Tabulator` header color [#7855](https://github.com/holoviz/panel/pull/7855)
- Ensure current view and selection lookups on `Tabulator` handle `None` case [#7858](https://github.com/holoviz/panel/pull/7858)
- Ensure `Modal` events are targeted to correct model [#7860](https://github.com/holoviz/panel/pull/7860)
- Ensure `ChatFeed` has inherent height [#7861](https://github.com/holoviz/panel/pull/7861)
- Ensure `Markdown` code blocks are always left aligned [#7862](https://github.com/holoviz/panel/pull/7862)
- Gracefully handle `ECharts` delayed rendering [#7869](https://github.com/holoviz/panel/pull/7869)

### Documentation

- List version agnostic wheel URLs in WASM standalone docs [#7857](https://github.com/holoviz/panel/pull/7857)
- Correct `ClassSelector` keyword in `build_todo.md` [#7819](https://github.com/holoviz/panel/pull/7819)
- Fix documentation of `--oauth-extra-params` [#7865](https://github.com/holoviz/panel/pull/7865)
- Fix minor issues in FastAPI docs [#7866](https://github.com/holoviz/panel/pull/7866)
- Clarify OAuth redirect uri [#7868](https://github.com/holoviz/panel/pull/7868)
- Add section in load balancing about Bokeh extensions ([#7832](https://github.com/holoviz/panel/pull/7832))

## Version 1.6.2

This release primarily introduces improvements for ESM and React components and refactoring to make it easy to subclass existing components. This is an effort to make it easier to provide alternative implementations for Panel components. Additionally this release includes compatibility for Bokeh 3.7, bug fixes for `TextEditor` and a variety of other bug fixes. Many thanks to our new contributor @s-alexey, our returning contributors @Coderambling and the core maintainer team including @Hoxbro, @ahuang11 and @philippjfr.

### Enhancements

- Make it easier to subclass components ([#7730](https://github.com/holoviz/panel/pull/7730), [#7744](https://github.com/holoviz/panel/pull/7744), [#7785](https://github.com/holoviz/panel/pull/7785))
- Allow `model.useState` in `ReactComponent`s  to reference nested parameter values ([#7743](https://github.com/holoviz/panel/pull/7743))
- Allow providing shared ESM modules ([#7757](https://github.com/holoviz/panel/pull/7757))
- Allow defining root node for `ReactComponent` ([#7787](https://github.com/holoviz/panel/pull/7787))
- Improve pretty printing in `HoloViews` pane ([#7775](https://github.com/holoviz/panel/pull/7775))
- Allow serializing joint dict/Parameterized types on `DataModel` ([#7789](https://github.com/holoviz/panel/pull/7789))
- Improve ListLike and NamedListLike to better match Python list behavior ([#7794](https://github.com/holoviz/panel/pull/7794))
- Improve rendering of ReactComponent children ([#7802](https://github.com/holoviz/panel/pull/7802))
- Allow overriding Param input widgets ([#7813](https://github.com/holoviz/panel/pull/7813))

### Performance

- Avoid redundant list operations in ListLike ([#7764](https://github.com/holoviz/panel/pull/7764))
- Optimize ipywidget reference transform ([#7778](https://github.com/holoviz/panel/pull/7778))

### Bug fixes

- Correctly handle empty source files ([#7732](https://github.com/holoviz/panel/pull/7732))
- Add extra guard around `get_ipython` check ([#7734](https://github.com/holoviz/panel/pull/7734))
- Ensure `ReactComponent` children are sized correctly ([#7741](https://github.com/holoviz/panel/pull/7741))
- Ensure `ChatStep` does not toggle from failed to success ([#7742](https://github.com/holoviz/panel/pull/7742))
- Ensure `Feed` and scrollable layout children heights are not fixed ([#7747](https://github.com/holoviz/panel/pull/7747))
- Declare more `Child` parameters on various components ([#7749](https://github.com/holoviz/panel/pull/7749))
- Do not sync parameters mapped to None on on ESM components ([#7750](https://github.com/holoviz/panel/pull/7750), [#7753](https://github.com/holoviz/panel/pull/7753))
- Always include esm.css for ESM components ([#7752](https://github.com/holoviz/panel/pull/7752))
- Do not duplicate stylesheets (d133eb9)
- Ensure `ChatStep` text does not overflow container ([#7770](https://github.com/holoviz/panel/pull/7770))
- Refactor `ChatFeed` post hook ensuring it processes correct message ([#7722](https://github.com/holoviz/panel/pull/7722))
- Ensure hooks are applied to root components with `Fast` design ([#7777](https://github.com/holoviz/panel/pull/7777))
- Ensure resource mode is set in notebooks ([#7776](https://github.com/holoviz/panel/pull/7776))
- Clear state cookie if OAuth access token expired and can't be refreshed ([#7780](https://github.com/holoviz/panel/pull/7780))
- Fix formatting in `TextEditor` widget ([#7739](https://github.com/holoviz/panel/pull/7739))
- Use Ace version with no require.js dependency ([#7781](https://github.com/holoviz/panel/pull/7781))
- Ensure multiple sequential notifications render ([#7790](https://github.com/holoviz/panel/pull/7790))
- Style correct column when frozen `Tabulator` column is an index ([#7792](https://github.com/holoviz/panel/pull/7792))
- Ensure IconButton tooltip timer is cleared on multiple mouseenter events ([#7798](https://github.com/holoviz/panel/pull/7798))
- Ensure pre-processors are applied to ESM children ([#7799](https://github.com/holoviz/panel/pull/7799))
- Ensure outputs are laid out correctly after initial render of `EditableTemplate` ([#7816](https://github.com/holoviz/panel/pull/7816))
- Fix regressiong related to providing Path to ESM component stylesheets ([#7809](https://github.com/holoviz/panel/pull/7809))

### Compatibility

- Compatibility with Bokeh 3.7 ([#7724](https://github.com/holoviz/panel/pull/7724), [#7815](https://github.com/holoviz/panel/pull/7815))
- Update `TextEditor` widget to Quill.js 2.0.2 ([#7739](https://github.com/holoviz/panel/pull/7739))
- Update `Plotly` pane to Plotly.js 3.0.1 ([#7731](https://github.com/holoviz/panel/pull/7731))

### Documentation

- Incorrect hover text for max_width and max_height: both said Minimum instead of Maximum ([#7729](https://github.com/holoviz/panel/pull/7729))
- Various minor documentation updates ([#7719](https://github.com/holoviz/panel/pull/7719), [#7738](https://github.com/holoviz/panel/pull/7738), [#7746](https://github.com/holoviz/panel/pull/7746), [#7755](https://github.com/holoviz/panel/pull/7755), [#7760](https://github.com/holoviz/panel/pull/7760), [#7761](https://github.com/holoviz/panel/pull/7761), [#7763](https://github.com/holoviz/panel/pull/7763))

## Version 1.6.1

This patch release primarily addresses issues running Panel behind a reverse proxy, improves the developer experience of working with custom ESM bundles and adds compatibility for Plotly 6.0. Congratulations to @fabiovincenzi and @pankajp for their first contribution fixing inlining of stylesheets. Many thanks to to our returning contributors @ceball, @Azaya89 and @Coderambling as well as our core developer team including @ahuang11, @Maximlt, @hoxbro and @philippjfr for contributing to this release.

### Enhancements

- Add `ChatFeed.scroll_to` method ([#7671](https://github.com/holoviz/panel/pull/7671))
- Implement watch feature for `panel compile` command ([#7683](https://github.com/holoviz/panel/pull/7683))
- Allow ESM components to load CSS bundles ([#7685](https://github.com/holoviz/panel/pull/7685), [#7691](https://github.com/holoviz/panel/pull/7691))
- Generalize `ReactiveESM.select` so children are automatically detected ([#7699](https://github.com/holoviz/panel/pull/7699))

### Bug fixes

- Ensure errors in sync periodic callbacks are logged ([#7665](https://github.com/holoviz/panel/pull/7665))
- Reset `visible_range` when `Feed.objects` are updated ([#7673](https://github.com/holoviz/panel/pull/7673))
- Ensure ESM bundles correctly resolve component implementations ([#7684](https://github.com/holoviz/panel/pull/7684), [#7698](https://github.com/holoviz/panel/pull/7698))
- Fix default avatar in send/stream ([#7677](https://github.com/holoviz/panel/pull/7677))
- Ensure index redirects are relative to fix index page behind a reverse proxy ([#7704](https://github.com/holoviz/panel/pull/7704))
- Ensure root_url is correctly determined during auth ([#7680](https://github.com/holoviz/panel/pull/7680))
- Ensure the modal is on top in EditableTemplate ([#7710](https://github.com/holoviz/panel/pull/7710))
- Ensure Tabulator selection is recalculated after filtering ([#7712](https://github.com/holoviz/panel/pull/7712))
- Fix custom login endpoints ([#7714](https://github.com/holoviz/panel/pull/7714))
- Ensure type checkers can correctly infer extension argument types ([#7709](https://github.com/holoviz/panel/pull/7709))
- Ensure custom components and extensions respect resource mode in notebooks ([#7701](https://github.com/holoviz/panel/pull/7701), [#7716](https://github.com/holoviz/panel/pull/7716))
- Ensure in process events are cleaned up after they are applied ([#7717](https://github.com/holoviz/panel/pull/7717))

### Compatibility

- Compatibility with Plotly 6.0 ([#7681](https://github.com/holoviz/panel/pull/7681), [#7682](https://github.com/holoviz/panel/pull/7682))
- Bump pyodide version to 0.27.2 and PyScript version to 2025.2.1 ([#7718](https://github.com/holoviz/panel/pull/7718))

### Docs

- Add links to other HoloViz libraries to the sidebar ([#7674](https://github.com/holoviz/panel/pull/7674))
- Minor documentation fixes ([#7664](https://github.com/holoviz/panel/pull/7664), [#7668](https://github.com/holoviz/panel/pull/7668), [#7692](https://github.com/holoviz/panel/pull/7692))

## Version 1.6.0

This release adds a number of features including a standalone `Modal` component, the ability to infer widget parameters from values, and the ability to easily edit a `ChatMessage`. Additionally it includes a number of enhancements for styling, particularly in dark themes, other enhancements for chat components and a large number of bug fixes. Many thanks for our returning contributor @kdheepak, our new contributors @pgierz, @jonatantreijs and @etihwo, and of course the whole maintainer team including @ahuang11, @MarcSkovMadsen @hoxbro, @maximlt and @philippjfr.

### Features

- Add PAM authentication support ([#6861](https://github.com/holoviz/panel/pull/6861))
- Add `Widget.from_values` method ([#7033](https://github.com/holoviz/panel/pull/7033))
- Add a standalone `Modal` layout ([#7083](https://github.com/holoviz/panel/pull/7083))
- Introduces `ChatMessage` and `ChatFeed` edit functionality ([#7559](https://github.com/holoviz/panel/pull/7559))

### Enhancements

- Allow `ChatFeed.callback_exception` to accept a callable and 'traceback' (alias for verbose) ([#7558](https://github.com/holoviz/panel/pull/7558))
- Fix Accordion active_header_background in dark theme ([#7576](https://github.com/holoviz/panel/pull/7576))
- Increase default max character limit on `ChatAreaInput` ([#7562](https://github.com/holoviz/panel/pull/7562))
- Fix chat message alignment issues ([#7563](https://github.com/holoviz/panel/pull/7563))
- Make `Markdown` pane line breaking behavior configurable ([#7582](https://github.com/holoviz/panel/pull/7582))
- Improve styling of chat components in dark theme ([#7601](https://github.com/holoviz/panel/pull/7601), [#7602](https://github.com/holoviz/panel/pull/7602))
- Automatically scroll when streaming to `ChatFeed` and `ChatStep` ([#7608](https://github.com/holoviz/panel/pull/7608))
- Add support for remote filesystems on `FileSelector` ([#7618](https://github.com/holoviz/panel/pull/7618))
- Add support for `FigureWidget` events on `Plotly` pane ([#7654](https://github.com/holoviz/panel/pull/7654), [#7662](https://github.com/holoviz/panel/pull/7662))

### Bug fixes

- Fix Azure Oauth issues ([#7587](https://github.com/holoviz/panel/pull/7587))
- Correctly display file not found paths in `panel convert` ([#7589](https://github.com/holoviz/panel/pull/7589))
- Fix `Tabulator.patch` when table is filtered ([#7621](https://github.com/holoviz/panel/pull/7621))
- Ensure `esbuild` can be detected on windows during `panel compile` ([#7625](https://github.com/holoviz/panel/pull/7625))
- Fix various issues styling `Tabulator` when it is wider than the viewport ([#7626](https://github.com/holoviz/panel/pull/7626))
- Fix resource loading when serving Panel app on nested FastAPI endpoint ([#7627](https://github.com/holoviz/panel/pull/7627))
- Fix `panel oauth-secret` command ([#7628](https://github.com/holoviz/panel/pull/7628))
- Ensure fonts are applied to `NotificationArea` ([#7633](https://github.com/holoviz/panel/pull/7633))
- Handle session context where session is not defined ([#7634](https://github.com/holoviz/panel/pull/7634))
- Ensure `CompositeWidget` can be populated in callback ([#7636](https://github.com/holoviz/panel/pull/7636))
- Correctly identify skimage and PIL packages when converting to pyodide ([#7637](https://github.com/holoviz/panel/pull/7637))
- Ensure we use CDN resources in pyodide ([#7638](https://github.com/holoviz/panel/pull/7638))
- Consistently apply sizing_mode to `FileSelector` components ([#7640](https://github.com/holoviz/panel/pull/7640))
- Ensure tasks are cancelled correctly ([#7641](https://github.com/holoviz/panel/pull/7641))
- Ensure `NotificationArea` stylesheet loads in panel-preview ([#7643](https://github.com/holoviz/panel/pull/7643))
- Ensure `NestedSelect` updates when `options` are changed ([#7649](https://github.com/holoviz/panel/pull/7649))
- Ensure `ButtonIcon` displays an icon during click ([#7650](https://github.com/holoviz/panel/pull/7650))

### Compatibility and Updates

- Update `panel convert` to latest versions of pyodide and pyscript ([#7584](https://github.com/holoviz/panel/pull/7584))
- Bump plotly.js version to 2.35.3 ([#7657](https://github.com/holoviz/panel/pull/7657))
- Bump tabulator.js version to 6.3.1 ([#7656](https://github.com/holoviz/panel/pull/7656))

### Documentation

- Ensure Open in JupyterLite links work ([#7622](https://github.com/holoviz/panel/pull/7622))
- Add admonitions for outdated guides and minor corrections ([#7635](https://github.com/holoviz/panel/pull/7635))
- Add form tutorial ([#7568](https://github.com/holoviz/panel/pull/7568))
- Fix and reorganize API docs ([#7659](https://github.com/holoviz/panel/pull/7659))

## Version 1.5.5

This release fixes a regression causing .node_modules to be bundled into our released wheel and introduces a number of bug fixes and enhancements. Many thanks to @mayonnaisecolouredbenz7, @pmeier, @Italirz, @Coderambling and our maintainer team @MarcSkovMadsen, @hoxbro, @ahuang11, @thuydotm, @maximlt and @philippjfr.

### Enhancements

- Add ability to `scroll_to` a particular object on `Column` ([#7206](https://github.com/holoviz/panel/pull/7206))
- Add pointer when hovering on `Markdown` copy button ([#7490](https://github.com/holoviz/panel/pull/7490))
- Allow streaming to  `ChatStep` ([#7520](https://github.com/holoviz/panel/pull/7520))
- Improve `ChatMessage` repr ([#7521](https://github.com/holoviz/panel/pull/7521))
- Add `ChatInterface` button tooltips ([#7552](https://github.com/holoviz/panel/pull/7552))

### Bug fixes

- Ensure Notifications are cleaned up correctly ([#4964](https://github.com/holoviz/panel/pull/4964))
- Ensure `FileDownload` label text updates correctly ([#7489](https://github.com/holoviz/panel/pull/7489))
- Fix `Tabulator` aggregation behavior ([#7450](https://github.com/holoviz/panel/pull/7450))
- Fix typing for `.servable` method ([#7530](https://github.com/holoviz/panel/pull/7530))
- Ensure `NestedSelect` respects `disabled` parameter ([#7533](https://github.com/holoviz/panel/pull/7533))
- Ensure errors in hooks aren't masked by fallback to different signature ([#7502](https://github.com/holoviz/panel/pull/7502))
- Ensure Notifications are only shown once if scheduled onload ([#7504](https://github.com/holoviz/panel/pull/7504))

### Documentation

- Improve `hold` how-to guide ([#7487](https://github.com/holoviz/panel/pull/7487), [#7500](https://github.com/holoviz/panel/pull/7500))

### Maintenance

- Enable strict type checking ([#7497](https://github.com/holoviz/panel/pull/7497))
- Ensure node_modules aren't bundled into package ([#7526](https://github.com/holoviz/panel/pull/7526))
- Internal cleanup of compatibility code for older param versions ([#7527](https://github.com/holoviz/panel/pull/7527))

### Compatibility

- Compatibility for websockets 14 when running on FastAPI server ([#7491](https://github.com/holoviz/panel/pull/7491))
- Compatibility with Textual 0.86 ([#7501](https://github.com/holoviz/panel/pull/7501))
- Compatibility with Altair 5.5.0 ([#7523](https://github.com/holoviz/panel/pull/7523))
- Bump Vizzu version to 0.15 ([#7485](https://github.com/holoviz/panel/pull/7485))

## Version 1.5.4

This release primarily focuses on improving the ESM components including fixes for serialization of parameter values, improvements for compiling bundles, and building custom layouts. Additionally this release includes the new `DatetimeSlider`, adds a copy button to codeblocks in `Markdown` panes, improves responsive sizing for Plotly and starts adding better support for Polars. Many thanks and a warm welcome to our new contributor @MP-MaximilianLattka as well as our maintainer team, including @Hoxbro, @thuydotm, @ahuang11, @MarcSkovMadsen and @philippjfr.

### Enhancements

- Add `DatetimeSlider` widget ([#7374](https://github.com/holoviz/panel/pull/7374))
- Improve Jupyter preview error handling ([#7434](https://github.com/holoviz/panel/pull/7434))
- Add copy button to `Markdown` codeblocks ([#7451](https://github.com/holoviz/panel/pull/7451))
- Various improvements for writing ESM components ([#7462](https://github.com/holoviz/panel/pull/7462))
- Log authorization callback errors ([#7463](https://github.com/holoviz/panel/pull/7463))
- Support polars in `pn.cache` ([#7472](https://github.com/holoviz/panel/pull/7472))
- Improve and document `hold` utility ([#7474](https://github.com/holoviz/panel/pull/7474))
- Improve how `panel compile` collects bundles ([#7477](https://github.com/holoviz/panel/pull/7477))

### Bug fixes

- Fix issues detecting changed property values during serialization ([#7432](https://github.com/holoviz/panel/pull/7432))
- Ensure ESM compilation correctly detects file extension ([#7446](https://github.com/holoviz/panel/pull/7446))
- Ensure parameter overrides are applied to ESM components ([#7452](https://github.com/holoviz/panel/pull/7452))
- Ensure component `Children` parameter correctly resolves when multiple types are defined ([#7454](https://github.com/holoviz/panel/pull/7454))
- Fix issues using Jupyter Preview with notifications enabled ([#7466](https://github.com/holoviz/panel/pull/7466))
- Ensure `HTML`/`Markdown` streaming does not freeze during rapid updates ([#7480](https://github.com/holoviz/panel/pull/7480))
- Ensure `Plotly` sizes correctly on initial render ([#7483](https://github.com/holoviz/panel/pull/7483))

## Version 1.5.3

This release fixes a number of smaller regressions related to `Tabulator` `row_content`, ensures `--dev`/`--autoreload` picks up on external modules correctly and resolves OAuth guest endpoints correctly. Additionally it introduces some enhancements and bug fixes for custom components, such as adding support for loading custom components ESM Javascript bundles from the inbuilt endpoint ensuring that the bundle can be cached by the browser. Many thanks and welcome to our new contributors @chryshumble and @haojungc, our returning contributors @TheoMathurin, @aktech and @Coderambling and the core maintainer team @Hoxbro, @ahuang11, @MarcSkovMadsen and @philippjfr for their contributions to this release.

### Enhancements

- Sync dark mode on `browser_info` object ([#7382](https://github.com/holoviz/panel/pull/7382))
- Allow loading custom component ESM bundles from URL ([#7410](https://github.com/holoviz/panel/pull/7410), [#7412](https://github.com/holoviz/panel/pull/7412))

### Bug fixes

- Address issues with `Tabulator` embed_content and optimize row expansion ([#7364](https://github.com/holoviz/panel/pull/7364))
- Prevent pipeline network plot from linking with other plots ([#7372](https://github.com/holoviz/panel/pull/7372))
- Various fixes for custom component compilation ([#7381](https://github.com/holoviz/panel/pull/7381))
- Fix OAuth guest endpoint ([#7385](https://github.com/holoviz/panel/pull/7385))
- Fix `ReactiveESM._importmap` typing ([#7392](https://github.com/holoviz/panel/pull/7392))
- Ensure that autoreload records modules to watch before startup ([#7399](https://github.com/holoviz/panel/pull/7399))
- Prevent `Tabulator` from overlapping when `max_height` is set ([#7403](https://github.com/holoviz/panel/pull/7403))
- Do not mutate layout `Children` inplace ([#7417](https://github.com/holoviz/panel/pull/7403))
- Set `Tabulator` null formatter to empty string ([#7421](https://github.com/holoviz/panel/pull/7421))
- Ensure Tabulator table content does not overflow ([#7425](https://github.com/holoviz/panel/pull/7425))
- Ensure `cache` handles hashing of classes and instances correctly ([#7478](https://github.com/holoviz/panel/issues/7478))

### Compatibility

- Upgraded `Tabulator` version to 6.3 ([#7419](https://github.com/holoviz/panel/pull/7419))

### Documentation

- Update components_overview.md with text fixes ([#7335](https://github.com/holoviz/panel/pull/7335))
- Corrected styles in doc ([#7371](https://github.com/holoviz/panel/pull/7371))
- Fix typo in `panel.io.server` docstring ([#7405](https://github.com/holoviz/panel/pull/7405))

## Version 1.5.2

Date: 2024-10-03

This release is a small patch release primarily addressing a regression handling selections on multi-indexed data on the Tabulator widget along with a number of documentation improvements. Many thanks to @jrycw along with @MarcSkovMadsen, @Hoxbro and @philippjfr for their contributions to this release.

### Bug fixes

- Fix regression handling selection on multi-indexed `Tabulator` data ([#7336](https://github.com/holoviz/panel/pull/7336))
- Fix Fast template theme toggle color ([#7341](https://github.com/holoviz/panel/pull/7341))

### Documentation

- Fix typo for FastListTemplate reference example ([#7339](https://github.com/holoviz/panel/pull/7339))
- Fix custom component docstrings ([#7342](https://github.com/holoviz/panel/pull/7342))
- Improve plotly style guide ([#7346](https://github.com/holoviz/panel/pull/7346))
- Ensure sidebar toggle patch is loaded correctly ([#7349](https://github.com/holoviz/panel/pull/7349))
- Fix and update WebLLM example ([#7351](https://github.com/holoviz/panel/pull/7351))
- Correctly document step unit on `DateSlider` ([#7353](https://github.com/holoviz/panel/pull/7353))

## Version 1.5.1

Date: 2024-09-27

This release primarily focuses on a number of tweaks and enhancements for the documentation and also resolves a number of bugs related to `Tabulator` rendering and the new `FastAPI` integration. As always, many thanks to our contributors including our new contributors @dennisjlee and @alexcjohnson, our returning contributors @thuydotm and @jbednar and the core maintainer team @hoxbro, @maximlt, @ahuang11, @MarcSkovMadsen and @philippjfr.

### Enhancements

- Add mapboxgl CSS to `Plotly` ([#7320](https://github.com/holoviz/panel/pull/7320))
- Tweak margins of icons in `ChatMessage` ([#7310](https://github.com/holoviz/panel/pull/7310))

### Bug fixes

- Fix langchain import in `panel.chat.langchain` ([#7297](https://github.com/holoviz/panel/pull/7297))
- Ensure Tabulator is consistently redrawn after render and resize ([#7305](https://github.com/holoviz/panel/pull/7305))
- Filter out empty plotly_selected events ([#7312](https://github.com/holoviz/panel/pull/7312))
- Improve parameter validation on `Timepicker` ([#7308](https://github.com/holoviz/panel/pull/7308))
- Ensure `Tabulator.selection` consistency when `pagination='local'` ([#7304](https://github.com/holoviz/panel/pull/7304))
- Correctly handle ipv6 localhost URI in `Location` ([#7316](https://github.com/holoviz/panel/pull/7316))
- Ensure resource URLs are handled correctly in all server implementations ([#7318](https://github.com/holoviz/panel/pull/7318))
- Ensure `Plotly` datetime are correctly converted from timestamp to date string ([#7319](https://github.com/holoviz/panel/pull/7319))

### Regressions

- Only postpone `--setup` script until after server startup if `--num-procs` is greater than 1 ([#7289](https://github.com/holoviz/panel/pull/7289))

### Compatibility

- Support for Bokeh 3.6.x releases ([#7322](https://github.com/holoviz/panel/pull/7322))

### Documentation

- Fix and improve JupyterLite pyodide distribution ([#7286](https://github.com/holoviz/panel/pull/7286))
- Document how to apply gradient styling o `Tabulator` cells ([#7291](https://github.com/holoviz/panel/pull/7291))
- Clarified wording in best practices docs ([#7290](https://github.com/holoviz/panel/pull/7290))
- Minor tweaks for the `FileDropper` ([#7307](https://github.com/holoviz/panel/pull/7307))
- Ensure docs consistently recommend `--dev` over `--autoreload` ([#7285](https://github.com/holoviz/panel/pull/7285))
- Tweaks for Tabulator docs ([#7315](https://github.com/holoviz/panel/pull/7315))
- Improve fastapi docs ([#7317](https://github.com/holoviz/panel/pull/7317))
- Add note about Tabulator font-size ([#7321](https://github.com/holoviz/panel/pull/7321))
- Tweak best practices ([#7301](https://github.com/holoviz/panel/pull/7301))
- Fix typo in JPG component docs ([#7323](https://github.com/holoviz/panel/pull/7323))

## Version 1.5.0

Date: 2024-09-13

This release, while technically a minor release hugely expands the scope of what is possible in Panel. In particular the introduction of the new `panel.custom` module makes it trivially easy to create new JS and React based components using modern tooling, a first-class developer experience and support for compilation and bundling. We are incredibly excited to see which new components you build using this approach. This release also includes native integration with FastAPI, such that you can now run Panel apps natively on an existing FastAPI server. We also introduce a number of new components, improved the developer experience, and squashed a huge number of bugs, particularly for the `Tabulator` component.

We really appreciate all the work that went into this release from 21 separate contributors. In particular we would like to welcome our new contributors @twobitunicorn, @justinwiley, @dwr-psandhu, @jordansamuels, @gandhis1, @jeffrey-hicks, @kdheepak, @sjdemartini, @alfredocarella and @pmeier. Next we want to recognize our returning contributors @cdeil, @Coderambling, @jrycw and @TBym, and finally the dedicated crew of core contributors which includes @Hoxbro, @MarcSkovMadsen, @ahuang11, @maximlt, @mattpap, @jbednar and @philippjfr.

### Features

- Allow building custom ESM based `JSComponent` and `ReactComponent` ([#5593](https://github.com/holoviz/panel/pull/5593))
- Add `Placeholder` pane ([#6790](https://github.com/holoviz/panel/pull/6790))
- Add `FileDropper` widget ([#6826](https://github.com/holoviz/panel/pull/6826))
- Add `ChatStep` component to show/hide intermediate steps ([#6617](https://github.com/holoviz/panel/pull/6617))
- Add `TimePicker` widget ([#7013](https://github.com/holoviz/panel/pull/7013))
- Add `PyComponent` baseclass ([#7051](https://github.com/holoviz/panel/pull/7051))
- Add native support for running Panel on FastAPI server ([#7205](https://github.com/holoviz/panel/pull/7205))

### Enhancements

- Allow callbacks after append and stream ([#6805](https://github.com/holoviz/panel/pull/6805))
- Enable directory uploads with `FileInput` ([#6808](https://github.com/holoviz/panel/pull/6808))
- Make `autoreload` robust to syntax errors and empty apps ([#7028](https://github.com/holoviz/panel/pull/7028))
- Add support for automatically determining optimal `Tabulator.page_size` ([#6978](https://github.com/holoviz/panel/pull/6978))
- Various typing improvements ([#7081](https://github.com/holoviz/panel/pull/7081), [#7092](https://github.com/holoviz/panel/pull/7092), [#7094](https://github.com/holoviz/panel/pull/7094), [#7132](https://github.com/holoviz/panel/pull/7132))
- Display value for player ([#7060](https://github.com/holoviz/panel/pull/7060))
- Optimize rendering and scrolling behavior of `Feed` ([#7101](https://github.com/holoviz/panel/pull/7101))
- Implement support for multi-index columns in `Tabulator` ([#7108](https://github.com/holoviz/panel/pull/7108))
- Add placeholder while loading to `ChatFeed` ([#7042](https://github.com/holoviz/panel/pull/7042))
- Allow streaming chunks to `HTML` and `Markdown` panes ([#7125](https://github.com/holoviz/panel/pull/7125))
- Show `Player` interval value on click ([#7064](https://github.com/holoviz/panel/pull/7064))
- Expose `Player` options to scale and hide buttons ([#7065](https://github.com/holoviz/panel/pull/7065))
- Add `on_keyup` and `value_input` for `CodeEditor` ([#6919](https://github.com/holoviz/panel/pull/6919))
- Detect WebGL support on `BrowserInfo` ([#6931](https://github.com/holoviz/panel/pull/6931))
- Tweak `ChatMessage` layout ([#7209](https://github.com/holoviz/panel/pull/7209), [#7266](https://github.com/holoviz/panel/pull/7266))
- Add nested editor to `Tabulator` ([#7251](https://github.com/holoviz/panel/pull/7251))
- Support anchor links in `HTML` and `Markdown` panes ([#7258](https://github.com/holoviz/panel/pull/7258), [#7263](https://github.com/holoviz/panel/pull/7263))

### Bug fixes

- Ensure `Gauge` is responsively sized ([#7034](https://github.com/holoviz/panel/pull/7034))
- Ensure `Tabulator` `sorters` are correctly synced ([#7036](https://github.com/holoviz/panel/pull/7036))
- Ensure `Tabulator` `selection` is consistent across paginated, sorted and filtered states ([#7058](https://github.com/holoviz/panel/pull/7058))
- Do not propagate clicks on input elements in `Card` header ([#7057](https://github.com/holoviz/panel/pull/7057))
- Ensure `Tabulator` range selection applies to current view ([#7063](https://github.com/holoviz/panel/pull/7063))
- Ensure `Tabulator.selection` is updated when indexes change ([#7066](https://github.com/holoviz/panel/pull/7066))
- Ensure `Tabulator` can be updated with None value ([#7067](https://github.com/holoviz/panel/pull/7067))
- Fix issues with PYTHONPATH in Jupyter Preview ([#7059](https://github.com/holoviz/panel/pull/7059))
- Ensure `Tabulator` styling is correctly applied on multi-index ([#7075](https://github.com/holoviz/panel/pull/7075))
- Fix various scrolling related Tabulator issues ([#7076](https://github.com/holoviz/panel/pull/7076))
- Ensure `Tabulator` data is updated after filters are changed ([#7074](https://github.com/holoviz/panel/pull/7074))
- Allow controlling `DataFrame` pane header and cell alignment ([#7082](https://github.com/holoviz/panel/pull/7082))
- Highlight active page in `Tabulator` using Fast Design ([#7085](https://github.com/holoviz/panel/pull/7085))
- Ensure follow behavior works when streaming to paginated `Tabulator` ([#7084](https://github.com/holoviz/panel/pull/7084))
- Avoid events boomeranging from frontend ([#7093](https://github.com/holoviz/panel/pull/7093))
- Correctly map `Tabulator` expanded indexes when paginated, filtered and sorted ([#7103](https://github.com/holoviz/panel/pull/7103))
- Ensure custom `HoloViews` backends do not error out ([#7114](https://github.com/holoviz/panel/pull/7114))
- Ensure events are always dispatched sequentially ([#7128](https://github.com/holoviz/panel/pull/7128))
- Ensure `'multiselect'` `Tabulator.header_filter` uses 'in' filter function ([#7111](https://github.com/holoviz/panel/pull/7111))
- Ensure no content warning is not displayed when template is added ([#7164](https://github.com/holoviz/panel/pull/7164))
- Make it easy to prompt user for input in `ChatFeed` ([#7148](https://github.com/holoviz/panel/pull/7148))
- Fix `LaTeX` pane MathJax rendering ([#7188](https://github.com/holoviz/panel/pull/7188))
- Ensure OAuth expiry is numeric and can be compared ([#7191](https://github.com/holoviz/panel/pull/7191))
- Correctly detect max depth of `NestedSelect` if level is empty ([#7194](https://github.com/holoviz/panel/pull/7194))
- Make `--setup`/`--autoreload`/`--warm` work with `--num-procs` ([#6913](https://github.com/holoviz/panel/pull/6913))
- Ensure error rendering application does not crash server ([#7223](https://github.com/holoviz/panel/pull/7223))
- Refactor `state.notifications` to fix pyodide ([#7235](https://github.com/holoviz/panel/pull/7235))
- Handle setting None value on `DateRangePicker` ([#7240](https://github.com/holoviz/panel/pull/7240))
- Add header_tooltips parameter to `Tabulator` ([#7241](https://github.com/holoviz/panel/pull/7241))
- Fix issue using `Tabulator.header_filter` with recent Pandas versions ([#7242](https://github.com/holoviz/panel/pull/7242))
- Fix setting of `Dial` background ([#7261](https://github.com/holoviz/panel/pull/7261))
- Fix issues when loading multiple times in a Jupyter(Lab) session ([#7269](https://github.com/holoviz/panel/pull/7269))

### Compatibility and Updates

- Update to Bokeh 3.5.x
- Update `Tabulator` to 6.2.1 ([#6840](https://github.com/holoviz/panel/pull/6840))
- Update to latest Pyscript (2024.08.01) and Pyodide (0.26.2) ([#7016](https://github.com/holoviz/panel/pull/7016))
- Add compatibility for latest `Textual` ([#7130](https://github.com/holoviz/panel/pull/7130))

### Documentation

- Update Tabulator.ipynb to show correct version number of `Tabulator` ([#7053](https://github.com/holoviz/panel/pull/7053))
- Update jupyterlite version ([#7129](https://github.com/holoviz/panel/pull/7129))
- Describe usage of pyscript editor ([#7017](https://github.com/holoviz/panel/pull/7017))
- Add pycafe deployment guide ([#7183](https://github.com/holoviz/panel/pull/7183))
- Add WebLLM example to gallery ([#7265](https://github.com/holoviz/panel/pull/7265))

### Deprecation and API Warnings

- `PasswordInput` and `TextAreaInput` no longer inherit directly from `TextInput` ([#6593](https://github.com/holoviz/panel/pull/6593))
- Remove deprecated `panel.depends.param_value_if_widget` function ([#7202](https://github.com/holoviz/panel/pull/7202))

## Version 1.4.5

Date: 2024-07-25

This release addresses includes a wide range of bug fixes and some minor enhancements primarily aimed at performance. Many thanks to @CodeRambling as a returning contributor, and the core developer team including @Hoxbro, @MarcSkovMadsen, @maximlt and @philippjfr for contributing to this release.

### Enhancements

- Ensure `Design` is applied globally when using global templates ([#6992](https://github.com/holoviz/panel/pull/6992))
- Do not re-render all children when expanding Tabulator row ([#7008](https://github.com/holoviz/panel/pull/7008))
- Allow providing `DataFrame` as part of vega(-lite) spec ([#6979](https://github.com/holoviz/panel/pull/6979))

### Bug fixes

- Clear selection if value change from pagination=remote ([#6008](https://github.com/holoviz/panel/pull/6008), [#6968](https://github.com/holoviz/panel/pull/6968))
- Ensure user cookie can be unencoded ([#6937](https://github.com/holoviz/panel/pull/6937))
- Do not trigger ScrollButton event unless clicked ([#6938](https://github.com/holoviz/panel/pull/6938))
- Do not error on autoreload shutdown ([#6940](https://github.com/holoviz/panel/pull/6940))
- Ensure hooks such as plot linking are applied across roots in a template ([#6975](https://github.com/holoviz/panel/pull/6975))
- Ensure `Feed` maintains scroll position ([#6984](https://github.com/holoviz/panel/pull/6984))
- Ensure correct Document is set after liveness session cleanup ([#6988](https://github.com/holoviz/panel/pull/6988))
- Fix issue detecting PyScript worker ([#6998](https://github.com/holoviz/panel/pull/6998))
- Fix `FileDownload` icon alignment ([#6981](https://github.com/holoviz/panel/pull/6981))
- Ensure redraw does not error out if `Tabulator` is undefined ([#6930](https://github.com/holoviz/panel/pull/6930))
- Guard auth against user being removed ([#6908](https://github.com/holoviz/panel/pull/6908))

### Documentation

- Add crossfiltering dashboard tutorial ([#6630](https://github.com/holoviz/panel/pull/6630))
- Add server video stream tutorial ([#6727](https://github.com/holoviz/panel/pull/6727))
- Improve `Param` pane docstring ([#6989](https://github.com/holoviz/panel/pull/6989))
- Fix streamz reference notebook ([#6980](https://github.com/holoviz/panel/pull/6980))
- Document that `Image` pane is a wrapper around PNG, JPEG, PDF etc. panes ([#7004](https://github.com/holoviz/panel/pull/7004))

## Version 1.4.4

Date: 2024-05-31

This release primarily addresses a critical regression in notebook comm channel handling introduced in 1.4.3 and includes a few minor fixes for Tabulator and documentation related issues. Many thanks to @justinwiley for his first contribution to Panel, @twobitunicorn as a returning contributor and the core contributors @maximlt and @philippjfr for their continued work.

### Bug fixes

- Fix notebook CommManager extraction of buffers ([#6880](https://github.com/holoviz/panel/pull/6880))
- Fix issue when editing timezone-aware datetime column `Tabulator` ([#6879](https://github.com/holoviz/panel/pull/6879))
- Ensure `Tabulator` does not rebuild children when using `embed_content` with `row_content` ([#6881](https://github.com/holoviz/panel/pull/6881))
- Ensure `ParamRef`, `ParamFunction` and `ParamMethod` resolve synchronous generators asynchronously ([#6885](https://github.com/holoviz/panel/pull/6885))
- Ensure periodic callback cleanup does not error on session warmup ([#6886](https://github.com/holoviz/panel/pull/6886))

### Documentation

- Update OAuth documentation to correctly reference auth_code provider ([#6875](https://github.com/holoviz/panel/pull/6875))
- Fix `CheckBoxGroup` `value` type annotation in reference docs ([#6877](https://github.com/holoviz/panel/pull/6877))

## Version 1.4.3

Date: 2024-05-23

This patch release is likely the last in the 1.4.x series. The most important fixes in this release are fixes to ensure keyboard shortcuts do not get triggered inside Panel components for for recent versions of JupyterLab, fixes for OAuth token refreshes, and various documentation fixes. The release also includes a small number of enhancements, including improved UX for the `FileSelector`. Many thanks to the many contributors to this release including @jrycw, @Coderambling, @cdeil, @twobitunicorn, and the maintainers @Hoxbro, @MarcSkovMadsen, @ahuang11, @maximlt and @philippjfr.

### Enhancements

- Add CSS on mouse interaction with `Card` ([#6636](https://github.com/holoviz/panel/pull/6636))
- Make `ChatMessage.reaction_icons` reactive ([#6807](https://github.com/holoviz/panel/pull/6807))
- Allow external library to define additional socket handler ([#6820](https://github.com/holoviz/panel/pull/6820))
- Allow navigating `FileSelector` with double click ([#6843](https://github.com/holoviz/panel/pull/6843))

### Bug fixes

- Ensure reference is resolved when passing options to `from_param` ([#6762](https://github.com/holoviz/panel/pull/6762))
- Ensure token refresh is always scheduled ([#6802](https://github.com/holoviz/panel/pull/6802))
- Fix small memory leak when caching `Design` modifiers ([#4978](https://github.com/holoviz/panel/pull/4978))
- Ensure refreshed tokens can be accessed across processes ([#6817](https://github.com/holoviz/panel/pull/6817))
- Ensure binary buffers are correctly extracted in notebook `CommManager` ([#6818](https://github.com/holoviz/panel/pull/6818))
- Make `Tabulator` resize handling more robust ([#6821](https://github.com/holoviz/panel/pull/6821))
- Fix links in `panel convert` index ([#6828](https://github.com/holoviz/panel/pull/6828))
- Suppress keyboard shortcuts in notebook output ([#6825](https://github.com/holoviz/panel/pull/6825))
- Ensure we don't error out when `FastDesignProvider` is undefined ([#6832](https://github.com/holoviz/panel/pull/6832))
- Ensure model changes are applied while session is starting ([#6835](https://github.com/holoviz/panel/pull/6835))

### Documentation

- Refactor the `hvplot.interactive` tutorial utilizing `pn.rx` ([#6700](https://github.com/holoviz/panel/pull/6700))
- Update styling after upgrade to latest pydata-sphinx-theme ([#6823](https://github.com/holoviz/panel/pull/6823))
- Fix bug in Reset Jupyterlite script ([#6834](https://github.com/holoviz/panel/pull/6834))
- Fix gallery deployment URL ([#6831](https://github.com/holoviz/panel/pull/6831))
- Add redirects for old documentation pages ([#6833](https://github.com/holoviz/panel/pull/6833))
- Remove Google Analytics ([#6836](https://github.com/holoviz/panel/pull/6836))
- Various documentation fixes ([#6829](https://github.com/holoviz/panel/pull/6829))
- Fix link in gallery index ([#6858](https://github.com/holoviz/panel/pull/6858))

## Version 1.4.2

Date: 2024-04-23

This micro-release fixes a number of smaller regressions and bugs including parsing of notebooks. Many thanks to our new contributor @bkreider, our returning contributors, @jrycw and @ea42gh, and our dedicated team of maintainers including @ahuang11, @MarcSkovMadsen and @philippjfr.

### Enhancements

- Allow toggling CTRL+Enter vs Enter to send `ChatAreaInput` ([#6592](https://github.com/holoviz/panel/pull/6592))
- Allow adding JS callbacks in `ChatInterface.button_properties` ([#6706](https://github.com/holoviz/panel/pull/6706))

### Bug fixes

- Fix regression in parsing notebooks served as apps ([#6736](https://github.com/holoviz/panel/pull/6736))
- Do not include placeholder in `ChatInterface.serialize` and properly replace placeholder for streams ([#6734](https://github.com/holoviz/panel/pull/6734))
- Remove `Perspective.toggle_config` which was erroneously reintroduced in 1.4.1 ([#6721](https://github.com/holoviz/panel/pull/6721))
- Fix dynamically setting `ChatMessage` `footer_objects`/`header_objects` ([#6705](https://github.com/holoviz/panel/pull/6705))
- Allow `Location.sync` of DataFrame parameters ([#6745](https://github.com/holoviz/panel/pull/6745))
- Fix and improve Plotly event handling ([#6753](https://github.com/holoviz/panel/pull/6753))
- Fix issue when converting templated apps to Pyodide/PyScript ([#6756](https://github.com/holoviz/panel/pull/6756))
- Fix styling of loading indicator in Fast design ([#6761](https://github.com/holoviz/panel/pull/6761))
- Ensure `VTK` nan, above and below colors are serialized ([#6763](https://github.com/holoviz/panel/pull/6763))
- Fix issues with `Perspective` theme and persist config when switching plugins ([#6764](https://github.com/holoviz/panel/pull/6764))
- Do not restore unmodified parameters in `config.set` triggering undesirable side-effects ([#6772 ([#6771](https://github.com/holoviz/panel/pull/6772))
- Make autoreload module cleanup more robust ([#6771](https://github.com/holoviz/panel/pull/6771))
- Ensure that cache `.clear()` clears the correct function  ([#6771](https://github.com/holoviz/panel/pull/6781))

### Documentation

- Various fixes and cleanup of documentation ([#6704](https://github.com/holoviz/panel/pull/6704), [#6707](https://github.com/holoviz/panel/pull/6707), [#6710](https://github.com/holoviz/panel/pull/6710), [#6755](https://github.com/holoviz/panel/pull/6755),)
- Document how display full html document in iframe ([#6740](https://github.com/holoviz/panel/pull/6740))
- Improve Plotly reference documentation ([#6751](https://github.com/holoviz/panel/pull/6751), [#6760](https://github.com/holoviz/panel/pull/6760))

## Version 1.4.1

Date: 2024-04-05

This micro-release fixes a number of regressions and other bugs introduced in recent releases and further improves the dashboard builder UI. Additionally it includes some tweaks and polish for the new tutorial material. Many thanks to our new contributor @jrycw, our returning contributors @cdeil and @TheoMathurin and our maintainers @ahuang11, @MarcSkovMadsen, @Hoxbro and @philippjfr for their contributions to this release.

### Enhancements

- Allow rendering raw `IPython.display` output in dashboard builder ([#6657](https://github.com/holoviz/panel/pull/6657))
- Improve snapping behavior and add undo functionality in dashboard builder UI ([#6687](https://github.com/holoviz/panel/pull/6687)))

### Bug Fixes

- Fix layout persistence issues in dashboard builder ([#6602](https://github.com/holoviz/panel/pull/6602))
- Ensure `Perspective` loads in notebooks and docs ([#6626](https://github.com/holoviz/panel/pull/6626))
- Allow full reset of dashboard builder layout ([#6625](https://github.com/holoviz/panel/pull/6625))
- Fix issues with `VTK` colormap serialization ([#6651](https://github.com/holoviz/panel/pull/6651))
- Allow `Tabulator` `HTMLTemplateFormatter` to reference multiple columns ([#6663](https://github.com/holoviz/panel/pull/6663))
- Fix loading spinner in converted app without template ([#6665](https://github.com/holoviz/panel/pull/6665))
- Avoid unnecessary rescroll on Column ([#6666](https://github.com/holoviz/panel/pull/6666))
- Fix dynamically updating description tooltips ([#6676](https://github.com/holoviz/panel/pull/6676))
- Ensure Perspective is fully loaded before attempting render ([#6689](https://github.com/holoviz/panel/pull/6689)))
- Ensure busy indicators are always reset ([#6698](https://github.com/holoviz/panel/pull/6698))

### Styling

- Only apply styling to Bootstrap buttons ([#6610](https://github.com/holoviz/panel/pull/6610))
- Change into a slicker `Card` button icon ([#6638](https://github.com/holoviz/panel/pull/6638))
- Fix card header margins ([#6639](https://github.com/holoviz/panel/pull/6639))
- Ensure `Perspective` renders correctly in all browsers ([#6664](https://github.com/holoviz/panel/pull/6664))

### Documentation

- Improve layout builder docs ([#6601](https://github.com/holoviz/panel/pull/6601))
- Various Tutorial fixes ([#6614](https://github.com/holoviz/panel/pull/6614), [#6669](https://github.com/holoviz/panel/pull/6669), [#6670](https://github.com/holoviz/panel/pull/6670), [#6679](https://github.com/holoviz/panel/pull/6679))
- Ensure all docs pages are indexed ([#6615](https://github.com/holoviz/panel/pull/6615))
- Document `Flexbox.gap` parameter ([#6616](https://github.com/holoviz/panel/pull/6616))
- Improve custom template documentation ([#6618](https://github.com/holoviz/panel/pull/6618))
- Improve Layout Builder Docs ([#6619](https://github.com/holoviz/panel/pull/6619))
- Improve PyCharm and Colab notebook documentation ([#6599](https://github.com/holoviz/panel/pull/6599))
- Update gallery endpoint in docs ([#6645](https://github.com/holoviz/panel/pull/6645))
- Various smaller documentation fixes and improvements ([#6682](https://github.com/holoviz/panel/pull/6682), [#6690](https://github.com/holoviz/panel/pull/6690))

## Version 1.4.0

Date: 2024-03-25

This minor release packs a punch both in terms of features, the number of enhancements and bug fixes and perhaps most importantly the addition of a set of tutorials that aim to get novices up-to-speed. The main new feature is a so called `EditableTemplate` which allows arranging dashboards using a drag-and-drop interface and also has strong integration with JupyterLab previews to go from a notebook to a deployed app without having to worry about writing layout code. Next, this release includes a number of need widgets (`NestedSelect`, `DateRangePicker`, `ButtonIcon`), layouts (`Feed`) and panes (`Textual`, `WebP`), and overhauls the autoreload feature with faster and more robust support for reloading entire modules. Lastly this release, along with Param 2.1.0, continues to build on the new reactive expression API making it easy to write reactive expressions and pipelines including support for streaming data with generators. We really appreciate all the work that went into this release and especially want to call out @MarcSkovMadsen's effort in putting together the new tutorial materials. There's more work to do but it's a huge step forward and we're excited to hear your feedback. We want to extend a special thanks to our amazing new crop of new contributors including @atisor73, @Osuwaidi, @suryako, @Davide-sd, @doraaki, @mayonnaisecolouredbenz7, @CTPassion, @J01024, @l3ender and @Coderambling. Next we want to recognize our returning contributors @vaniisgh, @cdeil, @limx0m, and @TheoMaturin, and the finally the dedicated crew of core contributors which include @maximelt, @Hoxbro, @MarcSkovMadsen, @ahuang11, @mattpap and @philippjfr.

### Features

- Add `EditableTemplate` to support dashboard builder UI in Jupyter ([#5802](https://github.com/holoviz/panel/pull/5802))
- Add `ChatAreaInput` as default text input widget for `ChatInterface` ([#6379](https://github.com/holoviz/panel/pull/6379))
- Add `NestedSelect` widget ([#5791](https://github.com/holoviz/panel/pull/5791), [#6011](https://github.com/holoviz/panel/pull/6011))
- Add Panel tutorials ([#5525](https://github.com/holoviz/panel/pull/5525), [#6208](https://github.com/holoviz/panel/pull/6208), [#6212](https://github.com/holoviz/panel/pull/6212), [#6388](https://github.com/holoviz/panel/pull/6388), [#6425](https://github.com/holoviz/panel/pull/6425), [#6466](https://github.com/holoviz/panel/pull/6466), [#6491](https://github.com/holoviz/panel/pull/6491))
- Add `DateRangePicker` widget ([#6027](https://github.com/holoviz/panel/pull/6027))
- Add `Feed` layout and use it as layout for `ChatFeed` ([#6031](https://github.com/holoviz/panel/pull/6031), [#6296](https://github.com/holoviz/panel/pull/6296))
- Add `WebP` pane ([#6035](https://github.com/holoviz/panel/pull/6035))
- Add `ButtonIcon` ([#6138](https://github.com/holoviz/panel/pull/6138))
- Add `Textual` pane ([#6181](https://github.com/holoviz/panel/pull/6181))

### Enhancements

- Improve `--autoreload` by using watchfiles and selectively reloading packages ([#5894](https://github.com/holoviz/panel/pull/5894), [#6459](https://github.com/holoviz/panel/pull/6459))
 Load loading indicator from file instead of inlining ([#6112](https://github.com/holoviz/panel/pull/6112))
- Allow providing additional stylesheets in `card_params` ([#6242](https://github.com/holoviz/panel/pull/6242))
- Add `scroll` options to permanently toggle on layouts ([#6266](https://github.com/holoviz/panel/pull/6266))
- Allow choosing position of frozen columns on `Tabulator` ([#6309](https://github.com/holoviz/panel/pull/6309))
- Add help message on `ChatFeed` ([#6311](https://github.com/holoviz/panel/pull/6311))
- Ensure CSS can be applied to every aspect of `ChatMessage` ([#6346](https://github.com/holoviz/panel/pull/6346))
- Add HoloViz logos as `ChatMessage` avatars ([#6348](https://github.com/holoviz/panel/pull/6348))
- Add `gap` parameter to `FlexBox` ([#6354](https://github.com/holoviz/panel/pull/6354))
- Set default `step` of `DatetimeRangeSlider` to 1 minute ([#6373](https://github.com/holoviz/panel/pull/6373))
- Add support for passing objects reference to `FlexBox` ([#6387](https://github.com/holoviz/panel/pull/6387))
- Allow editable sliders to be embedded ([#6391](https://github.com/holoviz/panel/pull/6391))
- Add `message` into `css_classes` to `ChatMessage` markup ([#6407](https://github.com/holoviz/panel/pull/6407))
- Allow appending objects to the `ChatMessage` header & footer ([#6410](https://github.com/holoviz/panel/pull/6410))
- Add ability to declare icon label ([#6411](https://github.com/holoviz/panel/pull/6411))
- Add title and settings and fix datetime to `Perspective` ([#6482](https://github.com/holoviz/panel/pull/6482))
- Warn user if loading extension in VSCode or Colab without `jupyter_bokeh` ([#6485](https://github.com/holoviz/panel/pull/6485))
- Throttle updates to Boolean indicators ([#6481](https://github.com/holoviz/panel/pull/6481))
- Add `ParamRef` baseclass for `ParamFunction` and `ParamMethod` ([#6392](https://github.com/holoviz/panel/pull/6392))
- Add ability to Skip `Param<Ref|Function|Method>` updates ([#6396](https://github.com/holoviz/panel/pull/6396))
- Add `Param<Ref|Method|Function>` and `ReactiveExpr` to panes module ([#6432](https://github.com/holoviz/panel/pull/6432))
- Set up `param.rx` display accessor on import ([#6470](https://github.com/holoviz/panel/pull/6470))
- Allow using Carto tiles in `DeckGL` ([#6531](https://github.com/holoviz/panel/pull/6531))
- Improve `VTKJS` binary serialization ([#6559](https://github.com/holoviz/panel/pull/6559))
- Ensure component CSS is pre-loaded if possible, avoiding flicker on load ([#6563](https://github.com/holoviz/panel/pull/6563))

#### Styling

- Ensure navbar toggle icon is correct color in `BootstrapTemplate` ([#6111](https://github.com/holoviz/panel/pull/6111))
- Change `loading` background filters to work better in dark themes ([#6112](https://github.com/holoviz/panel/pull/6112))
- Improve styling of `FileInput` widget ([#6479](https://github.com/holoviz/panel/pull/6479))
- Improve Jupyter Preview error handling and error template ([#6496](https://github.com/holoviz/panel/pull/6496))
- Add scale animation to icons on hover and click ([#6376](https://github.com/holoviz/panel/pull/6376))
- Redesign index pages ([#6497](https://github.com/holoviz/panel/pull/6497))
- Improve `Tabulator` editor text color in `Fast` design ([#6512](https://github.com/holoviz/panel/pull/6512))
- Ensure `BootstrapTemplate` hamburger icon is white ([#6562](https://github.com/holoviz/panel/pull/6562))

### Compatibility & Version Updates

- Bump `Perspective` version to 2.9.0 ([#5722](https://github.com/holoviz/panel/pull/5722))
- Upgrade to Bokeh 3.4.x ([#6072](https://github.com/holoviz/panel/pull/6072))
- Upgrade `Vizzu` to 0.9.3 ([#6476](https://github.com/holoviz/panel/pull/6476))
- Bump `JSONEditor` version to 10.0.1 ([#6477](https://github.com/holoviz/panel/pull/6477))
- Upgrade to PyScript Next and Pyodide 0.25.0 in `panel convert` ([#6490](https://github.com/holoviz/panel/pull/6490))
- Bump vtk.js version to 30.1.0 ([#6559](https://github.com/holoviz/panel/pull/6559))

### Bug fixes

- Add resize handler for `FloatPanel` ([#6201](https://github.com/holoviz/panel/pull/6201))
- Fix serving of global template in notebook ([#6210](https://github.com/holoviz/panel/pull/6210))
- Ensure `Tabulator` renders in collapsed `Card` ([#6223](https://github.com/holoviz/panel/pull/6223))
- Fix issues with `VTK`, `VTKVolume` and `VTKJS` due to webgpu renderer ([#6244](https://github.com/holoviz/panel/issues/6244))
- Ensure `HTML` and other markup panes can be emptied ([#6303](https://github.com/holoviz/panel/pull/6303))
- Ensure collapsed `Card` does not cause stretching ([#6305](https://github.com/holoviz/panel/pull/6305))
- Ensure notebook preview always uses server resources ([#6317](https://github.com/holoviz/panel/pull/6317))
- Remove animation from loading spinner without spin ([#6324](https://github.com/holoviz/panel/pull/6324))
- Ensure model is only added/removed from Document once ([#6342](https://github.com/holoviz/panel/pull/6342))
- Ensure `loading_indicator` resets when configured with context manager ([#6343](https://github.com/holoviz/panel/pull/6343))
- Fix modal overflow and resizing issues ([#6355](https://github.com/holoviz/panel/pull/6355))
- Ensure that ripple matches notification size ([#6360](https://github.com/holoviz/panel/pull/6360))
- Fully re-render `CodeEditor` on render calls ensuring it displays correctly ([#6361](https://github.com/holoviz/panel/pull/6361))
- Ensure `FileDownload` button has correct height ([#6362](https://github.com/holoviz/panel/pull/6362))
- Ensure `HTML` model is redrawn if `stylesheets` is emptied ([#6365](https://github.com/holoviz/panel/pull/6365))
- Allow providing custom template ([#6383](https://github.com/holoviz/panel/pull/6383))
- Ensure `Debugger` renders without error ([#6423](https://github.com/holoviz/panel/pull/6423))
- Ensure pending writes are dispatched in order and only from correct thread ([#6443](https://github.com/holoviz/panel/pull/6443))
- Ensure layout reuses model if available ([#6446](https://github.com/holoviz/panel/pull/6446))
- Improved exception handler in unlocked message dispatch ([#6447](https://github.com/holoviz/panel/pull/6447))
- Fix display of interactive `Matplotlib` ([#6450](https://github.com/holoviz/panel/pull/6450))
- Ensure `Plotly` pane renders and hides correctly in `Card` ([#6468](https://github.com/holoviz/panel/pull/6468))
- Fix issues rendering widget components with `Fast` design ([#6474](https://github.com/holoviz/panel/pull/6474))
- Fix binary serialization from JS -> Pyodide ([#6490](https://github.com/holoviz/panel/pull/6490))
- Avoid overeager garbage collection ([#6518](https://github.com/holoviz/panel/pull/6518))
- Fix floating point error in `IntRangeSlider` ([#6516](https://github.com/holoviz/panel/pull/6516))
- Load JS modules from relative path ([#6526](https://github.com/holoviz/panel/pull/6526))
- Ensure no events are dispatched before the websocket is open ([#6528](https://github.com/holoviz/panel/pull/6528))
- Ensure `Markdown` parsing does not choke on partial links ([#6535](https://github.com/holoviz/panel/pull/6535))
- Fixes to ensure larger `PDF`s can be rendered ([#6538](https://github.com/holoviz/panel/pull/6538))
- Ensure `IPywidget` comms are only opened once ([#6542](https://github.com/holoviz/panel/pull/6542))
- Fixes for message handling in Jupyter Preview context ([#6547](https://github.com/holoviz/panel/pull/6547))
- Fix unnecessary loading of `ReactiveHTML` resources ([#6552](https://github.com/holoviz/panel/pull/6552))
- Ensure `Template.raw_css` has higher precedence than default template CSS ([#6554](https://github.com/holoviz/panel/pull/6554))
- Avoid asyncio event loop startup issues in some contexts ([#6555](https://github.com/holoviz/panel/pull/6555))
- Ensure column subset is retained on `Tabulator.style` ([#6560](https://github.com/holoviz/panel/pull/6560))
- Ensure bokeh mathjax bundle when mathjax extension is loaded in notebook ([#6564](https://github.com/holoviz/panel/pull/6564))

#### Chat Components

- Ensure `ChatInterface` respect supplied default user ([#6290](https://github.com/holoviz/panel/pull/6290))
- Ensure `ChatMessage` internals correctly respect `Design` ([#6304](https://github.com/holoviz/panel/pull/6304))
- Fix `ChatInterface` `stop` button for synchronous functions ([#6312](https://github.com/holoviz/panel/pull/6312))
- Include `stylesheets` downstream, including layouts in ChatMessage ([#6405](https://github.com/holoviz/panel/pull/6405))
- Ensure `ChatMessage` `header` updates dynamically  ([#6441](https://github.com/holoviz/panel/pull/6441))
- Ensure streaming `ChatMessage` on `ChatInterface` and mention `serialize` ([#6452](https://github.com/holoviz/panel/pull/6452))
- Ensure ChatInterface supports chat input without `value_input` parameter  ([#6505](https://github.com/holoviz/panel/pull/6505))
- Ensure word breaks to avoid overflow in `ChatMessage` ([#6187](https://github.com/holoviz/panel/pull/6187), [#6509](https://github.com/holoviz/panel/pull/6509))
- Ensure nested disabled state stays disabled on `ChatFeed` ([#6507](https://github.com/holoviz/panel/pull/6507))
- Allow streaming `None` as the initial `ChatMessage` value ([#6522](https://github.com/holoviz/panel/pull/6522))

### Documentation

- Add Roadmap to documentation ([#5443](https://github.com/holoviz/panel/pull/5443))
- Refactor `ReactiveHTML` docs ([#5448](https://github.com/holoviz/panel/pull/5448), [#6358](https://github.com/holoviz/panel/pull/6358))
- Improve `HoloViews` reference guide ([#6065](https://github.com/holoviz/panel/pull/6065))
- Improve the user experience for resetting Jupyterlite ([#6198](https://github.com/holoviz/panel/pull/6198))
- Add explanation docs about APIs ([#6289](https://github.com/holoviz/panel/pull/6289), [#6469](https://github.com/holoviz/panel/pull/6469))
- Add section headers to Chat reference documentation ([#6370](https://github.com/holoviz/panel/pull/6370))
- Migrate gallery to new Anaconda DSP instance ([#6413](https://github.com/holoviz/panel/pull/6413))
- Improve home page ([#6422](https://github.com/holoviz/panel/pull/6422))
- Adding AWS deployment to documentation ([#6434](https://github.com/holoviz/panel/pull/6434))
- Update Streamlit comparison ([#6467](https://github.com/holoviz/panel/pull/6467))
- Add logging how-to guide ([#6511](https://github.com/holoviz/panel/pull/6511))
- Document pygments dependency for code syntax highlighting ([#6519](https://github.com/holoviz/panel/pull/6519))
- Add how-to guide on configuring PyCharm ([#6525](https://github.com/holoviz/panel/pull/6525))

### Deprecations & Removals

- Remove `Ace` alias for `CodeEditor`
- Remove `ChatBox` which has been replaced by `panel.chat` components
- Remove `HTML.style` which is now replaced with `HTML.styles`
- Remove `Trend.title` which is now replaced by `Trend.name`
- Remove `Viewable.app` which is now replaced with `pn.io.notebook.show_server`
- Remove `Viewable.background` which is now replaced with `Viewable(styles={'background': ...})`
- Remove `Viewable.pprint` which is now replaced with `print(Viewable(...))`

## Version 1.3.8

Date: 2024-01-24

This patch release fixes an important regression in the 1.3.6 release that resulted in global state to be incorrectly resolved in certain cases. Many thanks to our new contributor @fohrloop and our maintainers @ahuang11, @Hoxbro and @philippjfr for contributing to this release.

### Bug fixes

- Ensure `ReactiveHTML` correctly resets `Event` parameters ([#6247](https://github.com/holoviz/panel/pull/6247))
- Fix `ChatFeed` / `ChatInterface` tests and async generator placeholders ([#6245](https://github.com/holoviz/panel/pull/6245))
- Fix logic when looking up `pn.state.curdoc` ([#6254](https://github.com/holoviz/panel/pull/6254))
- Handle margin=None in layout sizing mode computation ([#6267](https://github.com/holoviz/panel/pull/6267))

### Compatibility

- Updates for compatibility with pandas 2.2 ([#6259](https://github.com/holoviz/panel/pull/6259))

### Documentation

- Fix typos and add a cross-reference in docs (User Profiling) ([#6263](https://github.com/holoviz/panel/pull/6263))
- Improve documentation on `TextAreaInput` ([#6264](https://github.com/holoviz/panel/pull/6264))

## Version 1.3.7

Date: 2024-01-19

This patch release focuses on a number of fixes and minor enhancements for the chat components and various other smaller improvements and fixes including docs improvements. In particular we want to highlight the new Ploomber deployment guide contributed by @neelash23. Next we want to welcome @jz314, @fayssalelmofatiche and @neelasha23 as new contributors and welcome back @SultanOrazbayev as a returning contributor. Lastly we want to thank the core contributor team, including @MarcSkovMadsen, @ahuang11, @maximlt, @Hoxbro and @philippjfr for their continued efforts maintaining Panel.

### Enhancements

- Add `filter_by` to `ChatMessage.serialize` ([#6090](https://github.com/holoviz/panel/pull/6090))
- Support using an SVG for `ToggleIcon` ([#6127](https://github.com/holoviz/panel/pull/6127))
- Add resizable param to `TextAreaInput` ([#6126](https://github.com/holoviz/panel/pull/6126))
- Improve date and datetime picker functionality ([#6152](https://github.com/holoviz/panel/pull/6152))
- Add activity indicator to `ChatMessage` ([#6153](https://github.com/holoviz/panel/pull/6153))
- Lazily import bleach HTML sanitizer ([#6179](https://github.com/holoviz/panel/pull/6179))

### Bug fixes

- Fix alignment issues in chat components ([#6104](https://github.com/holoviz/panel/pull/6104), [#6135](https://github.com/holoviz/panel/pull/6135))
- Fix generator placeholder and optimize updates in Chat components ([#6105](https://github.com/holoviz/panel/pull/6105))
- Fix issue with callback future handling on Chat components ([#6120](https://github.com/holoviz/panel/pull/6120))
- Fix bug in Chat interfaces related to `pn.state.browser_info` ([#6122](https://github.com/holoviz/panel/pull/6122))
- Allow instantiating empty `Matplotlib` pane ([#6128](https://github.com/holoviz/panel/pull/6128))
- Ensure icon displays inline with text on `FileDownload` ([#6133](https://github.com/holoviz/panel/pull/6133))
- Fix styling of links in `Tabulator` fast theme ([#6146](https://github.com/holoviz/panel/pull/6146))
- Fix passing of `card_params` on `ChatFeed` ([#6154](https://github.com/holoviz/panel/pull/6154))
- Handle `Tabulator.title_formatter` if is type `dict` ([#6166](https://github.com/holoviz/panel/pull/6166))
- Fix `per_session` caching ([#6169](https://github.com/holoviz/panel/pull/6169))
- Correctly reshape nd-arrays in `Plotly` pane ([#6174](https://github.com/holoviz/panel/pull/6174))
- Handle NaT values on `Perspective` pane ([#6176](https://github.com/holoviz/panel/pull/6176))
- Do not rerender output if `ReplacementPane` object identity is unchanged ([#6183](https://github.com/holoviz/panel/pull/6183))
- Tabulator: fix valuesLookup set up for older list-like editors ([#6192](https://github.com/holoviz/panel/pull/6192))
- Fix pyodide loading message styling issues ([#6194](https://github.com/holoviz/panel/pull/6194))
- More complete patch for the `TextEditor` to support being rendered in the Shadow DOM ([#6222](https://github.com/holoviz/panel/pull/6222))
- Add guard to `Tabulator` ensuring that it does not error when it is not rendered ([[#6223](https://github.com/holoviz/panel/pull/6223)](https://github.com/holoviz/panel/pull/6223))
- Fix race conditions when instantiating Comm in Jupyter causing notifications to break ([#6229](https://github.com/holoviz/panel/pull/6229), [#6234](https://github.com/holoviz/panel/pull/6234))
- Handle duplicate attempts at refreshing auth tokens ([#6233](https://github.com/holoviz/panel/pull/6233))

### Compatibility & Security

- Upgrade Plotly.js to 2.25.3 to address CVE-2023-46308 ([#6230](https://github.com/holoviz/panel/pull/6230))

### Documentation

- Add `Design` and `Theme` explanation documentation ([#4741](https://github.com/holoviz/panel/pull/4741))
- Fix pyodide execution in documentation
- Fix wrong and broken link ([#5988](https://github.com/holoviz/panel/pull/5988), [#6132](https://github.com/holoviz/panel/pull/6132))
- Use GoatCounter for website analytics ([#6117](https://github.com/holoviz/panel/pull/6117))
- Add Dask How to guide ([#4234](https://github.com/holoviz/panel/pull/4234))
- Fix `Material` template notebook .show() call ([#6137](https://github.com/holoviz/panel/pull/6137))
- Add missing item in docstring ([#6167](https://github.com/holoviz/panel/pull/6167))
- Ploomber Cloud deployment documentation ([#6182](https://github.com/holoviz/panel/pull/6182))
- Correct duplicate wording ([#6188](https://github.com/holoviz/panel/pull/6188))
- Update JupyterLite Altair example to latest API ([#6226](https://github.com/holoviz/panel/pull/6226))

## Version 1.3.6

Date: 2023-12-20

This patch release addresses a major regression in server performance introduced in 1.3.5 along with some additional minor fixes. We want to welcome @nenb as a new contributor and want to thank the maintainers @ahuang11, @maximlt and @philippjfr for their contributions to this release.

### Enhancements

- Add explicit size option to ToggleIcon ([#6092](https://github.com/holoviz/panel/pull/6092))

### Bug fixes

- Fix execution of OAuth of callback to refresh `access_token` ([#6084](https://github.com/holoviz/panel/pull/6084))
- Fix `ChatReactionIcons` alignment and trigger reactions correctly ([#6086](https://github.com/holoviz/panel/pull/6086))
- Change `Column` `scroll_position` default value from `None` to `0` ([#6082](https://github.com/holoviz/panel/pull/6082))
- Fix issue with accumulating callbacks on server ([#6091](https://github.com/holoviz/panel/pull/6091))
- Ensure ReactiveExpr renders in pyodide ([#6097](https://github.com/holoviz/panel/pull/6097))
- Ensure TooltipIcon description can be updated ([#6099](https://github.com/holoviz/panel/pull/6099))
- Fix IPyWidgets rendering in BootstrapTemplate ([#6100](https://github.com/holoviz/panel/pull/6100))
- Fix padding and alignment of FileDownload ([#6101](https://github.com/holoviz/panel/pull/6101))

## Version 1.3.5

Date: 2023-12-18

This micro-release fixes a large number of issues, applies some performance optimizations and resolves some regressions introduced in previous micro-releases. The main regressions that were addressed include rendering of `ChatMessage` reaction icons, the ability to obtain an OAuth `access_token` if it is not a valid JWT token, and issues with async callbacks. We are very pleased to welcome new contributors @mitulb, @fazledyn-or, @benbarn313 and @vaniisgh and want to thank them for their contributions. We also want to thank @cdeil for continuing to contribute and the maintainer team including @MarcSkovMadsen, @Hoxbro, @maximlt, @ahuang11, @droumis and @philippjfr for their continued efforts.

## Enhancements

- Add support for timestamp timezones for `ChatMessage` ([#5961](https://github.com/holoviz/panel/pull/5961))
- Replace whitelist blacklist with allowlist denylist ([#5975](https://github.com/holoviz/panel/pull/5975))
- Allow stopping respond callbacks midway on `ChatInterface` ([#5962](https://github.com/holoviz/panel/pull/5962))
- Add support for `Image.caption` ([#6003](https://github.com/holoviz/panel/pull/6003))
- Improvements for `Fast` template styling ([#6023](https://github.com/holoviz/panel/pull/6023))
- Replace `Player` widget unicode icons with SVG for more consistency ([#6030](https://github.com/holoviz/panel/pull/6030))
- Elaborate on `ChatInterface` callback exception summary ([#6046](https://github.com/holoviz/panel/pull/6046))
- Add `ToggleIcon` widget ([#6034](https://github.com/holoviz/panel/pull/6034))
- Use minified `Tabulator.js` ([#6060](https://github.com/holoviz/panel/pull/6060))
- Support rendering `GeoDataFrame` and `GeoSeries` in `DataFrame` pane ([#6061](https://github.com/holoviz/panel/pull/6061))
- Optimize rendering of `ChatMessage` ([#6069](https://github.com/holoviz/panel/pull/6069))
- Apply smaller  optimizations for `Viewable` and `ChatMessage` ([#6074](https://github.com/holoviz/panel/pull/6074))
- Add bottom padding to `MaterialTemplate` ([#6075](https://github.com/holoviz/panel/pull/6075))
- Update mapbox-gl version for `DeckGL` pane ([#6077](https://github.com/holoviz/panel/pull/6077))

## Bug fixes

- Remove duplicate property definition of `VizzuChart.config` ([#5947](https://github.com/holoviz/panel/pull/5947))
- Remove stray print in `Tabulator` styler handling ([#5944](https://github.com/holoviz/panel/pull/5944))
- Fix bug when clearing `pn.cache` before anything has been cached ([#5981](https://github.com/holoviz/panel/pull/5981))
- Fix `obj.save()` when threading is enabled ([#5993](https://github.com/holoviz/panel/pull/5993))
- Fix `Matplotlib` responsiveness and improve reference notebook ([#5973](https://github.com/holoviz/panel/pull/5973))
- Gracefully handle non-decodable `access_token` ([#5994](https://github.com/holoviz/panel/pull/5994))
- Ensure `onload` callbacks scheduled during or after load are still executed ([#6005](https://github.com/holoviz/panel/pull/6005))
- Don't attempt to set Tabulator `text_align` on Bokeh formatters that don't support it ([#6010](https://github.com/holoviz/panel/pull/6010))
- Correctly set error page to be rendered on auth failure ([#6014](https://github.com/holoviz/panel/pull/6014))
- Fix `ChatInterface` post callback for default ([#5998](https://github.com/holoviz/panel/pull/5998))
- Ensure matplotlib backend is set correctly in pyodide worker ([#6029](https://github.com/holoviz/panel/pull/6029))
- Synchronously create Document patch message to avoid race conditions ([#6028](https://github.com/holoviz/panel/pull/6028))
- Do not inline CSS if it can be loaded from CDN ([#6039](https://github.com/holoviz/panel/pull/6039))
- Fix `ChatMessage` reactions icon rendering ([#6034](https://github.com/holoviz/panel/pull/6034))
- Fix issues with `ChatInterface` stop ensuring send button is re-enabled and placeholder removed ([#6033](https://github.com/holoviz/panel/pull/6033))
- Ensure that `Design` does not override properties on `HoloViews` pane ([#6051](https://github.com/holoviz/panel/pull/6051))
- Ensure async callbacks correctly dispatch events when Websocket is locked ([#6052](https://github.com/holoviz/panel/pull/6052))
- Fix `state.add_periodic_callback` when callback is async ([#6053](https://github.com/holoviz/panel/pull/6053))
- Do no update objects inplace unless explicitly requested fixing issues with non-updating components ([#6055](https://github.com/holoviz/panel/pull/6055))
- Update sizing of Panel models dynamically ([#6054](https://github.com/holoviz/panel/pull/6054))
- Make `panel.chat.langchain` import lazy improving import time ([#6056](https://github.com/holoviz/panel/pull/6056))
- Change prominence of `TooltipIcon` ([#6057](https://github.com/holoviz/panel/pull/6057))

## Documentation

- Improve reactive expression notebook ([#5960](https://github.com/holoviz/panel/pull/5960))
- Document requirement to install `pyviz_comms` in same env as Jupyter ([#5980](https://github.com/holoviz/panel/pull/5980))
- Update documentation's pyodide version to use version from panel.io.convert ([#5996](https://github.com/holoviz/panel/pull/5996))

## Version 1.3.4

Date: 2023-11-29

This micro-release primarily addresses two important regressions related to the Tabulator `text_align` option and OAuth failing if the `id_token` does not contain the required user information. We are very excited to welcome @TBym to the growing list of contributors and thank the core maintainers @Hoxbro, @ahuang11, @MarcSkovMadsen and @philippjfr for their contributions to this release.

### Enhancements

- Allow passing partial function to tabulator filter ([#5912](https://github.com/holoviz/panel/pull/5912))
- Allow defining custom callbacks for `ChatInterface` buttons ([#5839](https://github.com/holoviz/panel/pull/5839))

### Bug fixes

- Fix regression when setting `text_align` and `HTMLTemplateFormatter` on `Tabulator` ([#5922](https://github.com/holoviz/panel/pull/5922))
- Ensure notifications are correctly destroyed ([#5924](https://github.com/holoviz/panel/pull/5924))
- Fix header overflow issues in `FastGridTemplate` ([#5935](https://github.com/holoviz/panel/pull/5935))
- Ensure `Audio` model respects sizing ([#5936](https://github.com/holoviz/panel/pull/5936))
- Persist Tabulator selection across pages when `pagination='remote'` for all selection modes ([#5929](https://github.com/holoviz/panel/pull/5929))
- Ensure `Tabulator` styler subset logic is not lost ([#5938](https://github.com/holoviz/panel/pull/5938))
- Fix regression in OAuth when `id_token` does not contain user key ([#5939](https://github.com/holoviz/panel/pull/5939))
- Ensure Vega/Altair plot with responsive width/height respects fixed width/height value when set ([#5940](https://github.com/holoviz/panel/pull/5940))
- Ensure `BrowserInfo` is imported by default ([#5942](https://github.com/holoviz/panel/pull/5942))

### Documentation

- Restore plot styling guides in how-to guide ([#5919](https://github.com/holoviz/panel/pull/5919))
- Document support for emojis on Button labels ([#5926](https://github.com/holoviz/panel/pull/5926))
- Update and improve `SVG` pane reference docs ([#5934](https://github.com/holoviz/panel/pull/5934))

## Version 1.3.2

Date: 2023-11-22

This micro-release focuses on a number of performance improvements, speeding up the initial rendering of simple apps by 2x in many cases. In addition it includes a number of smaller enhancements for various widgets, better support for async and threading and a number of bug fixes related to authentication, the `Tabulator` widget and a few other items. We are very pleased to welcome @isumitjha and @fohria as new contributors and want to thank our core team including @maximlt, @Hoxbro, @MarcSkovMadsen, @ahuang11 and @philippjfr for their continuing contributions.

### Performance

- Speed up `Pane.clone` ([#5848](https://github.com/holoviz/panel/pull/5848))
- Speed up `config` attribute access ([#5851](https://github.com/holoviz/panel/pull/5851))
- Cache templates loaded from string ([#5854](https://github.com/holoviz/panel/pull/5854))
- Only load extension entrypoints once ([#5855](https://github.com/holoviz/panel/pull/5855))
- Do not freeze document models unless needed ([#5864](https://github.com/holoviz/panel/pull/5864))

### Enhancements

- Use the compiled version of Pyodide by default ([#5808](https://github.com/holoviz/panel/pull/5808))
- Add support for `AutocompleteInput.search_strategy` parameter ([#5832](https://github.com/holoviz/panel/pull/5832))
- Use `stdlib_module_names` when determining pyodide dependencies  ([#5818](https://github.com/holoviz/panel/pull/5818))
- Add `Tabulator.sortable` parameter ([#5827](https://github.com/holoviz/panel/pull/5827))
- Add delay for tooltip to show up for buttons ([#5860](https://github.com/holoviz/panel/pull/5860))
- Add `serialize` method on `ChatMessage` and `ChatFeed` ([#5764](https://github.com/holoviz/panel/pull/5764))
- Allow running onload and defer_load tasks on threads ([#5865](https://github.com/holoviz/panel/pull/5865))
- Allow Image panes for `ChatMessage.avatar` ([#5870](https://github.com/holoviz/panel/pull/5870))
- Allow async callbacks on `FileDownload` ([#5878](https://github.com/holoviz/panel/pull/5878))
- Allow running scheduled tasks on threads ([#5879](https://github.com/holoviz/panel/pull/5879))

### Bug fixes

- Fix Google OAuth default scopes ([#5823](https://github.com/holoviz/panel/pull/5823))
- Fix logic for cleaning up OAuth user ([#5824](https://github.com/holoviz/panel/pull/5824))
- Set `text_align` correctly if `Tabulator` is given Bokeh `formatter` ([#5866](https://github.com/holoviz/panel/pull/5866))
- Fix `FileDownload` `embed=True` style for `Fast` design ([#5875](https://github.com/holoviz/panel/pull/5875))
- Enable `Tabulator` selection across pages with `pagination="remote"` and `selectable="checkbox"` ([#5889](https://github.com/holoviz/panel/pull/5889))
- Fix rendering of `VTK` colorbar ([#5902](https://github.com/holoviz/panel/pull/5902))
- Ensure HoloViews `DynamicMap` updates when widget dimension has unit ([#5904](https://github.com/holoviz/panel/pull/5904))
- Add space between `MaterialTemplate` app and site title separator ([#5905](https://github.com/holoviz/panel/pull/5905))
- Consistently handle errors during authentication ([#5909](https://github.com/holoviz/panel/pull/5909))

### Compatibility

- Updates for Numpy 2.0 compatibility ([#5817](https://github.com/holoviz/panel/pull/5817))
- Improve notebook handling when loading bokeh dev versions ([#5820](https://github.com/holoviz/panel/pull/5820))

### Documentation

- Enhance `extension` and `config` docs ([#5790](https://github.com/holoviz/panel/pull/5790))
- Document setting a *multiselect* header filter on `Tabulator` ([#5825](https://github.com/holoviz/panel/pull/5825))
- Add missing `GridSpec` docs ([#5840](https://github.com/holoviz/panel/pull/5840))
- Fix for getting_started widgets example ([#5859](https://github.com/holoviz/panel/pull/5859))
- Add more references to Panel Chat Examples ([#5881](https://github.com/holoviz/panel/pull/5881))
- Document `Tabulator` fontawesome css ([#5892](https://github.com/holoviz/panel/pull/5892))
- Fix broken link to panel tagged items in holoviz blog ([#5903](https://github.com/holoviz/panel/pull/5903))
- MenuButton docs improvements ([#5907](https://github.com/holoviz/panel/pull/5907))

## Version 1.3.1

Date: 2023-10-31

This micro-release primarily ships a variety of bug and regression fixes focusing on auth, the chat components, and WASM (i.e. PyScript and Pyodide) support. It also adds an enhancement to the auth components that now makes it possible to let users access applications as a guest. Many thanks to
our new contributors @art3xa, @polivbr and @tupui as well as our core development team including @MarcSkovMadsen, @maximlt, @ahuang11 and @philippjfr.

### Enhancements

- Add support for authenticating as guest using OAuth and basic auth components ([#5743](https://github.com/holoviz/panel/pull/5743))

### Bug fixes

- Ensure `ColorMap` widget correctly handles shared layout and display parameters ([#5732](https://github.com/holoviz/panel/pull/5732))
- Fix accessing refreshed `access_token` ([#5734](https://github.com/holoviz/panel/pull/5734))
- Ensure `Markdown` code blocks always wrap ([#5738](https://github.com/holoviz/panel/pull/5738))
- Fix returning `state.user_info` if no `id_token` is present in cookies ([#5747](https://github.com/holoviz/panel/pull/5747))
- Fix `Widget.from_param` type annotation ([#5754](https://github.com/holoviz/panel/pull/5754))
- Fix auto send for `ChatInterface` with `TextAreaInput` ([#5762](https://github.com/holoviz/panel/pull/5762))
- Add support for iframe `srcdoc` on `Location` ([#5774](https://github.com/holoviz/panel/pull/5774))
- Ensure `Tabulator.style` applies correctly with changing data ([#5757](https://github.com/holoviz/panel/pull/5757))
- Ensure `panel convert` can correctly detect `transformers_js` import ([#5772](https://github.com/holoviz/panel/pull/5772))
- Adjust `ReactiveHTML` css resources for relative paths ([#5779](https://github.com/holoviz/panel/pull/5779))
- Ensure invalid query parameters warn instead of erroring ([#5781](https://github.com/holoviz/panel/pull/5781))
- Apply pyscript CSS by default without the splashscreen ([#5784](https://github.com/holoviz/panel/pull/5784))
- Ensure components which require DOM element to be attached can be rendered in `Card` ([#5786](https://github.com/holoviz/panel/pull/5786))

### Documentation

- Fix typo in examples/reference/widgets/StaticText.ipynb ([#5739](https://github.com/holoviz/panel/pull/5739))
- Add `ReactiveExpr` reference docs and change default widget location ([#5755](https://github.com/holoviz/panel/pull/5755), [#5760](https://github.com/holoviz/panel/pull/5760))
- Fix pyscript WASM example ([#5771](https://github.com/holoviz/panel/pull/5771))
- Improve documentation for deep linking docs ([#5752](https://github.com/holoviz/panel/pull/5752))

## Version 1.3.0

Date: 2023-10-23

This minor release packs many exciting new features, specifically a new `panel.chat` subpackage containing components with powerful capabilities for interacting with LLM whether local or remote. Secondly this release adds compatibility with Param 2.0 bringing powerful new features including the ability to leverage reactive expressions using the `rx` wrapper and deeper support for reactively linking parameters, expressions and bound functions on Panel components. Lastly we overhauled the OAuth implementations adding support for code authorization and password based OAuth grant workflows and automatically refreshing the `access_token` when it expires. Beyond that this release includes many enhancements and numerous bug fixes. Special thanks to our first time contributors @aktech and @monodera and returning contributors @cdeil, @pierrotsmnrd and @TheoMartin. We also want to highlight the contribution of our new core contributor @ahuang11 for developing the chat components and recognize @MarcSkovMadsen and @philippjfr for their efforts on testing and improving these new components. Finally we thank the entire core team @Hoxbro, @MarcSkovMadsen, @maximlt, @ahuang11 and @philippjfr for their continued efforts.

### Feature

- Integrate support for param reactive expressions and expose `pn.rx` ([#5138](https://github.com/holoviz/panel/pull/5138), [#5582](https://github.com/holoviz/panel/pull/5582))
- Implement `ChatMessage`, `ChatFeed` and `ChatInterface` components ([#5333](https://github.com/holoviz/panel/pull/5333))
- Unify OAuth implementations and refresh `access_token` ([#5627](https://github.com/holoviz/panel/pull/5627))
- Add `ColorMap` widget ([#5647](https://github.com/holoviz/panel/pull/5647))

### Enhancement

- Add unit to widget in `HoloViews` pane if provided ([#5535](https://github.com/holoviz/panel/pull/5535))
- Allow registering global `on_session_destroyed` callback ([#5585](https://github.com/holoviz/panel/pull/5585))
- Implement `auto_grow` on `TextAreaInput` ([#5592](https://github.com/holoviz/panel/pull/5592))
- Add ability to redirect users from authorization callback ([#5594](https://github.com/holoviz/panel/pull/5594))
- Add support for `Path` object in `FileDownload` ([#5607](https://github.com/holoviz/panel/pull/5607))
- Add authorization_code and password based OAuth login handlers ([#5547](https://github.com/holoviz/panel/pull/5547))
- Add format to `EditableFloatSlider` and `EditableIntSlider` ([#5631](https://github.com/holoviz/panel/pull/5631))
- Add support for decorating async functions with `pn.io.cache` ([#5649](https://github.com/holoviz/panel/pull/5649))
- Map `param.Bytes` to `FileInput` widget ([#5665](https://github.com/holoviz/panel/pull/5665))

### Bug fixes

- Fixes for `Column` invisible `scroll_button` taking space ([#5532](https://github.com/holoviz/panel/pull/5532))
- Guard undefined values from being set on `BrowserInfo` ([#5588](https://github.com/holoviz/panel/pull/5588))
- Fix thumbnails and use Panel design on index page ([#5595](https://github.com/holoviz/panel/pull/5595))
- Fix regressions in `TextEditor` caused by migration to shadow DOM ([#5609](https://github.com/holoviz/panel/pull/5609))
- Sync `location` state from request ([#5581](https://github.com/holoviz/panel/pull/5581))
- Fix `Select` widget label offset in Material Design ([#5639](https://github.com/holoviz/panel/pull/5639))
- Override token contents when reusing sessions ([#5640](https://github.com/holoviz/panel/pull/5640))
- Fix patching a table with a `DataFrame` with a custom index ([#5645](https://github.com/holoviz/panel/pull/5645))
- Set `FloatPanel` status correctly on initialization ([#5651](https://github.com/holoviz/panel/pull/5651))
- Fix patching table with `pd.Timestamp` values ([#5650](https://github.com/holoviz/panel/pull/5650))
- Ensure `notifications` and `browser_info` are loaded when `HoloViews` is loaded ([#5657](https://github.com/holoviz/panel/pull/5657))
- Gracefully handle resolution of invalid paths in `_stylesheets` ([#5666](https://github.com/holoviz/panel/pull/5666))
- Handle patching tables with `NaT` values ([#5675](https://github.com/holoviz/panel/pull/5675))

### Compatibility

- Add support for Python 3.12 and drop Python 3.8 support
- Upgrade to Param 2.0 as minimum required version
- Compatibility with Bokeh 3.3.0

### Documentation

- Improved docs on deploying with GCP ([#5531](https://github.com/holoviz/panel/pull/5531))
- Add Streamlit migration guide for chat components ([#5670](https://github.com/holoviz/panel/pull/5670))

## Version 1.2.3

Date: 2023-09-18

This micro-release primarily fixes some critical regressions that were introduced in the 1.2.2 release, along with some other minor bug fixes. Many thanks for our users for reporting these issues so quickly and @monodera, @ndmlny-qs, @ahuang11, @mattpap, @Hoxbro and @philippjfr for their contributions to the release.

### Enhancements

- Add ability to change admin page endpoint ([#5447](https://github.com/holoviz/panel/pull/5447))
- Authentication `/logout` endpoint now serves configurable template ([#5514](https://github.com/holoviz/panel/pull/5514))
- Add options to sanitize `HTML` panes ([#5516](https://github.com/holoviz/panel/pull/5516))

### Bug fixes

- Fix regression introduced in 1.2.2 causing issues with periodic callbacks and `--autoreload` ([#5490](https://github.com/holoviz/panel/pull/5490))
- Fix regression introduced in 1.2.2 causing issues with authorization callbacks ([#5504](https://github.com/holoviz/panel/pull/5504))
- Fix regression introduced in 1.2.2 related to logout redirects ([#5484](https://github.com/holoviz/panel/pull/5484))
- Fix extracting `panel convert` requirements from requirements.txt ([#5509](https://github.com/holoviz/panel/pull/5509))
- Ensure visibility is applied correctly for all components when initialized as False ([#5508](https://github.com/holoviz/panel/pull/5508))
- Fix rendering of backticks in `ReactiveHTML` ([#5512](https://github.com/holoviz/panel/pull/5512))
- Ensure Quill `TextEditor` correctly detects selections and renders HTML ([#5511](https://github.com/holoviz/panel/pull/5511))
- Fix `Markdown` rendering with the MyST parser ([#5497](https://github.com/holoviz/panel/pull/5497))
- Fix OAuth login endpoint when `--prefix` is set ([#5492](https://github.com/holoviz/panel/issues/5492))

### Documentation

- Update outdated `DateRangeSlider.step` documentation ([#5510](https://github.com/holoviz/panel/pull/5510))

## Version 1.2.2

Date: 2023-08-31

This micro-release is likely the last in the 1.2.x series with a large number of bug fixes and a few enhancements to existing components. The enhancements include the ability to control the scroll position on a `Column`, improvements for authentication and authorization, the ability to add click event handlers to `Perspective` and a few other items. Bug fixes also center fixes for authentication, some improvements when rendering `Tabulator` avoiding various race conditions in its rendering pipeline, and fixes for `Perspective`, `Echarts`, `DeckGL` and a few other components. We are very grateful for a large number of community contributions to this release and welcome and congratulate new contributors @s22chan, @RaulPL, @dogbunny, @thomasjpfan, @SultanOrazbayev and @pierrotsmnrd. Many thanks also to returning contributors @TBym, @Lnk2past, @ndmlny-qs, @owenlamont and our core developer team @MarcSkovMadsen, @ahuang11, @Hoxbro, @maximlt, and @philippjfr.

### Enhancements

- Add scroll button, auto-scroll and scroll position options to `Column` ([#5245](https://github.com/holoviz/panel/pull/5245), [#5365](https://github.com/holoviz/panel/pull/5365), [#5369](https://github.com/holoviz/panel/pull/5369), [#5403](https://github.com/holoviz/panel/pull/5403))
- Add cache busting to server CSS resources ([#5414](https://github.com/holoviz/panel/pull/5414))
- Add `Tabulator.title_formatters` parameter ([#5421](https://github.com/holoviz/panel/pull/5421))
- Provide the the accessed path to authorization checks ([#5386](https://github.com/holoviz/panel/pull/5386))
- Add `Perspective` click events ([#5430](https://github.com/holoviz/panel/pull/5430))
- Add and improve `pn.io.hold` and `pn.io.immediate_dispatch` context managers to control events ([#5444](https://github.com/holoviz/panel/pull/5444))
- Allow to passing `basic_login_template` argument to panel server ([#5454](https://github.com/holoviz/panel/pull/5454))

### Bug fixes

- Ensure `BasicAuth` forwards to original URL after login ([#5357](https://github.com/holoviz/panel/pull/5357))
- Correct return types from `threading.Thread` to `panel.io.server.StoppableThread` ([#5396](https://github.com/holoviz/panel/pull/5396))
- Various guards and fixes ensuring `Tabulator` re-renders correctly ([#5410](https://github.com/holoviz/panel/pull/5410), [#5412](https://github.com/holoviz/panel/pull/5412))
- Avoid extra executions when executing periodic callback with counter ([#5344](https://github.com/holoviz/panel/pull/5344))
- Ensure updates to `DataModel` are correctly scheduled on the event loop ([#5360](https://github.com/holoviz/panel/pull/5360))
- Fixes for displaying single newlines in `Markdown` output and add `renderer_options` ([#5376](https://github.com/holoviz/panel/pull/5376))
- Allow update of `Accordion` title without updating content ([#5413](https://github.com/holoviz/panel/pull/5413))
- Fix authentication handling when prefix is set ([#5422](https://github.com/holoviz/panel/pull/5422))
- Fix serialization issues affecting `TextLayer` objects in `DeckGL` ([#5427](https://github.com/holoviz/panel/pull/5427))
- Fix height responsiveness of `Perspective` pane ([#5429](https://github.com/holoviz/panel/pull/5429))
- Ensure `FileDownload` button can be clicked anywhere ([#5431](https://github.com/holoviz/panel/pull/5431))
- Ensure `ReactiveHTML` children are rendered just like other models ([#5434](https://github.com/holoviz/panel/pull/5434))
- Set `Perspective` properties correctly to avoid causing unfocus on keypresses ([#5432](https://github.com/holoviz/panel/pull/5432))
- Ensure `FloatPanel` correctly exposes its children to allow linking ([#5433](https://github.com/holoviz/panel/pull/5433))
- Do no reset `Tabulator` options if DataFrame indexes are unchanged ([#5436](https://github.com/holoviz/panel/pull/5436))
- Add ability to work around issues when removing series from `ECharts` ([#5435](https://github.com/holoviz/panel/pull/5435))
- Fix race conditions when initializing and rendering IPyWidgets in notebooks ([#5462](https://github.com/holoviz/panel/pull/5462))
- Tweak `Accordion` CSS to remove gaps and avoid border overlap ([#5460](https://github.com/holoviz/panel/pull/5460))
- Ensure columns are deleted when updating traces on `Plotly` pane to avoid corruption ([#5464](https://github.com/holoviz/panel/pull/5464))
- Invalidate layout when `TextEditor` CSS loads ([#5465](https://github.com/holoviz/panel/pull/5465))
- Ensure `FloatPanel` reflects closed status ([#5466](https://github.com/holoviz/panel/pull/5466))
- Fix handling of string dtypes on `Perspective` pane ([#5467](https://github.com/holoviz/panel/pull/5467))

### Documentation

- Fix incorrectly linked images in streamlit migration guide and VSCode guide ([#5327](https://github.com/holoviz/panel/pull/5327), [#5329](https://github.com/holoviz/panel/pull/5329))
- Improve developer instructions ([#5305](https://github.com/holoviz/panel/pull/5305), [#5380](https://github.com/holoviz/panel/pull/5380), [#5426](https://github.com/holoviz/panel/pull/5426))

### Compatibility

- Compatibility with param 2.0 watchers ([#5350](https://github.com/holoviz/panel/pull/5350), [#5455](https://github.com/holoviz/panel/pull/5455))

## Version 1.2.1

Date: 2023-07-25

This micro-release focuses on a small number of enhancements and rendering related bug fixes. Specifically it adds support for notifying users when the page is ready and when the Websocket disconnects using corresponding config options and upgrades the Vizzu version, thereby adding support for tooltips and enabling animations when the data is updated. The bug fixes are primarily focused on ensuring components such as `GridStack` and `Tabulator` render correctly and do not unnecessarily re-render or reload stylesheets. Many thanks and welcome to @owenlamont, @sciemon, @DGLaurits, @Ciemarr and @Kislovskiy for their first contributions to Panel and the maintainers @MarcSkovMadsen, @Hoxbro and @philippjfr for contributing to this release.

### Enhancements

- Add `config.disconnect_notification` and `config.ready_notification` ([#5244](https://github.com/holoviz/panel/pull/5244))
- Add `Vizzu` tooltip support and allow animations when data is updated ([#5258](https://github.com/holoviz/panel/pull/5258))
- Style tweaks for `Card` and `Select` components ([#5280](https://github.com/holoviz/panel/pull/5280))

### Bug fixes

- Ensure `GridStack` children are sized correctly after render ([#5242](https://github.com/holoviz/panel/pull/5242))
- Fix `Tabulator` expanded row rendering ([#5253](https://github.com/holoviz/panel/pull/5253))
- Fix bug where local `PDF` pane is rendered as base64 string ([#5264](https://github.com/holoviz/panel/issues/5264))
- Avoid full re-rendering when updating `HTML` based components ([#5275](https://github.com/holoviz/panel/pull/5275))
- Ensure that `Design` does not trigger unnecessary updates to stylesheets ([#5278](https://github.com/holoviz/panel/pull/5278))
- Treat `Tabulator` `row_contents` as real children ensuring layout behaves correctly ([#5292](https://github.com/holoviz/panel/pull/5292))
- Fix `Video` `min_height` and `max_height` ([#5296](https://github.com/holoviz/panel/pull/5296))
- Make `TextEditor` invisible until CSS is loaded ([#5297](https://github.com/holoviz/panel/pull/5297))
- Fix `disabled` parameter on editable sliders ([#5319]((https://github.com/holoviz/panel/pull/5319))

### Compatibility

- Update pyodide and pyscript versions and switch to compiled build ([#5309](https://github.com/holoviz/panel/pull/5309))

### Documentation

- Add VS Code How To Guide ([#5196](https://github.com/holoviz/panel/pull/5196))
- Fix binder ([#5257](https://github.com/holoviz/panel/pull/5257))
- Various smaller documentation fixes ([#4821], [#5249](https://github.com/holoviz/panel/pull/5249), [#5266](https://github.com/holoviz/panel/pull/5266))
- Tweak example in the Build an App section of Getting Started ([#5302](https://github.com/holoviz/panel/pull/5302))
- Update pyodide documentation with latest versions ([#5234](https://github.com/holoviz/panel/pull/5234), [#5308](https://github.com/holoviz/panel/pull/5308))
- Remove MyST inline directives from JupyterLite notebooks ([#5311](https://github.com/holoviz/panel/pull/5311))

## Version 1.2.0

Date: 2023-07-06

This release primarily aims at providing compatibility with Bokeh 3.2 and the upcoming Param 2.0 release. Additionally it includes a number of improvements including the ability to generate multiple outputs from a generator using the new `'append'` mode and updates and fixes for Tabulator. We are also excited about the new Streamlit migration guide and a number of bug fixes. Many thanks to @sdc50, @xiaoyang-sde and the core team including @ahuang11, @MarcSkovMadsen, @Hoxbro, @maximlt and @philippjfr for contributing to this release.

### Enhancements

- Add `append` mode for reactive generator output ([#5129](https://github.com/holoviz/panel/pull/5129))
- Upgrade to `Tabulator` 5.5 ([[#5182](https://github.com/holoviz/panel/pull/5182)](https://github.com/holoviz/panel/pull/5182))
- Add support for `LoadingSpinner` label ([#5194](https://github.com/holoviz/panel/pull/5194))
- Add the `editable` parameter to `Perspective` ([#5211](https://github.com/holoviz/panel/pull/5211))
- Add support for setting `theme_classes` on `Tabulator` ([#5216](https://github.com/holoviz/panel/pull/5216))
- Move resource handling onto `BaseTemplate` ([#5228](https://github.com/holoviz/panel/pull/5228))

### Bug fixes

- Correctly process fields on `Vega` (and altair) selections ([#5164](https://github.com/holoviz/panel/pull/5164))
- Fix for resource handling particularly when working with Django ([#5175](https://github.com/holoviz/panel/pull/5175))
- Fix `ChatBox` bubble width ([#5172](https://github.com/holoviz/panel/pull/5172))
- Fix `Tabulator.visible` handling ([[#5182](https://github.com/holoviz/panel/pull/5182)](https://github.com/holoviz/panel/pull/5182))
- Fix programmatic updates to `Tabulator.page` ([#5187](https://github.com/holoviz/panel/pull/5187))
- Ensure bokeh events generated in pyodide convert `None` to `null` ([#5191](https://github.com/holoviz/panel/pull/5191))
- Improve notebook detection ([#5201](https://github.com/holoviz/panel/pull/5201))
- Reduce priority of `_repr_<img>_` to ensure `_repr_html_` takes precedence ([#5217](https://github.com/holoviz/panel/pull/5217))
- Ensure we do not modify `Tabulator.hidden_columns` inplace ([#5218](https://github.com/holoviz/panel/pull/5218))
- Alignment and styling fixes for text input and button widgets ([#5219](https://github.com/holoviz/panel/pull/5219))
- Fix updates to `Plotly` nested properties such as selections ([#5227](https://github.com/holoviz/panel/pull/5227))

### Documentation

- Add Streamlit migration guide ([#5027](https://github.com/holoviz/panel/pull/5027))
- Improve `defer_load` how-to guide ([#5112](https://github.com/holoviz/panel/pull/5112))

### Compatibility

- Remove markdown-it-py pins ([#5159](https://github.com/holoviz/panel/pull/5159))
- Forward compatibility fixes for Param 2.0 ([#5169](https://github.com/holoviz/panel/pull/5169), [#5198](https://github.com/holoviz/panel/pull/5198))
- Compatibility with Bokeh 3.2 ([#5185](https://github.com/holoviz/panel/pull/5185))

## Version 1.1.1

Date: 2023-06-21

The first micro-release in the 1.1.x series brings a large number of bug fixes and some minor enhancements. The most important fixes include compatibility with JupyterLab 4 and improved support for updating ipywidgets. This release saw a lot of contributors and we welcome @TBym, @Glatzli, @theyashi, and @enismaxim1 to the Panel developer community and thank our existing contributors and maintainers @ahuang11, @Hoxbro, @sophiamyang, @maximlt, @MarcSkovMadsen, and @philippjfr for their continued contributions.

### Enhancements

- Implement `per_session` cache ([#5117](https://github.com/holoviz/panel/pull/5117))
- Enhancements for `ChatBox` including methods to update rows and hide names ([#5118](https://github.com/holoviz/panel/pull/5118), [#5118](https://github.com/holoviz/panel/pull/5152))

### Bug fixes

- Fix `Progress` indicator `sizing_mode` ([#5051](https://github.com/holoviz/panel/pull/5051))
- Fix various `ChatBox` issues ([#5065](https://github.com/holoviz/panel/pull/5065), [#5101](https://github.com/holoviz/panel/pull/5101), [#5101](https://github.com/holoviz/panel/pull/5139))
- Ensure kernel shutdown futures are not collected in Jupyter server extension ([#5069](https://github.com/holoviz/panel/pull/5069))
- Add bokeh version check for notebook to better support bokeh dev versions ([#5071](https://github.com/holoviz/panel/pull/5071), [#5093](https://github.com/holoviz/panel/pull/5093))
- Fix false warning emitted when constructing a Param pane with `throttled` or `onkeyup` ([#5078](https://github.com/holoviz/panel/pull/5078))
- Allow to updating/clearing `enabled_dates` on `DatetimePicker` ([#5089](https://github.com/holoviz/panel/pull/5089))
- Ensure session arguments are correctly parsed by Jupyter executor ([#5106](https://github.com/holoviz/panel/pull/5106))
- Fix `defer_load` handling ([#5107](https://github.com/holoviz/panel/pull/5107))
- Fix styling with filters in `Tabulator` ([#5110](https://github.com/holoviz/panel/pull/5110))
- Fix issues when using `in` filter with single value on Tabulator ([#5125](https://github.com/holoviz/panel/pull/5125))
- Add fallback if `ReactiveHTML` shadow DOM lookup fails ([#5126](https://github.com/holoviz/panel/pull/5126))
- Allow automatic loading of extensions during launch and warn about missing extensions ([#5144](https://github.com/holoviz/panel/pull/5144))
- Correctly process fields on `Vega` (and altair) selections ([#5145](https://github.com/holoviz/panel/pull/5145))
- Immediately dispatch `ColumnDataChangedEvent` fixing `Plotly` plots not updating ([#5147](https://github.com/holoviz/panel/pull/5147))

### Documentation

- Overhaul Perspective reference page ([#5087](https://github.com/holoviz/panel/pull/5087))
- Add new HuggingFace deployment documentation ([#5158](https://github.com/holoviz/panel/pull/5150))
- Enable and document mathjax extension in Markdown reference ([#5158](https://github.com/holoviz/panel/pull/5158))

### Compatibility

- Correctly serialize new IPyWidget models on creation ([#5114](https://github.com/holoviz/panel/pull/5114))
- Ensure we handle JupyterLab 4 comm messages correctly ([#5140](https://github.com/holoviz/panel/pull/5140))

### Backward compatibility

- Renamed Trend parameter title to name ([#5092](https://github.com/holoviz/panel/pull/5092))

## Version 1.1.0

Date: 2023-05-31

This is the first minor release in the 1.x series with a number of new features and small bug fixes. The main features we are excited about are the new `ChatBox` widget added by @ahuang11 and support for reactive generators. Many thanks to @ahuang11, @philippjfr and @Hoxbro for contributing to this release and our amazing community for reporting issues.

### Features

- Add the `ChatBox` widget ([#4702](https://github.com/holoviz/panel/issues/4702))
- Add a standalone `TooltipIcon` indicator ([#4909](https://github.com/holoviz/panel/pull/4909))
- Implement support for reactive generator functions ([#5019](https://github.com/holoviz/panel/issues/5019))
- Allow setting `on_*` handlers in constructor ([#5026](https://github.com/holoviz/panel/issues/5026))
- Allow controlling initial `Template` sidebar state ([#5033](https://github.com/holoviz/panel/issues/5033))

### Bug fixes

- Handle height responsiveness of `HoloViews` layout correctly ([#5009](https://github.com/holoviz/panel/issues/5009))
- Apply `Plotly` toolbar colors depending on template ([#5012](https://github.com/holoviz/panel/issues/5012))
- Fix Fast `Design` style variables ([#5015](https://github.com/holoviz/panel/issues/5015))
- Allow reactive updates to override constant parameters ([#5032](https://github.com/holoviz/panel/issues/5032))
- Fix `Tabulator` header filter styling ([#5038](https://github.com/holoviz/panel/issues/5038))
- Ensure Jupyter extensions warns users if app has no contents ([#5041](https://github.com/holoviz/panel/issues/5041))


## Version 1.0.4

Date: 2023-05-31

Another micro-release in the 1.0.x series addressing small issues reported by our engaged community. Many thanks to @ahuang11, @simzer, @alexmilowski and the core contributors @droumis, @Hoxbro and @philippjfr for contributing to this release.

- Fix global loading spinner ([#4936](https://github.com/holoviz/panel/issues/4936))
- Fix issues resolving whether `IPyWidget` model ([#4939](https://github.com/holoviz/panel/issues/4939))
- Fix recursive and inplace updates on reactive panes ([#4946](https://github.com/holoviz/panel/issues/4946), [#4958](https://github.com/holoviz/panel/issues/4958))
- Fix issues with single `Select` widget ([#4947](https://github.com/holoviz/panel/issues/4947))
- Ensure CSS `config` parameters can be passed to `Template` constructor ([#4948](https://github.com/holoviz/panel/issues/4948))
- Fixed vizzu data series type conversion for datetime ([#4955](https://github.com/holoviz/panel/issues/4955))
- Small documentation fixes ([#4943](https://github.com/holoviz/panel/issues/4960), [#4960](https://github.com/holoviz/panel/issues/4943))
- Fix `icon` on `Toggle` and `Button` widget ([#4961](https://github.com/holoviz/panel/issues/4961))
- Fix Volume definition on `Video` pane
- Ensure icon renders on `Toggle` button ([#4969](https://github.com/holoviz/panel/pull/4969)) ([#4970](https://github.com/holoviz/panel/issues/4970))
- Ensure `Card.header_color` is correctly applied ([#4971](https://github.com/holoviz/panel/issues/4971))
- Update `param.List` signatures to suppress warnings ([#4973](https://github.com/holoviz/panel/pull/4973))
- Fix font loading in Vanilla template ([#4975](https://github.com/holoviz/panel/pull/4975))
- Guard is_file check on Windows ([#4985](https://github.com/holoviz/panel/pull/4985))
- Fix serialization of `Plotly.selection_data` ([#4987](https://github.com/holoviz/panel/pull/4987))
- Speed up dynamic layout updates ([#4989](https://github.com/holoviz/panel/pull/4989))

## Version 1.0.3

Date: 2023-05-25

Another micro-release in the 1.0.x series with a number of smaller bug fixes. Most importantly this resolves issues with loading indicators and with apps converted to the `pyodide-worker` target. Many thanks to @n3011, @Hoxbro and @philippjfr for contributing to this release.

- Resolve `_repr_jpeg_` methods correctly ([#4904](https://github.com/holoviz/panel/pull/4904))
- Fix handling of queued events in pyodide worker ([#4913](https://github.com/holoviz/panel/pull/4913))
- Various fixes for loading indicator ([#4915](https://github.com/holoviz/panel/pull/4915))
- Allow `-1` in `Tabs.active` and allow recovering from closed tabs ([#4920](https://github.com/holoviz/panel/pull/4920))
- Ensure `HoloViews` layout is correctly initialized when `center` is set ([#4921](https://github.com/holoviz/panel/pull/4921))
- Ensure VSCode editor does not apply white background to Panel output ([#4923](https://github.com/holoviz/panel/pull/4923))
- Do not error on deserialization errors in notebooks ([#4927](https://github.com/holoviz/panel/pull/4927))
- Ensure basic auth provider works when dynamically starting server ([#4926](https://github.com/holoviz/panel/pull/4926))
- Ensure `Param` pane `name` is updated when object changes ([#4928](https://github.com/holoviz/panel/pull/4928))
- Align functionality and styling of `FileDownload` with `Button` ([#4929](https://github.com/holoviz/panel/pull/4929))
- Fix equality comparisons of parameter values when updating a `Pane` ([#4934](https://github.com/holoviz/panel/pull/4934))
- Warn about ignored widget parameters on `Param` pane ([#4934](https://github.com/holoviz/panel/pull/4935))

## Version 1.0.2

Date: 2023-05-19

A micro-release in the 1.0.x series with a number of bug fixes and documentation tweaks. Many thanks to @jbednar and @philippjfr for contributing to this release.

### Bug fixes

- Ensure `Design` stylesheets are not replaced when updating component stylesheets ([#4883](https://github.com/holoviz/panel/pull/4883))
- Ensure tooltips are rendered correctly as HTML ([#4887](https://github.com/holoviz/panel/pull/4887))
- Fix loading of index page resources ([#4891](https://github.com/holoviz/panel/pull/4891))
- Ensure `FloatPanel` can be rendered in classic notebooks ([#4892](https://github.com/holoviz/panel/pull/4892))
- Attempt rendering output in notebooks even if not all resources have been initialized ([#4893](https://github.com/holoviz/panel/pull/4893))
- Do not load large bokeh-mathjax bundle in notebooks by default ([#4895](https://github.com/holoviz/panel/pull/4895))
- Make Fast template sidebar opening transition smoother ([#4898](https://github.com/holoviz/panel/pull/4898))
- Ensure new items added to `Card` layout are rendered ([#4899](https://github.com/holoviz/panel/pull/4899))
- Fix logo rendering in BasicAuth template ([#4900](https://github.com/holoviz/panel/pull/4900))

### Documentation

- Various documentation tweaks ([#4884](https://github.com/holoviz/panel/pull/4884), [#4888](https://github.com/holoviz/panel/pull/4888), [#4889](https://github.com/holoviz/panel/pull/4889), [#4901](https://github.com/holoviz/panel/pull/4901))
- Update Vega/Altair reference notebook to use altair 5 APIs ([#4894](https://github.com/holoviz/panel/pull/4894))

## Version 1.0.1

Date: 2023-05-18

A micro-release fixing some small issues discovered in Panel 1.0. Thank you to @droumis, @Hoxbro and @philippjfr for contributing fixes.

### Bug fixes

- Ensure `Reactive` objects wrapped in reactive are re-rendered correctly ([#4868](https://github.com/holoviz/panel/pull/4868))
- Tweaks for Material `Design` component inset label styling ([#4877](https://github.com/holoviz/panel/pull/4877))
- Ensure `SlidesTemplate` slides changes trigger updates in the `pn.state.location.hash` ([#4878](https://github.com/holoviz/panel/pull/4878))

### Documentation

- Fixes for cross-referencing and links in documentation ([#4870](https://github.com/holoviz/panel/pull/4870), [#4872](https://github.com/holoviz/panel/pull/4872), [#4874](https://github.com/holoviz/panel/pull/4874), [#4875](https://github.com/holoviz/panel/pull/4875))

## Version 1.0.0

Date: 2023-05-17

The Panel 1.0 release is finally here and it brings a huge number of improvements. The largest improvements in this release come from an upgrade from Bokeh 2.x to Bokeh 3.x. Bokeh overhauled its internal layout engine and stylesheet handling, making applications significantly more performant and customizable going forward.

This release marks a huge step forward in the usability of Panel but is also just a first step in leveraging many of the new capabilities that the updated layout engine and design system affords. In the coming months we will continue to improve and polish the UI and UX and make it easier for you to extend Panel as needed.

For now we want to thank the many people that contributed to this release either by contributing directly or by testing and providing feedback. Many thanks to the core contributors @MarcSkovMadsen, @Hoxbro, @maximlt, @jbednar, @droumis and @philippjfr and the outside contributors @ahuang11, @cdeil, @MridulS, @AndrewMaged814, @midnighter and @wendrul.

### Major Features

The three main features we want to highlight as part of this release are:

- Add new and highly performant layout engine, addressing many performance and layout issues ([#4326](https://github.com/holoviz/panel/pull/4326), [#4463](https://github.com/holoviz/panel/pull/4463), [#4491](https://github.com/holoviz/panel/pull/4491), [#4503](https://github.com/holoviz/panel/pull/4503), [#4522](https://github.com/holoviz/panel/pull/4522), [#4690](https://github.com/holoviz/panel/pull/4690))
- Add unified Design and Theme system ([#4413](https://github.com/holoviz/panel/pull/4413), [#4475](https://github.com/holoviz/panel/pull/4475), [#4466](https://github.com/holoviz/panel/pull/4466), [#4540](https://github.com/holoviz/panel/pull/4540), [#4548](https://github.com/holoviz/panel/pull/4548), [#4770](https://github.com/holoviz/panel/pull/4770), [#4792](https://github.com/holoviz/panel/pull/4792), [#4793](https://github.com/holoviz/panel/pull/4793), [#4801](https://github.com/holoviz/panel/pull/4801))
- Implement support for passing parameters, widgets and bound functions by reference for simple and powerful reactivity ([#4495](https://github.com/holoviz/panel/pull/4495), [#4505](https://github.com/holoviz/panel/pull/4505), [#4603](https://github.com/holoviz/panel/pull/4603), [#4606](https://github.com/holoviz/panel/pull/4606))

Some of the changes related to the new layout engine and design system will require small updates to your existing applications. To make this transition as smooth as possible we have provided an [upgrade/migration guide](https://panel.holoviz.org/panel/upgrade.html).

### New Components

This release also adds a number of exciting new components you can leverage in your applications:

- Add `Swipe` layout ([#3007](https://github.com/holoviz/panel/pull/3007))
- Add `Switch` widget ([[#4130](https://github.com/holoviz/panel/pull/4130)](https://github.com/holoviz/panel/pull/4130))
- Add `Vizzu` pane ([#4226](https://github.com/holoviz/panel/pull/4226), [#4739](https://github.com/holoviz/panel/pull/4739))
- Add `BrowserInfo` model to expose browser window and navigator APIs ([#4533](https://github.com/holoviz/panel/pull/4533))
- Add `BasicAuth` provider for quick password based auth ([#4684](https://github.com/holoviz/panel/pull/4684))
- Add `FloatPanel` layout ([#4707](https://github.com/holoviz/panel/pull/4707), [#4711](https://github.com/holoviz/panel/pull/4711))
- Add a `SlidesTemplate` based on reveal.js to create interactive presentations ([#4798](https://github.com/holoviz/panel/pull/4798))

### Major enhancements

There are also a number of major enhancements in this release that we are very excited about:

- Improved Markdown rendering ([#4688](https://github.com/holoviz/panel/pull/4688))
- Add support for tooltips on widgets ([[#4130](https://github.com/holoviz/panel/pull/4130)](https://github.com/holoviz/panel/pull/4130), [#4621](https://github.com/holoviz/panel/pull/4621), [#4643](https://github.com/holoviz/panel/pull/4643))
- Ensure `.ipynb` and `.md` based apps can be used as `--index` ([#4432](https://github.com/holoviz/panel/pull/4432))
- Add support for selecting `format` and `encoding` for Matplotlib image output and implemented  responsive Image sizing ([#4514](https://github.com/holoviz/panel/pull/4514))
- Add support for icons on `Button` ([#4797](https://github.com/holoviz/panel/pull/4797))
- Add generic `Image` pane that auto-detects the image filetype ([#4551](https://github.com/holoviz/panel/pull/4551))
- Add support for writing applications in Markdown ([#4602](https://github.com/holoviz/panel/pull/4602))
- Improve support for inline resources for Jupyter ([#3013](https://github.com/holoviz/panel/pull/3013), [#4787](https://github.com/holoviz/panel/pull/4787))
- Add ability to reuse sessions to speed up rendering ([#3679](https://github.com/holoviz/panel/pull/3679), [#4658](https://github.com/holoviz/panel/pull/4658))
- Improve notebook resource and extension loading ([#4752](https://github.com/holoviz/panel/pull/4752))
- Add ability to add global loading spinner to application(s) ([#4659](https://github.com/holoviz/panel/pull/4659))

### Documentation

The last major change we want to highlight is a complete overhaul of the documentation, moving from long and difficult-to-navigate user guides to distinct easily applied how-to guides along with separate, longer explanation sections. We also put in significant effort to ensure that most of our documentation can be run interactively in Pyodide or JupyterLite.

- Modernize documentation by using latest pydata-sphinx-theme ([#4609](https://github.com/holoviz/panel/pull/4609), [#4701](https://github.com/holoviz/panel/pull/4701))
- Add upgrade/migration guide ([#4693](https://github.com/holoviz/panel/pull/4693))
- Add Explanation section ([#2797](https://github.com/holoviz/panel/pull/2797), [#3168](https://github.com/holoviz/panel/pull/3168), [#4664](https://github.com/holoviz/panel/pull/4664))
- Migrate user guide to how-to guides ([#4244](https://github.com/holoviz/panel/pull/4244), [#4251](https://github.com/holoviz/panel/pull/4251), [#4267](https://github.com/holoviz/panel/pull/4267), [#4290](https://github.com/holoviz/panel/pull/4290), [#4412](https://github.com/holoviz/panel/pull/4412), [#4422](https://github.com/holoviz/panel/pull/4422), [#4759](https://github.com/holoviz/panel/pull/4759), [#4774](https://github.com/holoviz/panel/pull/4774))
- Completely overhaul App Gallery ([#4047](https://github.com/holoviz/panel/pull/4047), [#4565](https://github.com/holoviz/panel/pull/4565), [#4574](https://github.com/holoviz/panel/pull/4574), [#4598](https://github.com/holoviz/panel/pull/4598), [#4683](https://github.com/holoviz/panel/pull/4683))
- Use pyodide rendering throughout documentation and add JupyterLite links ([#4751](https://github.com/holoviz/panel/pull/4751))

### Deprecations & API changes

#### Compatibility

- Bokeh 3 compatibility ([#4098](https://github.com/holoviz/panel/pull/4098), [#4117](https://github.com/holoviz/panel/pull/4117), [#4129](https://github.com/holoviz/panel/pull/4129), [#4140](https://github.com/holoviz/panel/pull/4140), [#4150](https://github.com/holoviz/panel/pull/4150), [#4275](https://github.com/holoviz/panel/pull/4275), [#4467](https://github.com/holoviz/panel/pull/4467), [#4435](https://github.com/holoviz/panel/pull/4435), [#4441](https://github.com/holoviz/panel/pull/4441), [#4449](https://github.com/holoviz/panel/pull/4449), [#4448](https://github.com/holoviz/panel/pull/4448), [#4508](https://github.com/holoviz/panel/pull/4508))
- Upgrade plotly.js to 2.18.0 ([#4320](https://github.com/holoviz/panel/pull/4320))
- Upgrade Tabulator to 5.4 and optimize rendering ([#4482](https://github.com/holoviz/panel/pull/4482)](https://github.com/holoviz/panel/pull/4482))
- Upgrade Echarts to 5.4.1 ([#4538](https://github.com/holoviz/panel/pull/4538))
- Upgrade pyodide (0.23.1) and pyscript versions ([#4344](https://github.com/holoviz/panel/pull/4344))
- Add support for altair and vega-lite v5 ([#4488](https://github.com/holoviz/panel/pull/4488))
- Add support for latest versions of ipywidgets ([#4716](https://github.com/holoviz/panel/pull/4716), [#4766](https://github.com/holoviz/panel/pull/4766), [#4779](https://github.com/holoviz/panel/pull/4779))

#### Deprecations

- Deprecate `IDOM` pane ([#4293](https://github.com/holoviz/panel/pull/4293)](https://github.com/holoviz/panel/pull/4293), [#4323](https://github.com/holoviz/panel/pull/4323))
- Deprecate `Viewable.app` ([#4293](https://github.com/holoviz/panel/pull/4293)](https://github.com/holoviz/panel/pull/4293))
- Deprecate `Viewable.pprint` ([#4347](https://github.com/holoviz/panel/pull/4347))
- Deprecate and remove `RGGPlot`
- Rename `Ace` to `CodeEditor` ([#4627](https://github.com/holoviz/panel/pull/4627))

#### API changes & Backward Compatibility

- Pandas is now only a (lazy) runtime dependency ([#4411](https://github.com/holoviz/panel/pull/4411))
- `Tabulator.frozen_rows` now respects the order of rows in the data instead of the order in which the `frozen_rows` were defined ([#4482](https://github.com/holoviz/panel/pull/4482)](https://github.com/holoviz/panel/pull/4482))
- Make `margin` defaults consistent across widgets and panes ([#4528](https://github.com/holoviz/panel/pull/4528))
- Extension calls must specify all required extensions ([#4562](https://github.com/holoviz/panel/pull/4562))
- The `.embed` method now returns a Mimebundle object for rendering ([#4791](https://github.com/holoviz/panel/pull/4791))
- Remove `panel examples` CLI command and pyct dependency ([#4691](https://github.com/holoviz/panel/pull/4691))
- Expose all layout components in top-level API ([#4696](https://github.com/holoviz/panel/pull/4696))

### Other Enhancements

#### Configuration

- Allow to set the log level of the Admin logger ([#3495](https://github.com/holoviz/panel/pull/3495))
- Add `pn.state.served` to simplify determining whether script is executed as an application or in an interactive session ([#4252](https://github.com/holoviz/panel/pull/4252))
- Add `pn.config.loading_indicator` to determine whether to show loading indicator by default ([#4259](https://github.com/holoviz/panel/pull/4259))

#### Jupyter

- Improve startup, error handling and shutdown of Jupyter kernels ([#4364](https://github.com/holoviz/panel/pull/4364))
- Log errors in JupyterLab preview to server logs ([#4773](https://github.com/holoviz/panel/pull/4773))
- Support binary JS -> Python communication in notebooks ([#4635](https://github.com/holoviz/panel/pull/4635))
- Modify sys.path when running inside Jupyter Kernel ([#4489](https://github.com/holoviz/panel/pull/4489))

#### Pyodide

- IPython `display` compatibility in pyodide builds ([#4270](https://github.com/holoviz/panel/pull/4270))
- Ensure `panel convert` respects `pn.config` ([#4359](https://github.com/holoviz/panel/pull/4359))
- Fix notification support in Pyodide ([#4387](https://github.com/holoviz/panel/pull/4387))

#### Miscelleanous

- Handle cancelling and empty value edit events on `Tabulator` ([#4343](https://github.com/holoviz/panel/pull/4343))
- Add favicon to base template ([#4626](https://github.com/holoviz/panel/pull/4626))
- Ensure `CrossSelector` filters apply on each keystroke ([#4339](https://github.com/holoviz/panel/pull/4339))
- Do not re-create `Vega.selections` object unless selections changed ([#4497](https://github.com/holoviz/panel/pull/4497))
- Standardize parameter mapping APIs ([#4386](https://github.com/holoviz/panel/pull/4386))
- Add `Plotly.link_figure` parameter ([#4333](https://github.com/holoviz/panel/pull/4333))
- Add support for .JPEG file extension in the `JPG` pane ([#4532](https://github.com/holoviz/panel/pull/4532))
- Make periodic callback `counter` a parameter ([#4134](https://github.com/holoviz/panel/pull/4134))
- Add Echarts events ([#2174](https://github.com/holoviz/panel/pull/2174))
- Additional cache support ([#4663](https://github.com/holoviz/panel/pull/4663), [#4667](https://github.com/holoviz/panel/pull/4667))

### Bug fixes

- Fix caching on undecorated Parameterized method ([#4332](https://github.com/holoviz/panel/pull/4332))
- Ensure that global notification object can be used inside notebook callbacks ([#4331](https://github.com/holoviz/panel/pull/4331))
- Ensure `hash_funcs` are applied recursively in cache ([#4334](https://github.com/holoviz/panel/pull/4334))
- Fix cache `FIFO` policy bug ([#4789](https://github.com/holoviz/panel/pull/4789))
- Fix specifying custom index with relative path ([#4288](https://github.com/holoviz/panel/pull/4288))
- Fix issue reusing `FileDownload` model ([#4328](https://github.com/holoviz/panel/pull/4328))
- Fix `DeckGL` tooltip handling ([#4628](https://github.com/holoviz/panel/pull/4628))
- Fix NumPy integer/floating checks on `Perspective` ([#4366](https://github.com/holoviz/panel/pull/4366))
- Ensure `memray` profiler temporary file is flushed ([#4666](https://github.com/holoviz/panel/pull/4666))
- Fix mimetype issue on windows ([#4738](https://github.com/holoviz/panel/pull/4738))
- Fix `Plotly` undefined value errors for eventdata ([#4355](https://github.com/holoviz/panel/pull/4355))

#### Tabulator

- Ensure updates to `Tabulator` formatter or editor updates model ([#4296](https://github.com/holoviz/panel/pull/4296), [#4781](https://github.com/holoviz/panel/pull/4781))
- Ensure `Tabulator` internal `_index_mapping` is updated on stream ([#4292](https://github.com/holoviz/panel/pull/4292))
- Ensure `Tabulator` header filters aren't treated as regex ([#4423](https://github.com/holoviz/panel/pull/4423))
- Ensure `Tabulator` `styles` are re-applied when local pagination changes ([#4795](https://github.com/holoviz/panel/pull/4795))

#### Jupyter

- Ensure JupyterLab preview works on Windows ([#4819](https://github.com/holoviz/panel/pull/4819))
- Ensure notifications are enabled even if hv.extension has been loaded ([#4330](https://github.com/holoviz/panel/pull/4330))

## Version 0.14.4

Date: 2023-03-04

This release is a small bug fix release preceding the upcoming major release of Panel 1.0. Many thanks to the contributors to this release which include @MarcSkovMadsen, @maximlt, @Hoxbro and @philippjfr.

### Bugs

- Fix `Tabulator` client-side string filters by not parsing them as regex ([4423](https://github.com/holoviz/panel/pull/4423))
- Fix the RGGPlot pane ([#4380](https://github.com/holoviz/panel/pull/4380))
- Fix `panel examples` command by ensuring examples are correctly packaged ([#4484](https://github.com/holoviz/panel/pull/4484))
- Fix event generation by considering NaNs as equal when comparing Numpy arrays ([#4481](https://github.com/holoviz/panel/pull/4481))
- Use cache from previous sessions when using `to_disk` ([#4481](https://github.com/holoviz/panel/pull/4481))
- Fix relative imports when running inside Jupyter Kernel ([#4489](https://github.com/holoviz/panel/pull/4489))
- Do not re-create `Vega.selections` object unless selections changed ([#4497](https://github.com/holoviz/panel/pull/4497))

### Enhancements

- Add support for altair and vega-lite v5 ([#4488](https://github.com/holoviz/panel/pull/4488))

### Misc

- Use latest react-grid from CDN ([#4461](https://github.com/holoviz/panel/pull/4461))

## Version 0.14.3

Date: 2023-01-28

This release introduces a large number of bug fixes and minor enhancements. Due to the upcoming release of Panel 1.0 we have also made the unconventional decision to issue new deprecation in a micro release. Specifically the `IDOM` pane and `Viewable.app` and `Viewable.pprint` methods have been scheduled for deprecation. Many thanks to the contributors to this release which include @wendrul, @droumis and the core team @MarcSkovMadsen, @maximlt, @Hoxbro and @philippjfr.

### Bugs

#### Tabulator

- Ensure streamed rows on `Tabulator` can be edited ([#4292](https://github.com/holoviz/panel/pull/4292))
- Ensure changes on `Tabulator` `formatter` and `editor` models are reflected in frontend ([#4296](https://github.com/holoviz/panel/pull/4296))
- Ensure cancelling edit does not clear cell on `Tabulator` ([#4343](https://github.com/holoviz/panel/pull/4343))
- Ensure inserting empty data on numeric column in `Tabulator` does not error ([#4343](https://github.com/holoviz/panel/pull/4343))

#### Notebook

- Fix issues rendering components as ipywidgets for some versions of ipykernel ([#4289](https://github.com/holoviz/panel/pull/4289))
- Add warning if custom resources could not be loaded in notebook ([#4329](https://github.com/holoviz/panel/pull/4329))
- Ensure notifications are enabled even if `hv.extension` has been loaded ([#4330](https://github.com/holoviz/panel/pull/4330))
- Ensure global notification object can be used inside notebook callbacks ([#4331](https://github.com/holoviz/panel/pull/4331))

#### Type definitions

- Fix return type of `Widget.from_param` ([#4335](https://github.com/holoviz/panel/pull/4335))
- Ensure type annotation allows `str` and `PathLike` objects on `panel.serve` ([#4336](https://github.com/holoviz/panel/pull/4336))
- Fix type annotations on `panel.io.convert.convert_app`(s) ([#4342](https://github.com/holoviz/panel/pull/4342))

#### Misc

- Ensure markdown links render correctly in template sidebar ([#4222](https://github.com/holoviz/panel/pull/4222))
- Improve .applies for `ECharts` and `DeckGL` ([#4224](https://github.com/holoviz/panel/pull/4224))
- Fix specifying custom `--index` with relative path ([#4288](https://github.com/holoviz/panel/pull/4288))
- Skip `on_load` callbacks in liveness check ([#4302](https://github.com/holoviz/panel/pull/4302))
- Ensure re-rendered `FileDownload` still fetches live data ([#4328](https://github.com/holoviz/panel/pull/4328))
- Fix handling of `panel.cache` on undecorated `Parameterized` method ([#4332](https://github.com/holoviz/panel/pull/4332))
- Ensure user provided `hash_funcs` are applied in `panel.cache` ([#4334](https://github.com/holoviz/panel/pull/4334))
- Fix plotly eventdata undefined val ([#4355](https://github.com/holoviz/panel/pull/4355))
- Ensure `panel convert` respects `panel.config` options ([#4359](https://github.com/holoviz/panel/pull/4359))
- Propagate options from HoloViews and Bokeh plots to enclosing Pane ([#4360](https://github.com/holoviz/panel/pull/4360))
- Propagate options from dynamic components such as ParamMethod and Interactive to enclosing layout ([#4360](https://github.com/holoviz/panel/pull/4360))

### Minor enhancements

- Allow to set the log level of the Admin logger ([#3495](https://github.com/holoviz/panel/pull/3495))
- Make `refresh_token` available in Auth ([#4227](https://github.com/holoviz/panel/pull/4227))
- Simplify determining whether script is executed as application with `pn.state.served` property ([#4252](https://github.com/holoviz/panel/pull/4252))
- Add `loading_indicator` to global `config` ([#4259](https://github.com/holoviz/panel/pull/4259))
- IPython `display` compatibility in pyodide builds ([#4270](https://github.com/holoviz/panel/pull/4270))
- Split `PanelJupyterExecutor` into separate module ([#4276](https://github.com/holoviz/panel/pull/4276))
- Allow dynamic loading of javascript modules in `ReactiveHTML` ([#4319](https://github.com/holoviz/panel/pull/4319))
- Add `Plotly.link_figure` parameter ([#4333](https://github.com/holoviz/panel/pull/4333))
- Ensure `CrossSelector` filters apply on each keystroke ([#4339](https://github.com/holoviz/panel/pull/4339))
- Improve startup, error handling and shutdown of Jupyter kernels in `jupyter_server_extension` ([#4364](https://github.com/holoviz/panel/pull/4364))

### Compatibility and Version Updates

- Upgrade plotly.js to 2.10.1 ([#4320](https://github.com/holoviz/panel/pull/4320))
- Upgrade to pyodide 0.22.1 in `panel convert` ([#4334](https://github.com/holoviz/panel/pull/4334))
- Upgrade to pyscript 2022.12.01 in `panel convert` ([#4334](https://github.com/holoviz/panel/pull/4334))
- Fix compatibility of Perspective pane with Numpy 1.24 ([#4362](https://github.com/holoviz/panel/issues/4362))

### Deprecations

- Add deprecation warning to `IDOM` pane ([#4293](https://github.com/holoviz/panel/pull/4293))
- Add deprecation warning for `Viewable.app` and `Viewable.pprint` methods ([#4293](https://github.com/holoviz/panel/pull/4293), [#4347](https://github.com/holoviz/panel/pull/4347))

### Documentation

- Add CONTRIBUTING.md ([#4262](https://github.com/holoviz/panel/pull/4262))
- Add Gallery VideoStream example ([#4047](https://github.com/holoviz/panel/pull/4047))
- Add description of literal options to the docs for `ReactiveHTML` ([#3803](https://github.com/holoviz/panel/pull/3803))

## Version 0.14.2

Date: 2022-12-14

This release primarily focuses on bug fixes. In particular it resolves various issues with support for rendering `ipywidgets` (particularly in `ipywidgets>=8.0`) and also fixes a number of issues with the Jupyter Server previews. Many thanks for @govinda18, @joelostblom, @banesullivan, @xeldnahcram, @geronimogoemon, @minasouliman, @peterfpeterson, @jlstevens and the core maintainers @maximlt, @Hoxbro, @MarcSkovMadsen and @philippjfr for their contributions to this release.

### Enhancements

- Add support for `Tqdm.process_map` ([#4093](https://github.com/holoviz/panel/pull/4093))
- Support non-vtkPolyData types in vtk synchronizer ([#4124](https://github.com/holoviz/panel/pull/4124))
- Allow invoking `convert` functions from pyodide ([#4135](https://github.com/holoviz/panel/pull/4135))
- Support `step` format in date sliders ([#4152](https://github.com/holoviz/panel/pull/4152))
- Add a `Reacton` component to simplify rendering ([#4190](https://github.com/holoviz/panel/pull/4190))

### Bugs

- Ensure Jupyter server extension serves resources, extensions and paths correctly ([#4083](https://github.com/holoviz/panel/pull/4083), [#4133](https://github.com/holoviz/panel/pull/4133), [#4202](https://github.com/holoviz/panel/pull/4202))
- Ensure `IPyWidget` comm does not break when new widget is rendered ([#4091](https://github.com/holoviz/panel/pull/4091))
- Improving detection of comms in VSCode and Google Colab ([#4115](https://github.com/holoviz/panel/pull/4115))
- Ensure `.js` mimetype is served correctly on Windows ([#4118](https://github.com/holoviz/panel/pull/4118))
- Ensure unhiding `Tabulator` columns renders cells correctly ([#4119](https://github.com/holoviz/panel/pull/4119))
- Ensure embedded `Slider` widgets initialize with correct default ([#4121](https://github.com/holoviz/panel/pull/4121))
- Handle missing event loop in thread gracefully ([#4123](https://github.com/holoviz/panel/pull/4123))
- Ensure `Matplotlib` pane handles explicit `width`/`height` settings correctly ([#4128](https://github.com/holoviz/panel/pull/4128))
- Allow `Viewer` to render servable but non-viewable objects ([#4131](https://github.com/holoviz/panel/pull/4131))
- Fix regression in tracking sessions in admin interface ([#4132](https://github.com/holoviz/panel/pull/4132))
- Ensure `Tabs` headers do not scroll unnecessarily ([#4146](https://github.com/holoviz/panel/pull/4146))
- Ensure `Location` model reports as idle ([#4159](https://github.com/holoviz/panel/pull/4159))
- Fix auth error template rendering ([#4162](https://github.com/holoviz/panel/pull/4162))
- Fix issues with value on `EditableSlider` when it is outside `fixed_start` / `fixed_end` range ([#4169](https://github.com/holoviz/panel/pull/4169))
- Ensure `ipywidgets` events are handled the same way as regular events ([#4171](https://github.com/holoviz/panel/pull/4171))
- Don't raise `TypeError` for class which contains `__panel__` ([#4174](https://github.com/holoviz/panel/pull/4174))
- Do not dispatch events if bokeh `Document` is set to hold events ([#4178](https://github.com/holoviz/panel/pull/4178))
- Execute `onload` callbacks immediately in pyodide app ([#4191](https://github.com/holoviz/panel/pull/4191))
- Improve `IPyWidget` kernel handling in server contexts ([#4195](https://github.com/holoviz/panel/pull/4195))
- Fix rendering of `IPyWidget` with child views in the notebook ([#4197](https://github.com/holoviz/panel/pull/4197))

### Docs

- Add JupyterLite build and instructions ([#4122](https://github.com/holoviz/panel/pull/4122))
- Document deployment to Hugging Face Spaces ([#4143](https://github.com/holoviz/panel/pull/4143))

## Version 0.14.1

Date: 2022-10-28

This release primarily addresses regressions introduced in 0.14.0 and various long standing bugs. Many thanks to external contributors @liu-kan and @KedoKudo and the maintainers @Hoxbro, @maximlt and @philippjfr for contributing a number of fixes.

### Minor enhancements

- Improve support for `requests` in pyodide ([#3973](https://github.com/holoviz/panel/pull/3973))
- Add option to clear value of DatetimePicker ([#3990](https://github.com/holoviz/panel/pull/3990))
- Add support for hashing dates in pn.cache ([#4004](https://github.com/holoviz/panel/pull/4004))
- Silence `EMPTY_LAYOUT` warnings ([#4056](https://github.com/holoviz/panel/pull/4056))

### Compatibility

- Fix Jupyterlite and latest PyScript compatibility ([#4040](https://github.com/holoviz/panel/pull/4040))

### Bugs

#### Webassembly conversion

- Correctly handle resource mode in when converting to WebAssembly ([#3967](https://github.com/holoviz/panel/pull/3967))

### Jupyter and Server

- Correctly handle future exceptions on threads ([#3977](https://github.com/holoviz/panel/pull/3977))
- Fix `panel serve` index template ([#3980](https://github.com/holoviz/panel/pull/3980))
- Do not error if `curdoc` has been destroyed ([#3994](https://github.com/holoviz/panel/pull/3994))
- Ensure extensions loaded in jupyter kernel are served by StaticHandler ([#4000](https://github.com/holoviz/panel/pull/4000))
- Various fixes for OAuth handling with `pn.serve` ([#4006](https://github.com/holoviz/panel/pull/4006))
- Fix bug in `on_load` callback exception handling ([#4007](https://github.com/holoviz/panel/pull/4007))
- Ensure periodic callbacks are only started on main thread ([#4011](https://github.com/holoviz/panel/pull/4011))
- Ensure jupyter server extension handles explicit `root_dir` ([#4029](https://github.com/holoviz/panel/pull/4029))
- Ensure futures are correctly awaited when executed on thread ([#4031](https://github.com/holoviz/panel/pull/4031))

#### Components

- Ensure `Tabulator` handles filtering on edited values correctly if `show_index=False` ([#3988](https://github.com/holoviz/panel/pull/3988), [#4016](https://github.com/holoviz/panel/pull/4016))
- Ensure `Tabulator` declares numeric sorter for numeric dtypes ([#3999](https://github.com/holoviz/panel/pull/3999))
- Fix regression initializing `DiscreteSlider` with non-integer value ([#4009](https://github.com/holoviz/panel/pull/4009))
- Ensure that template.config.raw_css is correctly applied ([#4018](https://github.com/holoviz/panel/pull/4018))
- Fix handling `MenuButton` clicks when `split=True` ([#4021](https://github.com/holoviz/panel/pull/4021))
- Ensure styling on `Tabulator` with empty DataFrame does not error ([#4028](https://github.com/holoviz/panel/pull/4028))
- Allow changing `level` on `Debugger` widget ([#4057](https://github.com/holoviz/panel/pull/4057)

## Version 0.14.0

Date: 2022-09-30

This release focuses on three main themes:

- Support for running Panel apps entirely in the browser using WebAssembly (via Pyodide and PyScript)
- Improvements in the app-user experience by making it easier to build responsive and performant applications
- Improvements in the developer experience through static typing and docstrings.

Many, many thanks to everyone who filed issues or contributed to this release. In particular we would like to thank @janimo, @xavArtley, @thuydotm, @jmosbacher, @dmarx, @2WoLpH, @ipopa144, @sdc50 for contributions and @philippjfr, @Hoxbro, @maximlt, and @MarcSkovMadsen for ongoing maintenance and development.

### Features

- Add support for converting Panel apps to pyscript/pyodide ([#3817](https://github.com/holoviz/panel/pull/3817), [#3830](https://github.com/holoviz/panel/pull/3830), [#3851](https://github.com/holoviz/panel/pull/3851), [#3856](https://github.com/holoviz/panel/pull/3856), [#3857](https://github.com/holoviz/panel/pull/3857), [#3858](https://github.com/holoviz/panel/pull/3858), [#3860](https://github.com/holoviz/panel/pull/3860), [#3861](https://github.com/holoviz/panel/pull/3861), [#3863](https://github.com/holoviz/panel/pull/3863), [#3864](https://github.com/holoviz/panel/pull/3864), [#3868](https://github.com/holoviz/panel/pull/3868), [#3878](https://github.com/holoviz/panel/pull/3878))
- Manage our own CDN to improve performance and reliability for delivering JS payloads ([#3867](https://github.com/holoviz/panel/pull/3867), [#3870](https://github.com/holoviz/panel/pull/3870))
- Add ability to `defer_load` of components ([#3882](https://github.com/holoviz/panel/pull/3882))
- Add `pn.widget` helper function ([#1826](https://github.com/holoviz/panel/pull/1826), [#3589](https://github.com/holoviz/panel/pull/3589))
- Add `config.exception_handler` to easily capture, log and notify users about errors ([#3893](https://github.com/holoviz/panel/pull/3893))
- Implement `pn.cache` function for memoization support ([#2411](https://github.com/holoviz/panel/pull/2411))
- Rewrite server extension to run Panel applications in kernels so that previews run in the same environment as the deployed app ([#3763](https://github.com/holoviz/panel/pull/3763))
- Add ability to define authorization callback ([#3777](https://github.com/holoviz/panel/pull/3777))
- Support memray profiler ([#3509](https://github.com/holoviz/panel/pull/3509))
- Add liveness endpoint ([#3832](https://github.com/holoviz/panel/pull/3832))
- Add ability to configure exception handler ([#3896](https://github.com/holoviz/panel/pull/3896))

### Enhancements

- Ensure OAuth redirects to requested app and retains query arguments ([#3555](https://github.com/holoviz/panel/pull/3555))
- Add extension entry point ([#3738](https://github.com/holoviz/panel/pull/3738))
- Update Admin Logs page to use `Tabulator` ([#3694](https://github.com/holoviz/panel/pull/3694))
- Ensure `location.unsync` unsets query params ([#3806](https://github.com/holoviz/panel/pull/3806))
- Allow None value on numeric sliders and `LiteralInput` ([#3174](https://github.com/holoviz/panel/pull/3174))
- Allow serving admin panel with `pn.serve` ([#3798](https://github.com/holoviz/panel/pull/3798))
- Improve `ReactiveHTML` loop support and validation ([#3813](https://github.com/holoviz/panel/pull/3813))
- Support declaring `Perspective.plugin_config` pane ([#3814](https://github.com/holoviz/panel/pull/3814))
- Do not flicker busy indicator during `--autoreload` check ([#3804](https://github.com/holoviz/panel/pull/3804))
- Improve robustness of `state.curdoc` in threaded and async contexts ([#3776](https://github.com/holoviz/panel/pull/3776), [#3810](https://github.com/holoviz/panel/pull/3810), [#3834](https://github.com/holoviz/panel/pull/3834))
- Support datetime bounds for `DatetimePicker` and `DatetimeRangePicker` ([#3788](https://github.com/holoviz/panel/pull/3788))
- Allow setting the Oauth provider using environment variables ([#3698](https://github.com/holoviz/panel/pull/3698))
- Implement `Player.value_throttled` ([#3756](https://github.com/holoviz/panel/pull/3756))
- Ensure that URL query parameters are preserved during OAuth ([#3656](https://github.com/holoviz/panel/pull/3656))
- Improve `Markdown` code syntax highlighting ([#3758](https://github.com/holoviz/panel/pull/3758))
- Ensure components do not re-render if `background` or `loading` parameters change ([#3599](https://github.com/holoviz/panel/pull/3599))
- Add ability to define admin dashboard plugins ([#3668](https://github.com/holoviz/panel/pull/3668))
- Do not calculate embed state for disabled widgets ([#3757](https://github.com/holoviz/panel/pull/3757))
- Add hard bounds to editable sliders ([#3739](https://github.com/holoviz/panel/pull/3739))
- Add bundling of shared resources ([#3894](https://github.com/holoviz/panel/pull/3894))
- Add `Tabulator` as default `param.DataFrame` widget ([#3912](https://github.com/holoviz/panel/pull/3912))


### Documentation

- Overhaul documentation ([#3568](https://github.com/holoviz/panel/pull/3568))
- Improve Fast Template docstrings ([#3570](https://github.com/holoviz/panel/pull/3570))
- Reorganize docs and convert static notebooks to Markdown ([#3875](https://github.com/holoviz/panel/pull/3875), [#3833](https://github.com/holoviz/panel/pull/3833))
- Add DevelopingCustomModels to the webpage ([#3710](https://github.com/holoviz/panel/pull/3710))
- Improve typing ([#3561](https://github.com/holoviz/panel/pull/3561), [#3562](https://github.com/holoviz/panel/pull/3562), [#3592](https://github.com/holoviz/panel/pull/3592), [#3604](https://github.com/holoviz/panel/pull/3604), [#3714](https://github.com/holoviz/panel/pull/3714), [#3729](https://github.com/holoviz/panel/pull/3729))

### Compatibility & Version updates

- Support ipywidgets>=8.0 ([#3782](https://github.com/holoviz/panel/pull/3782))
- Bump jsoneditor package ([#3838](https://github.com/holoviz/panel/pull/3838))
- Upgrade to Tabulator 5.3.2 ([#3784](https://github.com/holoviz/panel/pull/3784))
- Improve Django compatibility ([#3843](https://github.com/holoviz/panel/pull/3843), [#3835](https://github.com/holoviz/panel/pull/3835))
- Remove all usage of deprecated `Pane`

### Bugs

#### Server

- Ensure closed websocket does not cause errors
- Handle session and websocket close cleanly ([#3769](https://github.com/holoviz/panel/pull/3769))
- Fix prefix handling for admin page ([#3809](https://github.com/holoviz/panel/pull/3809))
- Support admin dashboard in multi-process deployments ([#3812](https://github.com/holoviz/panel/pull/3812))
- Improve document cleanup when not invoked using `server_destroy` ([#3842](https://github.com/holoviz/panel/pull/3842))
- Ensure `pn.state.execute` dispatches immediately if possible ([#3859](https://github.com/holoviz/panel/pull/3859))
- Ensure autoload.js resources are appropriately prefixed ([#3873](https://github.com/holoviz/panel/pull/3873))

#### Notebook

- Fix support for copying cells and creating new views in JupyterLab ([#3652](https://github.com/holoviz/panel/pull/3652))
- Ensure output renders in VSCode notebook with latest ipywidgets ([#3765](https://github.com/holoviz/panel/pull/3765))
- Resolve issues with Jupyter slowdown due to event_loop patching on Windows ([#3770](https://github.com/holoviz/panel/pull/3770))
	- Ensure old comm managers do not raise errors in notebook ([#3853](https://github.com/holoviz/panel/pull/3853))
	- Simplify rendering of ipywidget ([#3937](https://github.com/holoviz/panel/pull/3937))

#### Tabulator

- Do not re-render `Tabulator` on `css_classes` or `background` change ([#3598](https://github.com/holoviz/panel/pull/3598))
- Ensure expand icon updates on `Tabulator.expanded` change ([#3703](https://github.com/holoviz/panel/pull/3703))
- Update `page` Parameter when pagination is 'local' ([#3704](https://github.com/holoviz/panel/pull/3704))
- Do not apply `sorters` on `Tabulator` cell edits ([#3744](https://github.com/holoviz/panel/pull/3744))
- Ensure `Tabulator.controls` renders ([#3768](https://github.com/holoviz/panel/pull/3768))
- Ensure correctness of event row and selection indices in `Tabulator` ([#3771](https://github.com/holoviz/panel/pull/3771), [#3841](https://github.com/holoviz/panel/pull/3841))
- Fix issues with frontend and backend sorters being out of sync in Tabulator ([#3825](https://github.com/holoviz/panel/pull/3825), [#3839](https://github.com/holoviz/panel/pull/3839))
- Fix default values of a list header filter in `Tabulator` ([#3826](https://github.com/holoviz/panel/pull/3826))
- Fix the edit event with a python filter in `Tabulator` ([#3829](https://github.com/holoviz/panel/pull/3829))
- Disable client-side date filtering on `Tabulator` ([#3849](https://github.com/holoviz/panel/pull/3849))
- Support editing of pandas masked array dtypes in `Tabulator` ([#3850](https://github.com/holoviz/panel/pull/3850))
- Fix issues editing a cell when client-side filtering applied ([#3852](https://github.com/holoviz/panel/pull/3852))
- Do not recompute data when local pagination is enabled ([#3854](https://github.com/holoviz/panel/pull/3854))
- Don't skip filtering when the column name is undefined ([#3862](https://github.com/holoviz/panel/pull/3862))

#### Misc

- Fix `FileInput.save` ([#3579](https://github.com/holoviz/panel/pull/3579))
- Fix issues with `Matplotlib.high_dpi` option ([#3591](https://github.com/holoviz/panel/pull/3591), [#3594](https://github.com/holoviz/panel/pull/3594))
- Ensure layout recomputes on `HTML`/`Markdown` re-rerender ([#3616](https://github.com/holoviz/panel/pull/3616))
- Allow overriding all widget parameters on `Param` pane ([#3754](https://github.com/holoviz/panel/pull/3754))
- Ensure `DatePicker` start/end are transformed when jslinked ([#3759](https://github.com/holoviz/panel/pull/3759))
- Ensure notifications can be enabled without a template ([#3820](https://github.com/holoviz/panel/pull/3820))
- Ensure `ReactiveHTML` inline callbacks on loop variables return correct node ([#3840](https://github.com/holoviz/panel/pull/3840))
- Ensure that `Perspective` does not take precedence on empty dict ([#3936](https://github.com/holoviz/panel/pull/3936))
- Improve `sizing_mode` behavior when width/height are specified ([#3955](https://github.com/holoviz/panel/pull/3955))
- Do not load notyf resources unless notifications are enabled ([#3958](https://github.com/holoviz/panel/pull/3958))

## Version 0.13.1

Date: 2022-05-20

### Enhancements

- Add repr to cell and edit events ([#3434](https://github.com/holoviz/panel/pull/3534))
- Improvements for pyodide handling ([#3444](https://github.com/holoviz/panel/pull/3444), [#3508](https://github.com/holoviz/panel/pull/3508), [#3511](https://github.com/holoviz/panel/pull/3511))
- Add support for `Plotly` animation frames ([#3449](https://github.com/holoviz/panel/pull/3499))
- Implement single and multi-selection in Vega pane ([#3470](https://github.com/holoviz/panel/pull/3470), [#3499](https://github.com/holoviz/panel/pull/3499), [#3505](https://github.com/holoviz/panel/pull/3505))
- Add typehints to help developers and users ([#3476](https://github.com/holoviz/panel/pull/3476))
- Add `pn.state.execute` method to run callbacks in the right context ([#3550](https://github.com/holoviz/panel/pull/3550))
- Add support for asynchronous `on_edit`/`on_click` Tabulator callbacks ([#3550](https://github.com/holoviz/panel/pull/3550))
- Add `DatetimeRangeSlider` widget ([#3548](https://github.com/holoviz/panel/pull/3548))


### Bug fixes

- Fix pyodide array buffer conversion ([#3409](https://github.com/holoviz/panel/pull/3409))
- Allow `placeholder` to be updated on `TextEditor` ([#3427](https://github.com/holoviz/panel/pull/3427))
- Fix issues editing data in sorted columns ([#3431](https://github.com/holoviz/panel/pull/3431))
- Ensure bokeh correctly detects whether `HTML`/`Markdown` contains latex ([#3438](https://github.com/holoviz/panel/pull/3438))
- Ensure notifications work on server created with `pn.serve` and `.show` ([#3445](https://github.com/holoviz/panel/pull/3445))
- Replace slickgrid background image in custom `FastTemplate` CSS ([#3461](https://github.com/holoviz/panel/pull/3461))
- Ensure `param.Array` is synced correctly in `ReactiveHTML` ([#3456](https://github.com/holoviz/panel/pull/3456))
- Ensure selection on filtered `Tabulator` does not raise out-of-bounds error ([#3462](https://github.com/holoviz/panel/pull/3462))
- Ensure updating `Tabulator` does not reset scroll position ([#3450](https://github.com/holoviz/panel/issues/3450))
- Various fixes for `FastTemplate` CSS ([#3464](https://github.com/holoviz/panel/pull/3464))
- Ensure `Tabulator` `on_click` and `on_edit` events return correct row when paginated ([#3410](https://github.com/holoviz/panel/pull/3410))
- Fix broken JupyterLab preview ([#3469](https://github.com/holoviz/panel/pull/3469))
- Skip `Tabulator` row selection when clicking on expand button ([#3474](https://github.com/holoviz/panel/pull/3474))
- Ensure overflow in `MaterialTemplate` is not clipped ([#3492](https://github.com/holoviz/panel/pull/3492))
- Allow providing `--index` for directory style apps ([#3493](https://github.com/holoviz/panel/pull/3493))
- Ensure Tabulator expanded rows are sized correctly after re-render ([#3507](https://github.com/holoviz/panel/pull/3507))
- Make CodeHandler robust to document that has been destroyed ([#3510](https://github.com/holoviz/panel/pull/3510))
- Do not sync `DataFrame` widget `sorters` parameter with bokeh model ([#3527](https://github.com/holoviz/panel/pull/3527))
- Ensure that HoloViews callback events are not auto-dispatched ([#3528](https://github.com/holoviz/panel/pull/3528))
- Ensure non-updateable `Pane` can be updated inside `Tabs` ([#3532](https://github.com/holoviz/panel/pull/3532))
- Fix slowdown of JupyterLab on Windows ([#3531](https://github.com/holoviz/panel/pull/3431))
- Fix issue with inverted data when editing a cell in a sorted Tabulator column ([#3531](https://github.com/holoviz/panel/pull/3531))
- Ensure `Tabulator` has correct layout after re-render ([#3536](https://github.com/holoviz/panel/pull/3536))
- Do not log events generated by admin page on the admin page ([#3539](https://github.com/holoviz/panel/pull/3539))
- Fix Tabulator events when the original column is not a string ([#3541](https://github.com/holoviz/panel/pull/3541))

### Documentation

- Adds docstrings to layouts ([#3417](https://github.com/holoviz/panel/pull/3417))
- Show how to filter categorical and temporal data from `Altair`/VegaLite ([#3401](https://github.com/holoviz/panel/pull/3401))
- Document how to make a `Tabulator` column non-editable ([#3489](https://github.com/holoviz/panel/pull/3489))

## Version 0.13.0

Date: 2022-04-15

Blog post: https://blog.holoviz.org/panel_0.13.0.html

### Features

- Add support for scheduling global callbacks ([#2661](https://github.com/holoviz/panel/pull/2661))
- MathJax now supported in `Markdown` and `HTML` ([#2847](https://github.com/holoviz/panel/pull/2847))
- Improved support for async (e.g. in ParamMethod/ParamFunction, bind, onload etc.) ([#2964](https://github.com/holoviz/panel/pull/2964), [#3264](https://github.com/holoviz/panel/pull/3264), [#2737](https://github.com/holoviz/panel/pull/2737))
- Support rendering Panel objects in Jupyterlite and Pyodide ([#3252](https://github.com/holoviz/panel/pull/3252), [#3361](https://github.com/holoviz/panel/pull/3361), [#3381](https://github.com/holoviz/panel/pull/3381))
- Add `JSONEditor` widget ([#1974](https://github.com/holoviz/panel/pull/1974))
- Add quill.js based `TextEditor` widget ([#2875](https://github.com/holoviz/panel/pull/2875))
- Add `GenericLoginHandler` for custom OAuth ([#2873](https://github.com/holoviz/panel/pull/2873), [#2960](https://github.com/holoviz/panel/pull/2960))
- Implement `Notifications` API for templates ([#3093](https://github.com/holoviz/panel/pull/3093))
- Implement built-in threading ([#2597](https://github.com/holoviz/panel/pull/2597), [#2632](https://github.com/holoviz/panel/pull/2632), [#3081](https://github.com/holoviz/panel/pull/3081))
- Implement profiling page for Panel ([#2645](https://github.com/holoviz/panel/pull/2645), [#2664](https://github.com/holoviz/panel/pull/2664), [#2667](https://github.com/holoviz/panel/pull/2667), [#2707](https://github.com/holoviz/panel/pull/2707), [#2905](https://github.com/holoviz/panel/pull/2905))
- Implement support for `Vega` events ([#2592](https://github.com/holoviz/panel/pull/2592))
- Implement `ArrayInput` widget ([#2047](https://github.com/holoviz/panel/pull/2047))
- Add `Debugger` widget ([#2548](https://github.com/holoviz/panel/pull/2548))
- Add LinearGauge indicator ([#3222](https://github.com/holoviz/panel/pull/3222))
- Add `ComponentResourceHandler` to server ([#3284](https://github.com/holoviz/panel/pull/3284), [#3289](https://github.com/holoviz/panel/pull/3289), [#3303](https://github.com/holoviz/panel/pull/3303))

### Enhancements

#### Components

- Editable sliders `name` can be changed ([#2678](https://github.com/holoviz/panel/pull/2678))
- Make `Plotly` pane resize when window resizes ([#2704](https://github.com/holoviz/panel/pull/2704))
- `Viewer` objects can now be used with `pn.serve` ([#2769](https://github.com/holoviz/panel/pull/2769))
- `VTK` improvement for NaN handling ([#2826](https://github.com/holoviz/panel/pull/2826))
- Add support for configuring `Vega` output ([#2846](https://github.com/holoviz/panel/pull/2846))
- Add a `groups` parameter to `Select` widget ([#2876](https://github.com/holoviz/panel/pull/2876))
- Add `Card.hide_header` option ([#2947](https://github.com/holoviz/panel/pull/2947))
- Support bytes and pathlib.Path objects on Image ([#2963](https://github.com/holoviz/panel/pull/2963), [#3294](https://github.com/holoviz/panel/pull/3294))
- Add programmatic control over Player widget ([#2970](https://github.com/holoviz/panel/pull/2970), [#2994](https://github.com/holoviz/panel/pull/2994))
- Add alphabetical and custom sort to `Param` ([#2986](https://github.com/holoviz/panel/pull/2986))
- Add `autoplay` and `muted` to `Audio` and `Video` ([#3053](https://github.com/holoviz/panel/pull/3053))
- Add a `disabled_options` parameter to a custom Select widget ([#3067](https://github.com/holoviz/panel/pull/3067))
- Expose the `orientation` parameter of the button group widgets ([#3083](https://github.com/holoviz/panel/pull/3083))
- Add support for rendering pandas styler objects ([#3152](https://github.com/holoviz/panel/pull/3152))
- `Viewer` now better at working with `depends` functions ([#3159](https://github.com/holoviz/panel/pull/3159))
- Improve support for jinja2 loops in `ReactiveHTML` ([#3236](https://github.com/holoviz/panel/pull/3236))
- Add ability to require explicit load of ReactiveHTML extension ([#3254](https://github.com/holoviz/panel/pull/3254))
- Improve datetime handling of sliders ([#3276](https://github.com/holoviz/panel/pull/3276))
- Add support for multiple files in `FileInput.save` ([#3300](https://github.com/holoviz/panel/pull/3300))
- Add improved Tabs model that resolves sizing and hover issues ([#3301](https://github.com/holoviz/panel/pull/3301), [#3321](https://github.com/holoviz/panel/pull/3321), [#3329](https://github.com/holoviz/panel/pull/3329))

#### Tabulator

- Add support to expand rows in `Tabulator` ([#2762](https://github.com/holoviz/panel/pull/2762), [#2837](https://github.com/holoviz/panel/pull/2837), [#3010](https://github.com/holoviz/panel/pull/3010), [#3163](https://github.com/holoviz/panel/pull/3163))
- Implement client-side filtering on `Tabulator` ([#2815](https://github.com/holoviz/panel/pull/2815), [#3298](https://github.com/holoviz/panel/pull/3298))
- Add `Tabulator.header_align` parameter ([#2861](https://github.com/holoviz/panel/pull/2861))
- Implement `Tabulator.on_edit` callbacks ([#2887](https://github.com/holoviz/panel/pull/2887), [#3209](https://github.com/holoviz/panel/pull/3209), [#2958](https://github.com/holoviz/panel/pull/2958))
- Implement DateEditor and DatetimeEditor for `Tabulator` ([#2899](https://github.com/holoviz/panel/pull/2899), [#3008](https://github.com/holoviz/panel/pull/3008))
- Implement `Tabulator.buttons` ([#3111](https://github.com/holoviz/panel/pull/3111))
- Redesign `Tabulator.styles` handling ([#3175](https://github.com/holoviz/panel/pull/3175))
- Set default alignment for `Tabulator` ([#3194](https://github.com/holoviz/panel/pull/3194))
- Bidirectionally sync `Tabulator.sorters` ([#3217](https://github.com/holoviz/panel/pull/3217))
- Add support for setting percentage widths on `Tabulator` columns ([#3239](https://github.com/holoviz/panel/pull/3239))
- Add `Tabulator.on_click` callback ([#3245](https://github.com/holoviz/panel/pull/3245))
- Restore `Tabulator` scroll position after patch ([#3273](https://github.com/holoviz/panel/pull/3273))
- Enable max row limits for `Tabulator` ([#3306](https://github.com/holoviz/panel/pull/3306))

#### Notebook

- Add basic JupyterLab theme support ([#2848](https://github.com/holoviz/panel/pull/2848))
- Support jupyter server `root_dir` with lab extension ([#3172](https://github.com/holoviz/panel/pull/3172))
- Avoid multiple extension execution in the notebook ([#3266](https://github.com/holoviz/panel/pull/3266))
- Added fullpath to `jupyter_server_extension` ([#3270](https://github.com/holoviz/panel/pull/3270))

#### General improvements

- Warn users if extension is not loaded before server page is rendered ([#2766](https://github.com/holoviz/panel/pull/2766))
- Sync URL location hash interactively ([#2982](https://github.com/holoviz/panel/pull/2982))
- Change accent and header background color for Fast Templates ([#2984](https://github.com/holoviz/panel/pull/2984))
- Add thread safety and TTL to `pn.state.as_cached` ([#3198](https://github.com/holoviz/panel/pull/3198))
- Add py.typed file to support mypy ([#3055](https://github.com/holoviz/panel/pull/3055))
- Handle authentication errors ([#3096](https://github.com/holoviz/panel/pull/3096))
- Support saving png to file-like objects ([#3155](https://github.com/holoviz/panel/pull/3155))
- Check if there are any query parameters in `baseurl` and adds it to `location.search` if possible ([#3214](https://github.com/holoviz/panel/pull/3214))
- Improve handling of `--index` CLI argument ([#3221](https://github.com/holoviz/panel/pull/3221))
- Fix event dispatch ([#3231](https://github.com/holoviz/panel/pull/3231))
- Add azure oauth v2.0 endpoint support ([#3224](https://github.com/holoviz/panel/pull/3224))
- Ensure `gc.collect` is not excessively called ([#3259](https://github.com/holoviz/panel/pull/3259))
- Added `panel.reactive` and `panel.viewable` to namespace ([#3157](https://github.com/holoviz/panel/pull/3157))
- Consistent handling of page title ([#3290](https://github.com/holoviz/panel/pull/3290))

### Bugs

#### Components

- Fix warnings in `ReactiveHTML` regex ([#2786](https://github.com/holoviz/panel/pull/2786))
- Fixed UTF-8 decoding in Terminal widget ([#2880](https://github.com/holoviz/panel/pull/2880))
- Allow a `param.Selector` with no objects to be casted to `AutocompleteInput` ([#2966](https://github.com/holoviz/panel/pull/2966))
- Update `ButtonGroup` value when changing options ([#2999](https://github.com/holoviz/panel/pull/2999))
- Fix `TQDM` style color reset ([#3040](https://github.com/holoviz/panel/pull/3040))
- Fix align-items on `Flexbox` ([#3122](https://github.com/holoviz/panel/pull/3122))
- Fix issue serializing `Spinner` with negative value ([#3154](https://github.com/holoviz/panel/pull/3154))
- Fixes for jslinking `HoloViews` components ([#3165](https://github.com/holoviz/panel/pull/3165))
- `BooleanStatus` and `LoadingSpinner` now update when changing color ([#3191](https://github.com/holoviz/panel/pull/3191))
- Fix `Widget.from_param` when precedence is negative ([#3199](https://github.com/holoviz/panel/pull/3199))
- Ensure `DiscreteSlider` label is updated ([#3278](https://github.com/holoviz/panel/pull/3278))
- Ensure `ReactiveHTML` template variables only escapes exact matches ([#3279](https://github.com/holoviz/panel/pull/3279))
- Fix handling of single and empty options on `DiscreteSlider` ([#3297](https://github.com/holoviz/panel/pull/3297))
- Ensure `Progress` correctly initializes as indeterminate ([#3307](https://github.com/holoviz/panel/pull/3307))
- Always resolve DOM nodes in ReactiveHTML._scripts ([#3311](https://github.com/holoviz/panel/pull/3311))
- Fixes `CrossSelector.disabled` parameter ([#3326](https://github.com/holoviz/panel/pull/3326))
- Fix `EditableSlider` updates when no `value_throttled` is set ([#3387](https://github.com/holoviz/panel/pull/3387))

#### Tabulator

- Fix HTMLTemplateFormatter on `Tabulator` ([#2781](https://github.com/holoviz/panel/pull/2781))
- Fix layout of `Tabulator` with non-default theme ([#3147](https://github.com/holoviz/panel/pull/3147))
- Ensure `Tabulator` selection is not reset on patch ([#3287](https://github.com/holoviz/panel/pull/3287))
- Fix `Tabulator.download` method ([#3292](https://github.com/holoviz/panel/pull/3292))
- Restore ability to limit number of `selectable` rows on `Tabulato` ([#3295](https://github.com/holoviz/panel/pull/3295))
- Ensure `Tabulator` value update reports correct old value ([#3308](https://github.com/holoviz/panel/pull/3308))

#### Templates

- Fix Fast template vertical slider CSS ([#3045](https://github.com/holoviz/panel/pull/3045))
- Fix template `theme.css` ([#3057](https://github.com/holoviz/panel/pull/3057))
- Ensure roots are rendered into `GoldenTemplate` ([#3313](https://github.com/holoviz/panel/pull/3313))
- Ensure correct theme is applied to `HoloViews` pane in template ([#3386](https://github.com/holoviz/panel/pull/3386))

#### General

- Added check for bool in `Location.parse_query` ([#2759](https://github.com/holoviz/panel/pull/2759))
- Ensure cleanup happens when enabling `--warm` or `--autoreload` with Bokeh 2.4 ([#2760](https://github.com/holoviz/panel/pull/2760))
- Ensure autoload.js correctly determines `state.rel_path` ([#2776](https://github.com/holoviz/panel/pull/2776))
- Fix issue with `.app` method ([#3047](https://github.com/holoviz/panel/pull/3047))
- Add document argument to django.py autoload_js_script call ([#3100](https://github.com/holoviz/panel/pull/3100))
- Avoid sending messages on closed or closing Websocket ([#3115](https://github.com/holoviz/panel/pull/3115))
- Fix Django resource handling ([#3116](https://github.com/holoviz/panel/pull/3116))
- Fix handling of `loading_max_height` ([#3205](https://github.com/holoviz/panel/pull/3205))
- Fix Django `DocConsumer` ([#3281](https://github.com/holoviz/panel/pull/3281))
- Fix `jupyter_server_config` for preview server extension ([#3291](https://github.com/holoviz/panel/pull/3291))
- Fix handling of `oauth_provider` argument to `panel.io.server.serve` ([#3293](https://github.com/holoviz/panel/pull/3293))
- Allow exporting absolute paths when saving ([#3305](https://github.com/holoviz/panel/pull/3305))

### Documentation

- Added `ToggleGroup` docs ([#2679](https://github.com/holoviz/panel/pull/2679))
- Adds a code of conduct ([#2892](https://github.com/holoviz/panel/pull/2892))
- Add docstrings to sliders module ([#3176](https://github.com/holoviz/panel/pull/3176))
- Gallery Examples for Graphviz and NetworkX ([#2732](https://github.com/holoviz/panel/pull/2732))
- Add layouts + throttling sections to Performance docs ([#3171](https://github.com/holoviz/panel/pull/3171))
- Adds `Plotly` styling gallery notebook ([#3038](https://github.com/holoviz/panel/pull/3038))
- Adds a matplotlib style guide notebook to gallery ([#3036](https://github.com/holoviz/panel/pull/3036))
- Adds vega altair style example for the gallery. ([#3032](https://github.com/holoviz/panel/pull/3032))
- Wrap new gallery examples into apps ([#2546](https://github.com/holoviz/panel/pull/2546))
- Add docstring to panel module ([#3177](https://github.com/holoviz/panel/pull/3177))
- added documentation for gcp ([#3119](https://github.com/holoviz/panel/pull/3119))
- Add docs about the file size limits of the `FileInput` widget ([#3044](https://github.com/holoviz/panel/pull/3044))
- Add docstrings for most widgets and panes ([#3352](https://github.com/holoviz/panel/pull/3352), [#3353](https://github.com/holoviz/panel/pull/3353), [#3354](https://github.com/holoviz/panel/pull/3354), [#3359](https://github.com/holoviz/panel/pull/3359), [#3365](https://github.com/holoviz/panel/pull/3365), [#3366](https://github.com/holoviz/panel/pull/3366), [#3367](https://github.com/holoviz/panel/pull/3367), [#3369](https://github.com/holoviz/panel/pull/3369))

### Compatibility

- Update to latest version of `Perspective` ([#3318](https://github.com/holoviz/panel/pull/3318))
- Update `Vega` version ([#3320](https://github.com/holoviz/panel/pull/3320))
- Update `ipywidgets` support for compatibility with latest bokeh ([#3206](https://github.com/holoviz/panel/pull/3206), [#3299](https://github.com/holoviz/panel/pull/3299))
- Bump plotly.js version ([#3227](https://github.com/holoviz/panel/pull/3227))
- Updates to Param 2.0 API ([#2845](https://github.com/holoviz/panel/pull/2845))
- Updates for Python 3.10 deprecations ([#3065](https://github.com/holoviz/panel/pull/3065))
- Update and improve `DeckGL` pane ([#3158](https://github.com/holoviz/panel/pull/3158))

### API Changes

- Make `Param.mapping` public ([#3173](https://github.com/holoviz/panel/pull/3173))
- Switch `DatetimePicker` `start`/`end` to `param.Date` ([#3202](https://github.com/holoviz/panel/pull/3202))
- `Perspective` parameters renamed: `row_pivots` -> `split_by`, `column_pivots` -> `group_by` and `computed_columns` -> `expressions` ([#3318](https://github.com/holoviz/panel/pull/3318))

## Version 0.12.7

Date: 2021-03-27

The 0.12.7 release primarily fixes an incompatibility with the new jinja2 3.1.0 release. Many thanks to @maartenbreddels, @govinda18, @raybellwaves and the maintainers @maximlt and @philippjfr for contributing further fixes to this release.

Bug fixes:

- Wrong offset when memoryview format is non-byte ([#3206](https://github.com/holoviz/panel/pull/3206))
- Support jupyter server root_dir with lab extension ([#3172](https://github.com/holoviz/panel/pull/3172))

Docs:

- add note on enabling panel widget on Jupyter Lab ([#3029](https://github.com/holoviz/panel/pull/3029))
- Remove redundant and confusing JupyterLab install instructions ([#3037](https://github.com/holoviz/panel/pull/3037))

Compatibility:

- Fix jinja2 imports ([#3258](https://github.com/holoviz/panel/pull/3258))

## Version 0.12.6

Date: 2021-12-08

The 0.12.6 release fixes a major regression introduced in the last release along with a small number of pre-existing bugs.

Regressions:

- Always load imported bokeh extensions ([#2957](https://github.com/holoviz/panel/pull/2957))
- Fix regression rendering `HoloViews` plotly backend ([#2961](https://github.com/holoviz/panel/pull/2961))

Bug fixes:

- Do not run `Ace` import on initialization ([#2959](https://github.com/holoviz/panel/pull/2959))
- Improve handling of `ReactiveHTML` cleanup ([#2974](https://github.com/holoviz/panel/pull/2974), [#2993](https://github.com/holoviz/panel/pull/2993))
- Ensure empty `Str` has same height as non-empty ([#2981](https://github.com/holoviz/panel/pull/2981))
- Ensure `Tabulator` supports grouping on numeric columns ([#2987](https://github.com/holoviz/panel/pull/2987))
- Fix `Tabulator` with multi-index and pagination ([#2989](https://github.com/holoviz/panel/pull/2989))
- Allow index as column name in table widgets ([#2990](https://github.com/holoviz/panel/pull/2990))
- Ensure TemplateActions component does not have height ([#2997](https://github.com/holoviz/panel/pull/2997))

## Version 0.12.5

Date: 2021-11-23

The 0.12.5 release contains a larger number of bug fixes and minor enhancements. Many thanks to @pmav99, @samuelyeewl, @xavArtley, @L8Y, @Prashant0kgp, @t-houssian, @kristw, @jlstevens and the maintainers @maximlt, @MarcSkovMadsen and @philippjfr for their contributions to this release.

Compatibility:

- Ensure ipywidget rendering is compatible with ipykernel>6 and bokeh>2.4 ([#2798](https://github.com/holoviz/panel/pull/2798))
- Build panel.js against bokeh.js 2.4.2 ([#2945](https://github.com/holoviz/panel/pull/2945))

Enhancements:

- Add 'light' to list of button types ([#2814](https://github.com/holoviz/panel/pull/2814), [#2816](https://github.com/holoviz/panel/pull/2816))
- Make OAuth cookie expiry configurable ([#2724](https://github.com/holoviz/panel/pull/2724))
- Run `onload` callbacks with `--warm` option ([#2844](https://github.com/holoviz/panel/pull/2844))
- Improve Plotly responsive sizing behavior ([#2838](https://github.com/holoviz/panel/pull/2838))
- Adds escape parameter to `DataFrame` pane to enable using html markup ([#2893](https://github.com/holoviz/panel/pull/2893))
- Allow to update the completions options from a parameter ([#2895](https://github.com/holoviz/panel/pull/2895))
- `Tabs` cache dynamic contents ([#2909](https://github.com/holoviz/panel/pull/2909))
- Allow setting a maximum height for the loading indicator ([#2910](https://github.com/holoviz/panel/pull/2910))
- Ensure loading of MathJax bundle is optional ([#2919](https://github.com/holoviz/panel/pull/2919))

Bug fixes:

- Resolve issues with inline resources on save ([#2794](https://github.com/holoviz/panel/pull/2794))
- Restore ability to set a maximum number of selectable rows on `Tabulator` ([#2791](https://github.com/holoviz/panel/pull/2791))
- Fixed bug where Tabulator with remote pagination would modify the wrong rows ([#2801](https://github.com/holoviz/panel/pull/2801))
- Ensure non-exported requirejs modules do not error ([#2808](https://github.com/holoviz/panel/pull/2808))
- Ensure `Tabulator` checkbox selection only happens in checkbox column ([#2812](https://github.com/holoviz/panel/pull/2812))
- `Vtkvolume` correction of dimensions order ([#2818](https://github.com/holoviz/panel/pull/2818))
- Allow data item to miss optional field in `Vega` pane ([#2853](https://github.com/holoviz/panel/pull/2853))
- Allow to set `AutoCompleteInput` in a Param pane ([#2874](https://github.com/holoviz/panel/pull/2874))
- Fix `Terminal` keystroke and size handling ([#2878](https://github.com/holoviz/panel/pull/2878))
- Fix `Tabulator` styles on scroll ([#2881](https://github.com/holoviz/panel/pull/2881))
- Do not sync `Indicator` properties from frontend to avoid errors ([#2886](https://github.com/holoviz/panel/pull/2886))
- Fix roundtrip of datetimes on `ReactiveData` components ([#2888](https://github.com/holoviz/panel/pull/2888))
- Fix handling of `Plotly` pane in `Tabs` ([#2890](https://github.com/holoviz/panel/pull/2890))
- Fix bokeh colorbar background for dark theme ([#2897](https://github.com/holoviz/panel/pull/2897))
- Fix issues when streaming or patching `ReactiveData` ([#2900](https://github.com/holoviz/panel/pull/2900))
- Ensure stream and patch events do not boomerang ([#2902](https://github.com/holoviz/panel/pull/2902))
- Fixes for `Card` rendering in `MaterialTemplate` ([#2911](https://github.com/holoviz/panel/pull/2911), [#2912](https://github.com/holoviz/panel/pull/2912))
- Ensure `HoloViews` matplotlib output uses tight layout ([#2920](https://github.com/holoviz/panel/pull/2920))
- Fix decoding of single quoted strings in url parameters ([#2925](https://github.com/holoviz/panel/pull/2925))
- Fix Tabulator checkbox selection ([#2931](https://github.com/holoviz/panel/pull/2931))
- Fix Vega pane sizing issues ([#2933](https://github.com/holoviz/panel/pull/2933))
- Ensure toggled Accordion only triggers one event on change of active Card ([#2934](https://github.com/holoviz/panel/pull/2934))
- Ensure LiteralInput JS deserializer does not insert extra spaces ([#2935](https://github.com/holoviz/panel/pull/2935))
- Fix issue in detecting script data assignment in `ReactiveHTML` ([#2939](https://github.com/holoviz/panel/pull/2939))
- Ensure `Card` collapsible icon offset is computed robustly ([#2940](https://github.com/holoviz/panel/pull/2940))
- Ensure `--autoreload` does not reload panel modules ([#2941](https://github.com/holoviz/panel/pull/2941))
- Ensure `pn.state.curdoc` is available to async callbacks ([#2942](https://github.com/holoviz/panel/pull/2942))

Documentation:

- Fix default values of panels.io.server.serve(](https://github.com/holoviz/panel/pull/)) ([#2799](https://github.com/holoviz/panel/pull/2799))
- Update docs about pn.serve per user state ([#2849](https://github.com/holoviz/panel/pull/2849))
- Added FastApi in the user guide for embedding apps ([#2870](https://github.com/holoviz/panel/pull/2870))
- Simplify homepage ([#2850](https://github.com/holoviz/panel/pull/2850))

CVEs:

- Update jQuery to remediate CVEs ([#2885](https://github.com/holoviz/panel/pull/2885))

## Version 0.12.4

Date: 2021-09-24

The 0.12.4 release fixes a number of bugs and a regression of the autoreload feature in 0.12.2 and 0.12.3.

Compatibility:

- Fix issues with `--autoreload` caused by changes in Bokeh 2.4 ([#2755](https://github.com/holoviz/panel/pull/2755))

Enhancements:

- Ensure user is warned if an extension was not loaded in time on server ([#2765](https://github.com/holoviz/panel/pull/2765))
- Allow Viewer classes to be served ([#2768](https://github.com/holoviz/panel/pull/2768))
- Add support for rendering `.ico` files and `pathlib` objects ([#2757](https://github.com/holoviz/panel/pull/2757))

Bug fixes:

- Fixed export of vtk.js module ([#2562](https://github.com/holoviz/panel/pull/2562))
- Fix broken `HTMLTemplateFormatter` on `Tabulator` ([#2730](https://github.com/holoviz/panel/pull/2730))
- Fix serialization issues of Panel components on `ReactiveHTML` ([#2743](https://github.com/holoviz/panel/pull/2743))
- Ensure `FlexBox` behaves like a layout and makes its children discoverable ([#2779](https://github.com/holoviz/panel/pull/2779))
- Ensure `Plotly` plots can be updated in tabs ([#2747](https://github.com/holoviz/panel/pull/2747))
- Fix embedding of Panel apps in Flask ([#2727](https://github.com/holoviz/panel/pull/2727))
- Ensure `Spinner` widget honors bounds when created from `Param` object ([#2740](https://github.com/holoviz/panel/pull/2740))
- Ensure `Tabulator` style does not disappear after resize event ([#2770](https://github.com/holoviz/panel/pull/2770))
- Fix `PeriodicCallback` errors ([#2764](https://github.com/holoviz/panel/pull/2764))
- Fix syncing of boolean types with URL parameters ([#2758](https://github.com/holoviz/panel/pull/2758))
- Ensure `Tabulator.download_menu` applies kwargs to the filename `TextInput` ([#2763](https://github.com/holoviz/panel/pull/2764))
- Ensure `Tabulator` does not error when no Styler is defined ([#2785](https://github.com/holoviz/panel/pull/2785))

Documentation:

- Fix MaterialUI custom component example ([#2680](https://github.com/holoviz/panel/pull/2680))
- Fix image url in `Markdown` reference gallery example ([#2734](https://github.com/holoviz/panel/pull/2734))
- Add Folium thumbnail in reference gallery ([#2744](https://github.com/holoviz/panel/pull/2744))


## Version 0.12.3

Date: 2021-09-17

The 0.12.2 release unfortunately has a compatibility issue with Bokeh 2.4 which broke the `show()` method. This release fixes this regression.

- Patch Bokeh to fix show() ([#2748](https://github.com/holoviz/panel/pull/2748))


## Version 0.12.2

Date: 2021-09-16

This a patch release with a small number of bug fixes and compatibility for bokeh 2.4. Many thanks to the contributors @Stubatiger, @maximlt, @nghenzi and the maintainers @MarcSkovMadsen and @philippjfr for the fixes in this release.

Enhancements:

- Add option to hide constant parameters on `Param` pane ([#2637](https://github.com/holoviz/panel/issues/2637))
- Added `on_session_destroyed` callback ([#2659](https://github.com/holoviz/panel/issues/2659))
- Stricter validation for linking syntax in `ReactiveHTML._template` ([#2689](https://github.com/holoviz/panel/issues/2689))

Bug fixes:

- Improved thread safety ([#2631](https://github.com/holoviz/panel/issues/2631))
- Ensure sessions get distinct files in `config` ([#2646](https://github.com/holoviz/panel/issues/2646))
- Fix bug when updating `Trend` data ([#2647](https://github.com/holoviz/panel/issues/2647))
- Ensure sorters are applied correctly after updating `Tabulator` value ([#2639](https://github.com/holoviz/panel/issues/2639))
- Correctly reflect filtered data on `Tabulator.selection` ([#2676](https://github.com/holoviz/panel/issues/2676)
- Unescape child literal HTML in ReactiveHTML ([#2690](https://github.com/holoviz/panel/issues/2690))
- Ensure Trend indicator can be rendered in layout ([#2694](https://github.com/holoviz/panel/issues/2694))

Documentation:

- Enhance templates docs ([#2658](https://github.com/holoviz/panel/issues/2658))
- Add Folium reference notebook ([#2672](https://github.com/holoviz/panel/issues/2672))

Compatibility:

- Add support for bokeh 2.4 ([#2644](https://github.com/holoviz/panel/issues/2644), [#2687](https://github.com/holoviz/panel/issues/2687), [#2696](https://github.com/holoviz/panel/issues/2696))


## Version 0.12.1

Date: 2021-08-10

This is a patch release with a small number of fixes following the 0.12.0 release. Many thanks to the maintainers @MarcSkovMadsen and @philippjfr for the fixes in this release.

Enhancements:

- Bundle .map files during build to allow source mapping ([#2591](https://github.com/holoviz/panel/issues/2591))
- Various style improvements for Fast templates ([#2604](https://github.com/holoviz/panel/issues/2604), [#2609](https://github.com/holoviz/panel/issues/2609), [#2611](https://github.com/holoviz/panel/issues/2611), [#2615](https://github.com/holoviz/panel/issues/2615))
- Implement hierarchical aggregation for `Tabulator` ([#2624](https://github.com/holoviz/panel/issues/2624))

Bug fixes:

- Fix logo on Fast templates ([#2184](https://github.com/holoviz/panel/issues/2184))
- Fix height responsiveness of Folium pane ([#2231](https://github.com/holoviz/panel/issues/2231))
- Fix bug updating `Tqdm` indicator ([#2554](https://github.com/holoviz/panel/issues/2554))
- Ensure `--autoreload` doesn't error on cleaned up session ([#2570](https://github.com/holoviz/panel/issues/2570))
- Don't use persisted layout if `save_layout=False` ([#2579](https://github.com/holoviz/panel/issues/2579))
- Pin version of tqdm with asyncio support ([#2595](https://github.com/holoviz/panel/issues/2595))
- Reset layout when resetting grid template layout ([#2576](https://github.com/holoviz/panel/issues/2576))
- Fix line-height issues in Fast templates ([#2600](https://github.com/holoviz/panel/issues/2600))
- Clean up sessions after warmup and ensure periodic callbacks are cleaned up ([#2601](https://github.com/holoviz/panel/issues/2601))

Documentation:

- Enable JupyterLab preview button on binder ([#2545](https://github.com/holoviz/panel/issues/2545))
- Update theme toggle documentation for Fast templates ([#2560](https://github.com/holoviz/panel/issues/2560))
- Update Fast template documentation and enable full screen ([#2577](https://github.com/holoviz/panel/issues/2577))
- Fix binder links on website ([#2590](https://github.com/holoviz/panel/issues/2590))
- Add docs about loading the ipywidgets extension ([#2594](https://github.com/holoviz/panel/issues/2594))


## Version 0.12.0

Date: 2021-07-18

Blog post: https://blog.holoviz.org/panel_0.12.0.html

The 0.12.0 release is a minor release with a lot of exciting and a huge amount of bug fixes. We are very excited about the growing community and the many contributions we received. In particular we would like to thank @douglas-raillard-arm, @mathrick, @jlstevens, @hyamanieu, @Liam-Deacon, @Stubatiger, @ablythed, @syamajala, @Hoxbro, @jbednar, @brl0, @OBITORASU, @fleming79, dhruvbalwada and @rmorshea for contributing various fixes and improvements and the core developers @xavArtley, @MarcSkovMadsen and @philippjfr for continuing to push the development of Panel.

Features:

- Add `ReactiveHTML` ([#1894](https://github.com/holoviz/panel/issues/1894), [#2091](https://github.com/holoviz/panel/issues/2091), [#2092](https://github.com/holoviz/panel/issues/2092), [#2098](https://github.com/holoviz/panel/issues/2098), [#2115](https://github.com/holoviz/panel/issues/2115), [#2210](https://github.com/holoviz/panel/issues/2210), [#2287](https://github.com/holoviz/panel/issues/2287), [#2290](https://github.com/holoviz/panel/issues/2290), [#2332](https://github.com/holoviz/panel/issues/2332), [#2345](https://github.com/holoviz/panel/issues/2345), [#2372](https://github.com/holoviz/panel/issues/2372), [#2373](https://github.com/holoviz/panel/issues/2373), [#2374](https://github.com/holoviz/panel/issues/2374), [#2383](https://github.com/holoviz/panel/issues/2383), [#2384](https://github.com/holoviz/panel/issues/2384), [#2393](https://github.com/holoviz/panel/issues/2393), [#2397](https://github.com/holoviz/panel/issues/2397), [#2399](https://github.com/holoviz/panel/issues/2399), [#2400](https://github.com/holoviz/panel/issues/2400), [#2401 [#2402](https://github.com/holoviz/panel/issues/2402), [#2404](https://github.com/holoviz/panel/issues/2404), [#2533](https://github.com/holoviz/panel/issues/2533), [#2535](https://github.com/holoviz/panel/issues/2535))
- Add `Terminal` Widget based on xterm.js ([#2090](https://github.com/holoviz/panel/issues/2090))
- Adding a `DatetimePicker` widget ([#2107](https://github.com/holoviz/panel/issues/2107), [#2135](https://github.com/holoviz/panel/issues/2135))
- Add editable sliders ([#2111](https://github.com/holoviz/panel/issues/2111), [#2133](https://github.com/holoviz/panel/issues/2133), [#2208](https://github.com/holoviz/panel/issues/2208))
- Add `FlexBox` layout ([#2233](https://github.com/holoviz/panel/issues/2233), [#2511](https://github.com/holoviz/panel/issues/2511))
- Add ability to configure global template ([#2271](https://github.com/holoviz/panel/issues/2271))
- Add `GridStack` layout ([#2375](https://github.com/holoviz/panel/issues/2375))
- Add `PDF` pane ([#2444](https://github.com/holoviz/panel/issues/2444))
- Add `/panel-preview` endpoint for Jupyter server extension ([#2341](https://github.com/holoviz/panel/issues/2341), [#2361](https://github.com/holoviz/panel/issues/2361))
- Add `Tqdm` Indicator ([#2079](https://github.com/holoviz/panel/issues/2079))

Enhancements:

- Add empty `Progress` bar ([#2088](https://github.com/holoviz/panel/issues/2088))
- Optimize initialization of templates ([#2096](https://github.com/holoviz/panel/issues/2096))
- Serialize `Perspective` schema ([#2130](https://github.com/holoviz/panel/issues/2130))
- Updated `JSON` pane to accept single quote and wrap properly ([#2143](https://github.com/holoviz/panel/issues/2143), [#2443](https://github.com/holoviz/panel/issues/2443))
- Improvements for `Perspective` ([#2153](https://github.com/holoviz/panel/issues/2153))
- Improve handling of server prefix and proxied deployment scenarios ([#2159](https://github.com/holoviz/panel/issues/2159), [#2162](https://github.com/holoviz/panel/issues/2162))
- Add support for setting bokeh theme ([#2164](https://github.com/holoviz/panel/issues/2164), [#2166](https://github.com/holoviz/panel/issues/2166), [#2170](https://github.com/holoviz/panel/issues/2170))
- Completely overhauled the default index template ([#2198](https://github.com/holoviz/panel/issues/2198), [#2340](https://github.com/holoviz/panel/issues/2340))
- Enhancements for `Template` modals ([#2269](https://github.com/holoviz/panel/issues/2269), [#2523](https://github.com/holoviz/panel/issues/2523))
- Make the Template sidebar width configurable ([#2301](https://github.com/holoviz/panel/issues/2301))
- Improve look and feel and styling of Fast templates ([#2303](https://github.com/holoviz/panel/issues/2303), [#2469](https://github.com/holoviz/panel/issues/2469), [#2484](https://github.com/holoviz/panel/issues/2484), [#2488](https://github.com/holoviz/panel/issues/2488))
- Allow setting kwargs in `Reactive.controls` ([#2304](https://github.com/holoviz/panel/issues/2304))
- Add global configuration variable to always throttle sliders ([#2306](https://github.com/holoviz/panel/issues/2306))
- Add support for controlling text alignment in `DataFrame` and `Tabulator` ([#2331](https://github.com/holoviz/panel/issues/2331))
- Add `Tabulator` theme for Fast Templates ([#2425](https://github.com/holoviz/panel/issues/2425))
- Add ability to make only certain `Tabulator` rows selectable ([#2433](https://github.com/holoviz/panel/issues/2433))
- Add `visible` parameter to all components ([#2440](https://github.com/holoviz/panel/issues/2440))
- Send `Plotly` restyle and relayout events rather than full updates ([#2445](https://github.com/holoviz/panel/issues/2445))
- Add `push_notebook` helper function for syncing bokeh property changes in notebooks ([#2447](https://github.com/holoviz/panel/issues/2447))
- Improve visual styling of `Card` ([#2343](https://github.com/holoviz/panel/issues/2343), [#2348](https://github.com/holoviz/panel/issues/2348), [#2376](https://github.com/holoviz/panel/issues/2376), [#2437](https://github.com/holoviz/panel/issues/2437), [#2527](https://github.com/holoviz/panel/issues/2437))
- Ensure `config` variables are configured per user session ([#2358](https://github.com/holoviz/panel/issues/2358), [#2455](https://github.com/holoviz/panel/issues/2455), [#2481](https://github.com/holoviz/panel/issues/2481))
- Add `save_layout` and `prevent_collision` to `ReactTemplate` and `FastGridTemplate` ([#2296](https://github.com/holoviz/panel/issues/2296), [#2357](https://github.com/holoviz/panel/issues/2357))
- Add ability to declare root application from `panel serve` ([#2392](https://github.com/holoviz/panel/issues/2392))
- Support jslinking Parameterized class ([#2441](https://github.com/holoviz/panel/issues/2441))
- Improve `config.sizing_mode` behavior ([#2442](https://github.com/holoviz/panel/issues/2442))
- Add separate `RangeSlider` `value_start` and `value_end` parameters ([#2457](https://github.com/holoviz/panel/issues/2457), [#2468](https://github.com/holoviz/panel/issues/2468))
- Allow saving Templates ([#2461](https://github.com/holoviz/panel/issues/))
- Bundle `Tabulator` resources to allow usage in airgapped environment ([#2471](https://github.com/holoviz/panel/issues/2471))
- Ensure `Trend` indicator title wraps ([#2483](https://github.com/holoviz/panel/issues/2483))
- Scroll on `Tabulator` selection ([#2503](https://github.com/holoviz/panel/issues/2503))
- Increase notebook resource load timeout ([#2515](https://github.com/holoviz/panel/issues/2515))
- Auto-detect VSCode and Colab comms ([#2536](https://github.com/holoviz/panel/issues/2536))
- Add tooltip to ``Tabulator`` cells to see unformatted value ([#2543](https://github.com/holoviz/panel/issues/2543))

Bug fixes:

- Fix missing video in `Video` ([#2109](https://github.com/holoviz/panel/issues/2109))
- use idom.config to set dist dir ([#2117](https://github.com/holoviz/panel/issues/2117))
- Remove bootstrap CSS from `FastGridTemplate` ([#2123](https://github.com/holoviz/panel/issues/2123))
- Fix issues with `Ace` z-index ([#2126](https://github.com/holoviz/panel/issues/2126))
- Fix updating of `Tabulator` selection property ([#2128](https://github.com/holoviz/panel/issues/2128))
- Ensure changes on ReactiveData source are scheduled correctly ([#2134](https://github.com/holoviz/panel/issues/2134))
- Fixed `Player` looping when start is 0 ([#2141](https://github.com/holoviz/panel/issues/2141))
- Fix divide by zero issues on Trend indicator ([#2148](https://github.com/holoviz/panel/issues/2148))
- Ensure `GridSpec` override handles duplicate matches ([#2150](https://github.com/holoviz/panel/issues/2150))
- Fix for `loading` parameter widget linking ([#2160](https://github.com/holoviz/panel/issues/2160))
- Fix `Tabulator` ajax call on empty data ([#2161](https://github.com/holoviz/panel/issues/2161))
- Fix `Tabulator` sorting and data initialization ([#2163](https://github.com/holoviz/panel/issues/2163))
- Fix editing `Tabulator` with filters applied ([#2165](https://github.com/holoviz/panel/issues/2165))
- Fix theming on `HoloViews` plot updates ([#2209](https://github.com/holoviz/panel/issues/2209))
- Fixed data handling on `Perspective` pane ([#2212](https://github.com/holoviz/panel/issues/2212))
- Improve template and resource management for png export ([#2221](https://github.com/holoviz/panel/issues/2221))
- Improve and standardize selection behavior of `Tabulator` ([#2230](https://github.com/holoviz/panel/issues/2230))
- Ensure JS changes to `Plotly` pane are applied if not explicitly triggered ([#2251](https://github.com/holoviz/panel/issues/2251))
- Fix server-side Tabulator selection changes ([#2252](https://github.com/holoviz/panel/issues/2252))
- Fix update of `Param` subobjects ([#2255](https://github.com/holoviz/panel/issues/2255))
- Add support for `vtkCornerAnnotations` ([#2257](https://github.com/holoviz/panel/issues/2257))
- Improve request handling for remote pagination on `Tabulator` ([#2265](https://github.com/holoviz/panel/issues/2265))
- Allow setting `Param` precedence to None ([#2266](https://github.com/holoviz/panel/issues/2266))
- Disable nested field separators on `Tabulator` ([#2289](https://github.com/holoviz/panel/issues/2289))
- Fix errors when applying `Perspective` filters ([#2300](https://github.com/holoviz/panel/issues/2300), [#2521](https://github.com/holoviz/panel/issues/2521))
- Ensure `Param` pane handles changes to unknown parameter ([#2346](https://github.com/holoviz/panel/issues/2346))
- Fix issues with local `Audio` and `Video` ([#2380](https://github.com/holoviz/panel/issues/2380))
- Ensure `ReactiveData` emits correct old data in event ([#2398](https://github.com/holoviz/panel/issues/2398))
- Ensure `Plotly` interactivity works when `Plotly` panes are displayed in tabs ([#2418](https://github.com/holoviz/panel/issues/2418), [#2463](https://github.com/holoviz/panel/issues/))
- Fix `Ace` widget disabled parameter ([#2449](https://github.com/holoviz/panel/issues/2449))
- Ensure external resources are configured correctly on save ([#2452](https://github.com/holoviz/panel/issues/2452))
- Ensure table formatters and editors are copied on render to avoid bokeh errors ([#2453](https://github.com/holoviz/panel/issues/2453))
- Allow unicode auth response body ([#2462](https://github.com/holoviz/panel/issues/2462))
- Workaround TypeError for non-string json keys on `Plotly` pane ([#2465](https://github.com/holoviz/panel/issues/2465))
- Fix issue with throttled updates on Param ([#2470](https://github.com/holoviz/panel/issues/2470))
- Ensure `Tabulator` style is applied while streaming ([#2478](https://github.com/holoviz/panel/issues/2478))
- Fix issues setting resources on save ([#2492](https://github.com/holoviz/panel/issues/2492))
- Fix `VideoStream` unpause ([#2508](https://github.com/holoviz/panel/issues/2508))
- Ensure `DataFrame` and `Tabulator` widget data can be updated in callback ([#2510](https://github.com/holoviz/panel/issues/2510))
- Fix chaining of `bind` functions ([#2513](https://github.com/holoviz/panel/issues/2513))
- Fix broken serialisation when syncing url parameters ([#2520](https://github.com/holoviz/panel/issues/2520))
- Fix `Perspective` for string types ([#2525](https://github.com/holoviz/panel/issues/2525))
- Fix race condition in `--autoreload` ([#2539](https://github.com/holoviz/panel/issues/2539))

Documentation:

- Update `Server_Deployment.ipynb` ([#2118](https://github.com/holoviz/panel/issues/2118))
- Expand description of `watch=True` in `Param.ipynb` ([#2120](https://github.com/holoviz/panel/issues/2120))
- Switch to PyData Sphinx Theme ([#2139](https://github.com/holoviz/panel/issues/2139))
- Replace altair iris example with penguins ([#2213](https://github.com/holoviz/panel/issues/2213))
- Enable Binder ([#2198](https://github.com/holoviz/panel/issues/2198))
- Updates and fixes for Developer Guide ([#2381](https://github.com/holoviz/panel/issues/2381))
- Fixed `Tabs` documentation ([#2448](https://github.com/holoviz/panel/issues/2448))
- Added basic description and example of the `Tabulator.configuration` parameter ([#2412](https://github.com/holoviz/panel/issues/2412))
- Add parameters to `Plotly` reference guide ([#2385](https://github.com/holoviz/panel/issues/2385))
- Add useful links to developer docs ([#2319](https://github.com/holoviz/panel/issues/2319))
- Add documentation about parameterized components ([#2454](https://github.com/holoviz/panel/issues/2454))
- Demonstrate how to lazily load tabs ([#2479](https://github.com/holoviz/panel/issues/2479))

Compatibility:

- Compatibility with HoloViews 2.0 ([#2344](https://github.com/holoviz/panel/issues/2344))
- Fix Tabulator styling with pandas 1.3 ([#2512](https://github.com/holoviz/panel/issues/2512))

Deprecations:

- Remove add_periodic_callback method ([#2439](https://github.com/holoviz/panel/issues/2439))
- Remove deprecated panel.callbacks modules
- Remove deprecated Ace pane and Audio Widget ([#2427](https://github.com/holoviz/panel/issues/2427))
- Remove Progress widget docs ([#2451](https://github.com/holoviz/panel/issues/2451))
- Tabulator no longer loaded by default, must be initialized with `pn.extension('tabulator'](https://github.com/holoviz/panel/issues/))` ([#2364](https://github.com/holoviz/panel/issues/2364))

## Version 0.11.3

Date: 2021-04-14

The 0.11.3 release is another micro-release in the 0.11 series primarily focused on updating the documentation theme and a regression in loading `Tabulator` data.

Bug fixes:

- Fix `Tabulator` sorting and data initialization ([#2163](https://github.com/holoviz/panel/issues/2163))
- Improved handling of `IDOM` build directory ([#2168](https://github.com/holoviz/panel/issues/2168))

Documentation:

- Switch to PyData Sphinx Theme ([#2139](https://github.com/holoviz/panel/issues/2139))


## Version 0.11.2

Date: 2021-04-08

The 0.11.2 release is a micro-release fixing a number of smaller bugs. Many thanks to @Hoxbro, @dhruvbalwada, @rmorshea, @MarcSkovMadsen, @fleming79, @OBITURASU and @philippjfr for their contributions to this release.

Enhancements:

- Optimize adding of roots to templates to avoid multiple preprocessing cycles ([#2096](https://github.com/holoviz/panel/issues/2096))
- Use schema to support date(time) dtypes on `Perspective` ([#2130](https://github.com/holoviz/panel/issues/2130))

Bug fixes:

- Fix regression on `Video` pane causing video not to be rendered at all ([#2109](https://github.com/holoviz/panel/issues/2109))
- Fix missing closing tag in Fast templates ([#2121](https://github.com/holoviz/panel/issues/2121))
- Remove bootstrap CSS from `FastGridTemplate` ([#2123](https://github.com/holoviz/panel/issues/2123))
- Ensure `Tabulator` selection can be set from Python ([#2128](https://github.com/holoviz/panel/issues/2128))
- Ensure changes on ReactiveData objects are scheduled correctly on server ([#2134](https://github.com/holoviz/panel/issues/2134))
- Fix for `Player` widget when start value is 0 ([#2141](https://github.com/holoviz/panel/issues/2141))
- Support single quotes on JSON pane ([#2143](https://github.com/holoviz/panel/issues/2143))
- Fix divide by zero issues when value_change is computed from zero baseline ([#2148](https://github.com/holoviz/panel/issues/2148))
- Ensure `GridSpec` handles overrides across multiple cells ([#2150](https://github.com/holoviz/panel/issues/2150))
- Fix for `loading` parameter widget linking ([#2160](https://github.com/holoviz/panel/issues/2160))
- Use relative URLs for resource loading to ensure proxied apps work ([#2159](https://github.com/holoviz/panel/issues/2159))
- Fix `Tabulator` ajax call on empty data ([#2161](https://github.com/holoviz/panel/issues/2161))

Documentation:

- Fix typo in Binder section of server deployment documentation ([#2118](https://github.com/holoviz/panel/issues/2118))
- Improve documentation surrounding watch=True in Param user guide ([#2120](https://github.com/holoviz/panel/issues/2120))

Compatibility:

- Ensure IDOM pane configures paths correctly for latest version ([#2117](https://github.com/holoviz/panel/issues/2127), [#2132](https://github.com/holoviz/panel/issues/2132))

## Version 0.11.1

Date: 2021-03-15

The 0.11.1 release is a micro-release addressing a number of smaller
bugs in the last release. Many thanks to the contributors to this
release including @Hoxbro, @xavArtley, @Jacob-Barhak and @philippjfr.

Enhancements:

- Allow setting horizontal and vertical alignment separately ([#2072](https://github.com/holoviz/panel/issues/2072))
- Expose widgets `visible` property ([#2065](https://github.com/holoviz/panel/issues/2065))
- Allow bind to extract dependencies and evaluate other dynamic functions ([#2056](https://github.com/holoviz/panel/issues/2056))
- Allow setting `root_directory` on `FileSelector` widget ([#2086](https://github.com/holoviz/panel/issues/2086()

Bug fixes:

- Fixed loading of jQuery in `BootstrapTemplate` ([#2057](https://github.com/holoviz/panel/issues/2057))
- Fix VTK imports to ensure `VTKVolume` pane renders grids ([#2071](https://github.com/holoviz/panel/issues/2071))
- Fix loading of template resources from relative paths ([#2067](https://github.com/holoviz/panel/issues/2067))
- Fix `Spinner` component overflow ([#2070](https://github.com/holoviz/panel/issues/2070))
- Handle integer column names on `Perspective` widget ([#2069](https://github.com/holoviz/panel/issues/2069))
- Fix bundling of template resources ([#2076](https://github.com/holoviz/panel/issues/2076))
- Fix `value_throttled` in `pn.depends` decorator ([#2085](https://github.com/holoviz/panel/issues/2085))

Compatibility:

- Switch GitHub OAuth to use header authorization token ([#2073](https://github.com/holoviz/panel/issues/2073))

## Version 0.11.0

Date: 2021-03-01

The 0.11.0 release brings a number of exciting new features to Panel
as well as some enhancements and bug fixes. This release is also
required for Bokeh 2.3 compatibility since a lot of changes to the
Bokeh property system required updates. Many thanks to the many
contributors to this release including @MarcSkovMadsen, @xavArtley,
@hyamanieu, @cloud-rocket, @kcpevey, @kaseyrussell, @miliante,
@AjayThorve and @philippjfr.

Major features:

- A `Perspective` pane based on the FINOS Perspective library ([#2034](https://github.com/holoviz/panel/issues/2034))
- Implement `--autoreload` functionality for the Panel server ([#1983](https://github.com/holoviz/panel/issues/1983))
- Add `--warm` option to panel serve, useful for pre-loading items into the state cache ([#1971](https://github.com/holoviz/panel/issues/1971))
- Add ability to define JS modules and Template specific resources ([#1967](https://github.com/holoviz/panel/issues/1967))
- `panel.serve` now supports serving static files and Bokeh apps, not just Panel apps ([#1939](https://github.com/holoviz/panel/issues/1939))
- Add a `TrendIndicator` for conveniently showing history and value of a numeric quantity ([#1895](https://github.com/holoviz/panel/issues/1895))
- Add `TextToSpeech` widget ([#1878](https://github.com/holoviz/panel/issues/1878))
- Add `SpeechToText` widget ([#1880](https://github.com/holoviz/panel/issues/1880))
- Add `loading` parameter and spinners to all components ([#1730](https://github.com/holoviz/panel/issues/1730), [#2026](https://github.com/holoviz/panel/issues/2026))
- Add `IDOM` pane to develop interactive HTML components in Python ([#2004](https://github.com/holoviz/panel/issues/2004))
- Add powerful new `Tabulator` widget for flexible and configurable display of tabular data ([#1531](https://github.com/holoviz/panel/issues/1531), [#1887](https://github.com/holoviz/panel/issues/1887))

Enhancements:

- Add watch argument to `bind` function so that covers all the features of pn.depends ([#2000](https://github.com/holoviz/panel/issues/2000))
- Add `format` parameter to DatetimeRangeInput widget ([#2043](https://github.com/holoviz/panel/issues/2043))
- Allow `ParamMethod` and `ParamFunction` to evaluate lazily ([#1966](https://github.com/holoviz/panel/issues/1966))
- Add `value_input` parameter to TextInput widgets ([#2007](https://github.com/holoviz/panel/issues/2007))
- Implement `Glyph3dMapper` support for `VTK` panes ([#2002](https://github.com/holoviz/panel/issues/2002), [#2003](https://github.com/holoviz/panel/issues/2003))
- Add Jupyter server extension to serve resources ([#1982](https://github.com/holoviz/panel/issues/1982))
- Enhancements for `DarkTheme` ([#1964](https://github.com/holoviz/panel/issues/1964))
- Add `refresh` functionality to `FileSelector` ([#1962](https://github.com/holoviz/panel/issues/1962))
- Add support for Auth0 authentication ([#1934](https://github.com/holoviz/panel/issues/1934))
- Avoid recursive preprocessing slowing down rendering ([#1852](https://github.com/holoviz/panel/issues/1852))
- Add support for per-layer tooltips on `DeckGL` pane ([#1846](https://github.com/holoviz/panel/issues/1846))
- Add `Viewer` baseclass for custom user components ([#2045](https://github.com/holoviz/panel/issues/2045))

Bug fixes:

- Fixed `FileSelector` file icon on selected files ([#2046](https://github.com/holoviz/panel/issues/2046))
- Drop query args when checking URLs ([#2037](https://github.com/holoviz/panel/issues/2037))
- Fix `Card.header_background` propagation ([#2035](https://github.com/holoviz/panel/issues/2035))
- Disable `GoldenTemplate` sidebar when empty ([#2017](https://github.com/holoviz/panel/issues/2017))
- Ensure `Card.collapsed` and `Accordion.active` parameters are synced ([#2009](https://github.com/holoviz/panel/issues/2009))
- Fix inline resources when saving ([#1956](https://github.com/holoviz/panel/issues/1956))
- Switch `Param` pane widget type when bounds (un)defined ([#1953](https://github.com/holoviz/panel/issues/1953))

Compatibility:

- Compatibility with Bokeh>=2.3 ([#1948](https://github.com/holoviz/panel/issues/1948), [#1988](https://github.com/holoviz/panel/issues/1988), [#1991](https://github.com/holoviz/panel/issues/1991))
- Updated `ECharts` pane to 5.0.2 of JS library ([#2016](https://github.com/holoviz/panel/issues/2016))

Documentation:

- Document pn.bind in API user guide ([#1973](https://github.com/holoviz/panel/issues/1973))

## Version 0.10.3

Date: 2021-01-18

Another micro-release in the 0.10.x series focusing primarily on bug and regression fixes. Many thanks to @miliante, @MarcSkovMadsen, @Hoxbro, @jlstevens, @jbednar and @philippjfr.

Bug fixes:

- Fix inverted axes on HoloViews plots ([#1732](https://github.com/holoviz/panel/issues/1732))
- Fix enabling/disabling of FileDownload widget ([#1510](https://github.com/holoviz/panel/issues/1510), [#1820](https://github.com/holoviz/panel/issues/1820))
- Fix issues serving template resources on server with route prefix ([#1821](https://github.com/holoviz/panel/issues/1821))
- Fixes for rendering ECharts from pyecharts ([#1874](https://github.com/holoviz/panel/issues/1874), [#1876](https://github.com/holoviz/panel/issues/1876))
- Fix issues with scroll behavior when expanding/collapsing Card/Accordion ([#1833](https://github.com/holoviz/panel/issues/1833), [#1884](https://github.com/holoviz/panel/issues/1884))
- Ensure DiscreSlider label is correctly linked to value ([#1906](https://github.com/holoviz/panel/issues/1906))
- Fix support for setting header_color and header_background on all templates ([#1872](https://github.com/holoviz/panel/issues/1872))
- Ensure that Template preprocessors are applied during initialization ([#1922](https://github.com/holoviz/panel/issues/1922))

Enhancements:

- Support throttled in Param widget ([#1800](https://github.com/holoviz/panel/pull/1800))
- Support rendering of hvPlot Interactive objects ([#1824](https://github.com/holoviz/panel/issues/1824))
- Allow recording session launch time in server session_info ([#1909](https://github.com/holoviz/panel/pull/1909))
- Add Button.value parameter ([#1910](https://github.com/holoviz/panel/issues/1910))
- Support upload of multiple parameters on FileInput ([#1911](https://github.com/holoviz/panel/pull/1911))
- Improve support for DarkTheme in templates ([#1855](https://github.com/holoviz/panel/pull/1855), [#1856](https://github.com/holoviz/panel/pull/1856))

Documentation:

- Fixed IntSlider and FloatSlider example ([#1825](https://github.com/holoviz/panel/pull/1825))
- Updated instructions for using Panel in JupyterLab ([#1908](https://github.com/holoviz/panel/pull/1908))

## Version 0.10.2

Date: 2020-11-13

This is another micro-release primarily fixing various minor bugs in functionality introduced as part of the 0.10.0 release. Many thanks to @MarcSkovMadsen, @ahuang11, @xavArtley, @Hoxbro, @jbednar and @philippjfr.

Bug fixes:

- Fix various issues with Template CSS ([#1663](https://github.com/holoviz/panel/pull/1663), [#1742](https://github.com/holoviz/panel/pull/1742))
- Fix BytesIO/StringIO buffers as input to image panes ([#1711](https://github.com/holoviz/panel/issues/1711))
- Fix out-of-bounds errors when assigning to `GridSpec` with fixed ncols ([#1721](https://github.com/holoviz/panel/pull/1721))
- Fix deserialization issues for `Plotly.hover_data` ([#1722](https://github.com/holoviz/panel/pull/))
- Fixed updating of `Alert` parameters after initialization ([#1725](https://github.com/holoviz/panel/pull/1725))
- Fix ordering of items added to Template areas ([#1736](https://github.com/holoviz/panel/pull/1736))
- Fix interactivity for items in Card ([#1750](https://github.com/holoviz/panel/pull/1750))
- Ensure onload callbacks are only run once ([#1746](https://github.com/holoviz/panel/pull/1746))
- Allow overriding items in grid based templates ([#1741](https://github.com/holoviz/panel/pull/1741))
- Ensure `ECharts` and `ipywidget` rerender when in `Card` ([#1765](https://github.com/holoviz/panel/pull/1765))
- Ensure template dark theme persists on HoloViews plots ([#1764](https://github.com/holoviz/panel/pull/1764))
- Fix responsive height in Plotly pane ([#1770](https://github.com/holoviz/panel/pull/1770))
- Ensure image panes resize in width and height ([#1777](https://github.com/holoviz/panel/pull/1777))
- Fix issues with Location.sync serialization ([#1784](https://github.com/holoviz/panel/pull/1784))
- Add throttled argument to interact ([#1259](https://github.com/holoviz/panel/pull/1259))
- ECharts pane now loads echarts-gl for 3D support ([#1785](https://github.com/holoviz/panel/pull/1785))

Enhancements:

- Improved OAuth encryption key validation ([#1762](https://github.com/holoviz/panel/pull/1762))
- Add `progress` option to `.save` method ([#1776](https://github.com/holoviz/panel/pull/1776))

## Version 0.10.1

Date: 2020-10-27

This is a micro release of Paanel primarily containing bug fixes following the 0.10.0 release. Many thanks to @MarcSkovMadsen, @jbednar and @philippjfr for contributing fixes to this release.

Enhancements:

- Add pn.bind function to bind parameters to a function ([#1629](https://github.com/holoviz/panel/issues/1629))

Bug fixes:

- Fix `WidgetBox` CSS ([#855](https://github.com/holoviz/panel/pull/855))
- Fix CSS load order in Templates ([#1698](https://github.com/holoviz/panel/pull/1698))
- Allow setting `DiscreteSlider` orientation ([#1683](https://github.com/holoviz/panel/pull/1683))
- Ensure JS callbacks and links are only set up once on templates ([#1700](https://github.com/holoviz/panel/pull/1700))
- Initialize pipeline only once ([#1705](https://github.com/holoviz/panel/pull/1705))
- Allow using `NumberInput` as `Param` pane widget ([#1708](https://github.com/holoviz/panel/issues/1708))

## Version 0.10.0

Date: 2020-10-23

This is a minor but jam-packed release of Panel, with a slew of new features and enhancements, plus a wide array of minor fixes and improvements to the documentation, and website.
Many thanks to the people who contributed to this release, including @philippjfr, @MarkSkovMadsen (alert pane, templates, docs), @xavArtley (VTK improvements, templates, input/spinner widgets), @maximlt (panel serve), @jbednar (docs, reviewing), @kebowen (templates), @ahuang11 (datepicker), @nghenzi (react template, bugfixes), @nritsche (panel serve), @ltalirz (autocomplete input), @BoBednar (docs), @tmikolajczyk, @halilbay, @Hoxbro, and @ceball (testing and automation).

Features:

- Add `Card` and `Accordion` layout ([#1262](https://github.com/holoviz/panel/pull/1262), [#1266](https://github.com/holoviz/panel/pull/1266), [#1267](https://github.com/holoviz/panel/pull/1267), [#1616](https://github.com/holoviz/panel/pull/1616), [#1619](https://github.com/holoviz/panel/pull/1619))
- Location component ([#1150](https://github.com/holoviz/panel/pull/1150), [#1297](https://github.com/holoviz/panel/pull/1297), [#1357](https://github.com/holoviz/panel/pull/1357), [#1407](https://github.com/holoviz/panel/pull/1407), [#1498](https://github.com/holoviz/panel/pull/1498), [#1519](https://github.com/holoviz/panel/pull/1519), [#1532](https://github.com/holoviz/panel/pull/1532), [#1638](https://github.com/holoviz/panel/pull/1638), [#1658](https://github.com/holoviz/panel/pull/1658))
- VTK improvements: colorbars ([#1270](https://github.com/holoviz/panel/pull/1270)), synchronization ([#1248](https://github.com/holoviz/panel/pull/1248), [#1637](https://github.com/holoviz/panel/pull/1637)), orientation widget ([#1635](https://github.com/holoviz/panel/pull/1635)), volume controller ([#1631](https://github.com/holoviz/panel/pull/1631)), serialization ([#1596](https://github.com/holoviz/panel/pull/1596)), follower ([#1451](https://github.com/holoviz/panel/pull/1451))
- Add default templates ([#1277](https://github.com/holoviz/panel/pull/1277), [#1374](https://github.com/holoviz/panel/pull/1374), [#1419](https://github.com/holoviz/panel/pull/1419), [#1421](https://github.com/holoviz/panel/pull/1421), [#1459](https://github.com/holoviz/panel/pull/1459), [#1472](https://github.com/holoviz/panel/pull/1472), [#1473](https://github.com/holoviz/panel/pull/1473), [#1479](https://github.com/holoviz/panel/pull/1479), [#1530](https://github.com/holoviz/panel/pull/1530), [#1535](https://github.com/holoviz/panel/pull/1535), [#1608](https://github.com/holoviz/panel/pull/1608), [#1617](https://github.com/holoviz/panel/pull/1617), [#1645](https://github.com/holoviz/panel/pull/1645), [#1647](https://github.com/holoviz/panel/pull/1647), [#1650](https://github.com/holoviz/panel/pull/1650), [#1660](https://github.com/holoviz/panel/pull/1660), [#1661](https://github.com/holoviz/panel/pull/1661), [#1662](https://github.com/holoviz/panel/pull/1662), [#1677](https://github.com/holoviz/panel/pull/1677), [#1682](https://github.com/holoviz/panel/pull/1682), [#1685](https://github.com/holoviz/panel/pull/1685), [#1687](https://github.com/holoviz/panel/pull/1687))
- Improvements for ipywidgets support ([#1285](https://github.com/holoviz/panel/pull/1285), [#1389](https://github.com/holoviz/panel/pull/1389), [#1476](https://github.com/holoviz/panel/pull/1476), [#1675](https://github.com/holoviz/panel/pull/1675))
- Add `pn.state.busy` and `pn.state.onload` callback ([#1392](https://github.com/holoviz/panel/pull/1392), [#1518](https://github.com/holoviz/panel/pull/1518))
- Add support for serving static files ([#1319](https://github.com/holoviz/panel/pull/1319), [#1492](https://github.com/holoviz/panel/pull/1492))
- Add an `Alert` pane ([#1181](https://github.com/holoviz/panel/pull/1181), [#1422](https://github.com/holoviz/panel/pull/1422))
- Add ability to declare OAuth provider ([#820](https://github.com/holoviz/panel/pull/820), [#1468](https://github.com/holoviz/panel/pull/1468), [#1470](https://github.com/holoviz/panel/pull/1470), [#1474](https://github.com/holoviz/panel/pull/1474), [#1475](https://github.com/holoviz/panel/pull/1475), [#1480](https://github.com/holoviz/panel/pull/1480), [#1508](https://github.com/holoviz/panel/pull/1508), [#1594](https://github.com/holoviz/panel/pull/1594), [#1625](https://github.com/holoviz/panel/pull/1625))
- Add `ECharts` pane ([#1484](https://github.com/holoviz/panel/pull/1484), [#1691](https://github.com/holoviz/panel/pull/1691))
- Add busy/loading indicators and enable on Template ([#1493](https://github.com/holoviz/panel/pull/1493))
- Allow serving REST APIs as part of panel serve ([#1164](https://github.com/holoviz/panel/pull/1164))
- Add `pn.state.as_cached` function ([#1526](https://github.com/holoviz/panel/pull/1526))
- Add MenuButton widget ([#1533](https://github.com/holoviz/panel/pull/1533))
- Add a number of `ValueIndicators` ([#1528](https://github.com/holoviz/panel/pull/1528), [#1590](https://github.com/holoviz/panel/pull/1590), [#1627](https://github.com/holoviz/panel/pull/1627), [#1628](https://github.com/holoviz/panel/pull/1628), [#1633](https://github.com/holoviz/panel/pull/1633))
- Add support for `param.Event` ([#1600](https://github.com/holoviz/panel/pull/1600))
- Add `IntInput` and `FloatInput` widgets ([#1513](https://github.com/holoviz/panel/pull/1513))
- Record session statistics on `pn.state.session_info` ([#1615](https://github.com/holoviz/panel/pull/1615), [#1620](https://github.com/holoviz/panel/pull/1620), [#1634](https://github.com/holoviz/panel/pull/1634))
- Bundle external JS dependencies for custom models and templates ([#1651](https://github.com/holoviz/panel/pull/1651), [#1655](https://github.com/holoviz/panel/pull/1655))
- Add support for ipympl (interactive mode) on Matplotlib ([#1469](https://github.com/holoviz/panel/pull/1469))

Enhancements:

- Allow defining explicit embed states ([#1274](https://github.com/holoviz/panel/pull/1274))
- Implement `__add__` and `__iadd__` on layouts ([#1282](https://github.com/holoviz/panel/pull/1282))
- Add support for hierarchical multi-indexed DataFrame ([#1383](https://github.com/holoviz/panel/pull/1383))
- Add `show_index` option to `DataFrame` widget ([#1488](https://github.com/holoviz/panel/pull/1488))
- Link widgets with same name during embed ([#1543](https://github.com/holoviz/panel/pull/1543))
- Wait until JS dependency is loaded before rendering ([#1577](https://github.com/holoviz/panel/pull/1577))
- For `AutocompleteInput`, allow user-defined values ([#1588](https://github.com/holoviz/panel/pull/1588)) and case-insensitivity ([#1548](https://github.com/holoviz/panel/pull/1548))
- Allow dates to be disabled in DatePicker ([#1524](https://github.com/holoviz/panel/pull/1524))
- Enable new features for a Bokeh DataTable ([#1512](https://github.com/holoviz/panel/pull/1512))
- Panel serve improvements: MethodType parameter ([#1450](https://github.com/holoviz/panel/pull/1450)), title per app ([#1354](https://github.com/holoviz/panel/pull/1354))
- Server deployment guide for Azure ([#1350](https://github.com/holoviz/panel/pull/1350))
- Add Widget.from_param classmethod ([#1344](https://github.com/holoviz/panel/pull/1344))
- More options for ACE widget ([#1391](https://github.com/holoviz/panel/pull/1391))

Bugfixes and minor improvements:

- VTK model compilation ([#1669](https://github.com/holoviz/panel/pull/1669)), findPokedRenderer ([#1456](https://github.com/holoviz/panel/pull/1456)), misc ([#1406](https://github.com/holoviz/panel/pull/1406), [#1409](https://github.com/holoviz/panel/pull/1409))
- Fix parameterized parameter handling ([#1584](https://github.com/holoviz/panel/pull/1584))
- Theming improvements ([#1670](https://github.com/holoviz/panel/pull/1670))
- JS dependency handling ([#1626](https://github.com/holoviz/panel/pull/1626))
- Parameterized: explicit triggering ([#1623](https://github.com/holoviz/panel/pull/1623)), strings with None default ([#1622](https://github.com/holoviz/panel/pull/1622))
- Docs and examples ([#1242](https://github.com/holoviz/panel/pull/1242), [#1435](https://github.com/holoviz/panel/pull/1435), [#1448](https://github.com/holoviz/panel/pull/1448), [#1467](https://github.com/holoviz/panel/pull/1467), [#1540](https://github.com/holoviz/panel/pull/1540), [#1541](https://github.com/holoviz/panel/pull/1541), [#1558](https://github.com/holoviz/panel/pull/1558), [#1570](https://github.com/holoviz/panel/pull/1570), [#1576](https://github.com/holoviz/panel/pull/1576), [#1609](https://github.com/holoviz/panel/pull/1609))
- Many other minor fixes and improvements ([#1284](https://github.com/holoviz/panel/pull/1284), [#1384](https://github.com/holoviz/panel/pull/1384), [#1423](https://github.com/holoviz/panel/pull/1423), [#1489](https://github.com/holoviz/panel/pull/1489), [#1495](https://github.com/holoviz/panel/pull/1495), [#1502](https://github.com/holoviz/panel/pull/1502), [#1503](https://github.com/holoviz/panel/pull/1503), [#1507](https://github.com/holoviz/panel/pull/1507), [#1520](https://github.com/holoviz/panel/pull/1520), [#1521](https://github.com/holoviz/panel/pull/1521), [#1536](https://github.com/holoviz/panel/pull/1536), [#1539](https://github.com/holoviz/panel/pull/1539), [#1546](https://github.com/holoviz/panel/pull/1546), [#1547](https://github.com/holoviz/panel/pull/1547), [#1553](https://github.com/holoviz/panel/pull/1553), [#1562](https://github.com/holoviz/panel/pull/1562), [#1595](https://github.com/holoviz/panel/pull/1595), [#1621](https://github.com/holoviz/panel/pull/1621), [#1639](https://github.com/holoviz/panel/pull/1639))

Backwards compatibility:

- Switch away from inline resources in notebook ([#1538](https://github.com/holoviz/panel/pull/1538), [#1678](https://github.com/holoviz/panel/pull/1678))
- `Viewable.add_periodic_callback` is deprecated; use pn.state.add_periodic_callback ([#1542](https://github.com/holoviz/panel/pull/1542))
- Use `widget_type` instead of `type` to override Param widget type in Param pane ([#1614](https://github.com/holoviz/panel/pull/1614))
- `Spinner` widget is now called `NumberInput` ([#1513](https://github.com/holoviz/panel/pull/1513))


## Version 0.9.7

The 0.9.6 release unfortunately caused a major regression in layout performance due to the way optimizations in Bokeh and Panel interacted. This release fixes this regression.

- Fix regression in layout performance ([#1453](https://github.com/holoviz/panel/pull/1453))

## Version 0.9.6

This is a minor bug fix release primarily for compatibility with Bokeh versions >=2.1.0 along with a variety of important bug fixes. Many thanks for the many people who contributed to this release including @mattpap, @kebowen730, @xavArtley, @maximlt, @jbednar, @mycarta, @basnijholt, @jbednar and @philippjfr.

- Compatibility with Bokeh 2.1 ([#1424](https://github.com/holoviz/panel/pull/1424), [#1428](https://github.com/holoviz/panel/pull/1428))
- Fixes for `FileDownload` widget handling of callbacks ([#1246](https://github.com/holoviz/panel/pull/1246), [#1306](https://github.com/holoviz/panel/pull/1306))
- Improvements and fixes for Param pane widget mapping ([#1301](https://github.com/holoviz/panel/pull/1301), [#1342](https://github.com/holoviz/panel/pull/1342), [#1378](https://github.com/holoviz/panel/pull/1378))
- Fixed bugs handling of closed Tabs ([#1337](https://github.com/holoviz/panel/pull/1337))
- Fix bug in layout `clone` method ([#1349](https://github.com/holoviz/panel/pull/1349))
- Improvements for `Player` widget ([#1353](https://github.com/holoviz/panel/pull/1353), [#1360](https://github.com/holoviz/panel/pull/1360))
- Fix for `jslink` on Bokeh models ([#1358](https://github.com/holoviz/panel/pull/1358))
- Fix for rendering geometries in `Vega` pane ([#1359](https://github.com/holoviz/panel/pull/1359))
- Fix issue with `HoloViews` pane overriding selected renderer ([#1429](https://github.com/holoviz/panel/pull/1429))
- Fix issues with `JSON` pane depth parameter and rerendering ([#1431](https://github.com/holoviz/panel/pull/1431))
- Fixed `param.Date` and `param.CalenderDate` parameter mappings ([#1433](https://github.com/holoviz/panel/pull/1433), [#1434](https://github.com/holoviz/panel/pull/1434))
- Fixed issue with enabling `num_procs` on `pn.serve` ([#1436](https://github.com/holoviz/panel/pull/1436))
- Warn if a particular extension could not be loaded ([#1437](https://github.com/holoviz/panel/pull/1437))
- Fix issues with garbage collection and potential memory leaks ([#1407](https://github.com/holoviz/panel/pull/1407))
- Support recent versions of pydeck in `DeckGL` pane ([#1443](https://github.com/holoviz/panel/pull/1443))
- Ensure JS callbacks on widget created from Parameters are initialized ([#1439](https://github.com/holoviz/panel/pull/1439))

## Version 0.9.5

Date: 2019-04-04

This release primarily focused on improvements and additions to the documentation. Many thanks to @MarcSkovMadsen, @philippjfr and @michaelaye for contributing to this release.

Enhancements:

- Add `Template.save` with ability to save to HTML and PNG but not embed ([#1224](https://github.com/holoviz/panel/pull/1224))

Bug fixes:

- Fixed formatting of datetimes in `DataFrame` widget ([#1221](https://github.com/holoviz/panel/pull/1221))
- Add `panel/models/vtk/` subpackage to MANIFEST to ensure it is shipped with packages

Documentation:

- Add guidance about developing custom models ([#1220](https://github.com/holoviz/panel/pull/1220))
- Add Folium example to gallery ([#1189](https://github.com/holoviz/panel/pull/1189))
- Add `FileDownload` and `FileInput` example to gallery ([#1193](https://github.com/holoviz/panel/pull/1193))

## Version 0.9.4

Date: 2020-04-02

This is a minor release fixing a number of regressions and compatibility issues which continue to crop up due to the upgrade to Bokeh 2.0 Additionally this release completely overhauls how communication in notebook environments are handled, eliminating the need to register custom callbacks with inlined JS callbacks to sync properties. Many thanks to the contributors to this release including @hyamanieu, @maximlt, @mattpap and the maintainer @philippjfr.

Enhancements:

- Switch to using CommManager in notebook hugely simplifying comms in notebooks and reducing the amount of inlined Javascript ([#1171](https://github.com/holoviz/panel/pull/1171))
- Add ability to serve Flask apps directly using pn.serve ([#1215](https://github.com/holoviz/panel/pull/1215))

Bug fixes:

- Fix bug in Template which caused all roots to instantiate two models for each component ([#1216](https://github.com/holoviz/panel/pull/1216))
- Fixed bug with Bokeh 2.0 DataPicker datetime format ([#1187](https://github.com/holoviz/panel/pull/1187))
- Publish Panel.js to CDN to allow static HTML exports with CDN resources to work ([#1190](https://github.com/holoviz/panel/pull/1190))
- Handle bug in rendering Vega models with singular dataset ([#1201](https://github.com/holoviz/panel/pull/1201))
- Removed escaping workaround for HTML models resulting in broken static exports ([#1206](https://github.com/holoviz/panel/pull/1206))
- Fixed bug closing Tabs ([#1208](https://github.com/holoviz/panel/pull/1208))
- Embed Panel logo in server index.html ([#1209](https://github.com/holoviz/panel/pull/1209))

Compatibility:

- This release adds compatibility with Bokeh 2.0.1 which caused a regression in loading custom models

## Version 0.9.3

Date: 2019-03-21

This is a minor release fixing an issue with recent versions of Tornado. It also fixes issue with the packages built on the PyViz conda channel.

- Respect write-locks on synchronous Websocket events ([#1170](https://github.com/holoviz/panel/pull/1170)](https://github.com/holoviz/panel/issues/1170))

## Version 0.9.2

Date: 2019-03-21

This is a minor release with a number of bug fixes. Many thanks to @ceball, @Guillemdb and @philippjfr for contributing these fixes.

Bug fixes:

- Fix regression in DiscreteSlider layout ([#1163](https://github.com/holoviz/panel/pull/1163)](https://github.com/holoviz/panel/issues/1164))
- Fix for saving as PNG which regressed due to changes in bokeh 2.0 ([#1165](https://github.com/holoviz/panel/pull/1165)](https://github.com/holoviz/panel/issues/1165))
- Allow pn.serve to resolve Template instances returned by a function ([#1167](https://github.com/holoviz/panel/pull/1167)](https://github.com/holoviz/panel/issues/1167))
- Ensure Template can render empty HoloViews pane ([#1168](https://github.com/holoviz/panel/pull/1168)](https://github.com/holoviz/panel/issues/1168))

## Version 0.9.1

Date: 2019-03-19

This is very minor releases fixing small regressions in the 0.9.0 release:

Bug fixes:

- Fix issue with `Button` label not being applied ([#1152](https://github.com/holoviz/panel/pull/1152)](https://github.com/holoviz/panel/issues/1152))
- Pin pyviz_comms 0.7.4 to avoid issues with undefined vars ([#1153](https://github.com/holoviz/panel/pull/1153)](https://github.com/holoviz/panel/issues/1153))

## Version 0.9.0

Date: 2019-03-13

This is a major release primarily for compatibility with the recent Bokeh 2.0 release. Additionally this release has a small number of features and bug fixes:

Features:

- Added a `MultiChoice` widget ([#1140](https://github.com/holoviz/panel/pull/1140)](https://github.com/holoviz/panel/issues/1140))
- Add `FileDownload` widget ([#915](https://github.com/holoviz/panel/issues/915), [#1146](https://github.com/holoviz/panel/pull/1146)](https://github.com/holoviz/panel/issues/1146))
- Add ability to define `Slider` format option ([#1142](https://github.com/holoviz/panel/pull/1142)](https://github.com/holoviz/panel/issues/1142))
- Expose `pn.state.cookies` and `pn.state.headers` to allow accessing HTTP headers and requests from inside an app ([#1143](https://github.com/holoviz/panel/pull/1143))

Bug fixes:

- Ensure `DiscreteSlider` respects layout options ([#1144](https://github.com/holoviz/panel/pull/1144)](https://github.com/holoviz/panel/issues/1144))

Removals:

- Slider no longer support `callback_policy` and `callback_throttle` as they have been replaced by the `value_throttled` property in bokeh

## Version 0.8.1

Date: 2019-03-11

This release is a minor release with a number of bug fixes and minor enhancements. Many thanks to the community of contributors including @bstadlbauer, @ltalirz @ceball and @gmoutsofor submitting the fixes and the maintainers, including @xavArtley, @jbednar and @philippjfr, for continued development.

Minor enhancements:

- Added verbose option to display server address ([#1098](https://github.com/holoviz/panel/pull/1098)](https://github.com/holoviz/panel/issues/1098)) [@philippjfr]

Bug fixes:

- Fix PNG export due to issue with PhantomJS ([#1081](https://github.com/holoviz/panel/pull/1081)](https://github.com/holoviz/panel/issues/1081), [#1092](https://github.com/holoviz/panel/pull/1092)](https://github.com/holoviz/panel/issues/1092)) [@bstadlbauer, @philippjfr]
- Fix for threaded server ([#1090](https://github.com/holoviz/panel/pull/1090)](https://github.com/holoviz/panel/issues/1090)) [@xavArtley]
- Ensure Plotly Pane does not perform rerender on each property change ([#1109](https://github.com/holoviz/panel/pull/1109)](https://github.com/holoviz/panel/issues/1109)) [@philippjfr]
- Fix issues with jslink and other callbacks in Template ([#1135](https://github.com/holoviz/panel/pull/1135)](https://github.com/holoviz/panel/issues/1135)) [@philippjfr]
- Various fixes for VTK pane ([#1123](https://github.com/holoviz/panel/pull/1123)](https://github.com/holoviz/panel/issues/1123)) [@xavArtley]
- Fixes for .show keyword arguments ([#1073](https://github.com/holoviz/panel/pull/1073)](https://github.com/holoviz/panel/issues/1073), [#1106](https://github.com/holoviz/panel/pull/1106)](https://github.com/holoviz/panel/issues/1106)) [@gmoutso]

## Version 0.8.0

Date: 2019-01-31

This release focuses primarily on solidifying existing functionality, significantly improving performance and fixing a number of important bugs. Additionally this release contains exciting new functionality, including several new components.  We want to thank the many contributors to this release (a full list is provided at the bottom), particularly @MarcSkovMadsen (the author of [awesome-panel.org](http://awesome-panel.org)) and @xavArtley, who has been hard at work at improving VTK support. We also want to thank the remaining contributors including @philippjfr, @ceball, @jbednar, @jlstevens, @Italirz, @mattpap, @Jacob-Barhak, @stefjunod and @kgullikson88. This release required only minimal changes in existing APIs and added a small number of new ones, reflecting the fact that Panel is now relatively stable and is progressing steadily towards a 1.0 release.

### Major Features & Enhancements

- Added new `DeckGL` pane ([#1019](https://github.com/holoviz/panel/issues/1019), [#1027](https://github.com/holoviz/panel/issues/1027))
- Major improvements to support for JS linking ([#1007](https://github.com/holoviz/panel/issues/1007))
- Huge performance improvements when nesting a lot of components deeply ([#867](https://github.com/holoviz/panel/issues/867), [#888](https://github.com/holoviz/panel/issues/888), [#895](https://github.com/holoviz/panel/issues/895), [#988](https://github.com/holoviz/panel/issues/988))
- Add support for displaying callback errors and print output in the notebook simplifying debugging ([#977](https://github.com/holoviz/panel/issues/977))
- Add support for dynamically populating `Tabs` ([#995](https://github.com/holoviz/panel/issues/995))
- Added `FileSelector` widget to browse the servers file system and select files ([#909](https://github.com/holoviz/panel/issues/909))
- Add `pn.serve` function to serve multiple apps at once on the same serve ([#963](https://github.com/holoviz/panel/issues/963))
- Add a `JSON` pane to display json data in a tree format ([#953](https://github.com/holoviz/panel/issues/953))

### Enhancements

- Updated Parameter mappings ([#999](https://github.com/holoviz/panel/issues/999))
- Ensure that closed tabs update `Tabs.objects` ([#973](https://github.com/holoviz/panel/issues/973))
- Fixed HoloViews axis linking across `Template` roots ([#980](https://github.com/holoviz/panel/issues/980))
- Merge FactorRange when linking HoloViews axes ([#968](https://github.com/holoviz/panel/issues/968))
- Expose title and other kwargs on `.show()` ([#962](https://github.com/holoviz/panel/issues/962))
- Let `FileInput` widget set filename ([#956](https://github.com/holoviz/panel/issues/956)
- Expose further bokeh CLI commands and added help ([#951](https://github.com/holoviz/panel/issues/951))
- Enable responsive sizing for `Vega`/altair pane ([#949](https://github.com/holoviz/panel/issues/949))
- Added encode parameter to `SVG` pane ([#913](https://github.com/holoviz/panel/issues/913))
- Improve `Markdown` handling including syntax highlighting and indentation ([#881](https://github.com/holoviz/panel/issues/881))
- Add ability to define Template variables ([#815](https://github.com/holoviz/panel/issues/815))
- Allow configuring responsive behavior globally ([#851](https://github.com/holoviz/panel/issues/851))
- Ensure that changes applied in callbacks are reflected on the frontend immediately ([#857](https://github.com/holoviz/panel/issues/857))
- Add ability to add axes coordinates to `VTK` view ([#817](https://github.com/holoviz/panel/issues/817))
- Add config option for `safe_embed` which ensures all state is recorded ([#1040](https://github.com/holoviz/panel/issues/1040))
- Implemented `__signature__` for tab completion ([#1029](https://github.com/holoviz/panel/issues/1029))

### Bug fixes

- Fixed `DataFrame` widget selection parameter ([#989](https://github.com/holoviz/panel/issues/989))
- Fixes for rendering long strings on Windows systems ([#986](https://github.com/holoviz/panel/issues/986))
- Ensure that panel does not modify user objects ([#967](https://github.com/holoviz/panel/issues/967))
- Fix multi-level expand `Param` subobject ([#965](https://github.com/holoviz/panel/issues/965))
- Ensure `load_notebook` is executed only once ([#1000](https://github.com/holoviz/panel/issues/1000))
- Fixed bug updating `StaticText` on server ([#964](https://github.com/holoviz/panel/issues/964))
- Do not link `HoloViews` axes with different types ([#937](https://github.com/holoviz/panel/issues/937))
- Ensure that integer sliders are actually integers ([#876](https://github.com/holoviz/panel/issues/876))
- Ensure that `GridBox` contents maintain size ([#971](https://github.com/holoviz/panel/issues/971))

### Compatibility

- Compatibility for new Param API ([#992](https://github.com/holoviz/panel/issues/992), [#998](https://github.com/holoviz/panel/issues/998))
- Changes for compatibility with Vega5 and altair 4 ([#873](https://github.com/holoviz/panel/issues/873), [#889](https://github.com/holoviz/panel/issues/889), [#892](https://github.com/holoviz/panel/issues/892), [#927](https://github.com/holoviz/panel/issues/927), [#933](https://github.com/holoviz/panel/issues/933))

### Backwards compatibility

- The Ace pane has been deprecated in favor of the Ace widget ([#908](https://github.com/holoviz/panel/issues/908))

### Docs

- Updated Django multiple app example and user guide ([#928](https://github.com/holoviz/panel/issues/928)) [@stefjunod]
- Clarify developer installation instructions, and fix up some metadata. ([#952](https://github.com/holoviz/panel/issues/952), [#978](https://github.com/holoviz/panel/issues/978))
- Added `Param` reference notebook ([#944](https://github.com/holoviz/panel/issues/944))
- Added `Divider` reference notebook

## Version 0.7.0

Date: 2019-11-18T21:22:16Z

This major release includes significant new functionality along with important bug and documentation fixes, including contributions from @philippjfr (maintainer and lead developer), @xavArtley (VTK support), @jbednar (docs), @DancingQuanta (FileInput), @a-recknagel (Python 3.8 support, misc), @julwin (TextAreaInput, PasswordInput), @rs2 (example notebooks), @xtaje (default values), @Karamya (Audio widget), @ceball, @ahuang11 , @eddienko, @Jacob-Barhak, @jlstevens, @jsignell, @kleavor, @lsetiawan, @mattpap, @maxibor, and @RedBeardCode.

Major enhancements:
- Added pn.ipywidget() function for using panels and panes as ipwidgets, e.g. in voila ([#745](https://github.com/holoviz/panel/issues/745), [#755](https://github.com/holoviz/panel/issues/755), [#771](https://github.com/holoviz/panel/issues/771))
- Greatly expanded and improved Pipeline, which now allows branching graphs ([#712](https://github.com/holoviz/panel/issues/712), [#735](https://github.com/holoviz/panel/issues/735), [#737](https://github.com/holoviz/panel/issues/737), [#770](https://github.com/holoviz/panel/issues/770))
- Added streaming helper objects, including for the streamz package ([#767](https://github.com/holoviz/panel/issues/767), [#769](https://github.com/holoviz/panel/issues/769))
- Added VTK gallery example and other VTK enhancements ([#605](https://github.com/holoviz/panel/issues/605), [#606](https://github.com/holoviz/panel/issues/606), [#715](https://github.com/holoviz/panel/issues/715), [#729](https://github.com/holoviz/panel/issues/729))
- Add GridBox layout ([#608](https://github.com/holoviz/panel/issues/608), [#761](https://github.com/holoviz/panel/issues/761), [#763](https://github.com/holoviz/panel/issues/763))
- New widgets and panes:
   * Progress bar ([#726](https://github.com/holoviz/panel/issues/726))
   * Video ([#696](https://github.com/holoviz/panel/issues/696))
   * TextAreaInput widget ([#658](https://github.com/holoviz/panel/issues/658))
   * PasswordInput widget ([#655](https://github.com/holoviz/panel/issues/655))
   * Divider ([#756](https://github.com/holoviz/panel/issues/756)),
   * bi-directional jslink ([#764](https://github.com/holoviz/panel/issues/764))
   * interactive DataFrame pane for Pandas, Dask and Streamz dataframes ([#560](https://github.com/holoviz/panel/issues/560), [#751](https://github.com/holoviz/panel/issues/751))

Other enhancements:
- Make Row/Column scrollable ([#760](https://github.com/holoviz/panel/issues/760))
- Support file-like objects (not just paths) for images ([#686](https://github.com/holoviz/panel/issues/686))
- Added isdatetime utility ([#687](https://github.com/holoviz/panel/issues/687))
- Added repr, kill_all_servers, and cache to pn.state ([#697](https://github.com/holoviz/panel/issues/697),[#776](https://github.com/holoviz/panel/issues/776))
- Added Slider value_throttled parameter ([#777](https://github.com/holoviz/panel/issues/777))
- Extended existing widgets and panes:
   * WidgetBox can be disabled programmatically ([#532](https://github.com/holoviz/panel/issues/532))
   * Templates can now render inside a notebook cell ([#666](https://github.com/holoviz/panel/issues/666))
   * Added jscallback method to Viewable objects ([#665](https://github.com/holoviz/panel/issues/665))
   * Added min_characters parameter to AutocompleteInput ([#721](https://github.com/holoviz/panel/issues/721))
   * Added accept parameter to FileInput ([#602](https://github.com/holoviz/panel/issues/602))
   * Added definition_order parameter to CrossSelector ([#570](https://github.com/holoviz/panel/issues/570))
   * Misc widget fixes and improvements ([#703](https://github.com/holoviz/panel/issues/703), [#717](https://github.com/holoviz/panel/issues/717), [#724](https://github.com/holoviz/panel/issues/724), [#762](https://github.com/holoviz/panel/issues/762), [#775](https://github.com/holoviz/panel/issues/775)](https://github.com/holoviz/panel/issues/775))

Bug fixes and minor improvements:
- Removed mutable default args ([#692](https://github.com/holoviz/panel/issues/692), [#694](https://github.com/holoviz/panel/issues/694))
- Improved tests ([#691](https://github.com/holoviz/panel/issues/691), [#699](https://github.com/holoviz/panel/issues/699), [#700](https://github.com/holoviz/panel/issues/700))
- Improved fancy layout for scrubber ([#571](https://github.com/holoviz/panel/issues/571))
- Improved plotly datetime handling ([#688](https://github.com/holoviz/panel/issues/688), [#698](https://github.com/holoviz/panel/issues/698))
- Improved JSON embedding ([#589](https://github.com/holoviz/panel/issues/589))
- Misc fixes and improvements ([#626](https://github.com/holoviz/panel/issues/626), [#631](https://github.com/holoviz/panel/issues/631), [#645](https://github.com/holoviz/panel/issues/645), [#662](https://github.com/holoviz/panel/issues/662), [#681](https://github.com/holoviz/panel/issues/681), [#689](https://github.com/holoviz/panel/issues/689), [#695](https://github.com/holoviz/panel/issues/695), [#723](https://github.com/holoviz/panel/issues/723), [#725](https://github.com/holoviz/panel/issues/725), [#738](https://github.com/holoviz/panel/issues/738), [#743](https://github.com/holoviz/panel/issues/743), [#744](https://github.com/holoviz/panel/issues/744), [#748](https://github.com/holoviz/panel/issues/748), [#749](https://github.com/holoviz/panel/issues/749), [#758](https://github.com/holoviz/panel/issues/758), [#768](https://github.com/holoviz/panel/issues/768), [#772](https://github.com/holoviz/panel/issues/772), [#774](https://github.com/holoviz/panel/issues/774), [#775](https://github.com/holoviz/panel/issues/775)](https://github.com/holoviz/panel/issues/775), [#779](https://github.com/holoviz/panel/issues/779), [#784](https://github.com/holoviz/panel/issues/784), [#785](https://github.com/holoviz/panel/issues/785), [#787](https://github.com/holoviz/panel/issues/787), [#788](https://github.com/holoviz/panel/issues/788), [#789](https://github.com/holoviz/panel/issues/789))
- Prepare support for python 3.8 ([#702](https://github.com/holoviz/panel/issues/702))

Documentation:
- Expanded and updated FAQ ([#750](https://github.com/holoviz/panel/issues/750), [#765](https://github.com/holoviz/panel/issues/765))
- Add Comparisons section ([#643](https://github.com/holoviz/panel/issues/643))
- Docs fixes and improvements ([#635](https://github.com/holoviz/panel/issues/635), [#670](https://github.com/holoviz/panel/issues/670), [#705](https://github.com/holoviz/panel/issues/705), [#708](https://github.com/holoviz/panel/issues/708), [#709](https://github.com/holoviz/panel/issues/709), [#740](https://github.com/holoviz/panel/issues/740), [#747](https://github.com/holoviz/panel/issues/747), [#752](https://github.com/holoviz/panel/issues/752))

## Version 0.6.4

Date: 2019-10-08T17:41:51Z

This release includes a number of important bug fixes along with some minor enhancements, including contributions from @philippjfr, @jsignell, @ahuang11, @jonmmease, and @hoseppan.

Enhancements:

- Allow pn.depends and pn.interact to accept widgets and update their output when widget values change ([#639](https://github.com/holoviz/panel/issues/639))
- Add fancy_layout option to HoloViews pane ([#543](https://github.com/holoviz/panel/issues/543))
- Allow not embedding local files (e.g. images) when exporting to HTML ([#625](https://github.com/holoviz/panel/issues/625))

Bug fixes and minor improvements:

- Restore logging messages that were being suppressed by the distributed package ([#682](https://github.com/holoviz/panel/issues/682))
- HoloViews fixes and improvements ([#595](https://github.com/holoviz/panel/issues/595), [#599](https://github.com/holoviz/panel/issues/599), [#601](https://github.com/holoviz/panel/issues/601), [#659](https://github.com/holoviz/panel/issues/659))
- Misc other bug fixes and improvements ([#575](https://github.com/holoviz/panel/issues/575), [#588](https://github.com/holoviz/panel/issues/588), [#649](https://github.com/holoviz/panel/issues/649), [#654](https://github.com/holoviz/panel/issues/654), [#657](https://github.com/holoviz/panel/issues/657), [#660](https://github.com/holoviz/panel/issues/660), [#667](https://github.com/holoviz/panel/issues/667), [#677](https://github.com/holoviz/panel/issues/677))

Documentation:
- Added example of opening a URL from jslink ([#607](https://github.com/holoviz/panel/issues/607))


## Version 0.6.3

Date: 2019-09-19T10:28:36Z

This release saw a number of important bug and documentation fixes along with some minor enhancements.

Enhancements:

- Added support for embedding Player widget ([#584](https://github.com/holoviz/panel/issues/584))
- Add support for linking HoloViews plot axes across panels ([#586](https://github.com/holoviz/panel/issues/586))
- Allow saving to BytesIO buffer ([#596](https://github.com/holoviz/panel/issues/596))
- Allow `PeriodicCallback.period` to be updated dynamically ([#609](https://github.com/holoviz/panel/issues/609))

Bug fixes:

- While hooks are applied to model no events are sent to frontend ([#585](https://github.com/holoviz/panel/issues/585))
- Various fixes for embedding and rendering ([#594](https://github.com/holoviz/panel/issues/594))

Documentation:

- New example of periodic callbacks ([#573](https://github.com/holoviz/panel/issues/573))
- Improve `panel serve` documentation ([#611](https://github.com/holoviz/panel/issues/611), [#614](https://github.com/holoviz/panel/issues/614))
- Add server deployment guide ([#642](https://github.com/holoviz/panel/issues/642))


## Version 0.6.2

Date: 2019-08-08T15:13:31Z

Minor bugfix release patching issues with 0.6.1, primarily in the CI setup. Also removed the not-yet-supported definition_order parameter of pn.CrossSelector.


## Version 0.6.1

Date: 2019-08-01T14:54:20Z


## Version 0.6.0

Date: 2019-06-02T17:56:26Z


## Version 0.5.1

Date: 2019-04-11T16:52:06Z

Minor release closely following up on 0.5.0 updating version requirements to include the officially released bokeh 1.1.0. This release also includes contributions from @philippjfr (with fixes for pipeline and embed features), @xavArtley (addition of a new widget) and @banesullivan (fixes for VTK support).

Features:

- Addition of ``Spinner`` widget for numeric inputs ([#368](https://github.com/holoviz/panel/issues/368))

Bugfixes:

- Skip jslinked widgets when using embed ([#376](https://github.com/holoviz/panel/issues/376))
- Correctly revert changes to pipelines when stage transitions fail ([#375](https://github.com/holoviz/panel/issues/375))
- Fixed bug handling scalar arrays in VTK pane ([#372](https://github.com/holoviz/panel/issues/372))

## Version 0.5.0

Date: 2019-04-04T00:42:59Z

Major new release, greatly improving usability and capabilities.  Includes contributions from  @philippjfr (docs, better layouts, and many other features),  @xavArtley (VTK support, Ace code editor), @banesullivan (VTK support),  @jbednar and @rtmatx (docs),  @jsignell (docs, infrastructure, interact support), and @jlstevens (labels for parameters).

Major new features:

- Now uses Bokeh 1.1's greatly improved layout system, requiring far fewer manual adjustments to spacing ([#32](https://github.com/holoviz/panel/issues/32))
- Greatly expanded docs, now with galleries ([#241](https://github.com/holoviz/panel/issues/241), [#251](https://github.com/holoviz/panel/issues/251), [#265](https://github.com/holoviz/panel/issues/265), [#281](https://github.com/holoviz/panel/issues/281), [#318](https://github.com/holoviz/panel/issues/318), [#332](https://github.com/holoviz/panel/issues/332), [#347](https://github.com/holoviz/panel/issues/347), [#340](https://github.com/holoviz/panel/issues/340))
- Allow embedding app state, to support static HTML export of panels ([#250](https://github.com/holoviz/panel/issues/250))
- Added new GridSpec layout type, making it simpler to make grid-based dashboards ([#338](https://github.com/holoviz/panel/issues/338))
- Added VTK 3D object pane ([#312](https://github.com/holoviz/panel/issues/312), [#337](https://github.com/holoviz/panel/issues/337), [#349](https://github.com/holoviz/panel/issues/349), [#355](https://github.com/holoviz/panel/issues/355), [#363](https://github.com/holoviz/panel/issues/363))
- Added Ace code editor pane ([#359](https://github.com/holoviz/panel/issues/359))
- Allow defining external JS and CSS resources via config, making it easier to extend Panel ([#330](https://github.com/holoviz/panel/issues/330))
- Add HTML model capable of executing JS code, allowing more complex embedded items ([#32](https://github.com/holoviz/panel/issues/32)6)
- Add a KaTeX and MathJax based LaTeX pane, replacing the previous limited matplotlib/PNG-based support ([#311](https://github.com/holoviz/panel/issues/311))

Other new features:

- Allow passing Parameter instances to Param pane, making it much simpler to work with individual parameters ([#303](https://github.com/holoviz/panel/issues/303))
- Added parameter for widget alignment ([#367](https://github.com/holoviz/panel/issues/367))
- Allow specifying initial value when specifying min/max/step for interact ([#334](https://github.com/holoviz/panel/issues/334))
- Add support for param.Number step ([#365](https://github.com/holoviz/panel/issues/365))
- Add a PeriodicCallback ([#348](https://github.com/holoviz/panel/issues/348))
- Expose curdoc and session_context when using serve ([#336](https://github.com/holoviz/panel/issues/336))
- Add support for saving and loading embedded data from JSON ([#301](https://github.com/holoviz/panel/issues/301))
- Add support for specifying arbitrary `label` for Parameters ([#290](https://github.com/holoviz/panel/issues/290))
- Add ColorPicker widget ([#267](https://github.com/holoviz/panel/issues/267))
- Add support for interact title ([#266](https://github.com/holoviz/panel/issues/266))

Bugfixes and minor improvements:

- Combine HTML and JS in MIME bundle to improve browser compatibility ([#32](https://github.com/holoviz/panel/issues/32)7)
- Inlined subobject expand toggle button ([#32](https://github.com/holoviz/panel/issues/32)9)
- Use Select widget for ObjectSelector consistently to avoid issues with short lists and numeric lists ([#362](https://github.com/holoviz/panel/issues/362))
- Various small improvements ([#238](https://github.com/holoviz/panel/issues/238), [#245](https://github.com/holoviz/panel/issues/245), [#257](https://github.com/holoviz/panel/issues/257), [#258](https://github.com/holoviz/panel/issues/258), [#259](https://github.com/holoviz/panel/issues/259), [#262](https://github.com/holoviz/panel/issues/262), [#264](https://github.com/holoviz/panel/issues/264), [#276](https://github.com/holoviz/panel/issues/276), [#289](https://github.com/holoviz/panel/issues/289), [#293](https://github.com/holoviz/panel/issues/293), [#307](https://github.com/holoviz/panel/issues/307), [#313](https://github.com/holoviz/panel/issues/313), [#343](https://github.com/holoviz/panel/issues/343), [#331](https://github.com/holoviz/panel/issues/331))
- Various bugfixes ([#247](https://github.com/holoviz/panel/issues/247), [#261](https://github.com/holoviz/panel/issues/261), [#263](https://github.com/holoviz/panel/issues/263), [#282](https://github.com/holoviz/panel/issues/282), [#288](https://github.com/holoviz/panel/issues/288), [#291](https://github.com/holoviz/panel/issues/291), [#297](https://github.com/holoviz/panel/issues/297), [#295](https://github.com/holoviz/panel/issues/295), [#305](https://github.com/holoviz/panel/issues/305), [#309](https://github.com/holoviz/panel/issues/309), [#32](https://github.com/holoviz/panel/issues/32)2, [#32](https://github.com/holoviz/panel/issues/32)8, [#341](https://github.com/holoviz/panel/issues/341), [#345](https://github.com/holoviz/panel/issues/345), [#354](https://github.com/holoviz/panel/issues/354), [#364](https://github.com/holoviz/panel/issues/364))

Changes potentially affecting backwards compatibility:

- Refactored io subpackage ([#315](https://github.com/holoviz/panel/issues/315))
- Moved panes and widgets into subpackage ([#283](https://github.com/holoviz/panel/issues/283))
- Cleaned up wdiget, deploy, and export APIs ([#268](https://github.com/holoviz/panel/issues/268), [#269](https://github.com/holoviz/panel/issues/269))
- Renamed pane precedence to priority to avoid confusion with Param precedence ([#235](https://github.com/holoviz/panel/issues/235))


## Version 0.4.0

Date: 2019-01-28T18:02:57Z

Thanks to @xavArtley for several contributions, and to @lebedov for bugfixes.

New features:

- Now Python2 compatible ([#225](https://github.com/holoviz/panel/issues/225))
- Audio player widget ([#215](https://github.com/holoviz/panel/issues/215),[#221](https://github.com/holoviz/panel/issues/221))
- FileInput widget ([#207](https://github.com/holoviz/panel/issues/207))
- General support for linking Panel objects, even in static exports ([#199](https://github.com/holoviz/panel/issues/199))
- New user-guide notebooks: Introduction ([#178](https://github.com/holoviz/panel/issues/178)), Links ([#195](https://github.com/holoviz/panel/issues/195)).

Enhancements:
- Improved Pipeline ([#220](https://github.com/holoviz/panel/issues/220), [#222](https://github.com/holoviz/panel/issues/222))

Bug fixes:
- Windows-specific issues ([#204](https://github.com/holoviz/panel/issues/204), [#209](https://github.com/holoviz/panel/issues/209), etc.)
- Various bugfixes ([#188](https://github.com/holoviz/panel/issues/188), [#189](https://github.com/holoviz/panel/issues/189), [#190](https://github.com/holoviz/panel/issues/190), [#203](https://github.com/holoviz/panel/issues/203))


## Version 0.3.1

Date: 2018-12-05T22:49:23Z

Minor release fixing packaging issues.


## Version 0.3.0

Date: 2018-12-05T00:47:25Z

Thanks to @mhc03 for bugfixes.

New features and enhancements
- New app: Euler's Method ([#161](https://github.com/holoviz/panel/issues/161))
- New widgets and panes: Player ([#110](https://github.com/holoviz/panel/issues/110)), DiscretePlayer ([#171](https://github.com/holoviz/panel/issues/171)), CrossSelector ([#153](https://github.com/holoviz/panel/issues/153))
- Spinner (spinner.gif)
- Compositional string reprs ([#129](https://github.com/holoviz/panel/issues/129))
- Add Param.widgets parameter to override default widgets ([#172](https://github.com/holoviz/panel/issues/172))
- Pipeline improvements ([#145](https://github.com/holoviz/panel/issues/145), etc.)
- Additional entry points for user commands ([#176](https://github.com/holoviz/panel/issues/176))
- Support calling from anaconda-project ([#133](https://github.com/holoviz/panel/issues/133))
- Improved docs

Bugfixes:
- Fix example packaging ([#177](https://github.com/holoviz/panel/issues/177))
- Various bugfixes and compatibility improvements ([#126](https://github.com/holoviz/panel/issues/126), [#128](https://github.com/holoviz/panel/issues/128), [#132](https://github.com/holoviz/panel/issues/132), [#136](https://github.com/holoviz/panel/issues/136), [#141](https://github.com/holoviz/panel/issues/141), [#142](https://github.com/holoviz/panel/issues/142), [#150](https://github.com/holoviz/panel/issues/150), [#151](https://github.com/holoviz/panel/issues/151), [#154](https://github.com/holoviz/panel/issues/154), etc.)

Compatibility changes
- Renamed Param expand options ([#127](https://github.com/holoviz/panel/issues/127))


## Version 0.1.3

Date: 2018-10-23T12:09:07Z
