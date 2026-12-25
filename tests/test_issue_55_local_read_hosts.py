"""Issue #55: a local read gives only the text of pages allowed_hosts allows."""

from freefall.server import supervise

from test_issue_15_supervised import _clean
from test_local_read import chunks, item, read, reading, refused

assert _clean  # the autouse fixture of issue 15 applies here too

CHROME = "com.google.Chrome"
OK, BAD = "www.example.com", "evil.example"


def on(text, *hosts):
    return item(text) | dict(hosts=list(hosts))


def got(monkeypatch, texts, patterns=(OK,), **reply):
    """(the supervisor's reply, the text a local program gets or None)"""
    out = []

    async def body(mcp, s, asked):
        s.cfg.allowed_hosts = list(patterns)
        status = await read(mcp)
        kept = [r for r in s.supervised.values() if isinstance(r, supervise.LocalRead)]
        assert bool(kept) == (status["state"] != "refused")
        out.extend([status, "\n".join([p["text"] for p in await chunks(s, status["task_id"])]) if kept else None])

    reading(monkeypatch, reply=dict(texts=texts) | reply)(body)
    return out


def test_only_pages_on_an_allowed_site_are_kept(monkeypatch):
    texts = [
        item("Other tab"),
        on("mine", OK),
        on("theirs", BAD),
        on("unknown"),
        on("frame", OK, BAD),
        on("framed", BAD, OK),
    ]
    status, text = got(monkeypatch, texts, bundle=CHROME)
    assert text == "mine" and status["local_complete"] is False
    status, text = got(monkeypatch, texts[:2] + [on("inner", OK, "WWW.example.com.")], bundle=CHROME)
    assert text == "mine\ninner" and status["local_complete"] is True
    assert got(monkeypatch, [on("a", "www.example.foo.ac.jp")], ["www.example.*.ac.jp"], bundle=CHROME)[1] == "a"


def test_nothing_allowed_is_refused(monkeypatch):
    for texts in ([on("theirs", BAD)], [on("unknown")], [item("from the picture")]):
        status, text = got(monkeypatch, texts, bundle=CHROME)
        refused(status, "site_not_allowed")
        assert text is None


def test_a_client_that_names_no_app_is_refused(monkeypatch):
    refused(got(monkeypatch, [item("theirs")])[0], "client_cannot_read")


def test_other_apps_and_no_allowed_hosts_read_as_before(monkeypatch):
    assert got(monkeypatch, [item("a"), on("b", BAD)], bundle="com.apple.Notes")[1] == "a\nb"
    texts = [item("tab"), on("theirs", BAD), on("unknown")]
    for reply in (dict(bundle=CHROME), {}):
        status, text = got(monkeypatch, texts, [], **reply)
        assert text == "tab\ntheirs\nunknown" and status["local_complete"] is True
