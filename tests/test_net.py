"""A model address can't reach cloud metadata, however it is written, nor the private network on a public deploy."""

import pytest

from june_backend import config, net
from june_backend.schemas.llm import LLMModelCreate


@pytest.mark.parametrize(
    "host",
    [
        "169.254.169.254",
        "2852039166",  # the same, as one decimal number
        "0xA9FEA9FE",  # ... as hex
        "0251.0376.0251.0376",  # ... as octal parts
        "169.254.43518",  # ... BSD shorthand
        "[::ffff:169.254.169.254]",  # ... IPv4-mapped IPv6
        "metadata.google.internal.",  # trailing dot
        "METADATA",
        "100.100.100.200",
        "168.63.129.16",
        "[fd00:ec2::254]",
        "0.0.0.0",
    ],
)
def test_metadata_addresses_are_refused_in_any_spelling(host):
    assert net.refused_host(host.strip("[]") if host.startswith("[") else host)
    with pytest.raises(ValueError):
        LLMModelCreate(label="x", provider="openai_compatible", model_name="m", base_url=f"http://{host}/v1")


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "192.168.1.20", "10.0.0.5", "api.openai.com"])
def test_local_and_named_addresses_are_allowed_on_this_computer(host, monkeypatch):
    monkeypatch.setattr(config, "SERVERLESS", False)
    assert not net.refused_host(host)


@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.1.20", "10.0.0.5", "100.64.0.1", "2130706433"])
def test_private_addresses_are_refused_on_a_public_deploy(host, monkeypatch):
    monkeypatch.setattr(config, "SERVERLESS", True)
    assert net.refused_host(host)


async def test_a_name_that_points_at_a_refused_address_is_caught(monkeypatch):
    async def getaddrinfo(host, port, **kwargs):
        return [(2, 1, 6, "", ("169.254.169.254", 0))]

    class Loop:
        pass

    loop = Loop()
    loop.getaddrinfo = getaddrinfo
    monkeypatch.setattr(net.asyncio, "get_running_loop", lambda: loop)
    assert await net.refused_url("http://169.254.169.254.nip.io/v1")
