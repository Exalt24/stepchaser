"""A small Trello REST API client, used to put a stalled partner on the team's board as a card.

Written from Atlassian's Trello documentation (the REST API description, the authorization guide and the rate
limit guide). Standard library only. Rules, each pinned by a test against a local stand-in server:
- The key and token travel in the Authorization header, never in the URL, and never appear in an error.
- A 429 is waited out and tried again, a bounded number of times: a refused request wrote nothing.
- A card create whose answer is lost (timeout, dropped connection, 5xx) is not repeated, because Trello may
  already hold the card. The next call reads the list first, so it finds that card instead of adding another.
- One open card per partner per list.
"""
from __future__ import annotations

import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.trello.com/1"
RETRY_WAITS = (2.0, 5.0, 10.0)  # the documented limits are counted over 10 second windows


class TrelloError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Trello:
    def __init__(self, key: str, token: str, base: str = API_BASE, timeout: float = 15, sleep=time.sleep):
        if not key or not token:
            raise TrelloError("Trello needs an API key and a token")
        self._auth = f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'
        self.base, self.timeout, self.sleep = base.rstrip("/"), timeout, sleep
        self._lock = threading.Lock()

    def _call(self, method: str, path: str, params: dict | None = None):
        url = f"{self.base}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
        for wait in (*RETRY_WAITS, None):
            req = urllib.request.Request(url, method=method, data=b"" if method != "GET" else None,
                                         headers={"Authorization": self._auth, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and wait is not None:
                    self.sleep(wait)
                    continue
                raise TrelloError(f"Trello answered {exc.code} to {method} {path}", exc.code) from None
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
                raise TrelloError(f"no usable answer to {method} {path}: {type(exc).__name__}") from None

    def cards_in_list(self, list_id: str) -> list[dict]:
        return self._call("GET", f"/lists/{urllib.parse.quote(list_id, safe='')}/cards")

    def create_card(self, list_id: str, name: str, desc: str = "") -> dict:
        return self._call("POST", "/cards", {"idList": list_id, "name": name, "desc": desc})

    def ensure_card(self, list_id: str, name: str, desc: str = "") -> tuple[dict, bool]:
        """The open card with this name in the list, made if it is not there. Returns (card, created)."""
        with self._lock:
            for card in self.cards_in_list(list_id):
                if card.get("name") == name:
                    return card, False
            return self.create_card(list_id, name, desc), True


class StalledCards:
    """One card for each partner the reminders gave up on."""

    def __init__(self, client: Trello, list_id: str):
        self.client, self.list_id = client, list_id

    @classmethod
    def from_env(cls, env=os.environ) -> "StalledCards | None":
        key, token, list_id = (env.get(k, "") for k in ("TRELLO_API_KEY", "TRELLO_TOKEN", "TRELLO_LIST_ID"))
        if not (key and token and list_id):
            return None
        return cls(Trello(key, token, base=env.get("TRELLO_API_BASE") or API_BASE), list_id)

    def add(self, chases: list[dict]) -> list[str]:
        """Card every stalled chase. A Trello failure is reported, never raised: the reminders must go on."""
        out: list[str] = []
        for chase in chases:
            if chase.get("kind") != "stalled":
                continue
            p = chase["partner"]
            desc = "Still missing after the last reminder:\n" + "\n".join(f"- {i}" for i in chase["missing"])
            try:
                _, created = self.client.ensure_card(self.list_id, f"Stalled onboarding: {p['name']} ({p['email']})", desc)
                out.append("created" if created else "already there")
            except TrelloError as exc:
                print("trello card failed:", exc, flush=True)
                out.append("failed")
        return out
