# Use the component host

A `JSComponent`, `ReactComponent` or `AnyWidgetComponent` can ask for `host` in its `render` function. Use `model` for component state and `host` for the place where Panel displays it. Each placement has its own host. Components that run in their own view can still use `view`, `el` and `data`.

## Lay out children

Suppose a JavaScript layout displays a row of children and removes their margins. With the view API, the layout needs each child's view and must restore the styles when Panel recalculates the layout:

```js
export function render({model, view, el}) {
  el.style.display = 'flex'
  el.append(...model.get_child('items'))
  const size = () => {
    for (const child of model.items) {
      view.get_child_view(child).parent_style.append(':host', {margin: '0px'})
    }
  }
  size()
  model.on('lifecycle:update_layout', size)
}
```

With `host.render_children`, specify the style once. Set `direction` to have Panel translate each child's sizing policy into flex rules along that axis. The parent still chooses how to arrange the elements.

```{pyodide}
import panel as pn
from panel.custom import Children, JSComponent

pn.extension()

class Strip(JSComponent):
    items = Children()

    _esm = """
    export function render({host}) {
      const row = host.content_el
      row.style.display = 'flex'
      row.append(...host.render_children('items', {
        direction: 'row', style: {margin: '0px'}
      }))
    }
    """

Strip(items=[pn.widgets.TextInput(sizing_mode='stretch_width'), pn.widgets.Button(label='Go')], width=400)
```

A `Child` renders as a single element and `Children` as an array. A React component gets React elements instead of DOM nodes. Call `render_children` at the top level of the React function, in the same order on each render, and put the result in JSX. `model.render_children` and `model.children` are aliases for the host methods, unless a parameter has the same name.

- `host.children('items')` returns handles with `id`, `kind`, `layout` and `get(name)`. You can inspect a child's width or value without rendering it.
- `host.child_elements('items')` returns the child boxes that exist so far, or all available child boxes if you omit the name. `host.has_child(otherHost)` checks a direct parent-child relationship.
- `host.children_ready()` checks whether every child has an element. It doesn't guarantee the browser has painted them. If a child loads asynchronously, use `host.on_children_change(callback)` to find out when the elements change. It returns a function that stops notifications. For DOM measurements, use a `ResizeObserver` on the element.

## Share a React root (experimental)

If a layout contains many small components, you can render them in the layout's React root. Set `pn.config.hosted = True` before Panel builds the document. Mark each component that can render without a Bokeh view with `_constants = {'hostable': True}`, including the React layout that owns the root.

```python
import panel as pn
from panel.custom import Children, ReactComponent

pn.extension(hosted=True)

class Stack(ReactComponent):
    items = Children()
    _constants = {'hostable': True}
    _esm = """
    export function render({host}) {
      return <div>{host.render_children('items')}</div>
    }
    """

class Counter(ReactComponent):
    _constants = {'hostable': True}
    _esm = """
    export function render({model, host}) {
      const [count, setCount] = React.useState(0)
      return <button onClick={() => setCount(count + 1)}>{count}</button>
    }
    """

counter = Counter()
Stack(items=[pn.Row(counter), pn.Row(counter)]).servable()
```

Click either button. The two placements share one model, but each keeps its own React state. Use `model.useState` instead of `React.useState` for a parameter that both buttons should share.

Panel keeps the original document root. Inside it, Panel can render plain rows, columns, Markdown and HTML directly. Components without the marker, components that load another copy of React, and specialized layouts such as cards keep their own views. A `JSComponent` can opt in to share the root as a child, but it doesn't start a React root itself.

A transparent wrapper that hosts a single child can call `host.render_children('object', {root: true})` at the React root. This passes the wrapper's parent and root status to the child without replacing the document model. Omit this option for ordinary layouts so that their children see them as their parent.

Only opt in if your component can use `host` instead of `view` and doesn't require a private shadow root. Panel scopes component stylesheets with CSS `@scope` where available. The CSS nesting fallback limits rules to the component's subtree but can also match its descendants. Bokeh's `GlobalInlineStyleSheet` and `GlobalImportedStyleSheet` apply to the document, so their rules can affect elements outside the component. The names of `@keyframes`, `@font-face` and `@property` rules are shared by all components in the root, so give them distinct names.

## Find the right element

Use `host.host_el` to measure or style the component's outer box and `host.content_el` to query its contents. `host.overlay_root` is the local container for a popup. If your library needs a top-layer popover, create it inside this container.

Insert style elements into `host.style_root`. If `host.shares_style_root` is true, scope selectors to the component because other components use the same root. `host.emotion_cache` is the active Emotion cache, or `null` if there isn't one.

To put a status indicator on the enclosing Page, append it to `host.page_el`. In a shadow root, use `host.page_el.host` for attributes matched by `:host`. For example:

```js
const page = host.page_el
const status = document.createElement('span')
status.textContent = 'Saving'
page.append(status)
const box = page.host ?? page
box.toggleAttribute('data-saving', true)
model.on('remove', () => {
  status.remove()
  box.removeAttribute('data-saving')
})
```

Without a Page, `page_el` falls back to the root component's content element or, for a native layout such as `pn.Column`, its shadow root. Use `host.parent` to walk up the enclosing layouts until you reach `null`, or go straight to `host.root`. A root (`is_root`) can be embedded without being a document root (`is_document_root`). `host.dev` indicates development mode. Read dimensions, margins and sizing policies from `host.layout`. Call `host.invalidate_layout()` if a change requires Panel to lay out the component again.

## Read and update state

`host.model` is the model passed to `render`. `model.id` identifies the component model, `model.kind` names its class, `model.constants` exposes `_constants`, and `model.tags` contains the component's tags. For a native layout ancestor, `host.parent.model` is a child handle instead.

Use `model.get('value')` for a one-time read and `model.set({value: 2})` to update state. Both support dotted paths through nested parameterized objects and can access layout properties such as `width`. Only properties linked to Python update Python parameters. Pass `{sync: false}` as the second argument to keep a change in the browser. In React, `const [value, setValue] = model.useState('settings.value')` subscribes to changes and raises `ReferenceError` for an unknown path.

`model.on(name, callback)` accepts a name or an array of names and returns an unsubscribe function. Use `change:value` for one parameter, `change` for any data change, `msg` for a message from Python, `layout` for a layout update and `remove` for cleanup. If the component has a parameter of the same name, the name selects the parameter. Use `msg:custom`, `lifecycle:update_layout` and `lifecycle:remove` for the events in that case. Send data to Python with `model.send_msg(data)` or forward a DOM event with `model.send_event(name, event)`.

For document events use `host.on('connection_lost', callback)` and keep the returned unsubscribe function. For example, in React:

```js
React.useEffect(() => host.on('connection_lost', showWarning), [host])
```

`host.document` is the Bokeh document, or `null` when detached. Subscribing without a document does nothing. Panel ends the subscriptions a component made through `host` or `host.parent` when the component is removed, and when a `JSComponent` renders again.

An AnyWidget keeps its own write protocol: call `model.set('value', 2)` followed by `model.save_changes()`. Its `render` function can return a cleanup function that receives `{model, host, el}`. The model-only `initialize` hook has no host.

## Check for a mount from Python

`component.mounted_documents` is a frozen set of live Bokeh documents rendering the component, including through a layout or template. Use `if component.mounted_documents:` to check for any mount or `if pn.state.curdoc in component.mounted_documents:` to check the current session. A mount starts when Panel builds the root and ends at cleanup or document destruction. It does not imply that the component is visible.
