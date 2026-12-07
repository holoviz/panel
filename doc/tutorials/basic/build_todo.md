# Build a Todo App

In this section, we will work on building a *Todo App* together so that our wind turbine technicians can keep track of their tasks. As a team, we will collaborate to create an app that provides the following functionality:

- Adding, removing, and clearing all tasks
- Marking a task as solved
- Keeping track of the number of completed tasks
- Disabling or hiding buttons when necessary

:::{note}
When we ask everyone to *run the code* in the sections below, you may either execute the code directly in the Panel docs via the green *run* button, in a cell in a notebook, or in a file `app.py` that is served with `panel serve app.py --dev`.
:::

<iframe src="https://panel-org-build-todo-app.hf.space" frameborder="0" style="width: 100%;height:500px"></iframe>

:::{dropdown} Requirements

```bash
panel
```

:::

:::{dropdown} Code

```{literalinclude} ../../../examples/tutorials/basic/build_todo/app.py
:language: python
```

:::

## Install the Requirements

::::{tab-set}

:::{tab-item} pip
:sync: pip

```bash
pip install panel
```

:::

:::{tab-item} conda
:sync: conda

```bash
conda install -y -c conda-forge panel
```

:::

::::

## Explanation

The app keeps its tasks in a single `tasks` column. Each task is a `Row` created by `create_task`, holding a `Checkbox`, the task text as `Markdown` and a remove `Button` with the `delete` icon. Binding `remove_task` to the remove button with `watch=True` removes that row from `tasks` whenever the button is clicked.

Checking a box changes a widget *inside* a row, which `tasks.param.objects` does not notice. We therefore keep a hidden `state_changed_count` counter and increment it whenever a task is added, removed or checked. The status report is bound to both the counter and `tasks.param.objects`, so `get_state` reruns and recounts the completed tasks on every change.

The buttons react to the state in the same way. The *Add* button is `disabled` while the text input is empty, because its `disabled` parameter is bound to `can_add` and the `value_input` of the `TextInput`, which updates on every keystroke. The *Remove All* button is only `visible` while there are tasks, because `visible` is bound to `has_tasks` and the counter. Finally, the `HSpacer` pushes the *Remove All* button to the right edge of its row.

The order of the `pn.bind(..., watch=True)` calls matters: callbacks run in the order they were bound, so the counter must be updated *after* a task has been added or removed, otherwise `get_state` would count the tasks before the change.

Let's perform the following actions:

- Remove one task
- Remove all tasks
- Add 3 Tasks
- Check 1 of 3 tasks and see the status report update accordingly.

:::{note}
A todo app can be built in many other ways. The main purpose of this example is for all of us to acquire the basic skills needed to develop *stateful*, *dynamically updating* apps like this one.
:::

## Recap

In this section, we have built a *Todo App* with many features. We needed to combine many of the things we have learned so far.
