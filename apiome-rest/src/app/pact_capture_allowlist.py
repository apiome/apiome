"""The addresses that may record into a workspace's capture sessions without an API key — RMK-6 (#7730).

An empty list, which every workspace starts with, means nobody may. The mock reads the list with
the workspace's limits (``apiome_mock.capture_access``); this module checks what is saved.
"""

from __future__ import annotations

import ipaddress
from typing import List, Sequence, Union

from .pact_capture import MAX_ALLOWED_CIDRS
from .repository_webhook_ip_allowlist import normalize_cidr

__all__ = ["capture_cidrs"]

_IPV4_MAPPED = ipaddress.IPv6Network("::ffff:0:0/96")


def _covers_everyone(networks: Sequence[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]) -> bool:
    """Whether the networks of either family together cover its whole address space.

    Merged first, so ``0.0.0.0/1`` with ``128.0.0.0/1`` counts as ``0.0.0.0/0``.
    """
    v4 = [network for network in networks if isinstance(network, ipaddress.IPv4Network)]
    v6 = [network for network in networks if isinstance(network, ipaddress.IPv6Network)]
    merged = [*ipaddress.collapse_addresses(v4), *ipaddress.collapse_addresses(v6)]
    return any(network.prefixlen == 0 for network in merged)


def capture_cidrs(values: Sequence[str], *, allow_any: bool = False) -> List[str]:
    """Check an allow-list and put it in the form it is stored in.

    Args:
        values: Addresses and networks as typed; a bare address means that one host.
        allow_any: The caller confirmed a list that covers every address.

    Returns:
        The canonical networks in the order given, each once.

    Raises:
        ValueError: An entry is not an address or network, has host bits or is an IPv4-mapped IPv6
            network; the list is too long; or it covers every address and ``allow_any`` is false.
    """
    cidrs = list(dict.fromkeys(normalize_cidr(value)[0] for value in values))
    if len(cidrs) > MAX_ALLOWED_CIDRS:
        raise ValueError(f"The allow-list may hold at most {MAX_ALLOWED_CIDRS} entries.")
    networks = [ipaddress.ip_network(cidr) for cidr in cidrs]
    for network in networks:
        # The mock compares such callers by their IPv4 address, so the entry would never match.
        if isinstance(network, ipaddress.IPv6Network) and network.subnet_of(_IPV4_MAPPED):
            raise ValueError(f"Write {network} as an IPv4 network.")
    if not allow_any and _covers_everyone(networks):
        raise ValueError(
            "This list lets every address record without an API key. Send confirm_any_address: true to save it."
        )
    return cidrs
