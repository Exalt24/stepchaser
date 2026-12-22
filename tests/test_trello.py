"""The Trello client against a local stand-in server that behaves like the documented endpoints."""
import json
import random
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from stepchaser.trello import StalledCards, Trello, TrelloError


class Board:
    def __init__(self):
        self.cards, self.faults, self.seen = [], [], []


@pytest.fixture
def standin():
    board = Board()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _serve(self):
            url = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(url.query))
            board.seen.append((self.command, self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != 'OAuth oauth_consumer_key="k", oauth_token="t"':
                return self._send(401, {"message": "invalid key"})
            fault = board.faults.pop(0) if board.faults else None
            if fault == "429":
                return self._send(429, {"error": "API_TOKEN_LIMIT_EXCEEDED"})
            if fault == "500":
                return self._send(500, {})
            if self.command == "GET" and url.path == "/1/lists/L1/cards":
                return self._send(200, board.cards)
            if self.command == "POST" and url.path == "/1/cards" and q.get("idList") == "L1":
                card = {"id": f"c{len(board.cards) + 1}", "name": q["name"], "desc": q["desc"]}
                board.cards.append(card)
                if fault == "lost":  # written, then the connection drops before the answer
                    self.close_connection = True
                    return
                return self._send(200, card)
            return self._send(404, {})

        do_GET = do_POST = _serve

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    board.base = f"http://127.0.0.1:{srv.server_port}/1"
    yield board
    srv.shutdown()
    srv.server_close()


def client(board, waits=None):
    return Trello("k", "t", base=board.base, timeout=5, sleep=(waits.append if waits is not None else lambda s: None))


def chase(email="ana@example.test", kind="stalled"):
    return {"kind": kind, "partner": {"name": "Ana", "email": email}, "missing": ["Identity check"], "n": 3}


def test_one_card_for_a_stalled_partner_and_none_for_a_reminder(standin):
    cards = StalledCards(client(standin), "L1")
    assert cards.add([chase(), chase("bo@example.test", "reminder")]) == ["created"]
    assert cards.add([chase()]) == ["already there"]
    assert len(standin.cards) == 1 and "- Identity check" in standin.cards[0]["desc"]


def test_the_secrets_travel_in_the_header_only(standin):
    client(standin).cards_in_list("L1")
    assert all("key=" not in path and "token=" not in path for _, path, _ in standin.seen)


def test_a_429_is_waited_out(standin):
    waits = []
    standin.faults = ["429", "429"]
    assert client(standin, waits).cards_in_list("L1") == [] and waits == [2.0, 5.0]


def test_a_429_that_never_clears_stops(standin):
    standin.faults = ["429"] * 10
    with pytest.raises(TrelloError) as err:
        client(standin).cards_in_list("L1")
    assert err.value.status == 429 and len(standin.seen) == 4


@pytest.mark.parametrize("fault", ["lost", "500"])
def test_a_create_that_may_have_landed_is_not_repeated(standin, fault):
    c = client(standin)
    standin.faults = [None, fault]
    with pytest.raises(TrelloError):
        c.ensure_card("L1", "n")
    assert [m for m, _, _ in standin.seen].count("POST") == 1


def test_a_wrong_token_is_reported_without_the_secret(standin, capsys):
    bad = StalledCards(Trello("k", "very-secret", base=standin.base), "L1")
    assert bad.add([chase()]) == ["failed"]
    assert "401" in (out := capsys.readouterr().out) and "very-secret" not in out


def test_settings_off_means_no_cards():
    assert StalledCards.from_env({}) is None
    assert StalledCards.from_env({"TRELLO_API_KEY": "k", "TRELLO_TOKEN": "t"}) is None
    assert StalledCards.from_env({"TRELLO_API_KEY": "k", "TRELLO_TOKEN": "t", "TRELLO_LIST_ID": "L1"}) is not None


@pytest.mark.parametrize("seed", range(40))
def test_random_faults_never_make_a_second_card(standin, seed):
    rng = random.Random(seed)
    cards = StalledCards(client(standin), "L1")
    who = [f"p{i}@example.test" for i in range(3)]
    for _ in range(8):
        standin.faults = [rng.choice([None, None, "429", "500", "lost"]) for _ in range(3)]
        cards.add([chase(rng.choice(who))])
        names = [c["name"] for c in standin.cards]
        assert len(names) == len(set(names))
