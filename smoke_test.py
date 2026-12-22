import argparse
import asyncio
import socket
import ssl

from network import SERVER_NAME, find_room, host_tls, packet, player_tls, read_message
from server import Question, QuizServer


async def expect(reader, kind):
    message = await asyncio.wait_for(read_message(reader), 3)
    assert message and message["type"] == kind, message
    return message


async def run(secure, address):
    questions = [Question("Test question", ["One", "Two", "Three", "Four"], "B", seconds)
                 for seconds in (2, 2, 1)]
    host = QuizServer(questions)
    tls = player_tls() if secure else None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        discovery_port = probe.getsockname()[1]
    port = await host.listen("0.0.0.0", 0, host_tls() if secure else None, discovery_port)
    connections = []

    async def connect(name, reply="JOIN_OK"):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", port, ssl=tls, server_hostname=SERVER_NAME if tls else None
        )
        connections.append(writer)
        writer.write(packet("JOIN", name=name))
        return (reader, writer), await expect(reader, reply)

    async def answer(player, question, option, expected):
        reader, writer = player
        writer.write(packet("ANSWER", id=question, option=option))
        status = await expect(reader, "ANSWER_STATUS")
        assert status["status"] == expected, status

    try:
        if secure:
            for context, identity in ((tls, "wrong-name.local"), (ssl.create_default_context(), SERVER_NAME)):
                try:
                    _, writer = await asyncio.open_connection(
                        "127.0.0.1", port, ssl=context, server_hostname=identity
                    )
                except ssl.SSLCertVerificationError:
                    continue
                writer.close()
                raise AssertionError("Invalid TLS identity/trust was accepted.")
            print("PASS: TLS rejects wrong hostnames and untrusted certificates.")

        _, found_port, room, locked = await asyncio.to_thread(find_room, 2, address, discovery_port)
        assert (found_port, room, locked) == (port, "CN Lab Quiz", False)
        print(f"PASS: UDP discovery using {address}.")

        first, _ = await connect("A")
        second, _ = await connect("B")
        third, _ = await connect("C")
        players = [first, second, third]
        _, error = await connect("a", "ERROR")
        assert "already in use" in error["message"]
        host.toggle_lock()
        _, error = await connect("Late join", "ERROR")
        assert "locked" in error["message"]

        host.start(3)
        received = [await expect(reader, "QUESTION") for reader, _ in players]
        assert received[0] == received[1] == received[2] and "correct" not in received[0]
        number = received[0]["id"]
        await answer(first, number, "A", "accepted")
        await answer(first, number, "B", "duplicate")
        await answer(second, number, "B", "accepted")
        await answer(third, number, "B", "accepted")
        results = [await expect(reader, "QUESTION_RESULT") for reader, _ in players]
        assert [result["feedback"]["points"] for result in results] == [0, 130, 120]
        assert results[0]["counts"] == {"A": 1, "B": 2, "C": 0, "D": 0}

        host.next_question()
        for reader, _ in players:
            current = await expect(reader, "QUESTION")
        await answer(first, number, "B", "stale")
        await answer(first, current["id"], "X", "invalid_option")
        host.close_question()
        for reader, _ in players:
            result = await expect(reader, "QUESTION_RESULT")
            assert result["feedback"]["chosen"] is None

        host.next_question()
        for reader, _ in players:
            current = await expect(reader, "QUESTION")
        await answer(second, current["id"], "B", "accepted")
        third[1].close()
        for reader, _ in players[:2]:
            await expect(reader, "QUESTION_RESULT")
            final = await expect(reader, "GAME_OVER")
            assert final["winners"] == ["B"]
            assert [(row["name"], row["score"]) for row in final["standings"]] == [
                ("B", 260), ("C", 120), ("A", 0)
            ]
        await answer(first, current["id"], "B", "closed")
        host.close_question()
        host.reset()
        for reader, _ in players[:2]:
            await expect(reader, "LOBBY_RESET")
        assert sum(row["score"] for row in host.standings()) == 0
        await connect("D")
        print("PASS: room/name locks, scoring, duplicate/stale/late rejection, "
              "early close, timeout, disconnect, automatic winner, and new game.")
    finally:
        for writer in connections:
            writer.close()
        await host.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tls", action="store_true")
    parser.add_argument("--broadcast", nargs="?", const="255.255.255.255", default="127.0.0.1",
                        metavar="ADDRESS", help="optionally test a broadcast address")
    args = parser.parse_args()
    asyncio.run(run(args.tls, args.broadcast))
