"""LAN auto-discovery responder (UDP broadcast).

Tablets broadcast ``{"cafepos":"discover","v":1}`` to UDP port 47800. This
responder answers with the server's name, HTTP port and LAN addresses so the
tablet can offer a one-tap connect without typing an IP address.
"""
from __future__ import annotations

import json
import socket
import threading

from .config import DISCOVERY_MAGIC, PROTOCOL_VERSION, VERSION


def local_ipv4_addresses() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def primary_ipv4() -> str:
    ips = local_ipv4_addresses()
    return ips[0] if ips else "127.0.0.1"


class DiscoveryResponder(threading.Thread):
    def __init__(self, port: int, http_port: int, get_shop_name):
        super().__init__(name="cafepos-discovery", daemon=True)
        self.port = port
        self.http_port = http_port
        self.get_shop_name = get_shop_name
        # NB: don't call this '_stop' — threading.Thread uses that name for an internal method
        self._stop_event = threading.Event()
        self.sock: socket.socket | None = None
        self.error: str | None = None

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_BROADCAST"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.port))
            sock.settimeout(0.5)
            self.sock = sock
        except OSError as exc:
            self.error = str(exc)
            return
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = json.loads(data.decode("utf-8"))
                if not isinstance(msg, dict) or msg.get(DISCOVERY_MAGIC) != "discover":
                    continue
                reply = {
                    DISCOVERY_MAGIC: "server",
                    "name": self.get_shop_name() or "CafePOS",
                    "host": primary_ipv4(),
                    "hosts": local_ipv4_addresses(),
                    "port": self.http_port,
                    "version": VERSION,
                    "protocol": PROTOCOL_VERSION,
                }
                sock.sendto(json.dumps(reply).encode("utf-8"), addr)
            except (ValueError, OSError, UnicodeDecodeError):
                continue
        try:
            sock.close()
        except OSError:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
