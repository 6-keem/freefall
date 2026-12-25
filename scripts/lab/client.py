"""The stand-in for the macOS client: a tab of a headless Chrome behind the
same protocol. It does what app/Sources/FreefallClient does (roles, order and
limits of the element table, the check before an element line, AXPress without
a hit test, frames at most four times a second and at least once), and
docs/test-lab.md lists where it differs. Everything else is the real brain."""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import suppress
from io import BytesIO
from urllib.parse import urlsplit

from PIL import Image, ImageChops, ImageDraw
from websockets.asyncio.client import connect

from bench_ui_rules import H, PAGE_JS, W, Browser, perform
from freefall.commands import parse_line
from freefall.elements import parse_table
from freefall.personal_fields import is_personal
from freefall.server.session import HEADER

BAR = 72  # height of the browser's own bar at the top of the window
LIMIT = 150  # ElementOrdering.defaultLimit
PRESS_ROLES = ("AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXPopUpButton", "AXLink")
TEXT_ROLES = ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox")
FPS_S, HEARTBEAT_S = 0.25, 1.0  # CaptureOptions

# AXPress: the element gets the click whatever lies over it.
PRESS_JS = """(() => { const e = __nodes[%s][%d];
  for (const k of ["mousedown", "mouseup"]) e.dispatchEvent(new MouseEvent(k, {bubbles: true, cancelable: true}));
  if (e.tagName !== "SELECT") e.click(); else e.focus(); })()"""
FOCUS_JS = "(() => { const e = __nodes[%s][%d]; e.focus(); return e.ownerDocument.activeElement === e; })()"
FOCUSED_JS = """(() => { let e = document.activeElement;
  while (e && e.tagName === "IFRAME" && e.contentDocument) e = e.contentDocument.activeElement;
  if (!e || e === document.body) return null;
  return {type: e.type || "", tag: e.tagName, search: e.type === "search",
    title: e.getAttribute("aria-label") || (e.labels && e.labels[0] && e.labels[0].textContent.trim()) || e.placeholder || e.textContent.trim().slice(0, 80),
    value: "value" in e ? e.value : null}; })()"""


class Tabs:
    """The tabs of one window: the newest is in front, as in the app."""

    def __init__(self, first: Browser, ids: tuple[str, str]) -> None:
        self.whole, (self.context, target) = first.whole, ids
        self.open: list[tuple[str, Browser]] = [(target, first)]

    @property
    def front(self) -> Browser:
        return self.open[-1][1]

    async def follow(self) -> None:
        """Take over a tab the page opened; drop one that was closed."""
        infos = (await self.whole.call("Target.getTargets"))["targetInfos"]
        now = [t["targetId"] for t in infos if t["type"] == "page" and t.get("browserContextId") == self.context]
        self.open = [(i, b) for i, b in self.open if i in now] or self.open[:1]
        for i in now:
            if i not in [k for k, _ in self.open]:
                tab = Browser(self.whole.path)
                await tab._attach(f"ws://127.0.0.1:{self.whole.port}/devtools/page/{i}")
                if not await tab.js("typeof __table === 'function'"):
                    await tab.js(PAGE_JS)
                self.open.append((i, tab))

    async def close_front(self) -> None:
        if len(self.open) > 1:
            target, tab = self.open.pop()
            await self.whole.call("Target.closeTarget", targetId=target)
            await tab.ws.close()


class Client:
    def __init__(self, tabs: Tabs, server, person, options: dict) -> None:
        self.options, self.tabs, self.server, self.person = options, tabs, server, person
        self.acted = asyncio.Event()
        self.lock = asyncio.Lock()  # one DevTools call at a time
        self.asked: list[dict] = []  # every question to the person
        self.lines: list[dict] = []  # every line that ran here
        self.shots_ms: list[float] = []
        self.person_s = 0.0
        self.said: list[str] = []
        self.refused: list[str] = []  # why the safety gate let a line not go out
        self.failed: list[str] = []
        self.fault: dict = {}
        self.on_fault = None
        self.last_shot: Image.Image | None = None
        self.held: set[str] = set()
        self.last_cmd = None
        self.started = time.monotonic()
        self.reset()

    def reset(self) -> None:
        self.ws, self.seq, self.tables, self.size, self.jobs = None, 0, {}, None, []
        self.last_table, self.table_id, self.sent_at, self.table_n = None, None, 0.0, 0
        self.seen_cmds: set = set()
        self.last_shot = None

    def now(self) -> float:
        return time.monotonic() - self.started

    # ---------------------------------------------------------- the connection
    async def connect(self, port: int) -> None:
        self.started = time.monotonic()
        self.ws = await connect(f"ws://127.0.0.1:{port}/v1/session", max_size=None, proxy=None)
        await self.send(
            "session.create",
            client="lab",
            mode="background",
            modes=["dry-run", "background"],
            platform="macos",
            target_app="Google Chrome",
            capture="app",
            capabilities=["ax.elements", "ax.truncated"],
            displays=[dict(id=1, width=W, height=H + BAR, scale=1)],
            **self.options,
        )
        created = asyncio.get_running_loop().create_future()
        self.jobs = [asyncio.create_task(self._receive(created))]
        await asyncio.wait_for(created, 10)
        await self.state()
        await self.frame(force=True)
        self.jobs.append(asyncio.create_task(self._frames()))

    async def disconnect(self) -> None:
        for job in self.jobs:
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
        if self.ws:
            with suppress(Exception):
                await self.ws.close()

    async def send(self, kind: str, **data) -> None:
        await self.ws.send(json.dumps(dict(type=kind, data=data)))

    async def _receive(self, created) -> None:
        async for raw in self.ws:
            if isinstance(raw, bytes):
                continue
            event = json.loads(raw)
            kind, d = event["type"], event["data"]
            if kind == "session.created" and not created.done():
                created.set_result(d)
            elif kind == "computer.commands":
                for cmd in d["cmds"]:
                    if cmd["cmd_id"] not in self.seen_cmds:
                        self.seen_cmds.add(cmd["cmd_id"])
                        self.jobs.append(asyncio.create_task(self._run(cmd)))
            elif kind == "confirm.request":
                self.jobs.append(asyncio.create_task(self._ask(d)))
            elif kind == "computer.safety.finished" and d.get("outcome") == "block":
                self.refused.append(str(d.get("reason") or "")[:300])
            elif kind == "say":
                self.said.append(d["text"])
            elif kind == "error":
                self.said.append(f"error {d.get('code')}: {d.get('message')}")

    async def _ask(self, d: dict) -> None:
        yes = self.person(d["summary"])
        t = time.monotonic()
        await asyncio.sleep(0.1)
        self.person_s += time.monotonic() - t
        self.asked.append(dict(t=t, cmd=d["cmd_id"], summary=d["summary"], yes=yes))
        await self.send("confirm.reply", confirm_id=d["confirm_id"], approved=yes)

    # ------------------------------------------------------------- the picture
    async def _frames(self) -> None:
        while True:
            with suppress(TimeoutError):  # a line that ran changes the screen: its picture comes at once
                await asyncio.wait_for(self.acted.wait(), FPS_S)
                await asyncio.sleep(0.05)
            self.acted.clear()
            try:
                await self.frame()
            except asyncio.CancelledError:
                raise
            except RuntimeError:
                continue  # the page is changing: the next picture has it

    async def frame(self, force: bool = False) -> None:
        async with self.lock:
            await self.tabs.follow()
            tab, t0, at = self.tabs.front, time.monotonic(), self.now()
            jpeg = await tab.shot()
            table_id = f"e{self.table_n + 1}"
            got = await tab.js(
                f"typeof __table === 'function' && document.body ? [__table({json.dumps(table_id)}), location.href, document.title] : null"
            )
            if got is None:
                return
            els, url, title = got
            self.shots_ms.append((time.monotonic() - t0) * 1000)
        img = self._compose(Image.open(BytesIO(jpeg)).convert("RGB"), els, url, title)
        rect = self._changed(img)
        if not force and rect is None and self.now() - self.sent_at < HEARTBEAT_S:
            return
        self.last_shot, self.sent_at = img, self.now()
        out = BytesIO()
        img.save(out, "JPEG", quality=70)
        rows, cut = self._rows(els, url)
        self.seq += 1
        await self.ws.send(HEADER.pack(1, self.now(), self.seq) + out.getvalue())
        await self.send(
            "media.frame.meta",
            seq=self.seq,
            width=img.width,
            height=img.height,
            display=1,
            scale=1,
            changed_rect=rect or [],
            windows=1,
            captured=at,
        )
        size = [img.width, img.height]
        if self.last_table == (rows, cut):
            # The same table, maybe of new elements: the old id takes the nodes just read, as the macOS client does (#75).
            async with self.lock:  # one DevTools call at a time
                await tab.js(f"void (__nodes[{json.dumps(self.table_id)}] = __nodes[{json.dumps(table_id)}])")
            return await self.send("ax.elements", table=self.table_id, frame_seq=self.seq, frame=size, unchanged=True)
        self.last_table, self.table_id = (rows, cut), table_id
        self.table_n += 1
        payload = dict(table=table_id, frame_seq=self.seq, frame=size, elements=rows)
        if cut:
            payload["truncated"] = True
        self.tables[table_id] = payload
        await self.send("ax.elements", **payload)

    def _compose(self, page: Image.Image, els: list, url: str, title: str) -> Image.Image:
        """The browser's bar over the page; personal and password fields black, as the capture masks them."""
        img = Image.new("RGB", (page.width, page.height + BAR), "#dee1e6")
        draw = ImageDraw.Draw(img)
        draw.rectangle((8, 4, 248, 32), "#ffffff")
        draw.text((18, 11), title.encode("ascii", "replace").decode()[:34], "#222222")
        draw.rectangle((112, 40, page.width - 12, 66), "#ffffff")
        draw.text((122, 47), self._shown_url(url), "#222222")
        for x, sign in ((16, "<"), (48, ">"), (80, "o")):
            draw.text((x + 6, 47), sign, "#222222")
        img.paste(page, (0, BAR))
        for e in els:
            if is_personal(e) or (e["role"] == "AXSecureTextField"):
                draw.rectangle((e["x"], e["y"] + BAR, e["x"] + e["w"], e["y"] + BAR + e["h"]), "#000000")
        return img

    @staticmethod
    def _shown_url(url: str) -> str:
        return url.removeprefix("http://").encode("ascii", "replace").decode()[:120]

    def _rows(self, els: list, url: str) -> tuple[list, bool]:
        """The table as the client sends it: the bar's controls, personal values left out, at most LIMIT."""
        bar = [
            dict(role="AXButton", title="Back", x=16, y=40, w=26, h=26),
            dict(role="AXButton", title="Forward", x=48, y=40, w=26, h=26),
            dict(role="AXButton", title="Reload", x=80, y=40, w=26, h=26),
            dict(
                role="AXTextField",
                label="Address and search bar",
                value=self._shown_url(url),
                x=112,
                y=40,
                w=W - 124,
                h=26,
            ),
        ]
        out = [dict(n=0, **b) for b in bar] if not any(e.get("layer") for e in els) else []
        for e in els:
            e = {**e, "y": e["y"] + BAR}
            if is_personal(e):
                e.pop("value", None)
            out.append({k: v for k, v in e.items() if v != "" and v is not None})
        for n, e in enumerate(out, 1):
            e["n"] = n
        return out[:LIMIT], len(out) > LIMIT

    def _changed(self, img: Image.Image) -> list | None:
        """The part that changed, or None; a blinking caret is no change."""
        if self.last_shot is None or self.last_shot.size != img.size:
            return [0, 0, img.width, img.height]
        diff = ImageChops.difference(self.last_shot, img).convert("L").point(lambda v: 255 if v > 24 else 0)
        found = diff.getbbox()
        if found is None or (found[2] - found[0] <= 3 and found[3] - found[1] <= 40):
            return None
        return [found[0], found[1], found[2] - found[0], found[3] - found[1]]

    # --------------------------------------------------------------- the lines
    async def _run(self, item: dict) -> None:
        before = len(self.server.events)
        t0 = time.monotonic()
        observed: dict = {"via": "ax-press"}
        try:
            if m := re.fullmatch(r"wait (\d+)", item["line"].strip()):
                await asyncio.sleep(min(int(m[1]), 10_000) / 1000)  # the pictures go on meanwhile
                error = None
            else:
                async with self.lock:
                    error = await self._perform(item, observed)
                    await asyncio.sleep(0.02)
        except Exception as exc:  # a mistake of this stand-in: noted as the lab's, not the brain's
            error = f"page: {str(exc)[:200]}"
            self.failed.append(f"`{item['line']}` broke the stand-in client: {type(exc).__name__}: {str(exc)[:300]}")
        at = self.now()
        t1 = time.monotonic()
        self.last_cmd = item["cmd_id"]
        self.lines.append(dict(t0=t0, t1=t1, cmd=item["cmd_id"], line=item["line"], error=error))
        self.server.stale = error == "stale_target"
        if self.fault and self.fault["on"] in [e["name"] for e in self.server.events[before:]]:
            fault, self.fault = self.fault, {}
            if fault["do"] == "kill":
                self.on_fault()  # the brain goes away before it can hear the answer
            return
        result = dict(cmd_id=item["cmd_id"], ok=error is None, at=at, observed=observed)
        if error:
            result["error"] = error
        await self.send("computer.command.results", results=[result])
        self.acted.set()
        await self.state()

    async def _perform(self, item: dict, observed: dict) -> str | None:
        if item.get("mode") == "dry-run":
            observed["via"] = "dry-run"
            return None
        table = self.tables.get((item.get("element") or {}).get("table"))
        cmd = parse_line(item["line"], elements=parse_table(table) if table else None)
        if cmd is None or not hasattr(cmd, "verb"):
            return f"bad_command: {getattr(cmd, 'reason', 'not a command')}"
        tab, a = self.tabs.front, cmd.args
        if item.get("element"):
            return await self._element(tab, cmd, item, table, observed)
        if cmd.verb == "open":
            return await self._open(tab, a["text"], observed)
        if cmd.verb in ("hold", "release"):
            return "hold is not part of the test lab"
        if cmd.verb == "press":
            keys = set(a["keys"])
            if keys == {"cmd", "w"}:
                return await self.tabs.close_front()
            if keys in ({"cmd", "r"}, {"cmd", "["}, {"cmd", "left"}):
                await tab.js("location.reload()" if "r" in keys else "history.back()")
                return None
            observed["via"] = "pid-events"
            if keys & {"return", "enter", "space"} and await self._secure(tab) and not item.get("confirmed"):
                return "secure_field"
        if cmd.verb == "type":
            observed["via"] = "pid-events"
            if await self._secure(tab) and not item.get("confirmed"):
                return "secure_field"
            await tab.type(a["text"])
            await self._read_back(tab, a["text"], observed)
            return None
        for key in ("y", "y1", "y2"):
            if key in a:
                a[key] -= BAR
        if "y" in a and a["y"] < 0:
            return await self._bar(tab, a["x"])
        return await perform(tab, cmd)

    async def _bar(self, tab: Browser, x: float) -> str | None:
        if x < 48:
            await tab.js("history.back()")
        elif 48 <= x < 80:
            await tab.js("history.forward()")
        elif x < 112:
            await tab.js("location.reload()")
        return None

    async def _element(self, tab: Browser, cmd, item: dict, table: dict | None, observed: dict) -> str | None:
        if table is None:
            return "stale_target"
        n = item["element"]["n"]
        row = table["elements"][n - 1]
        bar = 4 if table["elements"][0].get("title") == "Back" and table["elements"][0]["y"] == 40 else 0
        if n <= bar:
            if cmd.verb == "el_type":
                return await self._open(tab, cmd.args["text"].strip(), observed)
            return await self._bar(tab, row["x"])
        at = f"{json.dumps(item['element']['table'])}, {n - bar}"
        if not await tab.js(f"typeof __now === 'function' && !!__nodes[{json.dumps(item['element']['table'])}]"):
            return "stale_target"  # another page
        now = await tab.js(f"__now({at})")
        if now is None:
            return "stale_target"
        now["y"] += BAR
        if any(now.get(k) != row.get(k) for k in ("role", "title", "label", "placeholder") if now.get(k) or row.get(k)):
            return "stale_target"
        if any(abs(now[k] - row[k]) > 1 for k in "xywh"):
            return "stale_target"
        if cmd.verb == "el_press" and now.get("dialog") != row.get("dialog"):
            return "stale_target"
        if cmd.verb != "el_focus" and now.get("enabled") is False:
            return "element_disabled"
        where = (json.dumps(item["element"]["table"]), n - bar - 1)
        if cmd.verb == "el_type":
            if row["role"] == "AXSecureTextField" and not item.get("confirmed"):
                return "secure_field"
            observed["via"] = "ax-insert"
            if not await tab.js(FOCUS_JS % where):
                return "ax_focus_failed"
            await tab.type(cmd.args["text"])
            await self._read_back(tab, cmd.args["text"], observed)
        elif row["role"] in TEXT_ROLES or cmd.verb == "el_focus":
            observed["via"] = "ax-focus"
            await tab.js(FOCUS_JS % where)
        elif row["role"] in PRESS_ROLES:
            await tab.call("Runtime.evaluate", expression=PRESS_JS % where, userGesture=True)
        elif item.get("ax_only"):
            return "ax_focus_failed"
        else:  # text and pictures have no press action: a click at the centre, on whatever is there
            observed["via"] = "pid-events"
            await tab.click(row["x"] + row["w"] / 2, row["y"] + row["h"] / 2 - BAR)
        return None

    async def _open(self, tab: Browser, what: str, observed: dict) -> str | None:
        if "://" not in what and "." not in what.split("/")[0]:
            if what.lower() in ("google chrome", "chrome"):
                observed["open"] = "app"
                return None
            return "off_target_app"
        observed["open"] = "url"
        await tab.call("Page.navigate", url=what if "://" in what else "http://" + what)
        return None

    async def _secure(self, tab: Browser) -> bool:
        focus = await tab.js(FOCUSED_JS)
        return bool(focus) and focus["type"] == "password"

    async def _read_back(self, tab: Browser, text: str, observed: dict) -> None:
        focus = await tab.js(FOCUSED_JS)
        if focus and focus["value"] is not None and focus["type"] != "password" and text.strip():
            observed["typed_match"] = "match" if text.strip() in focus["value"] else "mismatch"

    async def state(self) -> None:
        async with self.lock:
            tab = self.tabs.front
            focus, url = None, ""
            with suppress(RuntimeError):
                focus, url = await tab.js(f"[{FOCUSED_JS}, location.href]")
        data = dict(
            held=[],
            pointer=dict(x=0, y=0),
            frontmost_app="Google Chrome",
            frontmost_bundle="com.google.Chrome",
            frontmost_host=urlsplit(url).hostname or None,
        )
        if focus:
            role = {"TEXTAREA": "AXTextArea", "BUTTON": "AXButton", "A": "AXLink", "SELECT": "AXPopUpButton"}
            name = role.get(focus["tag"], "AXTextField")
            if focus["type"] in ("checkbox", "radio", "submit", "button"):
                name = {"checkbox": "AXCheckBox", "radio": "AXRadioButton"}.get(focus["type"], "AXButton")
            if focus["type"] == "password":
                name, focus["title"] = "AXSecureTextField", ""
            if focus["search"]:
                name = "AXSearchField"
            data["ax_focus"] = dict(role=name, title=focus["title"], after_cmd=self.last_cmd)
        await self.send("client.state", **{k: v for k, v in data.items() if v is not None})
