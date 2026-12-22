# Testing the Todo App

In the previous section, we constructed a Todo app using the `Parameterized` class-based approach. Now, we'll delve into how this approach enables easy testing of your app in Python. Ensuring your app's testability guarantees its extensibility and maintainability over time.

We firmly believe that the simplicity and accessibility of testing Panel components underscore a truly invaluable facet of Panel.

<iframe src="https://panel-org-build-todo-app.hf.space" frameborder="0" style="width: 100%;height:500px"></iframe>

## Running the Tests

First, copy the app code below into a file named `app.py`, and the test code into a file named `test_app.py`.

Notice that `app.py` only creates the page inside an `if pn.state.served:` block. `pn.state.served` is `True` when the file runs under `panel serve`, and `False` when `test_app.py` imports it, so the tests get the classes without building an app they don't use.

:::{dropdown} Code: app.py

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/app.py
:language: python
```

:::

:::{dropdown} Code: test_app.py

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
```

:::

Run the tests with `pytest test_app.py -v`. The output should end like this:

```bash
$ pytest test_app.py -v
...
collected 10 items

test_app.py::test_create_task PASSED                                     [ 10%]
test_app.py::test_can_create_task_list_without_tasks PASSED              [ 20%]
test_app.py::test_can_create_task_list_with_tasks PASSED                 [ 30%]
test_app.py::test_can_add_new_task_to_task_list PASSED                   [ 40%]
test_app.py::test_can_replace_tasks PASSED                               [ 50%]
test_app.py::test_can_remove_tasks PASSED                                [ 60%]
test_app.py::test_create_task_input PASSED                               [ 70%]
test_app.py::test_enter_text_into_task_input PASSED                      [ 80%]
test_app.py::test_can_create_task_list_editor PASSED                     [ 90%]
test_app.py::test_task_list_editor_can_add_and_remove_tasks PASSED       [100%]

============================== 10 passed in 1.61s ==============================
```

## Explanation

### `test_create_task`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_create_task
```

This test ensures that a `Task` instance can be created successfully. It initializes a task with the description "Do this" and marks it as completed. Then, it checks if the task's attributes are correctly set and if the `__panel__()` method returns a valid Panel component.

### `test_can_create_task_list_without_tasks`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_create_task_list_without_tasks
```

This test validates the behavior of creating a `TaskList` instance without any tasks. It checks if the task list initializes with an empty list and if the status attributes are correctly set to reflect no tasks.

### `test_can_create_task_list_with_tasks`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_create_task_list_with_tasks
```

This test ensures that we can create a `TaskList` instance with a predefined list of tasks. It checks if the task list initializes with the provided tasks, calculates the total number of tasks accurately, and sets the status attribute accordingly.

### `test_can_add_new_task_to_task_list`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_add_new_task_to_task_list
```

This test verifies if we can add a new task to the `TaskList` instance successfully. It adds a new task to the task list, checks if the task list reflects the addition, and updates the status attribute accordingly when the task is marked as completed.

### `test_can_replace_tasks`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_replace_tasks
```

This test validates if we can replace the list of tasks in the `TaskList` instance successfully. It replaces the task list with a new list containing a single task, checks if the task list reflects the replacement, and updates the status attribute accordingly when the task is marked as completed.

### `test_can_remove_tasks`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_remove_tasks
```

This test verifies that removing tasks keeps the summary statistics in sync. After removing the completed task, the status must no longer count it, and changing the removed task must not affect the task list anymore. Finally, it removes all tasks and checks that the task list is empty again.

### `test_create_task_input`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_create_task_input
```

This test ensures that we can create a `TaskInput` widget successfully. It checks if the initial value of the widget is `None` and that the *Add* button starts out disabled.

### `test_enter_text_into_task_input`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_enter_text_into_task_input
```

This test verifies the behavior of entering text into the `TaskInput` widget. Because the `TaskInput` exposes its widgets as the `text_input` and `submit_task` attributes, the test can interact with them directly without depending on how they are laid out.

While the user types, the browser updates `value_input` on every keystroke. The parameter is read-only because only the browser is supposed to change it, so the test uses `edit_readonly` to play the browser's part and checks that typing enables the *Add* button. Setting `value` is what happens when the user presses <kbd>Enter</kbd> or clicks *Add* (the text input commits its value when it loses focus). It creates a task whose value matches the entered text, and the test checks that the input field is cleared and the button disabled again afterwards.

### `test_can_create_task_list_editor`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_can_create_task_list_editor
```

This test validates if we can create a `TaskListEditor` successfully. It initializes a task list with predefined tasks and creates a task list editor from it, ensuring that the editor is correctly instantiated and displays a row for each task.

### `test_task_list_editor_can_add_and_remove_tasks`

```{literalinclude} ../../../examples/tutorials/intermediate/build_todo/test_app.py
:language: python
:pyobject: test_task_list_editor_can_add_and_remove_tasks
```

This test simulates a user working with the `TaskListEditor`. It enters a new task by setting the `value` of the text input, just like pressing <kbd>Enter</kbd>, then checks that the task was added to the task list and displayed. Then it clicks the *Remove All* button and checks that all tasks are removed, the column of tasks is empty and the button is hidden.

## Recap

In this tutorial, you have learned how to test Panel apps built using the class-based approach.

We firmly believe that the simplicity and accessibility of testing Panel components underscore a truly invaluable facet of Panel.

## Further Learning

To dive deeper into testing Panel apps, explore the [Testing How-To Guides](../../how_to/test/index.md) and [Panel's own tests](https://github.com/holoviz/panel/tree/main/panel/tests). The tests above exercise the Python side of the app only. To check that the app also renders and responds correctly in a real browser, see [Test UI rendering](../../how_to/test/uitests.md), which shows how to test a Panel app with Pytest and Playwright.
