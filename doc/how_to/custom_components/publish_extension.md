# Publish a Panel Extension

If you've built a custom Panel component—a `Viewer`, `JSComponent`, `ReactComponent`, or `ReactiveHTML` subclass—and want to share it as a reusable, installable Python package, the **Panel Extension Copier Template** gives you a fully configured project scaffold to do just that.

## What the template provides

The [`copier-template-panel-extension`](https://github.com/panel-extensions/copier-template-panel-extension) generates a project pre-configured with:

- **pytest** for testing
- **Zensical + mkdocstrings** for auto-generated API documentation hosted on GitHub Pages
- **GitHub Actions** CI/CD for automated testing and publishing
- **Pixi** for reproducible environment management

## Quickstart

Make sure you have [Pixi](https://pixi.sh) installed, then run:

```bash
pixi exec --spec copier --spec ruamel.yaml -- \
  copier copy --trust \
  https://github.com/panel-extensions/copier-template-panel-extension \
  panel-name-of-extension
```

You'll be prompted for a few details such as extension type, project slug, and author info.

From there, follow the template's [step-by-step guide](https://github.com/panel-extensions/copier-template-panel-extension#getting-started) to set up GitHub Pages, link your package to PyPI, and publish your first release by creating a git tag.

## Load the extension by name

Users load Panel's own extensions by name, e.g. `pn.extension('tabulator')`. Your package can register a name of its own in the `panel.extensions` entry point group, mapping it to the module that defines your components:

```toml
[project.entry-points."panel.extensions"]
myextension = "panel_myextension"
```

Once the package is installed, `pn.extension('myextension')` imports `panel_myextension` and marks the extension as loaded, so its resources are included in notebooks and served apps without a separate import. Panel only reads the group when a name it does not ship itself is requested, and its own extensions always take priority over a registered name.

## Add components to `panel.ui`

Your package can also make its components importable from the `panel.ui` namespace, Panel's Material UI component library, by registering them in the `panel.ui.pane`, `panel.ui.widgets` or `panel.ui.layout` entry point group. The entry point name is the name of the component and its value the `module:attribute` defining it:

```toml
[project.entry-points."panel.ui.pane"]
MyPane = "panel_myextension:MyPane"

[project.entry-points."panel.ui.widgets"]
MyWidget = "panel_myextension:MyWidget"
```

Once the package is installed, `from panel.ui.pane import MyPane` and `from panel.ui import MyPane` both import `panel_myextension.MyPane`. Components are only imported when requested, and names `panel.ui` already defines always take priority over a registered one.

## Example extensions

Browse the [panel-extensions](https://github.com/orgs/panel-extensions/repositories) organization on GitHub to see community extensions built on Panel's custom component APIs. You may also open a PR to add your custom extension below.
