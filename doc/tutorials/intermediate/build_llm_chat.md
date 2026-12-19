# Build a Streaming LLM Chat App

In this tutorial we will build a chat app that answers questions about the US wind turbine dataset. Replies stream in token by token, the assistant remembers what you asked before, you can stop a reply halfway, and a failing model produces a friendly message instead of a traceback. Before answering, the app looks up the facts in the dataset with a small tool-like function and shows that lookup as a step in the conversation.

The app runs without an API key. A small local stand-in model produces the streamed replies, so everything below works offline once the dataset is downloaded. At the end we will see how to swap in a real model.

---

## Key Objectives

- Stream a reply from an `async` callback of `pn.ui.ChatInterface`.
- Pass the conversation history to the model, so follow-up questions work.
- Show a tool call as a `ChatStep` and keep it out of the history.
- Stop a reply and turn model errors into a helpful message.
- Swap the stand-in model for a real one.

---

## Implementation

The complete app lives in a single file, `app.py`. We will build it up step by step.

### 1. Import Dependencies and Load the Data

```python
import asyncio
import re

import pandas as pd

import panel as pn

pn.extension()

TURBINES_URL = "https://assets.holoviz.org/panel/tutorials/turbines.csv.gz"


@pn.cache
def load_turbines():
    return pd.read_csv(TURBINES_URL, usecols=["t_state", "t_manu", "p_year", "t_cap"])
```

We only need the state, manufacturer, first year of operation and capacity (in kW) of each turbine. `pn.cache` makes sure the file is downloaded once and then shared by every user of the app.

### 2. Write a Lookup Tool

Language models are good at writing and bad at counting, so we let ordinary Python code compute the numbers and let the model phrase the answer. `lookup_turbines` plays the role of a tool: it filters the dataset by state and manufacturer and returns a small dictionary of facts.

```python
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
```

### 3. Read the Conversation History

To answer *How many of those are Vestas?* the app has to remember which state the previous question was about. `find_query` walks backwards through the user messages and picks up the most recent state code and manufacturer it can find.

```python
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
```

The `messages` are a list of `{"role": ..., "content": ...}` dictionaries, the format that LLM APIs expect. We will get them from the chat in step 5. With a real model you would usually let the model decide when to call the tool and with which arguments. Pattern matching keeps this tutorial deterministic and free to run.

### 4. Stand In for the Model

`fake_model` behaves like a streaming LLM client. It receives the message history and the facts from the lookup and yields the answer a few characters at a time, pausing briefly between tokens the way a remote model would. Asking about an *outage* makes it raise a `ConnectionError`, so we can try out the error handling.

```python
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
```

Because `fake_model` is an async generator with the same shape as a real streaming client, replacing it later only touches one line of the callback.

### 5. Stream the Reply from an Async Callback

The callback is where everything comes together. `ChatInterface` calls it with the latest message `contents`, the `user` who sent it and the chat `instance` itself.

```python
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
```

`instance.serialize()` turns the whole conversation into the list of role and content dictionaries we used above. We exclude the help message and the lookup steps, since they are not part of the dialogue. The chat input wraps what you type in a Markdown pane, and `prefix_with_viewable_label=False` keeps the plain text.

The callback is an `async def`, so while it waits for the model, the server is free to serve other users. Loading the dataset is blocking work, so we hand it to a thread with `asyncio.to_thread`. The first call downloads the file and later calls hit the cache. The [Async and Concurrency](async_concurrency.md) tutorial explains why this matters.

The lookup is shown as a `ChatStep`, sent as its own message from a *Lookup* user. Using the step as a context manager marks it as running while the block executes and as successful when the block finishes, at which point it shows the `success_title`.

Each `yield` replaces the content of the reply message with the text so far, which is what makes the reply stream into the chat. If the model fails, we catch the error and yield a message the user can act on. Errors we don't catch are handled by the `callback_exception` parameter of the chat. Its default, `"summary"`, shows a short error message in the chat, and `"verbose"` shows the full traceback, which is handy during development.

### 6. Serve the Application

```python
chat = pn.ui.ChatInterface(
    callback=respond,
    help_text=(
        "Ask me about US wind turbines, for example *How many turbines are in TX?* "
        "and then *How many of those are Vestas?*"
    ),
)

pn.ui.Page(title="Wind Turbine Chat", main=[chat]).servable()
```

`help_text` shows a first message that explains what to ask. Serve the app with

```bash
panel serve app.py --dev --show
```

---

## Try It Out

Ask *How many turbines are in TX?* and watch the lookup step appear, followed by the streamed answer. Then ask *How many of those are Vestas?*. The new question doesn't mention Texas, but the history does, so the lookup searches for Vestas turbines in TX.

While a reply is streaming, the send button turns into a stop button. Stopping cancels the task running the callback: the stand-in model stops at its next `await`, and the part of the reply that was already streamed stays in the chat. You can do the same from code with `chat.stop()`.

Finally, ask *Is there an outage?* to see the error path, and use the menu next to the input to clear the conversation and start over.

---

## Swap in a Real Model

:::{note}
This step is optional and needs an account with a model provider and an API key.
:::

Any client that can stream tokens with `async for` fits into the callback. Here is a version of the model function that uses the [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) (`pip install anthropic`). The client reads your key from the `ANTHROPIC_API_KEY` environment variable.

```python
from anthropic import AsyncAnthropic

client = AsyncAnthropic()


async def claude_model(messages, facts):
    system = (
        "You answer questions about the US wind turbine dataset. "
        f"Base your answer only on these facts from the lookup tool: {facts}"
    )
    async with client.messages.stream(
        model="claude-sonnet-5-5",
        max_tokens=2048,
        system=system,
        messages=messages,
    ) as stream:
        async for text in stream.text_stream:
            yield text
```

In `respond`, call `claude_model(messages, facts)` instead of `fake_model(messages, facts)` and catch `anthropic.APIError` next to `ConnectionError`, so that rate limits and network problems end up in the friendly error message. The history from `instance.serialize()` already has the shape the API expects. Other providers work the same way, as long as their client offers an async streaming API. If a client only offers a blocking one, run it in a thread as described in the [Async and Concurrency](async_concurrency.md) tutorial.

---

## Summary

We built a streaming chat app that:

- streams replies from an `async` callback by yielding the text so far,
- passes the conversation history from `instance.serialize()` to the model,
- shows a tool-like lookup as a `ChatStep` that stays out of the history,
- lets users stop a reply and shows a friendly message when the model fails,
- runs offline with a stand-in model that can be swapped for a real one.

---

## References

- [`ChatInterface` reference](../../reference/chat/ChatInterface.md)
- [`ChatStep` reference](../../reference/chat/ChatStep.md)
- [Async and Concurrency tutorial](async_concurrency.md)
- [Build a Chat Bot](../basic/build_chatbot.md), the basic tutorial this one builds on
- [Panel Chat Examples](https://holoviz-topics.github.io/panel-chat-examples/) for more providers and frameworks

---

## Full Code

```{literalinclude} ../../../examples/tutorials/intermediate/build_llm_chat/app.py
:language: python
```

The tests in `examples/tutorials/intermediate/build_llm_chat/test_app.py` show how to check the lookup and the callback with `pytest`, using a small in-memory dataset instead of the download.
