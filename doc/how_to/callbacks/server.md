# Modify Bokeh Models

This guide addresses how to safely modify Bokeh models to avoid running into issues with the Bokeh `Document` lock.

---

The Bokeh server that Panel builds on is designed to be thread safe which requires a set of locks to avoid multiple threads modifying the Bokeh models simultaneously.  Panel being a high-level wrapper around Bokeh handles this locking for you. However, when you update Bokeh components directly you may need to schedule a callback to get around Bokeh's document lock to avoid errors like this:

```
RuntimeError: _pending_writes should be non-None when we have a document lock, and we should have the lock when the document changes
```

The example below launches an application on a thread using `pn.serve`. Inside `app`, `pn.state.execute` schedules the update to the plot’s `y_range` on the next tick of the current session, with the document lock held.

```python
import panel as pn

from bokeh.plotting import figure

def app():
    p = figure()
    p.line([1, 2, 3], [1, 2, 3])
    pn.state.execute(lambda: p.y_range.update(start=0, end=4), schedule=True)
    return p

pn.serve(app, threaded=True)
```

## Related Resources
