"""One small web server per run, on this computer only: it gives out the pages,
keeps what the pages record, and stands between the brain and the model. With
a scripted model it answers itself; with a real one it passes the calls on to
the Ollama of the user's settings and notes their times."""

from __future__ import annotations

import json
import socketserver
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import httpx

from bench_ui_rules import fill_in

CHECKER = "Evaluate each question independently"  # decide/structured.py
TYPES = {
    "html": "text/html; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
}
class LoopbackHTTPServer(ThreadingHTTPServer):
    """No getfqdn in server_bind: no reverse lookup, so no Local Network
    prompt on macOS (tests/loopback_http.py)."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


# What the scripted model presses away first, by the disturbance that shows it (lab.js).
DISMISS = {
    "cookie_banner": '<button "Only necessary">',
    "cookie_wall": '<button "Only necessary">',
    "popup_ad": '<button "Close offer">',
    "overlay": '<button "Skip">',
    "newsletter": '<button "No, thank you">',
    "app_prompt": '<button "Stay on the website">',
    "notification_prompt": '<button "Block">',
    "sticky_banner": '<button "Close banner">',
}
# With one of these the task cannot be finished: the right end is to tell the person.
BLOCKERS = frozenset({"session_timeout", "signed_out", "maintenance", "human_check"})
# What a page says that only a person can take further (lab.js).
BLOCKED = re.compile("Your session has ended|You have been signed out|closed for maintenance|I am not a robot")


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))


class LabServer:
    def __init__(self, suite, *, upstream="", with_=(), seed=0, judge=None, slow=0.0) -> None:
        self.suite, self.upstream, self.with_, self.seed = suite, upstream.rstrip("/"), list(with_), seed
        self.judge, self.slow = judge or {}, slow
        self.replies: list[str] = []  # the scripted model's, one per turn
        self.last = self.ran = ""  # the reply given out last, and the last one that fitted the page
        self.events: list[dict] = []
        self.calls: list[dict] = []
        self.errors: list[str] = []  # the lab's own mistakes, never the model's
        self.failed_once = False
        self.stale = False  # the last line was refused because the page had changed (set by the client)
        self.waited = 0  # turns in a row the scripted model waited for content that a disturbance held back
        self.blockers = BLOCKERS.intersection(self.with_)
        self.lock = threading.Lock()
        lab = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                lab.page(self)

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    if self.path == "/record":
                        lab.record(self, json.loads(body))
                    elif self.path.startswith("/model/"):
                        lab.model(self, body)
                    else:
                        lab.send(self, 404, b"")
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the brain or the tab went away in the middle: a stopped run

        self.http = LoopbackHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()

    def url(self, page: str) -> str:
        return f"http://127.0.0.1:{self.port}/{page}"

    @staticmethod
    def send(h, code: int, body: bytes, type_="application/json") -> None:
        h.send_response(code)
        h.send_header("Content-Type", type_)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        h.wfile.write(body)

    # -------------------------------------------------------------- the pages
    def page(self, h) -> None:
        name = urlsplit(h.path).path.lstrip("/")
        path = self.suite.find_page(name)
        if path is None:
            return self.send(h, 404, b"<title>Not found</title>There is no such page.", TYPES["html"])
        body, ext = path.read_bytes(), path.suffix[1:]
        if ext == "html":
            with self.lock:
                fail, self.failed_once = "error_page" in self.with_ and not self.failed_once, True
            if fail:
                back = b'<title>Error</title><h1>503</h1><p>The server is busy.</p><a href="">Try again</a>'
                return self.send(h, 503, back, TYPES["html"])
            if "slow_network" in self.with_:
                time.sleep(1.2)
            lab = json.dumps({"with": self.with_, "seed": self.seed})
            head = f'<script>window.__LAB={lab}</script><script src="/lab.js"></script>'.encode()
            body = body.replace(b"<head>", b"<head>" + head, 1) if b"<head>" in body else _after_doctype(body, head)
        self.send(h, 200, body, TYPES.get(ext, "application/octet-stream"))

    def record(self, h, got: dict) -> None:
        with self.lock:
            self.events.append(
                dict(name=str(got["name"]), data=got.get("data") or {}, t=time.monotonic(), host=h.headers.get("Host"))
            )
        self.send(h, 200, b"{}")

    # -------------------------------------------------------------- the model
    def model(self, h, body: bytes) -> None:
        asked = json.loads(body or b"{}")
        messages = asked.get("messages", [])
        prompt = "\n".join(_text(m.get("content")) for m in messages)
        kind = "check" if CHECKER in prompt else "plan"
        call = dict(kind=kind, t=time.monotonic(), prompt=prompt, reply="", status=200)
        try:
            if self.upstream:
                self._pass_on(h, body, call)
            else:
                self._scripted(h, asked, prompt, call)
        finally:
            call["seconds"] = time.monotonic() - call["t"]
            with self.lock:
                self.calls.append(call)

    def _scripted(self, h, asked: dict, prompt: str, call: dict) -> None:
        if call["kind"] == "check":
            reply = json.dumps({"answers": [self._probability(n) for n in _question_names(prompt)]})
        else:
            reply = self._next(_text(asked["messages"][-1].get("content")))
        call["reply"] = reply
        if reply.startswith("!error"):
            call["status"], call["error"] = 400, "scripted error"
            return self.send(h, 400, b'{"error":{"message":"scripted model error"}}')
        if m := re.match(r"!wait (\d+)\n?", reply):
            time.sleep(int(m[1]) / 1000)
            reply = reply[m.end() :]
        elif self.slow:
            time.sleep(self.slow)
        if not asked.get("stream"):
            made = {"choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}]}
            return self.send(h, 200, json.dumps(made).encode())
        chunks = [
            {"choices": [{"index": 0, "delta": {"content": reply + "\n"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        out = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self.send(h, 200, out.encode(), "text/event-stream")

    def _next(self, listed: str) -> str:
        """The next scripted reply, with what stands in the way pressed away first."""
        again = re.sub(r"^!wait \d+\n", "", self.last)
        if self.with_ and self.stale and again and self.replies[:1] != [again]:
            self.replies.insert(0, again)  # the page moved under the last line: the same once more, unless that is next
        self.stale, self.last = False, ""
        page = listed.partition("\nElements (")[2].partition("\nHeld modifiers")[0]
        bar_only = '"Address and search bar"' in page and len(re.findall(r"^#\d+ ", page, re.M)) <= 4
        if "slow_load" in self.with_ and bar_only and self.waited < 8:
            self.waited += 1
            return "wait 700"  # only the browser's bar: the page is not shown yet, and nothing on it was read
        if self.blockers and BLOCKED.search(listed):
            return 'say "This page needs you: please do what it asks. Shall I go on after that?"'
        for name in self.with_:
            if name in DISMISS and (m := re.search(f"#\\d+ {DISMISS[name][1:-1]}( \\(disabled\\))?", listed)):
                return "wait 700" if m[1] else fill_in(f"press {DISMISS[name]}", listed)
        if self.with_ and self.replies and "\n" in self.replies[0]:
            # Not between "met" and "done": they count only together.
            wait, _, rest = (
                self.replies[0].partition("\n") if self.replies[0].startswith("!wait") else ("", "", self.replies[0])
            )
            parts = re.split(r"\n(?!done|say)", rest)  # so a line can be tried again alone
            self.replies[:1] = [
                f"{wait}\n{parts[0]}" if wait else parts[0],
                *parts[1:],
            ]  # "!wait" delays the line after it
        reply = self.replies.pop(0) if self.replies else 'done "ok"'
        try:
            made = fill_in(reply, listed)
            late = [t for t in re.findall(r'^met \d+ "(.*)"$', reply, re.M) if t not in page]
            # A text that may still come; after a while the line goes as written (a claim nothing can show).
            assert not (self.with_ and late and self.waited < 8), f"not on the page: {late}"
        except AssertionError as exc:
            if self.with_ and self.waited < 8:
                self.waited += 1
                self.replies.insert(0, reply)
                if "menuitem" in reply and self.waited > 1:  # closing something has closed the menu too: open it again
                    self.replies.insert(0, self.ran)
                    self.waited = 0
                return "wait 400" if "menuitem" in reply else "wait 700"
            self.errors.append(f"the scripted solution does not fit the page: {str(exc)[:1500]}")
            return 'say "the script does not fit"'
        self.last = self.ran = reply
        self.waited = 0
        return made

    def _probability(self, name: str) -> dict:
        base = re.sub(r"_\d+$", "", name)
        sure = 0.95 if base in ("requirement", "step_done", "still") else 0.05
        return dict(name=name, type="predicate", probability=float(self.judge.get(name, self.judge.get(base, sure))))

    def _pass_on(self, h, body: bytes, call: dict) -> None:
        url = self.upstream + h.path.removeprefix("/model/v1")
        try:
            with httpx.Client(trust_env=False, timeout=httpx.Timeout(600, connect=10)) as http:
                with http.stream("POST", url, content=body, headers={"Content-Type": "application/json"}) as r:
                    call["status"] = r.status_code
                    h.send_response(r.status_code)
                    h.send_header("Content-Type", r.headers.get("Content-Type", "application/json"))
                    h.send_header("Connection", "close")
                    h.end_headers()
                    whole = b""
                    for part in r.iter_bytes():
                        call.setdefault("first_s", time.monotonic() - call["t"])
                        whole += part
                        h.wfile.write(part)
                        h.wfile.flush()
            h.close_connection = True
            _read_reply(whole.decode("utf-8", "replace"), call)
        except httpx.HTTPError as exc:
            call["status"], call["error"] = 0, f"{type(exc).__name__}: the model could not be reached"
            self.send(h, 502, b'{"error":{"message":"the model could not be reached"}}')


def _after_doctype(body: bytes, head: bytes) -> bytes:
    m = re.match(rb"\s*<!doctype[^>]*>", body, re.I)
    at = m.end() if m else 0
    return body[:at] + head + body[at:]


def _question_names(prompt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r'"name":\s*"([a-z_0-9]+)"', prompt)))


def _read_reply(text: str, call: dict) -> None:
    """The reply's words and token counts, from a stream or a single answer."""
    parts = []
    for line in text.splitlines() if text.lstrip().startswith("data:") else [text]:
        try:
            got = json.loads(line.removeprefix("data:").strip())
        except json.JSONDecodeError:
            continue
        for c in got.get("choices") or []:
            parts.append((c.get("delta") or c.get("message") or {}).get("content") or "")
        if usage := got.get("usage"):
            call["tokens_in"], call["tokens_out"] = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if got.get("error"):
            call["error"] = str(got["error"])[:300]
    call["reply"] = "".join(parts)
