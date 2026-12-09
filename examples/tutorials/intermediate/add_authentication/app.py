import io

import hvplot.pandas
import pandas as pd

import panel as pn

pn.extension("tabulator", sizing_mode="stretch_width")

ACCENT = "#008080"
ADMINS = {"alice"}
REGIONS = {"bob": ["IA", "KS", "OK", "TX"]}


@pn.cache
def get_data():
    return pd.read_csv("https://assets.holoviz.org/panel/tutorials/turbines.csv.gz")


def turbines_for(user):
    data = get_data()
    if user in REGIONS:
        return data[data.t_state.isin(REGIONS[user])]
    return data


user = pn.state.user or "guest"
data = turbines_for(user)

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

tabs = pn.ui.Tabs(("Capacity", pn.ui.HoloViews(capacity)))

if user in ADMINS:
    def to_csv():
        return io.StringIO(turbines.rx.value.to_csv(index=False))

    tabs.append((
        "Data",
        pn.ui.Column(
            pn.ui.Tabulator(turbines, pagination="remote", page_size=15),
            pn.ui.FileDownload(callback=to_csv, filename="turbines.csv", label="Download CSV"),
        ),
    ))

user_menu = pn.ui.Row(
    pn.ui.Chip(label=user, icon="account_circle", align="center"),
    pn.ui.Button(label="Log out", href="./logout", variant="outlined", visible=pn.state.user is not None),
    width=220,
)

pn.ui.Page(
    title="Wind Turbines",
    header=[pn.ui.HSpacer(), user_menu],
    sidebar=[state, "### Your session", pn.ui.JSON(pn.state.user_info or {}, depth=-1)],
    main=[indicators, tabs],
    theme_config={"palette": {"primary": {"main": ACCENT}}},
).servable()
