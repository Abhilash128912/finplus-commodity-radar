import socket
import pytest
import requests
import httpx
from src.utils.network_guard import NetworkBlockedError

def test_outbound_socket_strictly_blocked():
    """Verify that any attempt to open an external socket raises NetworkBlockedError."""
    s = socket.socket()
    with pytest.raises(NetworkBlockedError):
        s.connect(("8.8.8.8", 53))

def test_outbound_requests_strictly_blocked():
    """Verify that any unmocked requests call raises NetworkBlockedError."""
    with pytest.raises(NetworkBlockedError):
        requests.get("https://ntfy.sh/test", timeout=1)

def test_outbound_httpx_strictly_blocked():
    """Verify that any unmocked httpx call raises NetworkBlockedError."""
    with pytest.raises(NetworkBlockedError):
        httpx.get("https://api.indstocks.com/test", timeout=1)

