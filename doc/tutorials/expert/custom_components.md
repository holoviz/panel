# Build a Custom Component

In this tutorial we will build a *[Mario](https://mario.nintendo.com/) style button* with sounds and animations. Panel lets you write such a component with a few lines of Python plus your own JavaScript and CSS, and we will do it twice: with [`JSComponent`](../../reference/classic/custom_components/JSComponent.md), Panel's own base class, and with [`AnyWidgetComponent`](../../reference/classic/custom_components/AnyWidgetComponent.md), which follows the [AnyWidget](https://anywidget.dev/) API so that you can reuse or port code written for AnyWidget. The two versions differ in only a handful of lines, which the tabs below highlight.

![Mario chime button](https://assets.holoviz.org/panel/tutorials/ipymario.gif)

This tutorial draws heavily on the great [`ipymario` video and tutorial](https://youtu.be/oZhyilx3gqI?si=dFPFiHua4TuuqCpu) by [Trevor Manz](https://github.com/manzt).

## Overview

We'll build a `MarioButton` that displays a pixelated Mario icon and plays a chime sound when clicked. The button has parameters for gain, duration, size, and animation, which we can change from Python while the app is running.

The app consists of three files in one folder: `app.py` with the Python class and the app, `mario_button.js` with the code that renders the button in the browser, and `mario_button.css` with its styling.

### Prerequisites

Ensure you have HoloViz Panel installed:

```sh
pip install panel watchfiles
```

## Step 1: Define the `MarioButton` Component

We'll start by defining the Python class for the `MarioButton` component, including its parameters, and an app that displays it next to widgets for its parameters. Create a file named `app.py`:

::::{tab-set}

:::{tab-item} JSComponent
:sync: jscomponent

```{literalinclude} ../../../examples/tutorials/expert/custom_components/jscomponent/app.py
:language: python
```

:::

:::{tab-item} AnyWidgetComponent
:sync: anywidget

```{literalinclude} ../../../examples/tutorials/expert/custom_components/anywidget/app.py
:language: python
```

:::

::::

### Explanation - Python

- **`JSComponent` or `AnyWidgetComponent`**: The base class is the only difference on the Python side.
- **`_esm`**: Specifies the path to the JavaScript file for the component, relative to the Python file.
- **`_stylesheets`**: Specifies the path to the CSS file for styling the component.
- **`_box`**: The pixel data for the Mario icon. Parameters whose names start with an underscore are sent to the browser like any other parameter, and the underscore signals that it is an implementation detail rather than an option for users of the component.
- **`gain`, `duration`, `size`, `animate`**: Parameters for customizing the button's behavior.
- **`pn.ui.Param`**: Creates widgets to control the parameters.
- **`margin=10`**: Every component inherits Panel's layout parameters such as `margin`, so we set the spacing when constructing the button instead of redeclaring the parameter on the class.

## Step 2: Define the JavaScript for the `MarioButton`

Create a file named `mario_button.js`:

::::{tab-set}

:::{tab-item} JSComponent
:sync: jscomponent

```{literalinclude} ../../../examples/tutorials/expert/custom_components/jscomponent/mario_button.js
:language: javascript
```

:::

:::{tab-item} AnyWidgetComponent
:sync: anywidget

```{literalinclude} ../../../examples/tutorials/expert/custom_components/anywidget/mario_button.js
:language: javascript
```

:::

::::

### Explanation - JavaScript

- **`chime`**: A function that generates the Mario chime sound using the Web Audio API.
- **`render`**: The main function that renders the button, sets up the canvas, handles click events, and manages parameter changes.

The two versions access the model differently:

- A `JSComponent` reads parameters as attributes, `model.size`, and subscribes to changes with `model.on('size', ...)`. Its `render` function is exported by name and returns the element to display.
- An `AnyWidgetComponent` uses the AnyWidget API: it reads parameters with `model.get('size')`, subscribes with `model.on('change:size', ...)`, appends its element to `el` itself and exports `render` as part of a default object.

## Step 3: Define the CSS for the `MarioButton`

Create a file named `mario_button.css`. It is the same for both versions:

```{literalinclude} ../../../examples/tutorials/expert/custom_components/jscomponent/mario_button.css
:language: css
```

### Explanation - CSS

- **`.ipymario > canvas`**: Styles the canvas to ensure the Mario icon remains pixelated.
- **`@keyframes ipymario-bounce`**: Defines the bounce animation for the button when clicked.

## Step 4: Serve the Application

To serve the application, run the following command in your terminal:

```sh
panel serve app.py --dev
```

This command will start a Panel server and automatically reload changes as you edit the files.

The result should look like this:

<video muted controls loop poster="https://assets.holoviz.org/panel/tutorials/mario_button.png" style="max-height: 400px; max-width: 100%;">
    <source src="https://assets.holoviz.org/panel/tutorials/mario_button.mp4" type="video/mp4">
    Your browser does not support the video tag.
</video>

You'll have to turn on the sound to hear the chime.

## Step 5: Develop the Application with Autoreload

When you save your `.py`, `.js` or `.css` file, the Panel server will automatically reload the changes. This feature is called *auto reload* or *hot reload*.

Try changing `"ipymario-bounce 0.2s"` in the `mario_button.js` file to `"ipymario-bounce 2s"` and save the file. The Panel server will automatically reload the changes.

Try clicking the button to see the button bounce more slowly.

## Conclusion

You've now created a custom `MarioButton` component with both `JSComponent` and `AnyWidgetComponent`. This button features a pixelated Mario icon, plays a chime sound when clicked, and has customizable parameters for gain, duration, size, and animation.

## References

### Tutorials

- [Build Custom Components](../../how_to/custom_components/esm/custom_layout.md)

### How-To Guides

- [Convert `AnyWidget` widgets](../../how_to/migrate/anywidget/index.md)

### Reference Guides

- [`AnyWidgetComponent`](../../reference/classic/custom_components/AnyWidgetComponent.md)
- [`JSComponent`](../../reference/classic/custom_components/JSComponent.md)
- [`ReactComponent`](../../reference/classic/custom_components/ReactComponent.md)
