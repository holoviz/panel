import os

from functools import cache
from pathlib import Path

import pandas as pd

from fastapi import FastAPI

from panel.io.fastapi import add_applications

app = FastAPI()


@cache
def get_data():
    return pd.read_csv("https://assets.holoviz.org/panel/tutorials/turbines.csv.gz")


@app.get("/api/states")
def turbines_per_state():
    return get_data().t_state.value_counts().to_dict()


add_applications(
    {"/app": Path(__file__).parent / "app.py"},
    app=app,
    title="Wind Turbines",
    liveness=True,
    basic_auth=os.environ.get("PANEL_BASIC_AUTH"),
    cookie_secret=os.environ.get("PANEL_COOKIE_SECRET"),
)
