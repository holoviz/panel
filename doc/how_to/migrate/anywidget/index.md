# Converting from AnyWidget to Panel

This guide addresses how to convert [AnyWidget](https://anywidget.dev/) widgets to custom `JSComponent` or `ReactComponent` widgets.

Please note that AnyWidget widgets are [`ipywidgets`](https://ipywidgets.readthedocs.io/en/stable/) and can be used directly in Panel via the [`IPyWidgets`](../../../reference/panes/IPyWidget) pane and the `Traitlets` `@observe` API without a conversion. The [`AnyWidget`](../../../reference/panes/AnyWidget) pane renders them without `ipywidgets_bokeh` and makes their traits available as parameters, but requires Param 2.7 and doesn't support widgets that contain other widgets. We recommend trying these options first. If they do not work for your use case, please consider contributing to the existing `AnyWidget` before converting it to a Panel widget.

If you already have the ESM of an `AnyWidget` and only want to replace its Python class, use [`AnyWidgetComponent`](../../../reference/custom_components/AnyWidgetComponent.md). It runs the ESM as is, including `initialize`, `model.send`, `msg:custom` events and `experimental.invoke`, so you can skip the JavaScript steps below. Widgets that use `model.widget_manager` or contain other widgets are not supported.

Some reasons you might still want to convert an `AnyWidget` to a custom Panel widget are:

- **Familiar and Optimized API**: This enables you and your users to use the familiar `Param` parameter API for which Panel is optimized.
- **Customization**: You might want to use the `AnyWidget` as a starting point and customize it to your exact needs.
- **Efficiency**: You avoid loading  `AnyWidget`/`ipywidgets` JavaScript libraries can add significant overhead.

## Conversion Steps

The high-level steps needed for converting `AnyWidgets` components to Panel components are described in the section below.

### Convert Python Code

#### Step 1: Base Class Conversion

Convert from the `AnyWidget` base class to the Panel [`JSComponent`](../../../reference/custom_components/JSComponent.md) base class. If the `_esm` script is based on [React](https://react.dev/), use the [`ReactComponent`](../../../reference/custom_components/ReactComponent.md).

#### Step 2: Attribute Conversion

Convert from `AnyWidget`'s [Traitlets](https://traitlets.readthedocs.io/en/stable/) based attributes to Panel's [Param](https://param.holoviz.org) based parameters.

Convert the attributes below:

| `AnyWidget` | Comment                        | `Panel`        | Comment                                                          |
| ----------- | ------------------------------ | -------------- | ---------------------------------------------------------------- |
| `_esm`      | JavaScript string or Path      | `_esm`         | JavaScript string or Path                                        |
| `_css`      | CSS string or Path             | `_stylesheets` | List of CSS strings or Paths                                     |
| NA          | Not Available                  | `_importmap`  | [import map](https://developer.mozilla.org/en-US/docs/Web/HTML/Element/script/type/importmap) |

### Convert JavaScript Code

#### Step 3: Export Conversion

Convert the functions below:

| `AnyWidget` | Comment                                              | `JSComponent` | Comment                                                          |
| ----------- | ---------------------------------------------------- | ------------- | ---------------------------------------------------------------- |
| `initialize`| Has access to `model`.<br>Can return *end of life* callback. | NA            | Not Available                                                    |
| `render`    | Has access to `model` and `el`.<br>Can return *end of life* callback. | `render`     | Has access to `model`, `children`, `el`, and `view`.<br>Can return an `html` element to be appended to `el` or append to `el` manually. |

In the `_esm` script, either use the `default` export or *named exports*.

Their methods are also different reflecting differences between Traitlets and Panel/ Bokeh JavaScript models:

| AnyWidget | Panel/ Bokeh |
| --------- | ----- |
| `model.get('some_value')` | `model.some_value`|
| `model.save('some_value', 1)`<br>`model.save_changes()` | `model.some_value = 1`|
| `model.on("change:some_value", () => {...})` | `model.on('change:some_value', () => {...})` |
| `model.send(msg)` | `model.send_msg(msg)` |
| `model.on("msg:custom", (msg, buffers) => {...})` | `model.on('msg:custom', (msg) => {...})` |

In Python, register a callback for messages with `on_msg`. With `AnyWidgetComponent` it is called with the message, and with its binary buffers if it takes a second required argument or one named `buffers`. With `JSComponent` and `ReactComponent` it is called with an event that has the message as `event.data`.

### Convert React Code

#### Step 4: Drop JavaScript Tooling

Drop the local JavaScript tooling required by `AnyWidget`. Panel replaces this with automatic transpiling in the browser by [Sucrase](https://sucrase.io/).

#### Step 5: Convert `useModelState` to `state`

The `ReactComponent` `_esm` script works similarly to the `JSComponent` `_esm` script with the following differences:

| `AnyWidget` | Comment                                      | `ReactComponent` | Comment                                      |
| ----------- | -------------------------------------------- | ------------- | -------------------------------------------- |
| `render`    | Can use imports from `react` and `@anywidget/react` modules like `useState` and `useModelState` | `render`      | Can use hooks like `useState` from the `React` object<br><br>Has access to model `state`. |

## Examples

### Basic `CounterWidget`

#### AnyWidget `CounterWidget`

```python
import anywidget
import traitlets

class CounterWidget(anywidget.AnyWidget):

    value = traitlets.Int(0).tag(sync=True)

    _esm = """
    function render({ model, el }) {
      let count = () => model.get("value");
      let btn = document.createElement("button");
      btn.innerHTML = `count is ${count()}`;
      btn.addEventListener("click", () => {
        model.set("value", count() + 1);
        model.save_changes();
      });
      model.on("change:value", () => {
        btn.innerHTML = `count is ${count()}`;
      });
      el.appendChild(btn);
    }
    export default { render };
    """
```

#### Panel JS `CounterWidget`

```{pyodide}
import panel as pn
import param

from panel.custom import JSComponent

pn.extension()

class CounterButton(JSComponent):

    value = param.Integer()

    _esm = """
    export function render({ model }) {
      let count = () => model.value;
      let btn = document.createElement("button");
      btn.innerHTML = `count is ${count()}`;
      btn.addEventListener("click", () => {
          model.value += 1
      });
      model.on('change:value', () => {
        btn.innerHTML = `count is ${model.value}`;
      })
      return btn
    }
    """

# Display the component
CounterButton().servable()
```

:::{note}

With Panel you may replace the lines `export function render({ model })` and `return btn` with the lines `export function render({ model, el })` and `el.appendChild(btn)`, if you want to minimize the number of changes.

:::

#### Panel React `CounterWidget`

```{pyodide}
import panel as pn
import param

from panel.custom import ReactComponent

pn.extension()

class CounterButton(ReactComponent):

    value = param.Integer()

    _esm = """
    export function render({ model }) {
      const [value, setValue] = model.useState("value");
      return (
        <button onClick={e => setValue(value+1)}>
          count is {value}
        </button>
      );
    }
    """

# Display the component
CounterButton().servable()
```

### Mario Button

Check out our [Custom Components Tutorial](../../../tutorials/expert/custom_components) to see a converted version of the [ipymario](https://github.com/manzt/ipymario) widget.

[![Mario Button](https://assets.holoviz.org/panel/tutorials/ipymario.gif)](../../../tutorials/expert/custom_components)

## References

### Tutorials

- [Build a Custom Component](../../../tutorials/expert/custom_components)

### How-To Guides

- [Convert `AnyWidget` widgets](../../../how_to/migrate/anywidget/index)

### Reference Guides

- [`JSComponent`](../../../reference/custom_components/JSComponent.md)
- [`ReactComponent`](../../../reference/custom_components/ReactComponent.md)
- [`AnyWidgetComponent`](../../../reference/custom_components/AnyWidgetComponent.md)

With these skills, you are now equipped to pioneer and push the boundaries of what can be achieved with Panel. Happy coding!
