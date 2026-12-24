"""FREEFALL_MCP_ALLOWED_HOSTS extends the HTTP server's DNS-rebinding
allowlist beyond loopback (e.g. for a Tailscale Serve name in front of the
loopback port); without it, only loopback hosts are allowed."""

from freefall.mcp import build


def test_http_defaults_to_loopback_hosts(monkeypatch):
    monkeypatch.delenv("FREEFALL_MCP_ALLOWED_HOSTS", raising=False)
    m = build(http=True)
    ts = m.settings.transport_security
    assert ts.enable_dns_rebinding_protection is True
    assert ts.allowed_hosts == ["127.0.0.1:*", "localhost:*", "[::1]:*"]


def test_http_allowed_hosts_from_env(monkeypatch):
    monkeypatch.setenv(
        "FREEFALL_MCP_ALLOWED_HOSTS",
        "golurk.example.ts.net, golurk.example.ts.net:*",
    )
    m = build(http=True)
    hosts = m.settings.transport_security.allowed_hosts
    assert "127.0.0.1:*" in hosts
    assert "golurk.example.ts.net" in hosts
    assert "golurk.example.ts.net:*" in hosts
