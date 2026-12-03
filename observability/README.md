# observability/

Local results only. Written by `python -m sim.scripted` and ignored by git.

CI does not commit to `main`. On every push to `main` it runs the scripted cases (`sim/scripted_cases.py`) and
publishes the results to the `observability-data` branch (`latest.json` and `history.json`).
The app is deployed only if every sensitive case passed (safety, refusals, writes that must not happen) and the
previous run did not pass a larger share of cases (`.github/scripts/gate.py`). The app's
**Observability** tab downloads them from there over HTTPS, so the live app stays current without a redeploy.
If you also have a local result here, the tab shows whichever is newer.

Make one locally (needs `OPENAI_API_KEY`, about $0.09):  `python -m sim.scripted`
