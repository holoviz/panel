# Add interactivity to a function

This guide addresses how to make your functions interactive by binding widgets to them. This is done using `pn.bind`, which allows binding the value of a widget to a function or method.

---

The recommended approach to adding interactivity to your applications is by writing reactive functions or methods.

Let's start by creating a function. The function takes an argument `number` and will return a string of stars equal to the number:

```{pyodide}
def star_creator(number):
    return "⭐" * number

star_creator(5)
```

Calling a function repeatedly with different arguments is not very interactive, so as a second step we will create a widget. Here we have chosen the `pn.ui.IntSlider` with a value of 5 and a range between 1 and 10:

```{pyodide}
import panel as pn

pn.extension()

slider = pn.ui.IntSlider(value=5, start=1, end=10)
slider
```


To make our `star_creator` function interactive we can now bind the widget to the function and add it to a layout together with the `slider`:

```{pyodide}
interactive_star_creator = pn.bind(star_creator, slider)

pn.ui.Column(slider, interactive_star_creator)
```

:::{note}
`pn.bind` works very similarly to Python's [`functools.partial`](https://docs.python.org/3/library/functools.html#functools.partial), except that it automatically resolves the current value of any widgets, *Parameters* and other bound functions that are passed as arguments.
:::

The layout wraps the bound function in a `ParamFunction`, which calls it again whenever an input changes. Panel chooses a pane for each result. In this example, Panel updates the same Markdown pane as the number of stars changes. If the function returns SVG markup after plain text, Panel switches to an SVG pane even though both results are strings.

## pn.bind vs. @pn.depends

`pn.bind` is based on the general idea of binding values to arguments, and it accepts both widgets and constants for binding:

```python
import panel as pn

slider = pn.ui.IntSlider(value=1, start=1, end=5)

def add(a, b):
    return a + b

total = pn.bind(add, a=slider, b=1)
assert total() == 2

slider.value = 3
assert total() == 4
```

The `@pn.depends` decorator also lets arguments be driven by widgets, but it was designed for declaring dependencies between widget objects and function arguments, rather than implementing binding in general. As a result, it only accepts actual widgets or parameter values, and constants like 1 or "str" need to be supplied within the function definition to avoid a `ValueError`:

```python
@pn.depends(a=slider.param.value)
def total_with_depends(a):
    return add(a, b=1)

pn.ui.Column(slider, total_with_depends)
```

Normally, `pn.bind` will be used with standalone functions, providing full flexibility about binding to any argument at the point of use, while `@pn.depends` will be used to decorate methods within a Python class at the point of definition, explicitly declaring linkages between a Parameter and the argument it controls.

## Related Resources

- Learn [how to use reactive functions to update components](bind_component)
- Learn [how to use reactive generators to generate interactive components ](bind_generators)
- Understand [Param](../../explanation/dependencies/param)
