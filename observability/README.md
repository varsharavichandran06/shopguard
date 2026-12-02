# observability/

Written by CI on every push. Do not edit by hand.

- `latest.json`: the result of the last run of the scripted cases (`sim/scripted_cases.py`): every case, its rules, the expected vs actual tool calls, and the transcript. The app's **Observability** tab shows this file.
- `history.json`: one line per recent run (commit, pass count, cost) for the "Recent builds" table.

Make one locally with `python -m sim.scripted` 