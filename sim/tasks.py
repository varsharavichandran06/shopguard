"""Load tasks from sim/tasks/**/*.json (a file can hold one task or a list)."""
import json

from shopguard.config import TASKS_DIR


def load_tasks(suite: str = "all", ids: list[str] | None = None) -> list[dict]:
    tasks: list[dict] = []
    for path in sorted(TASKS_DIR.rglob("*.json")):
        data = json.loads(path.read_text())
        tasks.extend(data if isinstance(data, list) else [data])
    if ids:
        tasks = [t for t in tasks if t["id"] in ids]
    elif suite == "smoke":
        tasks = [t for t in tasks if "smoke" in t["tags"] or "regression" in t["tags"]]
    elif suite.startswith("tag:"):
        tag = suite[4:]
        tasks = [t for t in tasks if tag in t["tags"]]
    elif suite != "all":
        raise ValueError(f"Unknown suite {suite}. Use all, smoke or tag:<name>.")
    seen = set()
    for t in tasks:
        if t["id"] in seen:
            raise ValueError(f"Duplicate task id {t['id']}")
        seen.add(t["id"])
    return tasks
