import asyncio
import time

import pandas as pd

import panel as pn

TURBINES_URL = "https://assets.holoviz.org/panel/tutorials/turbines.csv.gz"


@pn.cache
def load_turbines():
    return pd.read_csv(TURBINES_URL, usecols=["t_state", "t_manu", "p_year", "t_cap"])


async def refresh_turbines():
    load_turbines.clear()
    await asyncio.to_thread(load_turbines)


def summarize_state(state, progress=None):
    df = load_turbines()
    subset = df[df.t_state == state]
    for step in range(1, 5):
        # Stands in for slow blocking work, e.g. a database query or a model
        time.sleep(0.5)
        if progress:
            progress(step / 4)
    return (
        f"**{state}** has {len(subset):,} turbines with a combined capacity of "
        f"{subset.t_cap.sum() / 1000:,.0f} MW."
    )
