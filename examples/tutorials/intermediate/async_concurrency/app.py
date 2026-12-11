import asyncio
import time

import pandas as pd
import param

from turbine_data import load_turbines, summarize_state

import panel as pn

pn.extension(sizing_mode="stretch_width")


class Heartbeat(pn.viewable.Viewer):
    lag = param.Number(default=0.0, doc="Delay of the latest tick in seconds")
    worst = param.Number(default=0.0, doc="Largest delay seen so far in seconds")

    def __init__(self, period=100, **params):
        super().__init__(**params)
        self._period = period / 1000
        self._last = time.perf_counter()
        pn.state.add_periodic_callback(self._tick, period=period)

    def _tick(self):
        now = time.perf_counter()
        self.lag = max(now - self._last - self._period, 0)
        self._last = now
        self.worst = max(self.worst, self.lag)

    @param.depends("lag", "worst")
    def _text(self):
        return f"Heartbeat delay: **{self.lag * 1000:.0f} ms**, longest stall: **{self.worst:.1f} s**"

    def __panel__(self):
        return pn.ui.Markdown(self._text)


state_select = pn.ui.Select(label="State", options=["TX"], value="TX")
summary = pn.ui.Markdown("Pick a state and summarize it.")
progress = pn.ui.LinearProgress(value=0, variant="determinate")


def summarize_sync(event):
    summary.object = summarize_state(state_select.value)


async def summarize_async_blocking(event):
    summary.object = summarize_state(state_select.value)


def show_progress(fraction):
    pn.state.execute(lambda: setattr(progress, "value", round(fraction * 100)))


async def summarize_async(event):
    async_button.loading = True
    progress.value = 0
    try:
        summary.object = await asyncio.to_thread(summarize_state, state_select.value, show_progress)
    finally:
        async_button.loading = False


sync_button = pn.ui.Button(label="Sync", color="warning", on_click=summarize_sync)
async_blocking_button = pn.ui.Button(label="Async, but blocking", color="error", on_click=summarize_async_blocking)
async_button = pn.ui.Button(label="Async with a thread", color="primary", on_click=summarize_async)


async def top_manufacturers(state):
    # Stands in for a slow call to a web service
    await asyncio.sleep(1)
    df = await asyncio.to_thread(load_turbines)
    counts = df[df.t_state == state].t_manu.value_counts().head(5)
    return pn.ui.DataFrame(counts.rename_axis("Manufacturer").reset_index(name="Turbines"), index=False)


manufacturers = pn.panel(pn.bind(top_manufacturers, state_select), loading_indicator=True)


class StateScanner(pn.viewable.Viewer):
    running = param.Boolean(default=False, label="Scan all states")

    @param.depends("running")
    async def _results(self):
        if not self.running:
            yield "Switch on the scan to rank every state by installed capacity."
            return
        df = await asyncio.to_thread(load_turbines)
        groups = df.groupby("t_state")
        rows = []
        for state, group in groups:
            # Stands in for one slow request per state
            await asyncio.sleep(0.2)
            rows.append({"State": state, "Capacity (MW)": round(group.t_cap.sum() / 1000)})
            ranking = pd.DataFrame(rows).nlargest(5, "Capacity (MW)")
            yield pn.ui.Column(f"Scanned {len(rows)} of {len(groups)} states", pn.ui.DataFrame(ranking, index=False))

    def __panel__(self):
        return pn.ui.Column(pn.ui.Switch.from_param(self.param.running), self._results)


controls = pn.ui.Column(
    state_select,
    pn.ui.Row(sync_button, async_blocking_button, async_button),
    progress,
    summary,
    loading=True,
)


async def load_states():
    df = await asyncio.to_thread(load_turbines)
    state_select.options = sorted(df.t_state.unique())
    controls.loading = False


pn.state.onload(load_states)

pn.ui.Page(
    title="Wind Turbines Without the Wait",
    main=[
        pn.ui.Card(Heartbeat(), title="Session heartbeat", collapsible=False),
        pn.ui.Card(controls, title="Blocking versus async callbacks", collapsible=False),
        pn.ui.Card(manufacturers, title="Top manufacturers (pn.bind)", collapsible=False),
        pn.ui.Card(StateScanner(), title="Progressive results (param.depends)", collapsible=False),
    ],
).servable()
