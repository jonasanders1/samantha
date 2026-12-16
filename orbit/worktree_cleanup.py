"""Archive a Paradev worktree once its work is merged AND live, without asking: a standing rule from the user.

The tool checks everything itself and archives nothing unless all of these hold:
- the worktree has no uncommitted changes, and its HEAD is exactly the head of a MERGED pull request (so no
  commit is left that isn't in the merge);
- the change is live: a successful deployment of the merge commit or a later commit that contains it (repos that
  deploy), or, for repos without deployments, the merge commit's checks all passed.
Only that one workspace is archived (Paradev removes its folder; the branch stays). Each cleanup is logged.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import time

from .remote_workers import _paradev


def _sh(host: str, path: str, *git: str) -> str:
    cmd = ["git", "-C", path, *git]
    if host != "local":
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, " ".join(shlex.quote(x) for x in cmd)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "git failed").strip().splitlines()[-1])
    return r.stdout.strip()


def _gh(*args: str):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=40)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "gh failed").strip().splitlines()[-1])
    return json.loads(r.stdout or "null")


def _repo(url: str) -> str:
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url.strip())
    if not m:
        raise RuntimeError(f"not a GitHub repo ({url})")
    return m.group(1)


def _contains(repo: str, base: str, sha: str) -> bool:
    """True if commit `sha` is part of `base` (a branch or a commit)."""
    cmp = _gh("api", f"repos/{repo}/compare/{sha}...{base}")
    return (cmp or {}).get("status") in ("ahead", "identical")


def is_live(repo: str, merge_sha: str, branch: str) -> tuple[bool, str]:
    """Done = the PR's branch (dev, test, staged, main...) was built and deployed with the change. Every environment
    that deploys from that branch must have a successful deployment containing the merge. Repos that don't deploy
    that branch: the merge's checks must be green."""
    deps = [d for d in _gh("api", f"repos/{repo}/deployments?ref={branch}&per_page=50") or [] if d.get("ref") == branch]
    envs = list(dict.fromkeys(d.get("environment") or "?" for d in deps))
    if not envs:
        runs = (_gh("api", f"repos/{repo}/commits/{merge_sha}/check-runs?per_page=100") or {}).get("check_runs", [])
        bad = [r["name"] for r in runs if r.get("status") != "completed"
               or r.get("conclusion") not in ("success", "skipped", "neutral")]
        if bad:
            return False, "checks not green on the merge: " + ", ".join(bad[:4])
        return True, f"merged into {branch}, which doesn't deploy; checks green"
    missing = []
    for env in envs:
        ok = False
        for d in (d for d in deps if (d.get("environment") or "?") == env):  # newest first
            states = _gh("api", f"repos/{repo}/deployments/{d['id']}/statuses?per_page=1") or []
            if states and states[0].get("state") == "success":
                ok = d["sha"] == merge_sha or _contains(repo, d["sha"], merge_sha)
                break
        if not ok:
            missing.append(env)
    if missing:
        return False, f"merged into {branch}, but not deployed yet to {', '.join(missing)}"
    return True, f"merged into {branch} and deployed to {', '.join(envs)}"


def archive_if_done(workspace: str, host_id: str = "local", host_name: str = "local", dry: bool = False) -> str:
    where = ["--local"] if host_id == "local" else ["--host", host_id]
    ws = _paradev("ws", "get", workspace, *where, timeout=60)
    ws = ws.get("workspace", ws) if isinstance(ws, dict) else {}
    path, branch, name = ws.get("worktreePath"), ws.get("branch"), ws.get("name", workspace)
    if not path or not branch:
        return f"Kept {name}: I can't tell its folder or branch."
    try:
        if _sh(host_name, path, "status", "--porcelain"):
            return f"Kept {name}: it has uncommitted changes."
        head = _sh(host_name, path, "rev-parse", "HEAD")
        repo = _repo(_sh(host_name, path, "remote", "get-url", "origin"))
        prs = _gh("pr", "list", "--repo", repo, "--head", branch, "--state", "merged",
                  "--json", "number,headRefOid,mergeCommit,baseRefName")
        pr = next((p for p in prs or [] if p.get("headRefOid") == head), None)
        if not pr:
            return f"Kept {name}: no merged pull request has its latest commit (something may be unmerged)."
        live, why = is_live(repo, pr["mergeCommit"]["oid"], pr["baseRefName"])
        if not live:
            return f"Kept {name}: PR #{pr['number']} is merged, but {why}."
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        return f"Kept {name}: couldn't verify ({e})."
    if dry:
        return f"Would archive {name}: PR #{pr['number']} merged and live ({why})."
    _paradev("ws", "archive", workspace, *where, timeout=60)
    _log_cleanup({"host": host_name, "workspace": name, "branch": branch, "repo": repo, "pr": pr["number"],
                  "why": why})
    return f"Archived {name}: PR #{pr['number']} is merged into {pr['baseRefName']} and live ({why}). Its branch stays."


def _log_cleanup(entry: dict) -> None:
    from . import profile

    p = profile.home() / "data" / "worktree-cleanups.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}) + "\n")
