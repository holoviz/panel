# Extensions

## Bundled components

Keep a component's Python, JavaScript and CSS together under `panel/_extensions/<name>/`. Use relative imports within the folder and absolute `panel` imports otherwise. Re-export the component from its public module, subclass `_BundledJSComponent` and add it to `ESM_COMPONENTS` in `panel/compiler.py`.

In a served app, declare the bundle name in `pn.extension` to preload its JavaScript, CSS and WebAssembly, e.g. `pn.extension('gridstack')` for `gridstack.bundle.js`. A call inside the app applies to that session only. A module-level call before `pn.serve` sets the default for all apps in the process. Undeclared bundles load on demand. Panel omits preload links from notebooks and saved HTML.

For files such as Vizzu's WebAssembly module, import the file in JavaScript and list its filename and MIME type in `_bundle_files`. The build places it beside the bundle in `panel/dist`. Read the inline URL from `model.esm.files?.[filename]` or, for URL bundles, resolve the imported path with `new URL(path, import.meta.url)`.

For an optional file, use a (MIME type, data parameter) pair, e.g. `_bundle_files = {'echarts-gl.js': ('text/javascript', '_gl')}`. Panel embeds the file once per document when the parameter first becomes true. For files esbuild cannot emit directly, define a static `_prepare_bundle(modules, dist)` method to prepare the installed npm modules or write files beside the bundle before esbuild runs.

If a library checks for another copy of itself on `globalThis`, list the property names in `_bundle_globals`. For example, DeckGL sets `_bundle_globals = ('deck', 'luma')` so esbuild redirects reads and writes of `globalThis.deck` and `globalThis.luma` to the bundle's own variables.

To keep existing JavaScript callbacks working, set `props['_data_aliases']` in `_get_properties` to the old model's parameter names. For a renamed property, use an `(old_name, data_field)` pair instead of a string. The aliases forward reads, writes and change signals to `model.data`. Names already on the model, such as `name` and `data`, take precedence. List any such conflicts in the upgrade guide.

Run `pixi run build-components` to build all bundles, or name the ones you need, e.g. `pixi run build-components vizzu`. Add `--watch` to rebuild a bundle when JavaScript, TypeScript or CSS files change in its source folder. Watch mode leaves unminified bundles in `panel/dist`, so rerun the command without `--watch` before measuring bundle sizes or building a wheel.

## Plugin support

Panel supports a number of entrypoint groups which can be used by external packages to extend its functionality.

 - panel.auth
 - panel.io.rest
 - panel.extension

### Authentication plugins

The `panel.auth` group should be used to register new authentication providers. The entrypoint should resolve to a subclass of `tornado.web.RequestHandler` that can handle authentication requests. The handler can be enabled for a given app by setting the `auth` config to to the name of the entrypoint.

### Rest plugins

The `panel.io.rest` entry point is deprecated and will be removed in Panel 2.0, together with `--rest-provider` and `pn.state.publish`. New HTTP endpoints belong in a [`--plugins`](../how_to/server/endpoints.md) module. [Serve a REST API](../how_to/server/rest_api.md) shows a session-scoped endpoint, function arguments and the OpenAPI page.

Until the entry point is removed it loads a callable with the following signature:

```python
from typing import List, Tuple, Type
from tornado.web import RequestHandler
RequestHandlerClass = Type[RequestHandler]

def provider(files: list, endpoint: str) -> List[Tuple[str,RequestHandlerClass,dict]]:
    pass

```

It should accept a list of files to serve and the endpoint it will serve on, it should return a list of tuples where the list of tuples returned include a pattern to match, a request handler class and a dictionary of keyword arguments to pass to the handler class on initialization.

### Extension plugins

The `panel.extension` entrypoint group can be used to apply runtime extensions. These entrypoints are resolved when `panel.extension()` is called. If the entrypoint resolves to a module, it will be imported and if it resolves to a callable it will be called with no arguments. If you need to access the current configuration within the extension code, the Panel global config object will already be initialized at the time these entrypoints are resolved and available via `panel.config`.
