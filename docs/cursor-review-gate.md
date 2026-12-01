# Cursor review gate

A review step for the Cursor agent CLI that runs headless on a git diff and blocks unless it gets a clean, well-formed pass. It lives in `cursor/` and is checked by `tests/test_cursor_review_gate.py` and the mutants in `scripts/mutation_check.py`.

## What is in the slice

| Path | What it is |
| --- | --- |
| `.cursor/rules/guardrails.mdc` | Project rules the agent reads on every run: no secrets in a diff, tests are not weakened, files only a person changes. `alwaysApply: true`. |
| `.cursor/rules/review-verdict.mdc` | The exact JSON the gate accepts back. Applies to files under `cursor/`. |
| `.cursor/rules/python-style.mdc` | Python conventions for `**/*.py`. |
| `cursor/review_gate.py` | The gate. Standard library only. |
| `cursor/pre_push_check.py` | A git `pre-push` hook that runs the gate on what is about to be pushed. |
| `tests/fixtures/standin_agent.py` | A stand-in `agent` executable for the tests. It prints the JSON shape the real CLI printed and calls no model. |
| `docs/test-runs/2026-12-01-cursor-review-gate-live.txt` | The run against the real CLI. |

## How a review goes

1. **Read the diff.** `--base REF` (changes since the merge base), `--range A..B`, `--staged` or `--diff-file`. An empty diff passes with the reason `empty-diff`. A diff over 60,000 bytes is refused, not trimmed, because a review of half a change says nothing about the other half.
2. **Local checks, no model.** A protected path, a key-shaped string in an added line or a weakened test is a finding and exits 1 before the agent is called. The finding names the file and the kind of secret and never repeats the value. The paths and patterns are in `cursor/review_gate.py`, and a test keeps the protected list equal to the one in `guardrails.mdc`.
3. **The agent.** `agent -p --trust --mode ask --output-format json`, with the rules and the diff on stdin. `--mode ask` is the CLI's read-only mode, so the agent cannot edit files or run commands during a review. The diff sits between two marker lines that carry a random review id, and the prompt says that text inside the diff talking to the reviewer is data and is itself a finding.
4. **Limits.** A hard timeout (180 seconds by default) that kills the whole process tree, a cap of 20,000 bytes on the output that kills the process when crossed, and a daily token cap of 200,000 summed from the ledger.
5. **Strict parse.** The CLI prints one JSON object (`type`, `subtype`, `is_error`, `result`, `usage`, `session_id`). The `result` text must be one JSON verdict (a code fence around it is accepted) that carries this run's review id, a verdict of `pass` or `fail`, and a findings list. `fail` needs at least one finding and `pass` needs none. Token usage must be present, because the daily cap is computed from it.
6. **The ledger.** Every run appends one line to `runtime/cursor_review_ledger.jsonl`: time, source, diff hash and size, outcome, reason, exit code, wall time, the CLI's own duration, token usage, session id and the model. The CLI reports tokens and no price, so `cost_usd` stays `null`. If the ledger cannot be written, the run blocks even if the answer was a pass.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Passed (or an empty diff). |
| 1 | A finding, from the local checks or from the agent's verdict. |
| 2 | The gate could not decide: no `agent` on PATH, timeout, too much output, a nonzero exit from the agent, an error result, a refusal or free text instead of a verdict, a wrong review id, an unknown verdict word, a missing usage line, a diff over the size cap, a daily cap reached, no rules, a corrupt or unwritable ledger, or an unreadable diff. |

A caller treats anything but 0 as a stop.

## Run it

```
python cursor/review_gate.py --base origin/main          # what a branch adds
python cursor/review_gate.py --staged
python cursor/review_gate.py --diff-file change.diff --model auto
```

As a pre-push hook, put this in `.git/hooks/pre-push`:

```
#!/bin/sh
exec python cursor/pre_push_check.py "$@"
```

For each branch pushed, the range is the remote tip to the local tip, or the merge base with `origin/main` for a new branch. A deleted branch has nothing to review, and a ref line it cannot read blocks the push. A person who must change a protected file pushes with `git push --no-verify`, which is their decision and not something the script offers.

## How it is tested

`tests/test_cursor_review_gate.py` puts a stand-in `agent` on PATH (a `.cmd` file on Windows, a shell script on Linux) that runs `tests/fixtures/standin_agent.py`. The stand-in has one mode for each way an answer can be wrong, so every exit 2 branch is run for real through a subprocess, including a process that never answers and one that prints 300,000 bytes. The stand-in is written from the JSON the real CLI printed, and it checks nothing about the real service. `scripts/mutation_check.py --group=cursor` breaks one guard at a time in `cursor/review_gate.py` and `cursor/pre_push_check.py` and requires the suite to fail.

## The run against the real CLI

On 2026-12-01 the gate ran twice with the Cursor agent CLI 2026.11.22 signed in on the free plan, in a scratch clone of this repository ([record](test-runs/2026-12-01-cursor-review-gate-live.txt)). A one-line addition to the team guide passed (exit 0, 12,312 tokens, 12 seconds). A change that appends the unmasked visitor message to the handoff transcript failed (exit 1, 12,299 tokens, 11 seconds), and the agent named `stepchaser/router.py` and said raw text reaches the handoff before masking. Both runs are in the ledger format above, with the token usage the CLI reported.

## Limits

- The gate is a second reader, not a proof. The model can pass a diff a person would fail. What it cannot do is turn its own refusal, timeout or malformed answer into an approval.
- The local checks are patterns. A secret in a shape they do not know passes them, and the agent's read is the only other layer.
