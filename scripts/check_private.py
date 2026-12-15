#!/usr/bin/env python3
"""Block personal data and secrets from getting into the repo (pre-commit hook and a full scan).

    python scripts/check_private.py            the files staged for commit (the pre-commit hook)
    python scripts/check_private.py --all      every tracked file
    python scripts/check_private.py PATH...    those files or folders

What counts as private comes from the owner's home folder, never from the repo (the list itself is private):
  - ~/Library/Application Support/Samantha/private-words.txt: one word or phrase per line (names, companies,
    phone numbers, account ids...); lines starting with # are comments
  - profile.yaml there: the owner's name, work areas, their aliases and the mail label
  - routing.md there: every email address in it
Plus common secret patterns (API keys, tokens, private keys). gitleaks runs too when it's installed.
Install as a hook:  ln -sf ../../scripts/check_private.py .git/hooks/pre-commit
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "AWS key": r"\bAKIA[0-9A-Z]{16}\b",
    "GitHub token": r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "OpenAI/Anthropic key": r"\bsk-(ant-)?[A-Za-z0-9_-]{20,}",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{35}\b",
    "Stripe key": r"\b(sk|rk)_live_[0-9A-Za-z]{20,}",
    "password in code": r"(?i)\b(password|passwd|secret|api_key|apikey|token)\s*[:=]\s*['\"][^'\"\s{}<>]{8,}['\"]",
}
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".wav", ".aiff", ".mp3", ".npz", ".onnx", ".icns", ".ico", ".pdf"}


def home() -> Path:
    env = os.environ.get("SAMANTHA_HOME")
    return Path(env).expanduser() if env else Path.home() / "Library/Application Support/Samantha"


def private_terms() -> list[str]:
    h = home()
    terms: list[str] = []
    try:
        for line in (h / "private-words.txt").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                terms.append(line)
    except OSError:
        pass
    try:
        import yaml

        prof = yaml.safe_load((h / "profile.yaml").read_text(encoding="utf-8")) or {}
        if prof.get("name"):
            terms.append(str(prof["name"]))
        for name, p in (prof.get("projects") or {}).items():
            terms.append(str(name))
            terms += [str(a) for a in ((p or {}).get("aliases") or [])]
        if (prof.get("mail") or {}).get("label"):
            terms.append(str(prof["mail"]["label"]))
    except Exception:  # noqa: BLE001
        pass
    try:
        terms += re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", (h / "agent" / "routing.md").read_text(encoding="utf-8"))
    except OSError:
        pass
    return sorted({t for t in terms if len(t) >= 3}, key=str.lower)


def word_rx(term: str) -> re.Pattern:
    # whole words, but code names count too (an_owner_name_tool): only letters next to it end a match
    return re.compile(r"(?<![A-Za-zÀ-ÿ])" + re.escape(term) + r"(?![A-Za-zÀ-ÿ])", re.I)


def files(args: list[str]) -> list[Path]:
    if not args:
        out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd=ROOT,
                             capture_output=True, text=True).stdout.split("\n")
        return [ROOT / f for f in out if f]
    if args == ["--all"]:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
        return [ROOT / f for f in out if f]
    found: list[Path] = []
    for a in args:
        p = Path(a)
        found += [q for q in p.rglob("*") if q.is_file() and ".git" not in q.parts] if p.is_dir() else [p]
    return found


def scan(paths: list[Path], terms: list[str]) -> list[str]:
    rx_terms = [(t, word_rx(t)) for t in terms]
    rx_secrets = [(k, re.compile(v)) for k, v in SECRETS.items()]
    hits = []
    for p in paths:
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = p.relative_to(ROOT) if p.is_relative_to(ROOT) else p
        hits += [f"{rel}: private name in the path ({t})" for t, rx in rx_terms if rx.search(str(rel))]
        for n, line in enumerate(text.splitlines(), 1):
            for t, rx in rx_terms:
                if rx.search(line):
                    hits.append(f"{rel}:{n}: private word ({t})")
            for k, rx in rx_secrets:
                if rx.search(line):
                    hits.append(f"{rel}:{n}: looks like a {k}")
    return hits


def main(argv: list[str]) -> int:
    terms = private_terms()
    hits = scan(files(argv), terms)
    if shutil.which("gitleaks"):
        mode = ["protect", "--staged"] if not argv else ["detect", "--no-git", "--source", str(ROOT)]
        r = subprocess.run(["gitleaks", *mode, "--no-banner", "--redact"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode:
            hits.append("gitleaks found something:\n" + (r.stdout + r.stderr).strip()[-2000:])
    if hits:
        print("Personal data or secrets found (nothing was committed):", file=sys.stderr)
        for h in hits[:200]:
            print("  " + h, file=sys.stderr)
        return 1
    if not terms:
        print("check_private: no private-words.txt or profile.yaml found; only secret patterns were checked.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
