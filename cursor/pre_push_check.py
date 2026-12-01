"""Git pre-push hook that runs the Cursor review gate on what is about to be pushed.

Install it by putting this in .git/hooks/pre-push (git feeds the refs on stdin):

    #!/bin/sh
    exec python cursor/pre_push_check.py "$@"

For each branch being pushed the range is the remote's current tip to the local tip, or the merge base with origin/main for a
new branch. Any range the gate does not pass blocks the push. A deleted branch has nothing to review. Options the gate
understands (--agent, --model, --timeout, --ledger and the others) are passed through.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cursor import review_gate  # noqa: E402

ZERO = "0" * 40


def main(argv: list[str] | None = None, stdin=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # git calls the hook with the remote name and url first; keep only option flags and their values
    extra, i = [], 0
    while i < len(argv):
        if argv[i].startswith("--"):
            extra.append(argv[i])
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                extra.append(argv[i + 1])
                i += 1
        i += 1
    repo = ROOT
    if "--repo" in extra:
        repo = Path(extra[extra.index("--repo") + 1])
    lines = [ln for ln in (stdin or sys.stdin).read().splitlines() if ln.strip()]
    worst = review_gate.EXIT_PASS
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            print(f"cursor pre-push: BLOCKED, cannot read the ref line {line!r}", file=sys.stderr)
            return review_gate.EXIT_ERROR
        _local_ref, local_sha, _remote_ref, remote_sha = parts
        if local_sha == ZERO:
            continue
        if remote_sha == ZERO:
            base = subprocess.run(["git", "-C", str(repo), "merge-base", local_sha, "origin/main"], capture_output=True, text=True)
            if base.returncode != 0 or not base.stdout.strip():
                print("cursor pre-push: BLOCKED, no merge base with origin/main for a new branch", file=sys.stderr)
                return review_gate.EXIT_ERROR
            remote_sha = base.stdout.strip()
        code = review_gate.main(["--range", f"{remote_sha}..{local_sha}", *extra])
        worst = max(worst, code)
    return worst


if __name__ == "__main__":
    sys.exit(main())
