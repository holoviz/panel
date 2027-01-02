import app
import pandas as pd
import pytest

from panel.tests.util import async_wait_until

TURBINES = pd.DataFrame({
    "t_state": ["TX", "TX", "IA"],
    "t_manu": ["Vestas", "GE Wind", "Vestas"],
    "p_year": [2001, 1999, 2010],
    "t_cap": [2000, 1500, 3000],
})


@pytest.fixture(autouse=True)
def turbines(monkeypatch):
    monkeypatch.setattr(app, "load_turbines", lambda: TURBINES)


def test_find_query_keeps_earlier_context():
    messages = [
        {"role": "user", "content": "How many turbines are in TX?"},
        {"role": "assistant", "content": "The dataset lists 2 turbines in TX."},
        {"role": "user", "content": "How many of those are Vestas?"},
    ]
    assert app.find_query(messages, TURBINES) == {"manufacturer": "Vestas", "state": "TX"}


def test_lookup_turbines():
    facts = app.lookup_turbines(TURBINES, state="TX")
    assert facts["subject"] == "turbines in TX"
    assert facts["turbines"] == 2
    assert facts["first_year"] == 1999
    assert facts["top_manufacturers"] == {"Vestas": 1, "GE Wind": 1}


async def test_respond_streams_answer_with_lookup():
    chat = app.pn.ui.ChatInterface(callback=app.respond)
    chat.send("How many turbines are in IA?")
    await async_wait_until(lambda: "mentioned before." in str(chat.objects[-1].object), timeout=10000)
    assert [message.user for message in chat.objects] == ["User", "Lookup", "Assistant"]
    assert chat.objects[1].object.status == "success"
    assert chat.objects[2].object.startswith("The dataset lists **1 turbines in IA**")


async def test_respond_reports_model_errors():
    chat = app.pn.ui.ChatInterface(callback=app.respond)
    chat.send("Is there an outage?")
    await async_wait_until(lambda: len(chat.objects) == 2 and "try again" in str(chat.objects[-1].object))
    assert chat.objects[-1].user == "Assistant"
