# Style ECharts plots

The [ECharts pane](../../reference/panes/ECharts.md) follows the app's light or dark mode by default. Choose `light` for the classic ECharts 5 palette, `dark` for a dark background, or `v6` for the ECharts 6 palette and layout.

Use the selector below to compare themes. To set individual colors, add a `color` list to the chart options.

```{pyodide}
import panel as pn

pn.extension()

echart_bar = {
    "title": {"text": "ECharts Example"},
    "tooltip": {},
    "legend": {"data": ["Sales"]},
    "xAxis": {"data": ["shirt", "cardigan", "chiffon shirt", "pants", "heels", "socks"]},
    "yAxis": {},
    "series": [{"name": "Sales", "type": "bar", "data": [5, 20, 36, 10, 10, 20]}],
}

plot = pn.ui.ECharts(
    echart_bar,
    height=500,
    sizing_mode="stretch_width",
    theme="default",
)
pn.ui.Column(plot.param.theme, plot, sizing_mode="stretch_width").servable()
```
