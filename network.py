import asyncio
import json
import socket
import ssl
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TCP_PORT = 5050
UDP_PORT = 5051
SERVER_NAME = "quiz-host.local"
CERTIFICATE = ROOT / "certs" / "host.crt"
PRIVATE_KEY = ROOT / "certs" / "host.key"
DISCOVERY_REQUEST = b"DISCOVER_QUIZ"
MAX_MESSAGE = 16_384


def packet(message_type, **fields):
    return (json.dumps({"type": message_type, **fields}, ensure_ascii=False) + "\n").encode("utf-8")


async def read_message(reader):
    line = await reader.readline()
    if not line:
        return None
    if len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
        raise ValueError("Invalid message length or framing.")
    message = json.loads(line)
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ValueError("Expected a JSON message with a type.")
    return message


def host_tls():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(CERTIFICATE, PRIVATE_KEY)
    return context


def player_tls():
    context = ssl.create_default_context(cafile=str(CERTIFICATE))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def find_room(timeout=2.0, broadcast="255.255.255.255", discovery_port=UDP_PORT):
    """Return the first valid LAN reply. Joining is a separate TCP operation."""
    import time

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            client.sendto(DISCOVERY_REQUEST, (broadcast, discovery_port))
        except OSError as error:
            raise OSError("LAN discovery unavailable. Enter the host IP and port manually.") from error
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("No room found. Enter the host IP and port manually.")
            client.settimeout(remaining)
            try:
                data, sender = client.recvfrom(1024)
            except socket.timeout:
                raise TimeoutError("No room found. Enter the host IP and port manually.") from None
            try:
                reply = json.loads(data)
            except (ValueError, UnicodeError):
                continue
            if (
                isinstance(reply, dict)
                and reply.get("type") == "QUIZ_ROOM"
                and isinstance(reply.get("name"), str)
                and type(reply.get("port")) is int
                and 1 <= reply["port"] <= 65535
                and type(reply.get("locked")) is bool
            ):
                return sender[0], reply["port"], reply["name"], reply["locked"]


class BackgroundLoop:

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        pending = asyncio.all_tasks(self.loop)
        for task in pending:
            task.cancel()
        self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.run_until_complete(self.loop.shutdown_default_executor())
        self.loop.close()

    def submit(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def call(self, function, *args):
        self.loop.call_soon_threadsafe(function, *args)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.worker.join(timeout=3)
