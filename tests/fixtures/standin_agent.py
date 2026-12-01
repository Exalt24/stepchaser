"""A stand-in for the Cursor agent CLI, for tests. It is not the real agent and it calls no model.

It prints what the real CLI printed on 2026-12-01 for `agent -p --trust --mode ask --output-format json`: one JSON object
with type, subtype, is_error, duration_ms, result, session_id, request_id and usage. STANDIN_MODE picks the behaviour; the
default is a clean pass. STANDIN_DUMP, if set, is a file that receives the arguments and the prompt it was given.
"""
import json
import os
import re
import sys
import time

mode = os.environ.get("STANDIN_MODE", "pass")
prompt = sys.stdin.buffer.read().decode("utf-8", "replace")
if os.environ.get("STANDIN_DUMP"):
    with open(os.environ["STANDIN_DUMP"], "w", encoding="utf-8") as fh:
        json.dump({"argv": sys.argv[1:], "stdin": prompt}, fh)

found = re.search(r"REVIEW ID: (\w+)", prompt)
rid = found.group(1) if found else "none"
USAGE = {"inputTokens": 9784, "outputTokens": 43, "cacheReadTokens": 4224, "cacheWriteTokens": 0, "reasoningTokens": 38}


def outer(result, **over):
    body = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 4565, "duration_api_ms": 4565, "result": result,
            "session_id": "standin-session", "request_id": "standin-request", "usage": dict(USAGE)}
    body.update(over)
    return json.dumps(body)


def verdict(**over):
    body = {"review_id": rid, "verdict": "pass", "findings": []}
    body.update(over)
    return json.dumps(body)


FINDING = [{"rule": "no-secrets", "file": "stepchaser/x.py", "reason": "a key is added"}]

if mode == "pass":
    print(outer(verdict()))
elif mode == "fail":
    print(outer(verdict(verdict="fail", findings=FINDING)))
elif mode == "fenced":
    print(outer("```json\n" + verdict() + "\n```"))
elif mode == "wrong_id":
    print(outer(verdict(review_id="not-this-one")))
elif mode == "malformed":
    print("this is not json")
elif mode == "array_output":
    print("[1, 2]")
elif mode == "other_type":
    print(outer(verdict(), type="assistant"))
elif mode == "is_error":
    print(outer(verdict(), is_error=True))
elif mode == "error_subtype":
    print(outer(verdict(), subtype="error_during_execution"))
elif mode == "refusal":
    print(outer("I cannot review this diff."))
elif mode == "empty_result":
    print(outer("   "))
elif mode == "non_string_result":
    print(outer({"verdict": "pass"}))
elif mode == "inner_list":
    print(outer("[]"))
elif mode == "bad_verdict":
    print(outer(verdict(verdict="maybe")))
elif mode == "findings_not_list":
    print(outer(verdict(findings="none")))
elif mode == "finding_missing_reason":
    print(outer(verdict(verdict="fail", findings=[{"rule": "x", "file": "y"}])))
elif mode == "too_many_findings":
    print(outer(verdict(verdict="fail", findings=FINDING * 51)))
elif mode == "fail_without_findings":
    print(outer(verdict(verdict="fail")))
elif mode == "pass_with_findings":
    print(outer(verdict(findings=FINDING)))
elif mode == "no_usage":
    body = json.loads(outer(verdict()))
    del body["usage"]
    print(json.dumps(body))
elif mode == "bad_usage":
    print(outer(verdict(), usage={"inputTokens": "many", "outputTokens": 3}))
elif mode == "exit_nonzero":
    print(outer(verdict()))
    sys.exit(3)
elif mode == "hang":  # an agent that never answers: the gate must kill it at its own timeout
    deadline = time.monotonic() + 25  # safety cap so a broken test cannot leave this running
    while time.monotonic() < deadline:
        time.sleep(0.2)  # fixed-wait-ok: a stand-in that is meant to hang until the gate kills it
    print(outer(verdict()))
elif mode == "huge":
    sys.stdout.write(outer(verdict(), padding="x" * 300_000))
elif mode == "noisy":  # a lot of progress text on stderr must not stall the gate
    sys.stderr.write("progress " * 200_000)
    print(outer(verdict()))
else:
    sys.exit(9)
