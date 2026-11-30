"""Write an immutable release manifest: what exactly shipped, and how it scored.

    python -m sim.release --report runs/<id>/report.json

Copies Sierra's "immutable agent release" idea at small scale: model versions, a hash of
the prompts, a hash of the policy docs and tools, and the eval numbers, in one file.
"""
import argparse
import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

from shopguard import config
from shopguard.mcp_server import VERSION


def sha(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def git_sha() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=config.ROOT, text=True).strip()
    except Exception:
        return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", help="eval report.json to attach")
    a = p.parse_args()
    pkg = config.ROOT / "shopguard"
    manifest = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "models": {"agent": config.AGENT_MODEL, "reasoning": config.AGENT_REASONING, "guard": config.GUARD_MODEL, "embed": config.EMBED_MODEL},
        "prompt_sha": sha([pkg / "prompts.py"]),
        "policy_sha": sha(list(config.POLICY_DIR.glob("*.md"))),
        "tools_sha": sha([pkg / "actions.py", pkg / "rules.py", pkg / "mcp_server.py"]),
        "mcp_server_version": VERSION,
    }
    if a.report:
        rep = json.loads(Path(a.report).read_text())
        manifest["eval"] = {"run_id": rep.get("meta", {}).get("run_id"), **rep["summary"]}
    release_id = f"{manifest['created'][:10]}-{manifest['prompt_sha'][:6]}-{manifest['tools_sha'][:6]}"
    manifest["release_id"] = release_id
    out = config.RELEASE_DIR / f"manifest-{release_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise SystemExit(f"{out} already exists. Releases are immutable: change something or wait a day.")
    out.write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
