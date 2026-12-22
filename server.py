import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from network import DISCOVERY_REQUEST, MAX_MESSAGE, ROOT, TCP_PORT, UDP_PORT, packet, read_message

LOG = logging.getLogger("quiz")
OPTIONS = "ABCD"
BONUSES = (30, 20, 10)


@dataclass(frozen=True)
class Question:
    text: str
    options: list[str]
    correct: str
    seconds: int


def load_questions(path=ROOT / "questions.json"):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows or len(rows) > 100:
        raise ValueError("questions.json must contain a list of 1 to 100 questions.")
    questions = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Question {number} must be an object.")
        text, choices = row.get("text"), row.get("options")
        answer, seconds = row.get("correct"), row.get("seconds", 15)
        if (
            not isinstance(text, str) or not 1 <= len(text.strip()) <= 250
            or not isinstance(choices, list) or len(choices) != 4
            or any(not isinstance(choice, str) or not 1 <= len(choice.strip()) <= 120 for choice in choices)
            or answer not in list(OPTIONS)
            or type(seconds) is not int or not 1 <= seconds <= 300
        ):
            raise ValueError(f"Invalid text, options, answer, or time for question {number}.")
        questions.append(Question(text.strip(), [choice.strip() for choice in choices], answer, seconds))
    return questions


@dataclass
class Player:
    name: str
    writer: asyncio.StreamWriter
    score: int = 0


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, game):
        self.game = game
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        if data == DISCOVERY_REQUEST and self.game.phase == "lobby":
            self.transport.sendto(
                packet("QUIZ_ROOM", name=self.game.name, port=self.game.port, locked=self.game.locked),
                address,
            )


class QuizServer:
    def __init__(self, questions, on_event=lambda event: None, name="CN Lab Quiz"):
        self.questions = questions
        self.on_event = on_event
        self.name = name
        self.phase = "lobby"
        self.locked = False
        self.players = {}
        self.connections = set()
        self.handlers = set()
        self.answers = {}
        self.total = 0
        self.index = -1
        self.question_id = 0
        self.deadline = 0
        self.opened = 0
        self.timer = None
        self.tcp = None
        self.udp = None
        self.port = None
        self.last_result = None

    async def listen(self, host="0.0.0.0", port=TCP_PORT, tls=None, discovery_port=UDP_PORT):
        self.tcp = await asyncio.start_server(
            self.handle_client, host, port, ssl=tls, limit=MAX_MESSAGE,
            ssl_handshake_timeout=5 if tls else None,
        )
        self.port = self.tcp.sockets[0].getsockname()[1]
        if discovery_port is not None:
            try:
                self.udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                    lambda: Discovery(self), local_addr=(host, discovery_port)
                )
            except OSError as error:
                LOG.warning("UDP discovery unavailable: %s", error)
        self.notify()
        return self.port

    async def close(self):
        if self.timer:
            self.timer.cancel()
        if self.udp:
            self.udp.close()
        if self.tcp:
            self.tcp.close()
        for writer in list(self.connections):
            writer.close()
        handlers = self.handlers.copy()
        for handler in handlers:
            handler.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)
        if self.tcp:
            try:
                await asyncio.wait_for(self.tcp.wait_closed(), 1)
            except asyncio.TimeoutError:
                LOG.info("A connection was still closing when the host stopped.")

    def send(self, writer, message_type, **fields):
        if writer.is_closing():
            return
        if writer.transport.get_write_buffer_size() > 64_000:
            writer.close()
            return
        try:
            writer.write(packet(message_type, **fields))
        except OSError:
            writer.close()

    def standings(self):
        ordered = sorted(self.players.values(), key=lambda p: (-p.score, p.name.casefold()))
        rows, previous_score, rank = [], None, 0
        for position, player in enumerate(ordered, 1):
            if player.score != previous_score:
                rank = position
                previous_score = player.score
            rows.append({"name": player.name, "score": player.score, "rank": rank,
                         "connected": player.writer in self.connections})
        return rows

    def notify(self):
        self.on_event({
            "phase": self.phase, "locked": self.locked, "port": self.port,
            "discovery": self.udp is not None, "standings": self.standings(),
            "index": self.index, "total": self.total, "deadline": self.deadline,
            "submitted": len(self.answers), "expected": len(
                self.active_names().union(self.answers)
            ),
            "question": self.questions[self.index] if self.index >= 0 else None,
            "result": self.last_result,
        })

    def active_names(self):
        return {key for key, player in self.players.items() if player.writer in self.connections
                and not player.writer.is_closing()}

    def toggle_lock(self):
        if self.phase == "lobby":
            self.locked = not self.locked
            self.notify()

    def start(self, number):
        if self.phase == "lobby" and self.active_names() and 1 <= number <= len(self.questions):
            self.total = number
            self.locked = True
            self.open_question()

    def next_question(self):
        if self.phase == "between":
            self.open_question()

    def open_question(self):
        self.index += 1
        self.question_id += 1
        self.phase = "question"
        self.answers = {}
        self.last_result = None
        question = self.questions[self.index]
        self.opened = time.monotonic_ns()
        self.deadline = self.opened + question.seconds * 1_000_000_000
        self.timer = asyncio.get_running_loop().call_later(question.seconds, self.expire, self.question_id)
        for key in self.active_names():
            self.send(self.players[key].writer, "QUESTION", id=self.question_id,
                      number=self.index + 1, total=self.total, text=question.text,
                      options=question.options, seconds=question.seconds)
        self.notify()

    def expire(self, question_id):
        if self.phase != "question" or question_id != self.question_id:
            return
        remaining = (self.deadline - time.monotonic_ns()) / 1_000_000_000
        if remaining > 0:
            self.timer = asyncio.get_running_loop().call_later(remaining, self.expire, question_id)
        else:
            self.close_question("timer")

    def handle_answer(self, key, message):
        received = time.monotonic_ns()
        player = self.players[key]
        answer = message.get("option")
        message_id = message.get("id")
        if type(message_id) is not int or message_id != self.question_id:
            reason = "stale"
        elif self.phase != "question" or received >= self.deadline:
            reason = "closed"
        elif key in self.answers:
            reason = "duplicate"
        elif answer not in list(OPTIONS):
            reason = "invalid_option"
        else:
            reason = "accepted"
            self.answers[key] = (received, len(self.answers), answer)
        self.send(player.writer, "ANSWER_STATUS", id=message_id, status=reason)
        elapsed = (received - self.opened) / 1_000_000_000
        LOG.info("Q%s | %s | %s | %.3fs", self.question_id, player.name, reason, elapsed)
        if reason == "accepted":
            self.check_submitted()
            if self.phase == "question":
                self.notify()
        elif reason == "closed" and self.phase == "question":
            self.close_question("timer")

    def check_submitted(self):
        active = self.active_names()
        if self.phase == "question" and active and active.issubset(self.answers):
            self.close_question("all players submitted")

    def close_question(self, reason="host"):
        if self.phase != "question":
            return
        self.timer.cancel()
        correct = self.questions[self.index].correct
        order = sorted(
            (key for key, answer in self.answers.items() if answer[2] == correct),
            key=lambda key: self.answers[key][:2],
        )
        bonuses = dict(zip(order, BONUSES))
        counts = dict.fromkeys(OPTIONS, 0)
        feedback = {}
        for key, player in self.players.items():
            answer = self.answers.get(key)
            chosen = answer[2] if answer else None
            base = 100 if chosen == correct else 0
            bonus = bonuses.get(key, 0)
            points = base + bonus
            player.score += points
            if chosen:
                counts[chosen] += 1
                elapsed = (answer[0] - self.opened) / 1_000_000_000
                LOG.info("Q%s | %s | option %s | %.3fs | +%s points",
                         self.question_id, player.name, chosen, elapsed, points)
            feedback[key] = {"chosen": chosen, "base": base, "bonus": bonus, "points": points}
        LOG.info("Q%s closed: %s", self.question_id, reason)
        standings = self.standings()
        self.last_result = {"correct": correct, "counts": counts, "reason": reason}
        final = self.index + 1 == self.total
        self.phase = "final" if final else "between"
        winners = [row["name"] for row in standings if row["rank"] == 1]
        for key, player in self.players.items():
            if player.writer in self.connections:
                self.send(player.writer, "QUESTION_RESULT", id=self.question_id,
                          number=self.index + 1, correct=correct, counts=counts,
                          feedback=feedback[key], standings=standings)
                if final:
                    self.send(player.writer, "GAME_OVER", standings=standings, winners=winners)
        self.notify()

    def reset(self):
        if self.phase != "final":
            return
        active = self.active_names()
        self.players = {key: player for key, player in self.players.items() if key in active}
        self.phase = "lobby"
        self.locked = False
        self.index = -1
        self.total = 0
        self.answers = {}
        self.last_result = None
        for player in self.players.values():
            player.score = 0
            self.send(player.writer, "LOBBY_RESET")
        self.notify()

    async def handle_client(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        self.connections.add(writer)
        key, joined = None, False
        try:
            message = await asyncio.wait_for(read_message(reader), 8)
            if message is None:
                return
            name = message.get("name")
            if message["type"] != "JOIN" or not isinstance(name, str) or not 1 <= len(name.strip()) <= 24 or not name.strip().isprintable():
                self.send(writer, "ERROR", message="Enter a name with 1 to 24 visible characters.")
                return
            name = name.strip()
            key = name.casefold()
            if self.phase != "lobby" or self.locked:
                self.send(writer, "ERROR", message="This room is locked.")
                return
            if key in self.players:
                self.send(writer, "ERROR", message="That name is already in use.")
                return
            if len(self.players) >= 20:
                self.send(writer, "ERROR", message="The room is full (20 players).")
                return
            self.players[key] = Player(name, writer)
            joined = True
            self.send(writer, "JOIN_OK", name=name, room=self.name)
            self.notify()
            while (message := await read_message(reader)) is not None:
                if message["type"] == "ANSWER":
                    self.handle_answer(key, message)
                else:
                    self.send(writer, "ERROR", message="Unknown player message.")
        except (ConnectionError, OSError, ValueError, asyncio.TimeoutError) as error:
            LOG.info("Connection ended: %s", error)
        finally:
            self.connections.discard(writer)
            if joined:
                if self.phase == "lobby":
                    self.players.pop(key, None)
                self.check_submitted()
                self.notify()
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1)
            except (OSError, asyncio.TimeoutError):
                pass
            finally:
                self.handlers.discard(task)
