"""The Microsoft Graph client against a local stand-in written from Microsoft's documentation."""
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from stepchaser.m365 import Graph, GraphError, StalledToMicrosoft365


class Standin:
    def __init__(self):
        self.rows, self.mails, self.log, self.token_forms = [], [], [], []
        self.faults = []  # (method, path part, status, headers), used once each
        self.tokens = 0
        self.page_size = 100
        self.drop_create_answer = False
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None, headers=None):
                raw = b"" if obj is None else json.dumps(obj).encode()
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _handle(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path
                outer.log.append((self.command, path, self.headers.get("Authorization")))
                if path.endswith("/oauth2/v2.0/token"):
                    outer.tokens += 1
                    outer.token_forms.append({k: v[0] for k, v in parse_qs(body.decode()).items()})
                    return self._send(200, {"token_type": "Bearer", "expires_in": 3599, "access_token": f"tok{outer.tokens}"})
                for i, (method, part, status, headers) in enumerate(outer.faults):
                    if method == self.command and part in path:
                        outer.faults.pop(i)
                        return self._send(status, {"error": {"code": str(status)}}, headers)
                if self.command == "POST" and path.endswith("/sendMail"):
                    outer.mails.append((path, json.loads(body)))
                    return self._send(202)
                if "/lists/" in path and self.command == "GET":
                    skip = int(path.split("skip=")[1]) if "skip=" in path else 0
                    page = {"value": outer.rows[skip:skip + outer.page_size]}
                    if skip + outer.page_size < len(outer.rows):
                        page["@odata.nextLink"] = f"{outer.url}/sites/s1/lists/l1/items?expand=fields&skip={skip + outer.page_size}"
                    return self._send(200, page)
                if "/lists/" in path and self.command == "POST":
                    row = {"id": str(len(outer.rows) + 1), "fields": json.loads(body)["fields"]}
                    outer.rows.append(row)
                    if outer.drop_create_answer:
                        outer.drop_create_answer = False
                        return self._send(503)
                    return self._send(201, row)
                return self._send(404)

            do_GET = do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def standin():
    s = Standin()
    yield s
    s.server.shutdown()
    s.server.server_close()


def graph(s, sleeps=None):
    return Graph("tenant-1", "client-1", "sec ret&=", base=s.url, login=s.url, timeout=5,
                 sleep=(sleeps.append if sleeps is not None else lambda _s: None))


def lane(s):
    return StalledToMicrosoft365(graph(s), "s1", "l1", "desk@example.test", "team@example.test")


def stalled(email="ana@example.test"):
    return {"kind": "stalled", "partner": {"name": "Ana", "email": email}, "missing": ["W-9", "Photo ID"]}


def test_a_stalled_partner_becomes_one_row_and_one_mail(standin):
    assert lane(standin).add([{"kind": "reminder"}, stalled()]) == ["recorded"]
    assert [r["fields"]["Title"] for r in standin.rows] == ["Stalled onboarding: Ana (ana@example.test)"]
    path, sent = standin.mails[0]
    assert path == "/users/desk@example.test/sendMail"
    assert sent["message"]["toRecipients"] == [{"emailAddress": {"address": "team@example.test"}}]
    assert "- W-9" in sent["message"]["body"]["content"] and sent["saveToSentItems"] is True


def test_the_same_partner_again_writes_nothing(standin):
    target = lane(standin)
    target.add([stalled()])
    assert target.add([stalled()]) == ["already there"]
    assert len(standin.rows) == 1 and len(standin.mails) == 1


def test_a_row_on_the_second_page_is_found(standin):
    standin.page_size = 1
    standin.rows = [{"id": "1", "fields": {"Title": "other"}},
                    {"id": "2", "fields": {"Title": "Stalled onboarding: Ana (ana@example.test)"}}]
    assert lane(standin).add([stalled()]) == ["already there"]
    assert standin.mails == []


def test_the_secret_goes_only_in_the_token_form(standin):
    lane(standin).add([stalled()])
    assert standin.token_forms[0] == {"client_id": "client-1", "client_secret": "sec ret&=",
                                      "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}
    assert all("sec" not in path and "sec" not in (auth or "") for _m, path, auth in standin.log)
    assert standin.tokens == 1


def test_a_401_fetches_the_token_once_more(standin):
    standin.faults = [("GET", "/lists/", 401, {})]
    assert lane(standin).add([stalled()]) == ["recorded"]
    assert standin.tokens == 2


def test_two_401s_in_a_row_fail(standin):
    standin.faults = [("GET", "/lists/", 401, {}), ("GET", "/lists/", 401, {})]
    assert lane(standin).add([stalled()]) == ["failed"]
    assert standin.rows == [] and standin.mails == []


def test_a_429_waits_for_retry_after(standin):
    sleeps = []
    standin.faults = [("POST", "/sendMail", 429, {"Retry-After": "7"})]
    graph(standin, sleeps).send_mail("desk@example.test", "team@example.test", "s", "t")
    assert sleeps == [7.0] and len(standin.mails) == 1


def test_endless_429_gives_up_after_a_bounded_number_of_waits(standin):
    sleeps = []
    standin.faults = [("POST", "/sendMail", 429, {"Retry-After": "900"})] * 10
    with pytest.raises(GraphError) as err:
        graph(standin, sleeps).send_mail("desk@example.test", "team@example.test", "s", "t")
    assert err.value.status == 429 and sleeps == [60.0, 60.0, 60.0]


def test_a_lost_create_answer_is_not_repeated(standin):
    target = lane(standin)
    standin.drop_create_answer = True
    assert target.add([stalled()]) == ["failed"]
    assert target.add([stalled()]) == ["already there"]
    assert len(standin.rows) == 1


def test_a_lost_mail_answer_is_not_resent_and_the_row_stays(standin):
    standin.faults = [("POST", "/sendMail", 503, {})]
    assert lane(standin).add([stalled()]) == ["row only"]
    assert sum(1 for m, p, _a in standin.log if p.endswith("/sendMail")) == 1 and len(standin.rows) == 1


@pytest.mark.parametrize("seed", range(25))
def test_random_worlds_never_double_record_or_merge_partners(seed):
    """Partners (some sharing a name), repeats, pages and faults together, over many runs."""
    rng = random.Random(seed)
    s = Standin()
    try:
        s.page_size = rng.choice([1, 2, 100])
        target = lane(s)
        partners = [(rng.choice(["Ana", "Ben"]), f"p{i}@example.test") for i in range(rng.randint(2, 5))]
        seen = set()
        for _step in range(12):
            if rng.random() < 0.4:
                s.faults.append((rng.choice(["GET", "POST"]), rng.choice(["/lists/", "/sendMail"]),
                                 rng.choice([401, 429, 503]), {"Retry-After": "1"}))
            if rng.random() < 0.15:
                s.drop_create_answer = True
            batch = rng.sample(partners, rng.randint(1, len(partners)))
            out = target.add([{"kind": "stalled", "partner": {"name": n, "email": e}, "missing": ["x"]} for n, e in batch])
            assert len(out) == len(batch)
            seen.update(e for _n, e in batch)
            titles = [r["fields"]["Title"] for r in s.rows]
            mailed = [m["message"]["subject"] for _p, m in s.mails]
            assert len(titles) == len(set(titles))
            assert len(mailed) == len(set(mailed)) and set(mailed) <= set(titles)
        s.faults, s.drop_create_answer = [], False
        everyone = [{"kind": "stalled", "partner": {"name": n, "email": e}, "missing": ["x"]} for n, e in partners]
        target.add(everyone)
        assert {r["fields"]["Title"] for r in s.rows} == {f"Stalled onboarding: {n} ({e})" for n, e in partners}
    finally:
        s.server.shutdown()
        s.server.server_close()


def test_the_token_never_follows_a_link_to_another_address(standin):
    with pytest.raises(GraphError):
        graph(standin).call("GET", "http://elsewhere.example.test/items")
    assert standin.log == []


def test_from_env_needs_every_setting():
    env = {"M365_TENANT_ID": "t", "M365_CLIENT_ID": "c", "M365_CLIENT_SECRET": "s", "M365_SITE_ID": "a",
           "M365_LIST_ID": "l", "M365_SENDER": "desk@example.test"}
    assert StalledToMicrosoft365.from_env(env).team == "desk@example.test"
    for name in env:
        assert StalledToMicrosoft365.from_env({**env, name: ""}) is None
