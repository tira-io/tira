#!/usr/bin/env python3
"""Stands in for Discourse during development: log in as any demo user, without a password, and change their groups.

Implements only what TIRA uses: Discourse Connect, the user lookup of the admin API and the webhook for group changes.
"""

import hashlib
import hmac
import json
import os
from base64 import b64decode, b64encode
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request, urlopen

PORT = 8083
WEBHOOK_URL = "http://127.0.0.1:8080/auth/discourse/webhook"
USERS = {
    "1": {"username": "admin", "name": "Ed Ministraitor", "groups": "admins,tira_reviewer"},
    "2": {"username": "organizer1", "name": "Big Wig", "groups": "tira_org_org_1"},
    "3": {"username": "user1", "name": "John Doe", "groups": ""},
}


def sign(secret_name: str, payload: bytes) -> str:
    return hmac.new(os.environ[secret_name].encode(), payload, hashlib.sha256).hexdigest()


def send_webhook(user_id: str) -> None:
    body = json.dumps({"group_user": {"user_id": int(user_id)}}).encode()
    signature = f"sha256={sign('TIRA_DISCOURSE_WEBHOOK_SECRET', body)}"
    urlopen(Request(WEBHOOK_URL, body, {"X-Discourse-Event-Signature": signature}), timeout=10)


class FakeDiscourse(BaseHTTPRequestHandler):
    def respond(self, status: int, body: str = "", content_type: str = "text/html", **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        user = USERS.get(path.removeprefix("/admin/users/").removesuffix(".json"))
        if path in ("/", "/session/sso_provider"):
            self.respond(200, self.page())
        elif user and self.headers["Api-Key"] == os.environ["DISCOURSE_API_KEY"]:
            groups = [{"name": group} for group in user["groups"].split(",") if group]
            self.respond(
                200, json.dumps({**user, "avatar_template": "/{size}.png", "groups": groups}), "application/json"
            )
        else:
            self.respond(404)

    def page(self) -> str:
        """A form for every user. Logging in is only possible if TIRA has sent the browser here."""
        login = '<button name="action" value="login">Log in</button>' if "sso=" in self.path else ""
        forms = "".join(
            f"""<form method="post"><h2>{escape(user["name"])} ({user["username"]})</h2>
            <input type="hidden" name="id" value="{user_id}">
            <label>Groups <input name="groups" size="50" value="{escape(user["groups"])}"></label>
            <button name="action" value="save">Save groups</button> {login}</form>""" for user_id, user in USERS.items()
        )
        return f"<!DOCTYPE html><title>Fake Discourse</title><h1>Fake Discourse</h1>{forms}"

    def do_POST(self) -> None:
        form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        user = USERS[form["id"]]
        user["groups"] = form.get("groups", "")
        if form["action"] == "save":
            send_webhook(form["id"])
            self.respond(303, Location=self.path)
            return

        query = dict(parse_qsl(urlsplit(self.path).query))
        if not hmac.compare_digest(sign("TIRA_DISCOURSE_CONNECT_SECRET", query["sso"].encode()), query["sig"]):
            self.respond(422, "The login request was signed with a different secret.")
            return
        request = dict(parse_qsl(b64decode(query["sso"]).decode()))
        sso = b64encode(urlencode({**user, "nonce": request["nonce"], "external_id": form["id"]}).encode())
        answer = urlencode({"sso": sso.decode(), "sig": sign("TIRA_DISCOURSE_CONNECT_SECRET", sso)})
        self.respond(303, Location=f"{request['return_sso_url']}?{answer}")


if __name__ == "__main__":
    print(f"The fake Discourse runs on http://127.0.0.1:{PORT}")
    HTTPServer(("", PORT), FakeDiscourse).serve_forever()
