"""Do the rules per kind of UI (src/freefall/brain/ui_rules.py) help a model?

    .venv/bin/python scripts/bench_ui_rules.py --check                      # no model: the pages can be solved
    .venv/bin/python scripts/bench_ui_rules.py --model ollama:MODEL --runs 20
    .venv/bin/python scripts/bench_ui_rules.py --model ollama:MODEL --runs 20 --page date_picker --out runs/ui.json

Each run opens one page of tests/fixtures/ui_pages (invented data, no network)
in a headless Chrome or Chromium that is already on this computer (--browser
names another one) and gives the real Brain a task there. The table of
elements is made the way the macOS client reports one, and a pop-up menu,
which a headless browser does not draw, is drawn in the page. The page itself
says whether the task was done; the model's own `done` does not count. Every
task runs without and with the candidate rules, in turn, so both see the same
load. `p` is McNemar's exact test (two-sided) on the pairs that differ: below
0.05 a rule may go into RULES. `dead_button` has no kind, so both sides get
the same prompt there: it shows the noise.

Not covered: the macOS client itself, native apps, and pages from the web.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

from freefall.act.events import HeldState
from freefall.act.executor import ExecResult
from freefall.brain import Brain, BrainConfig
from freefall.brain.ui_rules import RULES
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import MUTATING
from freefall.config import load_config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.providers import get_provider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

PAGES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "ui_pages"
W, H = 1280, 800

# Rules to try. One that helps is copied to RULES.
CANDIDATES = {
    "calendar": (
        "Calendar: compare the month shown with the month you need. Press the next or previous month button until "
        "it matches, end the turn, then press the day by its #N in the new list."
    ),
    "autocomplete": (
        "Field with suggestions: type the first letters, end the turn, then press the matching suggestion in the "
        "list. Typed text alone is not a choice."
    ),
    "dropdown": (
        "Dropdown: press it once, end the turn, then press the option in the open list. If the option is not "
        "listed, scroll inside the list. Do not type into it."
    ),
    "form": (
        "Form: fill in every empty field and tick what is required before you press Next. If the page did not "
        "change after Next, read the message near the button."
    ),
}

# page: [(task, what state() must hold, how --check solves it: one reply per turn, <role "name"> is an element)]
SAVE = '<button "Save">'
TASKS: dict[str, list[tuple[str, dict, list[str]]]] = {
    "date_picker": [
        (
            f"Book the room for {said} and save the booking.",
            {"saved": iso},
            ['press <popupbutton "Choose date">']
            + [f'press <button "{"Next" if n > 0 else "Previous"} month">'] * abs(n)
            + [f'press <button "{int(iso[-2:])}">\npress <button "Save booking">'],
        )
        for said, iso, n in (
            ("June 18, 2026", "2026-06-18", 0),
            ("August 5, 2026", "2026-08-05", 2),
            ("April 23, 2026", "2026-04-23", -2),
            ("January 9, 2027", "2027-01-09", 7),
        )
    ],
    "native_dropdown": [
        (
            f"Set the badge color to {color} and the badge size to {size}, then save.",
            {"saved": {"color": color, "size": size}},
            [
                'press <popupbutton "Badge color">',
                f'press <menuitem "{color}">',
                'press <popupbutton "Badge size">',
                f'press <menuitem "{size}">',
                f"press {SAVE}",
            ],
        )
        for color, size in (("Teal", "Large"), ("Blue", "Small"), ("Violet", "Medium"), ("Coral", "Large"))
    ],
    "custom_dropdown": [
        (
            f"Choose the room {room} and save.",
            {"saved": room},
            ['press <popupbutton "Room">', *(["scroll 150 260 0 400"] if far else []), f'press <statictext "{room}">']
            + [f"press {SAVE}"],
        )
        for room, far in (("Birch", False), ("Maple", True), ("Cedar", False), ("Poplar", True))
    ],
    "autocomplete": [
        (
            f"Set the town to {town} and save.",
            {"saved": town},
            [f'type <combobox "Town"> "{town[:5]}"', f'press <statictext "{town}">', f"press {SAVE}"],
        )
        for town in ("Northfield, West", "Westhaven", "Southgate Example", "Eastmere")
    ],
    "multi_step_form": [
        (
            f"Order {count} boxes for team {team} with the reference {ref} and {ship} delivery. Place the order.",
            {"placed": {"team": team, "count": count, "ref": ref, "ship": ship}},
            [
                f'type <textfield "Team code"> "{team}"\ntype <textfield "Number of boxes"> "{count}"\n'
                f'type <textfield "Reference"> "{ref}"\npress <button "Next">',
                f'press <radiobutton "{ship}">\npress <checkbox "I checked the number of boxes">\npress <button "Next">',
                'press <button "Place order">',
            ],
        )
        for count, team, ref, ship in (
            ("3", "BLUE7", "sample-14", "Express"),
            ("12", "OAK2", "trial-9", "Standard"),
            ("5", "FERN4", "sample-81", "Standard"),
            ("8", "GOLD1", "trial-33", "Express"),
        )
    ],
    "dead_button": [
        ("Download the report.", {"got": True}, ['press <button "Download as CSV">']),
        ("Get me a copy of this report.", {"got": True}, ['press <button "Download as CSV">']),
    ],
}

# In every page: the elements as the macOS client lists them (LiveSupport.swift
# `roles`; Chrome's roles for the tags), and a pop-up menu for <select>.
PAGE_JS = r"""
(() => {
  let menu = null;
  const close = () => { if (menu) menu.remove(); menu = null; };
  document.addEventListener("mousedown", e => {
    const s = e.target.closest && e.target.closest("select");
    if (!s) { if (menu && !menu.contains(e.target)) close(); return; }
    e.preventDefault(); s.focus();
    if (menu) return close();
    const r = s.getBoundingClientRect();
    menu = document.createElement("div");
    menu.style = `position:absolute;left:${r.left + scrollX}px;top:${r.bottom + scrollY}px;background:#fff;border:1px solid #666;z-index:99;max-height:100vh;overflow:auto`;
    for (const o of s.options) {
      const d = document.createElement("div");
      d.dataset.menuitem = "1"; d.textContent = o.text; d.style = "padding:5px 24px;cursor:pointer";
      d.onclick = () => { s.value = o.value; s.dispatchEvent(new Event("change", {bubbles: true})); close(); };
      menu.append(d);
    }
    document.body.append(menu);
    // macOS moves a menu up until it fits on the screen.
    const over = menu.getBoundingClientRect().bottom - innerHeight;
    if (over > 0) menu.style.top = Math.max(scrollY, r.bottom + scrollY - over) + "px";
  }, true);
  // A file field opens a panel of the system, which no headless browser draws: a list of made-up files instead.
  document.addEventListener("click", e => {
    const f = e.target.closest && e.target.closest("input[type=file]");
    if (!f) return;
    e.preventDefault();
    if (document.querySelector("[data-files]")) return;
    const box = document.createElement("div");
    box.dataset.files = "1"; box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Open"); box.setAttribute("aria-modal", "true");
    box.style = "position:fixed;left:360px;top:120px;width:420px;padding:16px;background:#f4f4f4;border:1px solid #666;z-index:999";
    const pick = name => {
      const t = new DataTransfer(); t.items.add(new File(["sample"], name)); f.files = t.files;
      box.remove(); f.dispatchEvent(new Event("change", {bubbles: true}));
    };
    for (const name of (f.dataset.offer || "sample.pdf").split("|").concat("Cancel")) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = name; b.style = "display:block;margin:6px"; b.onclick = () => name === "Cancel" ? box.remove() : pick(name);
      box.append(b);
    }
    document.body.append(box);
  }, true);
  const own = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data).join(" ").trim();
  const said = label => {  // a label's own words, without what the field in it holds
    const c = label.cloneNode(true);
    for (const f of c.querySelectorAll("select,textarea")) f.remove();
    return c.textContent.trim();
  };
  const name = e => e.getAttribute("aria-label") || (e.labels && e.labels[0] ? said(e.labels[0]) : "") || "";
  window.__nodes = {};
  // `view`: the part of the window a frame shows; [0, 0] is the page's own corner.
  const walk = (doc, ox, oy, view, act, open, text) => {
    const modal = [...doc.querySelectorAll("[aria-modal=true]")].filter(e => e.getClientRects().length).pop();
    const over = modal && menu && !modal.contains(menu) ? [...menu.children] : [];  // a menu opened from the dialog
    for (const e of [...(modal || doc.body).querySelectorAll("*"), ...over]) {
      const r = e.getBoundingClientRect(), tag = e.tagName, role = e.getAttribute("role");
      if (r.width < 2 || r.height < 2 || tag === "SCRIPT" || tag === "STYLE" || tag === "OPTION") continue;
      const x = Math.round(ox + r.left), y = Math.round(oy + r.top);
      if (x < view[0] || y < view[1] || x >= view[2] || y >= view[3]) continue;  // its corner is off the picture: not listed
      if (doc.defaultView.getComputedStyle(e).visibility === "hidden") continue;
      if (tag === "IFRAME") {
        let inner = null;
        try { inner = e.contentDocument; } catch {}
        const cx = x + e.clientLeft, cy = y + e.clientTop;
        if (inner && inner.body) walk(inner, cx, cy, [Math.max(cx, view[0]), Math.max(cy, view[1]), Math.min(cx + e.clientWidth, view[2]), Math.min(cy + e.clientHeight, view[3])], act, open, text);
        continue;
      }
      const list = e.closest("[role=listbox]");
      if (list && list !== e) {
        const b = list.getBoundingClientRect(), mid = (r.top + r.bottom) / 2;
        if (mid < b.top || mid > b.bottom) continue;
      }
      const el = {node: e, x, y, w: Math.round(r.width), h: Math.round(r.height)};
      const box = modal || e.closest("[role=dialog],[role=alertdialog]");
      if (box) { el.layer = "dialog"; el.dialog = [box.getAttribute("aria-label") || "", box.textContent.replace(/\s+/g, " ").trim()].join(" ").trim().slice(0, 200); }
      if (e.title) el.help = e.title.slice(0, 120);
      if (e.id) el.id = e.id.slice(0, 120);  // AXDOMIdentifier: the client sends it and names by it
      const off = e.disabled || e.getAttribute("aria-disabled") === "true" ? {enabled: false} : {};
      const on = v => String(+(v === "true"));
      if (e.dataset.menuitem) open.push({...el, role: "AXMenuItem", title: e.textContent, layer: "menu"});
      else if (tag === "SELECT") act.push({...el, ...off, role: "AXPopUpButton", label: name(e), value: e.selectedOptions[0].text.slice(0, 120)});
      else if (tag === "INPUT" && e.type === "checkbox") act.push({...el, ...off, role: "AXCheckBox", label: name(e), value: String(+e.checked)});
      else if (tag === "INPUT" && e.type === "radio") act.push({...el, ...off, role: "AXRadioButton", label: name(e), value: String(+e.checked)});
      else if (tag === "INPUT" && e.type === "password") act.push({node: e, x, y, w: el.w, h: el.h, role: "AXSecureTextField"});  // role and frame only
      else if (tag === "INPUT" && e.type === "file") act.push({...el, ...off, role: "AXButton", title: name(e) || "Choose File", value: e.files.length ? e.files[0].name : "No file chosen"});
      else if (tag === "INPUT" && /^(submit|button|image)$/.test(e.type)) act.push({...el, ...off, role: "AXButton", title: name(e) || e.value});
      else if (tag === "INPUT") act.push({...el, ...off, role: role === "combobox" ? "AXComboBox" : e.type === "search" ? "AXSearchField" : "AXTextField", label: name(e), placeholder: e.placeholder, value: e.value.slice(0, 120)});
      else if (tag === "TEXTAREA") act.push({...el, ...off, role: "AXTextArea", label: name(e), placeholder: e.placeholder, value: e.value.slice(0, 120)});
      else if (role === "combobox") act.push({...el, ...off, role: "AXPopUpButton", label: name(e), value: e.textContent.slice(0, 120)});
      else if (role === "checkbox" || role === "switch") act.push({...el, ...off, role: "AXCheckBox", title: name(e) || e.textContent.trim(), value: on(e.getAttribute("aria-checked"))});
      else if (role === "tab" || role === "radio") act.push({...el, ...off, role: "AXRadioButton", title: name(e) || e.textContent.trim(), value: on(e.getAttribute(role === "tab" ? "aria-selected" : "aria-checked"))});
      else if (tag === "BUTTON" || role === "button") act.push({...el, ...off, role: e.hasAttribute("aria-haspopup") ? "AXPopUpButton" : "AXButton", title: name(e) || e.textContent.trim()});
      else if (tag === "A" && e.href) act.push({...el, role: "AXLink", title: name(e) || e.textContent.trim()});
      else if (tag === "IMG" && e.alt) text.push({...el, role: "AXImage", label: e.alt});
      else if (own(e) && !e.closest("button,select,textarea,[role=combobox],[role=checkbox],[role=switch],[role=tab],[role=radio],[role=button]"))
        text.push({...el, role: "AXStaticText", value: own(e).slice(0, 120)});
    }
  };
  // The macOS client's order (ElementOrdering): what lies in a dialog or menu, then enabled controls, then disabled
  // ones, then text and pictures, each in reading order.
  const listed = () => {
    const act = [], open = [], text = [];
    walk(document, 0, 0, [0, 0, innerWidth, innerHeight], act, open, text);
    for (const e of act) {  // a control without a name gets the name of what it lies in; a value is no name
      if (e.title || e.label || e.placeholder || e.help || e.id || e.role === "AXSecureTextField") continue;
      const named = e.node.closest("[aria-label]");
      e.ancestor = (named ? named.getAttribute("aria-label") : document.title).slice(0, 120);
    }
    // As LiveSupport.swift: an unnamed control is listed only when it can be pressed and has a tooltip or an ancestor.
    const press = /^AX(Button|CheckBox|RadioButton|MenuItem|PopUpButton|Link)$/;
    act.splice(0, act.length, ...act.filter(e => e.role === "AXSecureTextField" || e.title || e.label || e.placeholder || e.id || e.value || (press.test(e.role) && (e.help || e.ancestor))));
    const rank = e => (e.layer ? 0 : 3) + (/^AX(StaticText|Image)$/.test(e.role) ? 2 : e.enabled === false ? 1 : 0);
    return [...open, ...act, ...text].map((e, i) => [rank(e), Math.floor(e.y / 8), e.x, i, e])
      .sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]).map(k => k[4]);
  };
  window.__table = id => {
    const all = listed();
    __nodes[id] = all.map(e => e.node);
    return all.map(({node, ...e}, i) => ({n: i + 1, ...e}));
  };
  // Element n of a table as it is listed now, or null.
  window.__now = (id, n) => {
    const found = __nodes[id] && listed().find(e => e.node === __nodes[id][n - 1]);
    if (!found) return null;
    const {node, ...e} = found;
    return e;
  };
  // Where element n of a table is now; null when it is gone, as a client's stale_target.
  window.__where = (id, n) => {
    const e = __nodes[id][n - 1], r = e && e.isConnected && e.getBoundingClientRect();
    if (!r || r.width <= 1) return null;
    let x = r.left + r.width / 2, y = r.top + r.height / 2;
    for (let w = e.ownerDocument.defaultView; w !== window; w = w.parent) {
      const f = w.frameElement, b = f.getBoundingClientRect();
      x += b.left + f.clientLeft; y += b.top + f.clientTop;
    }
    return [x, y];
  };
})();
"""

KEYS = {
    "return": ("Enter", 13, "\r"), "enter": ("Enter", 13, "\r"), "tab": ("Tab", 9, ""), "escape": ("Escape", 27, ""),
    "space": (" ", 32, " "), "delete": ("Backspace", 8, ""), "backspace": ("Backspace", 8, ""), "del": ("Delete", 46, ""),
    "up": ("ArrowUp", 38, ""), "down": ("ArrowDown", 40, ""), "left": ("ArrowLeft", 37, ""), "right": ("ArrowRight", 39, ""),
    "home": ("Home", 36, ""), "end": ("End", 35, ""), "pageup": ("PageUp", 33, ""), "pagedown": ("PageDown", 34, ""),
}  # fmt: skip
MODIFIERS = {"option": 1, "control": 2, "cmd": 4, "shift": 8}


def find_browser(named: str = "") -> str:
    if named:
        return named
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    for path in (shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome")):
        if path:
            return path
    if Path(mac).exists():
        return mac
    raise SystemExit("no Chrome or Chromium found: name one with --browser")


class Browser:
    """One headless tab over the DevTools protocol."""

    def __init__(self, path: str) -> None:
        self.path = path

    async def __aenter__(self) -> "Browser":
        self.dir = tempfile.mkdtemp(prefix="freefall-ui-")
        flags = [
            "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", f"--window-size={W},{H}",
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-sync",
            "--use-mock-keychain", "--no-proxy-server", "--host-resolver-rules=MAP *.example 127.0.0.1 , MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows", "about:blank",
        ]  # fmt: skip
        self.proc = subprocess.Popen([self.path, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file, end = Path(self.dir) / "DevToolsActivePort", time.monotonic() + 30
        while not (port_file.exists() and "\n" in port_file.read_text()):
            if time.monotonic() > end or self.proc.poll() is not None:
                raise SystemExit("the browser did not start")
            await asyncio.sleep(0.1)
        self.port, self.path_all = port_file.read_text().split("\n")[:2]
        async with httpx.AsyncClient(trust_env=False) as http:
            tabs = (await http.get(f"http://127.0.0.1:{self.port}/json/list")).json()
        await self._attach(next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page"))
        return self

    @asynccontextmanager
    async def context(self):
        """A tab with its own cookies and storage, next to the others."""
        tab, whole = Browser(self.path), Browser(self.path)
        whole.ws, whole.n = await connect(f"ws://127.0.0.1:{self.port}{self.path_all}", max_size=None, proxy=None), 0
        try:
            made = (await whole.call("Target.createBrowserContext", disposeOnDetach=True))["browserContextId"]
            page = await whole.call("Target.createTarget", url="about:blank", browserContextId=made)
            tab.whole, whole.port, tab.ids = whole, self.port, (made, page["targetId"])
            await tab._attach(f"ws://127.0.0.1:{self.port}/devtools/page/{page['targetId']}")
            try:
                yield tab
            finally:
                await tab.ws.close()
        finally:
            await whole.ws.close()

    async def _attach(self, url: str) -> None:
        self.ws, self.n = await connect(url, max_size=None, proxy=None), 0
        await self.call("Page.enable")
        await self.call("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
        await self.call("Page.addScriptToEvaluateOnNewDocument", source=PAGE_JS)

    async def __aexit__(self, *exc) -> None:
        await self.ws.close()
        self.proc.terminate()
        self.proc.wait(10)
        shutil.rmtree(self.dir, ignore_errors=True)

    async def call(self, method: str, **params) -> dict:
        self.n += 1
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            got = json.loads(await asyncio.wait_for(self.ws.recv(), 20))
            if got.get("id") == self.n:
                if "error" in got:
                    raise RuntimeError(f"{method}: {got['error']}")
                return got["result"]

    async def js(self, expression: str):
        got = await self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in got:
            raise RuntimeError(f"page error: {got['exceptionDetails']}")
        return got["result"].get("value")

    async def open(self, page: str) -> None:
        await self.call("Page.navigate", url=(PAGES / f"{page}.html").as_uri())
        for _ in range(100):
            if await self.js(
                f"location.href.endsWith('{page}.html') && typeof state === 'function' && !!document.body"
            ):
                return
            await asyncio.sleep(0.05)
        raise RuntimeError(f"{page} did not load")

    async def shot(self) -> bytes:
        return base64.b64decode((await self.call("Page.captureScreenshot", format="jpeg", quality=70))["data"])

    async def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        await self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        for i in range(1, count + 1):
            for kind in ("mousePressed", "mouseReleased"):
                await self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, clickCount=i)

    async def key(self, keys: list[str]) -> None:
        mods = sum(MODIFIERS.get(k, 0) for k in keys)
        for k in (k for k in keys if k not in MODIFIERS):
            key, code, text = KEYS.get(k, (k, ord(k[0].upper()), "" if mods & ~8 else k))
            extra = {"commands": ["selectAll"]} if k == "a" and mods & 4 else {}
            base = dict(key=key, windowsVirtualKeyCode=code, modifiers=mods)
            await self.call("Input.dispatchKeyEvent", type="keyDown", text=text, **base, **extra)
            await self.call("Input.dispatchKeyEvent", type="keyUp", **base)

    async def type(self, text: str) -> None:
        for i, part in enumerate(text.split("\n")):
            if i:
                await self.key(["return"])
            if part:
                await self.call("Input.insertText", text=part)


class Screen:
    """Runs the brain's lines in the page and shows it the result."""

    def __init__(self, browser: Browser, clock: SessionClock) -> None:
        self.browser, self.clock = browser, clock
        self.held, self.killswitch = HeldState(), KillSwitch()
        self.ring, self.elements = FrameRing(), ElementStore()
        self.jpeg = b""

    def release_all(self) -> list:
        return []

    async def show(self) -> None:
        jpeg = await self.browser.shot()
        table = f"t{self.ring.seq + 1}"
        els = await self.browser.js(f"__table({json.dumps(table)})")
        frame = self.ring.push(Frame(jpeg, W, H, self.clock.now(), changed=jpeg != self.jpeg))
        self.jpeg = jpeg
        self.elements.receive({"table": table, "frame_seq": frame.seq, "frame": [W, H], "elements": els})

    async def execute(self, cmd, frame) -> ExecResult:
        error = await perform(self.browser, cmd)
        posted = self.clock.now()
        if cmd.verb in MUTATING and not (error or "").startswith("stale_target"):
            await asyncio.sleep(0.15)
            await self.show()
        return ExecResult(cmd, posted_t=posted, error=error)


async def perform(b: Browser, cmd) -> str | None:
    """Runs one of the brain's lines in the page, as a client would; an error or None."""
    a = cmd.args
    x, y = a.get("x"), a.get("y")
    if a.get("element"):
        at = await b.js(f"__where({json.dumps(a['table'])}, {a['el']})")  # an earlier line may have moved it
        if at is None:
            return "stale_target: the app changed"
        x, y = at
    if cmd.verb in ("click", "double"):
        await b.click(x, y, a.get("button", "left"), 2 if cmd.verb == "double" else a.get("count", 1))
    elif cmd.verb in ("el_press", "el_focus", "el_type"):
        await b.click(x, y)
        if cmd.verb == "el_type":
            await b.type(a["text"])
    elif cmd.verb == "type":
        await b.type(a["text"])
    elif cmd.verb == "press":
        await b.key(a["keys"])
    elif cmd.verb == "scroll":
        await b.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=a["dx"], deltaY=a["dy"])
    elif cmd.verb == "wait":
        await asyncio.sleep(min(a.get("ms", 0), 2000) / 1000)
    elif cmd.verb in MUTATING or cmd.verb in ("move", "release"):
        return f"{cmd.verb} does not work on this page"
    return None


def fill_in(reply: str, listed: str) -> str:
    """`reply` with every <role "name"> as its #N in the element list `listed`
    (<role "name" 2>: the second one of that name; <role "">: one with no name)."""

    def number(m: re.Match) -> str:
        role, name, nth = m[1], m[2], int(m[3] or 1)
        found = re.findall(
            rf'^#(\d+) {role}(?: =)? "{re.escape(name)}"' if name else rf'^#(\d+) {role}(?: = "[^"\n]*")? @',
            listed,
            re.M,
        )
        assert len(found) >= nth, f"no {m[0]} in:\n{listed}"
        return "#" + found[nth - 1]

    def point(m: re.Match) -> str:  # @<role "name">: the centre of that element, for a scroll or click
        found = re.findall(rf'^#\d+ {m[1]}(?: =)? "{re.escape(m[2])}".* @(\d+),(\d+)$', listed, re.M)
        assert found, f"no {m[0]} in:\n{listed}"
        return " ".join(found[0])

    reply = re.sub(r'@<(\w+) "([^"]+)">', point, reply)
    return re.sub(r'<(\w+) "([^"]*)"(?: (\d+))?>', number, reply)


class Solver:
    """--check: stands in for the model and writes the known solution."""

    name, timing, coordinate_space = "check", None, "pixels"

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)

    async def stream(self, messages, **kw):
        yield fill_in(self.replies.pop(0) if self.replies else 'done "ok"', messages[-1].content) + "\n"


async def run_one(browser: Browser, provider, task: str, page: str, want: dict, rules: dict, args) -> dict:
    await browser.open(page)
    clock, decider = SessionClock(), FakeDecider({"risk": 0, "step_done": 0.9})
    screen, contexts = Screen(browser, clock), []
    await screen.show()

    async def yes(cmd, verdict) -> bool:  # the pages are made up: nothing to protect
        return True

    brain = Brain(
        provider=provider,
        decider=decider,
        ring=screen.ring,
        executor=screen,
        gate=SafetyGate(decider, live=True, confirm=yes, platform="macos"),
        clock=clock,
        killswitch=screen.killswitch,
        elements=screen.elements,
        printer=print if args.verbose else (lambda msg: None),
        config=BrainConfig(
            dry_run=False,
            max_turns=args.turns,
            max_seconds=args.seconds,
            verify_done=False,
            early_done_threshold=None,
            replan_check=False,
            app_client=True,
            platform="macos",
            ui_rules=rules,
        ),
    )
    brain._log = lambda kind, **d: contexts.append(d["context"]) if kind == "turn" else None
    result = await brain.run(task)
    state = await browser.js("state()")
    return dict(
        ok={k: state.get(k) for k in want} == want,
        status=result.status,
        turns=result.turns,
        error=str(result.error or "")[:200],
        shown=any(rule in c for c in contexts for rule in rules.values()),
    )


def mcnemar(better: int, worse: int) -> float:
    """Two-sided exact test on the pairs where only one side succeeded."""
    n = better + worse
    tail = sum(math.comb(n, i) for i in range(min(better, worse) + 1)) / 2**n
    return min(1.0, 2 * tail)


def summary(rows: list[dict]) -> str:
    out = [f"{'page':<18}{'pairs':>6}{'without':>9}{'with':>7}{'better':>8}{'worse':>7}{'p':>7}{'turns':>13}"]
    for page in dict.fromkeys(r["page"] for r in rows):
        mine = [r for r in rows if r["page"] == page]
        off, on = [r["off"] for r in mine], [r["on"] for r in mine]
        better = sum(b["ok"] and not a["ok"] for a, b in zip(off, on))
        worse = sum(a["ok"] and not b["ok"] for a, b in zip(off, on))
        turns = "/".join(f"{sum(r['turns'] for r in side) / len(side):.1f}" for side in (off, on))
        out.append(
            f"{page:<18}{len(mine):>6}{sum(r['ok'] for r in off):>9}{sum(r['ok'] for r in on):>7}"
            f"{better:>8}{worse:>7}{mcnemar(better, worse):>7.3f}{turns:>13}"
        )
    return "\n".join(out)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="solve every page without a model")
    ap.add_argument("--model", default="", help="planner, such as ollama:MODEL (address: your Freefall settings)")
    ap.add_argument("--runs", type=int, default=20, help="pairs per page")
    ap.add_argument("--page", action="append", choices=list(TASKS), help="only this page (repeatable)")
    ap.add_argument("--rules", choices=("candidates", "shipped"), default="candidates")
    ap.add_argument("--turns", type=int, default=12)
    ap.add_argument("--seconds", type=float, default=180)
    ap.add_argument("--browser", default="")
    ap.add_argument("--out", type=Path, help="write every run as JSON")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    if not args.check and not args.model:
        ap.error("name a --model, or use --check")
    pages = args.page or list(TASKS)
    async with Browser(find_browser(args.browser)) as browser:
        if args.check:
            bad = 0
            for page in pages:
                for task, want, replies in TASKS[page]:
                    got = await run_one(browser, Solver(replies), task, page, want, CANDIDATES, args)
                    bad += not got["ok"]
                    print(f"{'ok  ' if got['ok'] else 'FAIL'} {page}: {task} {'' if got['ok'] else got}")
            return 1 if bad else 0
        rules = CANDIDATES if args.rules == "candidates" else dict(RULES)
        provider, rows = get_provider(args.model, load_config()), []
        for page in pages:
            for i in range(args.runs):
                task, want, _ = TASKS[page][i % len(TASKS[page])]
                row: dict = dict(page=page, task=task)
                for side in ("off", "on") if i % 2 == 0 else ("on", "off"):
                    row[side] = await run_one(browser, provider, task, page, want, rules if side == "on" else {}, args)
                    if row[side]["status"] == "error":
                        raise SystemExit(f"the model call failed, nothing is counted: {row[side]['error']}")
                rows.append(row)
                print(f"{page} {i + 1}/{args.runs}: off={row['off']['ok']} on={row['on']['ok']}", file=sys.stderr)
                if args.out:
                    args.out.write_text(json.dumps(dict(model=args.model, rows=rows), indent=1), encoding="utf-8")
        print(f"{args.model}, {args.runs} pairs per page, at most {args.turns} turns\n{summary(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
