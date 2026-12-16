# Extensions

## Plugin support

Panel supports a number of entrypoint groups which can be used by external packages to extend its functionality.

 - panel.auth
 - panel.io.rest
 - panel.extension
 - panel.extensions
 - panel.ui.pane, panel.ui.widgets and panel.ui.layout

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

### Named extensions

The `panel.extensions` group registers names that `pn.extension` accepts, e.g. `pn.extension('myextension')`. The entry point name is the extension name and its value the module to import:

```toml
[project.entry-points."panel.extensions"]
myextension = "panel_myextension"
```

Unlike the `panel.extension` group, the module is only imported when its name is requested, and Panel only reads the group the first time a name it does not ship itself is requested. The extension is then treated like a built-in one: it is recorded as loaded for the session and components with a matching `_extension_name` count as loaded.

An entry point named after an extension Panel ships is ignored, so a package that took over an extension Panel used to ship can register its name while Panel versions that still ship it keep using their own copy. If several packages register the same name the first one found is used and a warning is emitted. Requesting the name of an extension that moved out of Panel without the package that now provides it raises an `ImportError` with the `pip install` command.

### `panel.ui` components

The `panel.ui.pane`, `panel.ui.widgets` and `panel.ui.layout` groups add components to the matching `panel.ui` module. The entry point name is the name the component is imported under and its value the `module:attribute` defining it:

```toml
[project.entry-points."panel.ui.pane"]
MyPane = "panel_myextension:MyPane"
```

The component can then be imported both from its module and from the flat namespace, `from panel.ui.pane import MyPane` and `from panel.ui import MyPane`. Panel reads the three groups once, the first time a name the namespaces do not define is requested, and only imports a component when it is requested. Registered names are listed by `dir()` but not added to `__all__`, so `from panel.ui import *` does not import every installed extension.

A name `panel.ui` already defines in any of the three modules or the flat namespace is ignored, so a registered pane cannot shadow `panel.ui.Button`. If several packages register the same name in one group the first one found is used and a warning is emitted. A name registered in several groups resolves to its own component in each module, while the flat namespace takes the first of `pane`, `widgets` and `layout` and warns if they differ. A registered component that fails to import raises an `ImportError` naming the package and entry point.

A registered pane only takes part in `pn.panel` type detection once its module has been imported. A package that provides panes should therefore also register a `panel.extensions` name that imports them, so that `pn.extension('myextension')` makes `pn.panel(obj)` pick the pane.
