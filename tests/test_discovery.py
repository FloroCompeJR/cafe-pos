from __future__ import annotations

import json
import socket
import time

from server.discovery import DiscoveryResponder


def _free_udp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_udp_discovery_responder_answers_broadcast():
    port = _free_udp_port()
    responder = DiscoveryResponder(port, 8090, lambda: "Brew & Bean Cafe")
    responder.start()
    try:
        time.sleep(0.3)
        assert responder.error is None
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3.0)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        request = json.dumps({"cafepos": "discover", "v": 1}).encode()
        reply = None
        for _ in range(3):  # UDP is lossy under load — be forgiving once in a while
            sock.sendto(request, ("127.0.0.1", port))
            try:
                data, _ = sock.recvfrom(4096)
                reply = json.loads(data.decode())
                break
            except socket.timeout:
                continue
        assert reply is not None, "no discovery reply received"
        data = json.dumps(reply).encode()
        assert reply["cafepos"] == "server"
        assert reply["name"] == "Brew & Bean Cafe"
        assert reply["port"] == 8090 and reply["protocol"] == 1 and reply["version"]
        assert isinstance(reply["hosts"], list) and reply["host"]
        # unrelated packets are ignored
        sock.sendto(b"hello there", ("127.0.0.1", port))
        sock.sendto(json.dumps({"cafepos": "something-else"}).encode(), ("127.0.0.1", port))
        # responder is still alive and answers another discovery
        sock.sendto(json.dumps({"cafepos": "discover", "v": 1}).encode(), ("127.0.0.1", port))
        data, _ = sock.recvfrom(4096)
        assert json.loads(data.decode())["cafepos"] == "server"
        sock.close()
    finally:
        responder.stop()
        responder.join(timeout=2)
    assert not responder.is_alive()
