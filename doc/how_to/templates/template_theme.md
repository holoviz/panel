# Customize Template Theme

This guide addresses how to customize the theme of a template.

```{admonition} Prerequisites
1. The [How to > Set a Template](./template_set) guide demonstrates how to set a template for a deployable app.
```

---

A template's design selects a theme for light or dark mode. To customize the Bokeh plots in a dark `MaterialTemplate`, subclass `MaterialDarkTheme` and register it with a custom Material design:

```python
from bokeh.themes import DARK_MINIMAL
from panel.theme.material import Material, MaterialDarkTheme

class CustomDarkTheme(MaterialDarkTheme):
    bokeh_theme = DARK_MINIMAL

class CustomMaterial(Material):
    _themes = {**Material._themes, 'dark': CustomDarkTheme}
```

Pass `design=CustomMaterial, theme='dark'` to `pn.template.MaterialTemplate` to use this theme. The standalone example below uses Panel's built-in dark theme instead.

:::{card} app.py

```python
import hvplot.pandas
import numpy as np
import pandas as pd
import panel as pn
from panel.template import DarkTheme

# Data and Widgets
xs = np.linspace(0, np.pi)
freq = pn.ui.FloatSlider(label="Frequency", start=0, end=10, value=2)
phase = pn.ui.FloatSlider(label="Phase", start=0, end=np.pi)

# Interactive data pipeline
def sine(freq, phase):
    return pd.DataFrame(dict(y=np.sin(xs*freq+phase)), index=xs)

dfi_sine = hvplot.bind(sine, freq, phase).interactive()

template = pn.template.MaterialTemplate(title='Material Dark', theme=DarkTheme)

template.sidebar.append(freq)
template.sidebar.append(phase)
template.main.append(
    pn.ui.Card(dfi_sine.hvplot(min_height=400).output(), title='Sine')
)
template.servable();
```
:::

Now, we can activate this app on the command line:

``` bash
panel serve app.py --show --dev
```

<img src="../../_static/images/template_mat_dark.png" alt="dark themed panel app">

## Related Resources

- See [How-to > Apply Templates > Build a Custom Template](./template_custom) to create a completely custom template.
- See [How-to > Apply Templates > Set a Template](./template_set) for alternate approaches to set a template.
- Read [Background > Templates](../../explanation/styling/templates_overview) for explanation.
