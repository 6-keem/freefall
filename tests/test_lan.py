"""local_networks: a model server on the user's own network counts as local
(safety/lan.py); a public one never does, whatever its name says."""

import asyncio

import httpx
import pytest

from freefall.config import Config, ConfigError, check_base_url, load_config
from freefall.providers import _http, get_provider
from freefall.safety import lan
from freefall.safety.egress import LocalOnlyError, is_local


def resolver(table):
    return lambda name: table.get(name, [])


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "localhost", "[::1]", "192.168.0.20", "10.1.2.3", "172.16.5.5", "169.254.1.1", "fd00::1", "fe80::1"],
)
def test_private_addresses_are_local(host):
    assert lan.host_is_local(host)


@pytest.mark.parametrize("host", ["8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:db8::1", "::ffff:8.8.8.8", "", None])
def test_public_addresses_are_not(host):
    assert not lan.host_is_local(host)


def test_a_name_counts_only_when_every_address_is_private():
    r = resolver(
        {
            "gpu-pc.local": ["192.168.0.20"],
            "evil.example": ["93.184.216.34"],
            "mixed.example": ["192.168.0.20", "93.184.216.34"],
        }
    )
    assert lan.host_is_local("gpu-pc.local", resolve=r)
    assert not lan.host_is_local("evil.example", resolve=r)
    assert not lan.host_is_local("mixed.example", resolve=r)
    assert not lan.host_is_local("unknown.example", resolve=r)  # does not resolve


def test_the_ranges_are_configurable():
    assert not lan.host_is_local("192.168.0.20", ["127.0.0.0/8"])
    assert lan.host_is_local("100.64.0.1", ["100.64.0.0/10"])
    with pytest.raises(ValueError, match="local_networks"):
        lan.networks(["not-a-range"])


def test_bad_ranges_in_the_config_are_refused(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('local_networks = ["192.168.0.0/33"]\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="local_networks"):
        load_config(path)


def test_http_to_a_lan_server_is_allowed_once_noted(capsys, monkeypatch):
    monkeypatch.delenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", raising=False)
    lan._noted.clear()
    check_base_url("ollama", "http://192.168.0.20:11434/v1")
    check_base_url("ollama", "http://192.168.0.20:11434/v1")
    assert capsys.readouterr().err.count("not encrypted") == 1
    with pytest.raises(ValueError, match="cleartext"):
        check_base_url("ollama", "http://93.184.216.34:11434/v1")


def test_local_only_and_keep_local_accept_a_lan_ollama():
    lan_cfg = Config(local_only=True, base_urls={"ollama": "http://192.168.0.20:11434/v1"})
    assert is_local("provider", "ollama:qwen3-vl:8b", lan_cfg)
    assert get_provider("ollama:qwen3-vl:8b", lan_cfg) is not None
    public = Config(local_only=True, base_urls={"ollama": "https://93.184.216.34/v1"})
    with pytest.raises(LocalOnlyError):
        get_provider("ollama:qwen3-vl:8b", public)


def test_a_name_resolving_to_a_public_address_is_refused(monkeypatch):
    monkeypatch.setattr(lan, "_resolve", resolver({"ollama.example": ["93.184.216.34"]}))
    cfg = Config(local_only=True, base_urls={"ollama": "https://ollama.example/v1"})
    with pytest.raises(LocalOnlyError):
        get_provider("ollama:qwen3-vl:8b", cfg)


def test_a_redirect_is_never_followed():
    hits = []

    def handler(request):
        hits.append(request.url.host)
        return httpx.Response(307, headers={"location": "https://93.184.216.34/v1/chat/completions"})

    async def go():
        c = _http.client("http://192.168.0.20:11434/v1")
        assert c.follow_redirects is False
        c._transport = httpx.MockTransport(handler)
        r = await c.post("http://192.168.0.20:11434/v1/chat/completions", json={})
        await _http.aclose_all()
        return r.status_code

    assert asyncio.run(go()) == 307 and hits == ["192.168.0.20"]
