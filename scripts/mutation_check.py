"""Break one safeguard at a time in the real source and require the tests to fail.

Each mutant is an exact text replacement in one file. The file is restored byte for byte afterwards, even if the run is
interrupted. A mutant that the tests do not catch is a missing test, and the script exits 1.

  python scripts/mutation_check.py [--group=core|cursor|all]   # writes the records under docs/proof
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ["tests/test_ledger.py", "tests/test_properties.py"]
REM = ["tests/test_reminders.py", "tests/test_properties.py"]
ROUTER = ["tests/test_router.py", "tests/test_mask.py"]
DESK = ["tests/test_desk.py"]
M365 = ["tests/test_m365.py"]

# (name, file, old text, new text, tests that must fail)
MUTANTS = [
    ("ledger: duplicate signup check removed (dedupe)", "stepchaser/ledger.py", "            if row is not None:\n                self._event(\"duplicate-signup\"", "            if False:\n                self._event(\"duplicate-signup\"", LEDGER),
    ("ledger: a repeated checklist item counts again", "stepchaser/ledger.py", "if cur.rowcount == 0:", "if False:", LEDGER),
    ("ledger: finished partners are still chased", "stepchaser/ledger.py", "WHERE completed_at IS NULL AND stalled_at IS NULL", "WHERE stalled_at IS NULL", LEDGER),
    ("ledger: stalled partners are chased again", "stepchaser/ledger.py", "WHERE completed_at IS NULL AND stalled_at IS NULL", "WHERE completed_at IS NULL", LEDGER),
    ("ledger: reminder cap not enforced", "stepchaser/ledger.py", "if row[\"reminder_count\"] >= self.max_reminders:", "if False:", LEDGER),
    ("ledger: reminder interval ignored", "stepchaser/ledger.py", "if last + self.remind_every > now:", "if False:", LEDGER),
    ("ledger: a failed send does not release its claim", "stepchaser/ledger.py", "reminder_count=reminder_count-1", "reminder_count=reminder_count", LEDGER),
    ("ledger: reminder lists every item, not what is missing", "stepchaser/ledger.py", "                missing = self._missing(pid)\n                if row[\"reminder_count\"]", "                missing = list(REQUIRED_ITEMS)\n                if row[\"reminder_count\"]", LEDGER),
    ("reminders: cancelled bookings are reminded", "stepchaser/reminders.py", "WHERE status='active'", "WHERE 1=1", REM),
    ("reminders: sent reminders are not remembered", "stepchaser/reminders.py", "                self._record(b, off, \"sent\", now)", "                pass", REM),
    ("reminders: reminders for a started appointment", "stepchaser/reminders.py", "if start <= now:\n                    continue", "if False:\n                    continue", REM),
    ("reminders: a reminder that passed before booking is sent", "stepchaser/reminders.py", "if moment < created:", "if False:", REM),
    ("reminders: earlier offsets not superseded", "stepchaser/reminders.py", "for off, moment in due[:-1]:", "for off, moment in []:", REM),
    ("reminders: time zone ignored", "stepchaser/reminders.py", "first = naive.replace(tzinfo=zone, fold=0)", "first = naive.replace(tzinfo=timezone.utc, fold=0)", REM),
    ("reminders: reschedule keeps the old start", "stepchaser/reminders.py", "UPDATE bookings SET start_utc=?, version=version+1", "UPDATE bookings SET start_utc=start_utc, version=version+1", REM),
    ("reminders: a second cancel sends a second notice", "stepchaser/reminders.py", "if b[\"status\"] == \"cancelled\":\n                return b  # a second cancel", "if False:\n                return b  # a second cancel", REM),
    ("reminders: a failed send is marked as sent", "stepchaser/reminders.py", "                if not ok:  # the mail server refused it", "                if False:  # the mail server refused it", REM),
    ("router: masking removed", "stepchaser/router.py", "        masked = mask(message)\n        turns =", "        masked = type('M', (), {'text': message, 'kinds': {}, 'sensitive': False})()\n        turns =", ROUTER),
    ("router: the floor before the model removed", "stepchaser/router.py", "floor = self._floor(masked)", "floor = None", ROUTER),
    ("router: grounding guard off", "stepchaser/router.py", "elif not answer or not self._grounded(answer, text):", "elif not answer:", ROUTER),
    ("router: a price or percentage may come from the visitor", "stepchaser/router.py", "(money_or_percent or n not in said)", "(n not in said)", ROUTER),
    ("router: promise guard off", "stepchaser/router.py", "elif PROMISE.search(answer):", "elif False:", ROUTER),
    ("router: confidence threshold ignored", "stepchaser/router.py", "elif confidence < self.threshold:", "elif False:", ROUTER),
    ("router: the model's needs_human ignored", "stepchaser/router.py", "elif needs_human:", "elif False:", ROUTER),
    ("router: handoff is never delivered", "stepchaser/router.py", "                sink.deliver(reply.handoff)", "                pass", ROUTER),
    ("router: unmasked text joins a handoff after it", "stepchaser/router.py", "self.handoff[\"transcript\"].append({\"role\": \"visitor\", \"text\": masked.text})", "self.handoff[\"transcript\"].append({\"role\": \"visitor\", \"text\": message})", ROUTER),
    ("mask: social security pattern removed", "stepchaser/mask.py", "    out = SSN.sub(lambda m: bump(\"SSN\"), out)\n", "", ROUTER),
    ("mask: card check ignores Luhn", "stepchaser/mask.py", "if _luhn(re.sub(r\"\\D\", \"\", m.group(0))) and len", "if True and len", ROUTER),
    ("desk: ledger key check removed", "stepchaser/desk.py", "if self.headers.get(\"X-Desk-Key\") != desk.key:", "if False:", DESK),
    ("m365: an existing row is written again", "stepchaser/m365.py", "if any((r.get(\"fields\") or {}).get(\"Title\") == title for r in rows):", "if False:", M365),
    ("m365: only the first page of the list is read", "stepchaser/m365.py", "url = page.get(\"@odata.nextLink\")", "url = None", M365),
    ("m365: the token follows a link to any address", "stepchaser/m365.py", "elif not url.startswith(self.base + \"/\"):", "elif False:", M365),
    ("m365: a 401 is not retried with a new token", "stepchaser/m365.py", "if exc.code == 401 and not renewed:", "if False:", M365),
    ("m365: the 429 wait has no upper bound", "stepchaser/m365.py", "self.sleep(min(max(seconds, 0.0), MAX_WAIT_SECONDS))", "self.sleep(seconds)", M365),
    ("m365: 429 retries have no limit", "stepchaser/m365.py", "if exc.code == 429 and waits < MAX_WAITS:", "if exc.code == 429 and waits < 100:", M365),
    ("m365: a failed row still mails the team", "stepchaser/m365.py", "                out.append(\"failed\")\n                continue\n", "                out.append(\"failed\")\n", M365),
]

G = "cursor/review_gate.py"
P = "cursor/pre_push_check.py"
# (name, old, new) in cursor/review_gate.py, the rest name their file
CURSOR_MUTANTS = [
    ("cursor gate: protected paths ignored", G, 'if any(is_protected(p) for p in f["paths"]):', "if False:"),
    ("cursor gate: a protected file renamed away is missed", G, 'if any(is_protected(p) for p in f["paths"]):', "if is_protected(path):"),
    ("cursor gate: secret scan off", G, "                if pattern.search(text):", "                if False:"),
    ("cursor gate: private key pattern removed", G, "-----BEGIN [A-Z ]*PRIVATE KEY-----", "-----BEGIN NEVER-----"),
    ("cursor gate: added lines starting with plus signs are skipped", G, 'elif in_hunk and line.startswith("+"):', 'elif in_hunk and line.startswith("+") and not line.startswith("+++"):'),
    ("cursor gate: a skip marker added to a test is allowed", G, 'if any(SKIP_MARKER.search(t) for t in f["added"]):', "if False:"),
    ("cursor gate: assert True added to a test is allowed", G, 'if any(EMPTY_ASSERT.match(t) for t in f["added"]):', "if False:"),
    ("cursor gate: a deleted test file is allowed", G, '            if f["deleted"]:', "            if False:"),
    ("cursor gate: removed asserts are not counted", G, 'if gone > came and not f["deleted"]:', "if False:"),
    ("cursor gate: a failing verdict exits 0", G, 'return Result(EXIT_FINDING, "fail", "agent-verdict", findings, usage, agent_ms, session)', 'return Result(EXIT_PASS, "fail", "agent-verdict", findings, usage, agent_ms, session)'),
    ("cursor gate: a local finding exits 0", G, 'return Result(EXIT_FINDING, "fail", "blocked-before-the-agent", local)', 'return Result(EXIT_PASS, "fail", "blocked-before-the-agent", local)'),
    ("cursor gate: a local finding still calls the agent", G, "    if local:\n", "    if False:\n"),
    ("cursor gate: the agent is not run read-only", G, '["-p", "--trust", "--mode", "ask", "--output-format", "json"]', '["-p", "--trust", "--output-format", "json"]'),
    ("cursor gate: no timeout on the agent", G, "        proc.wait(timeout=timeout)", "        proc.wait()"),
    ("cursor gate: no cap on the agent's output", G, "            if len(out) > max_output:", "            if False:"),
    ("cursor gate: an over-cap run is not reported", G, "    if over.is_set():", "    if False:"),
    ("cursor gate: a nonzero agent exit is accepted", G, '    if proc.returncode != 0:\n        raise GateError("agent-exit-nonzero"', '    if False:\n        raise GateError("agent-exit-nonzero"'),
    ("cursor gate: a failed git diff reads as an empty diff", G, '    if proc.returncode != 0:\n        raise GateError("git-failed"', '    if False:\n        raise GateError("git-failed"'),
    ("cursor gate: a missing agent is not detected", G, "    if exe is None:", "    if False:"),
    ("cursor gate: the result type is not checked", G, 'if not isinstance(outer, dict) or outer.get("type") != "result":', "if not isinstance(outer, dict):"),
    ("cursor gate: is_error is ignored", G, 'outer.get("is_error") is not False or outer.get("subtype") != "success"', 'outer.get("subtype") != "success"'),
    ("cursor gate: the subtype is ignored", G, 'outer.get("is_error") is not False or outer.get("subtype") != "success"', 'outer.get("is_error") is not False'),
    ("cursor gate: an empty answer gets through", G, "if not isinstance(answer, str) or not answer.strip():", "if not isinstance(answer, str):"),
    ("cursor gate: missing token usage is accepted", G, "    if not isinstance(usage, dict) or not all(", "    if False and not all("),
    ("cursor gate: a verdict that is not an object", G, "    if not isinstance(verdict, dict):", "    if False:"),
    ("cursor gate: the review id is not checked", G, 'if verdict.get("review_id") != review_id:', "if False:"),
    ("cursor gate: any verdict word is accepted", G, 'if verdict.get("verdict") not in ("pass", "fail"):', "if False:"),
    ("cursor gate: the findings count is unbounded", G, "if not isinstance(findings, list) or len(findings) > MAX_FINDINGS:", "if not isinstance(findings, list):"),
    ("cursor gate: a finding without rule, file and reason", G, 'if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip() for k in ("rule", "file", "reason")):', "if not isinstance(item, dict):"),
    ("cursor gate: a fail verdict that names nothing", G, 'if verdict["verdict"] == "fail" and not clean:', "if False:"),
    ("cursor gate: a pass verdict that lists findings", G, 'if verdict["verdict"] == "pass" and clean:', "if False:"),
    ("cursor gate: the daily token cap is off", G, "if used >= daily_token_cap:", "if False:"),
    ("cursor gate: the daily token cap is off by one", G, "if used >= daily_token_cap:", "if used > daily_token_cap:"),
    ("cursor gate: yesterday's tokens count today", G, 'if str(row["ts"]).startswith(today)', "if True"),
    ("cursor gate: a corrupt ledger line is skipped", G, 'raise GateError("ledger-corrupt", f"line {n} of {ledger.name} cannot be read") from None', "continue"),
    ("cursor gate: an unwritable ledger does not block", G, "    except OSError as err:\n        result = Result(EXIT_ERROR, \"error\", \"ledger-write-failed\"", "    except ZeroDivisionError as err:\n        result = Result(EXIT_ERROR, \"error\", \"ledger-write-failed\""),
    ("cursor gate: no cap on the diff size", G, '    if len(diff.encode("utf-8")) > max_diff_bytes:', "    if False:"),
    ("cursor gate: the review marker inside a diff is allowed", G, '    if f"DIFF-{review_id}" in diff:', "    if False:"),
    ("cursor gate: no rules is accepted", G, "    if not texts:", "    if False:"),
    ("cursor gate: an empty diff is sent to the agent", G, "    if not diff.strip():", "    if False:"),
    ("cursor gate: the command line always exits 0", G, "    return res.code\n", "    return 0\n"),
    ("cursor gate: an unreadable diff source passes", G, "        return EXIT_ERROR\n    res = review(", "        return EXIT_PASS\n    res = review("),
    ("cursor pre-push: the first failing range wins over a later worse one", P, "        worst = max(worst, code)", "        worst = code"),
    ("cursor pre-push: an unreadable ref line is allowed", P, "        if len(parts) != 4:", "        if False:"),
    ("cursor pre-push: a deleted branch is reviewed", P, "        if local_sha == ZERO:\n            continue", "        if False:\n            continue"),
    ("cursor pre-push: a new branch without a merge base is allowed", P, "            if base.returncode != 0 or not base.stdout.strip():", "            if False:"),
]
CURSOR_TESTS = ["tests/test_cursor_review_gate.py"]
MUTANTS += [(name, rel, old, new, CURSOR_TESTS) for name, rel, old, new in CURSOR_MUTANTS]
CURSOR_NAMES = {name for name, *_ in CURSOR_MUTANTS}



def main() -> int:
    group = sys.argv[1].split("=", 1)[1] if len(sys.argv) > 1 and sys.argv[1].startswith("--group=") else "all"
    if group not in ("all", "core", "cursor"):
        print("usage: mutation_check.py [--group=core|cursor|all]")
        return 2
    records = {"core": [], "cursor": []}
    caught = {"core": 0, "cursor": 0}
    errors = 0
    for name, rel, old, new, tests in MUTANTS:
        part = "cursor" if name in CURSOR_NAMES else "core"
        if group not in ("all", part):
            continue
        path = ROOT / rel
        original = path.read_bytes()
        text = original.decode("utf-8")
        if "\r\n" in text:  # a file written on Windows keeps CRLF, and the snippets above use LF
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        if text.count(old) != 1:
            records[part].append(f"ERROR   {name}: the text to break was found {text.count(old)} times")
            print(records[part][-1], flush=True)
            errors += 1
            continue
        try:
            path.write_bytes(text.replace(old, new).encode("utf-8"))
            res = subprocess.run([sys.executable, "-m", "pytest", *tests, "-x", "-q", "-p", "no:cacheprovider"], cwd=ROOT, capture_output=True, timeout=300)
        finally:
            path.write_bytes(original)
        died = res.returncode != 0
        caught[part] += died
        records[part].append(f"{'caught ' if died else 'MISSED '} {name}")
        print(records[part][-1], flush=True)
    out = ROOT / "docs" / "proof"
    out.mkdir(parents=True, exist_ok=True)
    total = wanted = 0
    for part, fname in (("core", "mutation_check_last_run.txt"), ("cursor", "cursor_mutation_check_last_run.txt")):
        if group in ("all", part):
            n = sum(1 for m in MUTANTS if (m[0] in CURSOR_NAMES) == (part == "cursor"))
            records[part].append(f"{caught[part]} of {n} mutants caught")
            (out / fname).write_text("\n".join(records[part]) + "\n", encoding="utf-8")
            print(f"{part}: {records[part][-1]}")
            total += caught[part]
            wanted += n
    return 0 if total == wanted and not errors else 1

if __name__ == "__main__":
    sys.exit(main())
