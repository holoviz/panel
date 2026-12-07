"""Test of the Todo App components"""
from app import (
    Task, TaskInput, TaskList, TaskListEditor,
)

from panel.util import edit_readonly


def test_create_task():
    """We can create a Task"""
    task = Task(value="Do this", completed=True)
    assert task.value == "Do this"
    assert task.completed
    assert task.__panel__()


def test_can_create_task_list_without_tasks():
    """We can create a Task list without Tasks"""
    task_list = TaskList()
    assert task_list.value == []
    assert not task_list.has_tasks
    assert task_list.total_tasks == 0
    assert task_list.status == "0 of 0 tasks completed"


def test_can_create_task_list_with_tasks():
    """We can create a Task list with Tasks"""
    tasks = [
        Task(value="Inspect the blades", completed=True),
        Task(value="Inspect the nacelle"),
        Task(value="Tighten the bolts"),
    ]

    task_list = TaskList(value=tasks)
    assert task_list.value == tasks
    assert task_list.has_tasks
    assert task_list.total_tasks == 3
    assert task_list.status == "1 of 3 tasks completed"


def test_can_add_new_task_to_task_list():
    """We can add a new task to the task list"""
    task_list = TaskList()
    task = Task(value="Inspect the nacelle")

    task_list.add_task(task)

    assert task_list.value == [task]
    assert task_list.has_tasks
    assert task_list.total_tasks == 1
    assert task_list.status == "0 of 1 tasks completed"

    task.completed = True
    assert task_list.status == "1 of 1 tasks completed"


def test_can_replace_tasks():
    """We can replace the list of tasks"""
    task_list = TaskList()
    task = Task(value="Inspect the nacelle")

    task_list.value = [task]

    assert task_list.value == [task]
    assert task_list.has_tasks
    assert task_list.total_tasks == 1
    assert task_list.status == "0 of 1 tasks completed"

    task.completed = True
    assert task_list.status == "1 of 1 tasks completed"


def test_can_remove_tasks():
    """We can remove a single task or all tasks from the task list"""
    completed_task = Task(value="Inspect the blades", completed=True)
    task = Task(value="Inspect the nacelle")
    task_list = TaskList(value=[completed_task, task])

    task_list.remove_task(completed_task)

    assert task_list.value == [task]
    assert task_list.status == "0 of 1 tasks completed"

    completed_task.completed = False
    assert task_list.status == "0 of 1 tasks completed"

    task_list.remove_all_tasks()

    assert task_list.value == []
    assert not task_list.has_tasks
    assert task_list.status == "0 of 0 tasks completed"


def test_create_task_input():
    """We can create a TaskInput widget"""
    task_input = TaskInput()
    assert not task_input.value
    assert task_input.submit_task.disabled


def test_enter_text_into_task_input():
    """When we enter text into a TaskInput a Task is created"""
    task_input = TaskInput()

    with edit_readonly(task_input.text_input):
        task_input.text_input.value_input = "some value"
    assert not task_input.submit_task.disabled

    task_input.text_input.value = "some value"
    assert task_input.value
    assert task_input.value.value == "some value"
    assert task_input.text_input.value == ""
    assert task_input.text_input.value_input == ""
    assert task_input.submit_task.disabled


def test_can_create_task_list_editor():
    """We can create a TaskListEditor"""
    tasks = [
        Task(value="Inspect the blades", completed=True),
        Task(value="Inspect the nacelle"),
        Task(value="Tighten the bolts"),
    ]

    task_list = TaskList(value=tasks)
    task_list_editor = TaskListEditor(value=task_list)
    assert task_list_editor.__panel__()
    assert len(task_list_editor.task_column) == 3


def test_task_list_editor_can_add_and_remove_tasks():
    """We can add and remove tasks using the TaskListEditor"""
    task_list = TaskList(value=[Task(value="Inspect the blades", completed=True)])
    task_list_editor = TaskListEditor(value=task_list)

    task_list_editor.task_input.text_input.value = "Tighten the bolts"

    assert [task.value for task in task_list.value] == ["Inspect the blades", "Tighten the bolts"]
    assert len(task_list_editor.task_column) == 2
    assert task_list.status == "1 of 2 tasks completed"

    task_list_editor.clear_button.clicks += 1

    assert task_list.value == []
    assert len(task_list_editor.task_column) == 0
    assert not task_list_editor.clear_button.visible
    assert task_list.status == "0 of 0 tasks completed"
