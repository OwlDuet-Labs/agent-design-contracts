"""Simple Python fixture library for Universal Library Loader tests.

Carries ADC-IMPLEMENTS markers and public functions/classes so the ULL
Python bridge (introspection) and marker scanner have something to find.

ADC-IMPLEMENTS: <fixture-lib-01>
"""


# ADC-IMPLEMENTS: <fixture-lib-create-task>
def create_task(title: str, description: str) -> dict:
    """Create a new task."""
    return {"id": "task-123", "title": title, "description": description}


# ADC-IMPLEMENTS: <fixture-lib-list-tasks>
def list_tasks() -> list:
    """List all tasks."""
    return [{"id": "task-1"}, {"id": "task-2"}]


# ADC-IMPLEMENTS: <fixture-lib-complete-task>
def complete_task(task_id: str) -> dict:
    """Mark a task as completed."""
    return {"id": task_id, "completed": True}


class TaskStore:
    """A public class the bridge should surface as a symbol."""


__all__ = ["create_task", "list_tasks", "complete_task", "TaskStore"]
