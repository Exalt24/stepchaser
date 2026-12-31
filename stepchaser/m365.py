"""A small Microsoft Graph client: a stalled partner becomes a row on a SharePoint list and an Outlook mail to the team.

Written from Microsoft's documentation (the client credentials flow, user sendMail, listItem list and create, and the
throttling guide). Standard library only. Rules, each pinned by a test against a local stand-in server:
- The client secret goes only in the token request body. It is never in a URL or an error message.
- The token is reused until shortly before it expires, and fetched again once if Graph answers 401.
- A 429 is waited out for the seconds in Retry-After and tried again, a bounded number of times.
- A row or a mail whose answer is lost (timeout, dropped connection, 5xx) is not repeated. The next run reads the
  list first, so it finds a row that was written.
- One row per stalled partner, and the team is mailed only when that row is new.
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

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
LOGIN_BASE = "https://login.microsoftonline.com"
MAX_WAITS = 3
MAX_WAIT_SECONDS = 60.0
MAX_PAGES = 50


class GraphError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Graph:
    def __init__(self, tenant: str, client_id: str, secret: str, base: str = GRAPH_BASE, login: str = LOGIN_BASE,
                 timeout: float = 15, sleep=time.sleep, now=time.monotonic):
        if not (tenant and client_id and secret):
            raise GraphError("Microsoft Graph needs a tenant id, a client id and a client secret")
        self.tenant, self.client_id, self._secret = tenant, client_id, secret
        self.base, self.login = base.rstrip("/"), login.rstrip("/")
        self.timeout, self.sleep, self.now = timeout, sleep, now
        self._token, self._expires = "", 0.0
        self._lock = threading.Lock()

    def _fetch_token(self) -> str:
        form = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self._secret,
                                       "scope": "https://graph.microsoft.com/.default",
                                       "grant_type": "client_credentials"}).encode()
        req = urllib.request.Request(f"{self.login}/{urllib.parse.quote(self.tenant, safe='')}/oauth2/v2.0/token", data=form,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode())
            self._token, self._expires = data["access_token"], self.now() + float(data.get("expires_in", 3599)) - 60
        except urllib.error.HTTPError as exc:
            raise GraphError(f"the token request was answered {exc.code}", exc.code) from None
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, KeyError, TypeError) as exc:
            raise GraphError(f"no usable token answer: {type(exc).__name__}") from None
        return self._token

    def token(self, fresh: bool = False) -> str:
        with self._lock:
            if fresh or not self._token or self.now() >= self._expires:
                return self._fetch_token()
            return self._token

    def call(self, method: str, url: str, body: dict | None = None):
        """One Graph request. `url` is a path under the base or an absolute nextLink on the same base."""
        if url.startswith("/"):
            url = self.base + url
        elif not url.startswith(self.base + "/"):
            raise GraphError("refusing to send the token to another address")
        data = None if body is None else json.dumps(body).encode()
        waits, renewed = 0, False
        while True:
            headers = {"Authorization": f"Bearer {self.token()}", "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, method=method, data=data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read()
                    return json.loads(raw.decode()) if raw.strip() else None
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and not renewed:
                    renewed = True
                    self.token(fresh=True)
                    continue
                if exc.code == 429 and waits < MAX_WAITS:
                    waits += 1
                    try:
                        seconds = float(exc.headers.get("Retry-After", ""))
                    except ValueError:
                        seconds = float(2 ** waits)
                    self.sleep(min(max(seconds, 0.0), MAX_WAIT_SECONDS))
                    continue
                raise GraphError(f"Graph answered {exc.code} to {method}", exc.code) from None
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
                raise GraphError(f"no usable answer to {method}: {type(exc).__name__}") from None

    # ---- Outlook ------------------------------------------------------------------------------------------------
    def send_mail(self, sender: str, to: str, subject: str, text: str) -> None:
        """Ask Exchange to send one mail. 202 means accepted, not delivered."""
        self.call("POST", f"/users/{urllib.parse.quote(sender, safe='@')}/sendMail", {
            "message": {"subject": subject, "body": {"contentType": "Text", "content": text},
                        "toRecipients": [{"emailAddress": {"address": to}}]},
            "saveToSentItems": True,
        })

    # ---- SharePoint lists ---------------------------------------------------------------------------------------
    def _items_path(self, site_id: str, list_id: str) -> str:
        return f"/sites/{urllib.parse.quote(site_id, safe=',.')}/lists/{urllib.parse.quote(list_id, safe='')}/items"

    def list_items(self, site_id: str, list_id: str) -> list[dict]:
        url, out = self._items_path(site_id, list_id) + "?expand=fields", []
        for _ in range(MAX_PAGES):
            page = self.call("GET", url) or {}
            out.extend(page.get("value") or [])
            url = page.get("@odata.nextLink")
            if not url:
                return out
        raise GraphError("the list has more pages than this client reads")

    def create_item(self, site_id: str, list_id: str, fields: dict) -> dict:
        return self.call("POST", self._items_path(site_id, list_id), {"fields": fields})


class StalledToMicrosoft365:
    """One SharePoint row, and one Outlook mail to the team, for each partner the reminders gave up on."""

    def __init__(self, graph: Graph, site_id: str, list_id: str, sender: str, team: str):
        self.graph, self.site_id, self.list_id, self.sender, self.team = graph, site_id, list_id, sender, team
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, env=os.environ) -> "StalledToMicrosoft365 | None":
        names = ("M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET", "M365_SITE_ID", "M365_LIST_ID", "M365_SENDER")
        tenant, client_id, secret, site_id, list_id, sender = (env.get(k, "") for k in names)
        if not all((tenant, client_id, secret, site_id, list_id, sender)):
            return None
        graph = Graph(tenant, client_id, secret, base=env.get("M365_GRAPH_BASE") or GRAPH_BASE,
                      login=env.get("M365_LOGIN_BASE") or LOGIN_BASE)
        return cls(graph, site_id, list_id, sender, env.get("TEAM_EMAIL") or sender)

    def add(self, chases: list[dict]) -> list[str]:
        """Record every stalled chase. A Microsoft failure is reported, never raised: the reminders must go on."""
        out: list[str] = []
        for chase in chases:
            if chase.get("kind") != "stalled":
                continue
            p = chase["partner"]
            title = f"Stalled onboarding: {p['name']} ({p['email']})"
            missing = "\n".join(f"- {i}" for i in chase["missing"])
            try:
                with self._lock:
                    rows = self.graph.list_items(self.site_id, self.list_id)
                    if any((r.get("fields") or {}).get("Title") == title for r in rows):
                        out.append("already there")
                        continue
                    self.graph.create_item(self.site_id, self.list_id, {"Title": title})
            except GraphError as exc:
                print("microsoft 365 row failed:", exc, flush=True)
                out.append("failed")
                continue
            try:
                self.graph.send_mail(self.sender, self.team, title, "Still missing after the last reminder:\n" + missing)
                out.append("recorded")
            except GraphError as exc:   # the row is on the list, so the team can still see the partner there
                print("microsoft 365 mail failed:", exc, flush=True)
                out.append("row only")
        return out
