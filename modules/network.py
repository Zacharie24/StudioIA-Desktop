"""Utilitaires HTTP resilients pour les APIs externes sous Windows."""

import socket
import threading
from contextlib import contextmanager

import requests

_DNS_LOCK = threading.RLock()


@contextmanager
def _prefer_ipv4():
    """Evite les timeouts quand IPv6 est annonce mais non routable."""
    original = socket.getaddrinfo

    def ipv4_first(*args, **kwargs):
        addresses = original(*args, **kwargs)
        ipv4 = [address for address in addresses if address[0] == socket.AF_INET]
        return ipv4 or addresses

    with _DNS_LOCK:
        socket.getaddrinfo = ipv4_first
        try:
            yield
        finally:
            socket.getaddrinfo = original


def get(url, **kwargs):
    """requests.get avec résolution IPv4 préférentielle et timeout explicite."""
    kwargs.setdefault("timeout", (3, 8))
    with _prefer_ipv4():
        return requests.get(url, **kwargs)
