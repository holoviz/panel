import io

import hvplot.pandas
import pandas as pd
import requests

import panel as pn

pn.extension(sizing_mode="stretch_width")

ACCENT = "#008080"


@pn.cache
def get_data():
    response = requests.get("https://assets.holoviz.org/panel/tutorials/turbines.csv.gz")
    return pd.read_csv(io.BytesIO(response.content), compression="gzip")


data = get_data()

state = pn.ui.Select(label="State", options=sorted(data.t_state.unique()), value="TX")


def filter_state(state):
    return data[data.t_state == state]


turbines = pn.rx(filter_state)(state)

capacity = (turbines.groupby("p_year").t_cap.sum() / 1e3).hvplot.bar(
    title="Installed capacity per year", xlabel="Year", ylabel="Capacity (MW)",
    color=ACCENT, rot=90, responsive=True, height=400,
)

indicators = pn.ui.Row(
    pn.ui.Number(value=turbines.rx.len(), label="Turbines", format="{value:,.0f}", font_size="28pt"),
    pn.ui.Number(
        value=turbines.t_cap.sum() / 1e3, label="Capacity (MW)", format="{value:,.0f}", font_size="28pt"
    ),
)

pn.ui.Page(
    title="Wind Turbines",
    sidebar=[state],
    main=[indicators, pn.ui.HoloViews(capacity)],
    theme_config={"palette": {"primary": {"main": ACCENT}}},
).servable()
