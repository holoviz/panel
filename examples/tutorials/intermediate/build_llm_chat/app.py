import asyncio
import re

import pandas as pd

import panel as pn

pn.extension()

TURBINES_URL = "https://assets.holoviz.org/panel/tutorials/turbines.csv.gz"


@pn.cache
def load_turbines():
    return pd.read_csv(TURBINES_URL, usecols=["t_state", "t_manu", "p_year", "t_cap"])


def describe_query(query):
    parts = []
    if query.get("manufacturer"):
        parts.append(f"built by {query['manufacturer']}")
    if query.get("state"):
        parts.append(f"in {query['state']}")
    return "turbines " + " ".join(parts)


def lookup_turbines(df, state=None, manufacturer=None):
    if state:
        df = df[df.t_state == state]
    if manufacturer:
        df = df[df.t_manu == manufacturer]
    return {
        "subject": describe_query({"state": state, "manufacturer": manufacturer}),
        "turbines": len(df),
        "capacity_mw": round(df.t_cap.sum() / 1000),
        "first_year": None if df.p_year.isna().all() else int(df.p_year.min()),
        "top_manufacturers": df.t_manu.value_counts().head(3).to_dict(),
    }


def find_query(messages, df):
    states = set(df.t_state.unique())
    manufacturers = sorted(df.t_manu.dropna().unique(), key=len, reverse=True)
    query = {}
    for message in reversed(messages):
        if message["role"] != "user":
            continue
        text = message["content"]
        if "state" not in query:
            codes = [code for code in re.findall(r"\b[A-Z]{2}\b", text) if code in states]
            if codes:
                query["state"] = codes[0]
        if "manufacturer" not in query:
            for name in manufacturers:
                if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
                    query["manufacturer"] = name
                    break
    return query


def compose_answer(facts):
    if facts["turbines"] == 0:
        return f"I could not find any {facts['subject']} in the dataset."
    top = ", ".join(f"{name} ({count:,})" for name, count in facts["top_manufacturers"].items())
    return (
        f"The dataset lists **{facts['turbines']:,} {facts['subject']}**, "
        f"with a combined capacity of about **{facts['capacity_mw']:,} MW**. "
        f"The oldest of these projects went online in {facts['first_year']}. "
        f"The most common manufacturers are {top}. "
        "Ask a follow-up question and I will keep the state or manufacturer you mentioned before."
    )


async def fake_model(messages, facts):
    question = messages[-1]["content"]
    if "outage" in question.lower():
        raise ConnectionError("the model provider did not respond")
    if facts is None:
        answer = (
            "I can answer questions about the US wind turbine dataset. "
            "Mention a state code such as TX or IA, a manufacturer such as Vestas, or both."
        )
    else:
        answer = compose_answer(facts)
    for token in re.split(r"(\s+)", answer):
        await asyncio.sleep(0.05)
        yield token


async def respond(contents, user, instance):
    messages = instance.serialize(exclude_users=["help", "lookup"], prefix_with_viewable_label=False)
    df = await asyncio.to_thread(load_turbines)
    query = find_query(messages, df)
    facts = None
    if query:
        step = pn.ui.ChatStep(title=f"Looking up {describe_query(query)}")
        instance.send(step, user="Lookup", avatar="🔎", respond=False)
        with step:
            facts = lookup_turbines(df, **query)
            step.stream(f"`lookup_turbines({query})` returned `{facts}`")
            step.success_title = f"Found {facts['turbines']:,} {facts['subject']}"

    reply = ""
    try:
        async for token in fake_model(messages, facts):
            reply += token
            yield reply
    except ConnectionError as error:
        yield f"Sorry, I could not answer that because {error}. Please try again in a moment."


chat = pn.ui.ChatInterface(
    callback=respond,
    help_text=(
        "Ask me about US wind turbines, for example *How many turbines are in TX?* "
        "and then *How many of those are Vestas?*"
    ),
)

pn.ui.Page(title="Wind Turbine Chat", main=[chat]).servable()
