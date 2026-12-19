# Async and Concurrency

Sooner or later an app has to do something slow: query a database, call a web service, run a model. How you write that callback decides who has to wait for it. Get it wrong and the button you clicked freezes your page, or worse, every page served by the same process.

In this tutorial we will build a small wind turbine app that makes the difference visible. A heartbeat on the page tells us when the server stops responding, and three buttons run the same slow summary in three different ways. Along the way we will use `async` callbacks, threads, `pn.state.execute`, `pn.bind` and `param.depends` with async functions, async generators for progressive results, loading indicators, task cancellation, periodic callbacks and scheduled tasks.

---

## Key Objectives

- Measure how responsive a session is with a periodic heartbeat.
- See which sessions a blocking callback freezes, and how `async def` and threads avoid it.
- Show loading state while work runs and report progress from a thread.
- Use async functions with `pn.bind` and `param.depends`, and stream progressive results from async generators.
- Cancel work that is no longer needed and schedule work that is shared by all users.

---

## Implementation

The app consists of three files in one folder: `turbine_data.py` holds the data access, `app.py` is the app itself and `schedule.py` is a setup script for the server.

### 1. Put the Slow Work in Its Own Module

`turbine_data.py` loads the turbine dataset and contains `summarize_state`, which stands in for any slow, blocking piece of work. It takes two seconds and can report its progress through an optional callback.

```python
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
```

`refresh_turbines` clears the cache and downloads the data again. We will schedule it in step 8, which is why it lives in a module rather than in `app.py`.

### 2. Measure Responsiveness with a Heartbeat

Before we make anything faster, we need a way to see when something is slow. `pn.state.add_periodic_callback` runs a function every `period` milliseconds for as long as the session is open. If the session is busy, the next tick has to wait, so the time between ticks tells us how long the session was unresponsive.

```python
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
```

`add_periodic_callback` returns a `PeriodicCallback` object with `start()` and `stop()` methods, and it also accepts `count` and `timeout` arguments if the callback should end by itself. The callback is tied to the session, so it stops when the user closes the page.

### 3. Run a Slow Callback in Three Ways

Now for the actual experiment. All three callbacks below compute the same summary for the selected state.

```python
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
```

To see the effect, open the app in two browser tabs, click a button in the first tab and watch the longest stall reported by the heartbeat in both tabs. This is what we measured:

| Button | Stall in the tab you clicked | Stall in the other tab |
|---|---|---|
| Sync | 2.0 s | 0.0 s |
| Async, but blocking | 2.0 s | 2.0 s |
| Async with a thread | 0.0 s | 0.0 s |

**Sync.** The server runs a regular callback on a worker thread while it holds the lock on your session. Other sessions carry on, but your own session can't process anything else until the callback returns: the heartbeat stalls, and further clicks queue up behind it.

**Async, but blocking.** An `async def` callback runs on the server's event loop, the single thread that handles all sessions in the process. That is what makes async efficient, but only if the callback gives control back with `await` while it waits. `summarize_async_blocking` never awaits anything, so it holds the event loop for two seconds and every user of the app freezes. Calling blocking code, such as `time.sleep`, `requests.get` or a slow database driver, inside `async def` is the most common concurrency bug in Panel apps.

**Async with a thread.** `await asyncio.to_thread(...)` runs the blocking function on a worker thread and suspends the callback until the result is ready. While it waits, the event loop and your session are free, so the heartbeat keeps ticking everywhere. When the result arrives, the callback resumes and updates the summary. If the library you call offers an async API, for example `httpx.AsyncClient` or an async database driver, you can `await` it directly instead.

`summarize_async` also shows two ways of keeping users informed. Setting `loading` on the button disables it and shows a spinner, and the `try`/`finally` makes sure it is reset even if the work fails. The progress bar is updated by `show_progress`, which `summarize_state` calls from the worker thread. `pn.state.execute` hands the update back to the session on the event loop, the safe place to modify a session's components from.

### 4. Bind an Async Function

Async functions work with `pn.bind` just like regular ones. `top_manufacturers` simulates a call to a slow web service with `await asyncio.sleep(1)`, which, unlike `time.sleep`, lets other work run while it waits.

```python
async def top_manufacturers(state):
    # Stands in for a slow call to a web service
    await asyncio.sleep(1)
    df = await asyncio.to_thread(load_turbines)
    counts = df[df.t_state == state].t_manu.value_counts().head(5)
    return pn.ui.DataFrame(counts.rename_axis("Manufacturer").reset_index(name="Turbines"), index=False)


manufacturers = pn.panel(pn.bind(top_manufacturers, state_select), loading_indicator=True)
```

Panel awaits the function whenever the selected state changes. With `loading_indicator=True` the table shows a loading spinner while it waits for the new result. If the user picks another state before the previous call has finished, Panel cancels the outdated call, so a slow, stale answer can never overwrite a newer one.

### 5. Stream Progressive Results from an Async Generator

Some work produces useful intermediate results. A function that `yield`s instead of `return`s lets Panel update the output every time a new value arrives. This works for regular and async generators, and with `pn.bind` as well as `param.depends`. Here we use an async generator method on a `Viewer` that ranks all states by installed capacity, one state at a time.

```python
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
```

The same cancellation rule as in step 4 gives us a stop button for free. Switching the scan off changes `running`, Panel calls `_results` again and cancels the generator that is still scanning. The cancellation takes effect at the next `await`, which is one more reason to await while waiting. For tasks you start yourself with `asyncio.create_task`, keep the returned task and call its `cancel()` method.

### 6. Load Data After the Page Renders

The first session has to download the dataset before it can fill the state selector. Rather than making the user stare at a blank page, we render the page immediately with the controls in a loading state and fetch the data once the page is shown.

```python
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
```

`pn.state.onload` runs the callback once the page has loaded in the browser. Any component, including layouts, has a `loading` parameter that overlays a spinner and blocks interaction until we set it back to `False`.

### 7. Serve the Application

```python
pn.ui.Page(
    title="Wind Turbines Without the Wait",
    main=[
        pn.ui.Card(Heartbeat(), title="Session heartbeat", collapsible=False),
        pn.ui.Card(controls, title="Blocking versus async callbacks", collapsible=False),
        pn.ui.Card(manufacturers, title="Top manufacturers (pn.bind)", collapsible=False),
        pn.ui.Card(StateScanner(), title="Progressive results (param.depends)", collapsible=False),
    ],
).servable()
```

### 8. Refresh the Data on a Schedule

Everything so far happens per session. Some work should happen once for the whole server, such as keeping the cached dataset fresh. `pn.state.schedule_task` runs a callback at a fixed `period` (or on a `cron` schedule) independently of any session. Scheduled callbacks must not be defined in the app script, because the script's namespace is cleaned up with each session, so we import `refresh_turbines` from our module and schedule it in a separate setup script, `schedule.py`:

```python
from turbine_data import refresh_turbines

import panel as pn

pn.state.schedule_task("refresh_turbines", refresh_turbines, period="1h")
```

The first run happens right away, so the data is already cached when the first user arrives. Since `refresh_turbines` is an async function that downloads in a thread, the refresh doesn't stall anyone either. A scheduled task can be stopped with `pn.state.cancel_task("refresh_turbines")`.

Serve the app together with the setup script:

```bash
panel serve app.py --setup schedule.py --dev --show
```

---

## Try It Out

Open the app in two browser tabs side by side. Click *Sync* in one tab and watch its heartbeat stall for two seconds while the other tab keeps ticking. Click *Async, but blocking* and both tabs stall. Click *Async with a thread* and neither does, while the progress bar fills up and the button shows that it is busy.

Then change the state a few times in quick succession and see the manufacturer table catch up with the last choice. Finally, switch on the scan, watch the ranking build up and switch it off again halfway.

---

## Threads, Processes and `--num-threads`

By default all async callbacks of a server process share one event loop. Starting the server with a thread pool changes how regular callbacks run:

```bash
panel serve app.py --setup schedule.py --num-threads 4
```

With `--num-threads 4` Panel hands regular callbacks to a pool of four threads. In our measurements the *Sync* button then no longer stalled even its own session (0.1 s instead of 2 s), while *Async, but blocking* still froze both tabs, because it still runs on the event loop. Threads come with a cost: callbacks of the same session may now run at the same time, so be careful when they modify shared state.

Threads help when the slow work waits on something, like the network, a database or `time.sleep`, or when it runs in libraries that release Python's global interpreter lock, such as many NumPy and pandas operations. Pure Python number crunching holds the lock and slows down all threads, so move it to another process instead, either with `--num-procs` to run several server processes or with a `concurrent.futures.ProcessPoolExecutor` for the expensive function.

The heartbeat is a quick way to measure responsiveness. For a closer look, start the server with `--admin` and open the `/admin` page to see per-session timings and logs, or use the profiling tools described in the [profiling guides](../../how_to/profiling/index.md).

---

## Summary

In this tutorial we:

- measured responsiveness with a heartbeat built on `pn.state.add_periodic_callback`,
- saw that a blocking callback freezes its own session, and blocking code inside `async def` freezes everyone,
- moved blocking work to a thread with `asyncio.to_thread` and reported progress back with `pn.state.execute`,
- showed loading state with `loading` and `loading_indicator=True`,
- used async functions with `pn.bind` and `param.depends`, and streamed progressive results from an async generator,
- relied on Panel cancelling outdated async calls, and stopped a running scan,
- deferred work with `pn.state.onload` and refreshed shared data with `pn.state.schedule_task`.

---

## References

- [Use Asynchronous Callbacks](../../how_to/callbacks/async.md)
- [Periodically Run Callbacks](../../how_to/callbacks/periodic.md)
- [Schedule Global Tasks](../../how_to/callbacks/schedule.md)
- [Defer Long Running Tasks to Improve the User Experience](../../how_to/callbacks/load.md)
- [Concurrency how-to guides](../../how_to/concurrency/index.md)
- [Build a Streaming LLM Chat App](build_llm_chat.md), which applies the same ideas to a chat

---

## Full Code

`turbine_data.py`

```{literalinclude} ../../../examples/tutorials/intermediate/async_concurrency/turbine_data.py
:language: python
```

`app.py`

```{literalinclude} ../../../examples/tutorials/intermediate/async_concurrency/app.py
:language: python
```

`schedule.py`

```{literalinclude} ../../../examples/tutorials/intermediate/async_concurrency/schedule.py
:language: python
```
