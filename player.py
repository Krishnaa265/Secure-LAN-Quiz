import argparse
import asyncio
import queue
import ssl
import time
import tkinter as tk
from tkinter import ttk

from network import BackgroundLoop, MAX_MESSAGE, SERVER_NAME, TCP_PORT, find_room, packet, player_tls, read_message
from ui import block, fill_board, scoreboard, seconds_left, setup


class PlayerConnection:
    def __init__(self, emit):
        self.emit = emit
        self.writer = None

    async def connect(self, address, port, name, plaintext):
        writer = None
        try:
            tls = None if plaintext else player_tls()
            reader, writer = await asyncio.wait_for(asyncio.open_connection(
                address, port, ssl=tls, server_hostname=SERVER_NAME if tls else None, limit=MAX_MESSAGE
            ), 5)
            self.writer = writer
            writer.write(packet("JOIN", name=name))
            await writer.drain()
            first = await asyncio.wait_for(read_message(reader), 5)
            if first is not None:
                self.emit(first)
                if first["type"] == "JOIN_OK":
                    while (message := await read_message(reader)) is not None:
                        self.emit(message)
        except ssl.SSLError as error:
            self.emit({"type": "ERROR", "message": f"TLS connection failed: {error}"})
        except FileNotFoundError:
            self.emit({"type": "ERROR", "message": "Copy the host's certs/host.crt into the player's certs folder."})
        except (OSError, asyncio.TimeoutError, ValueError) as error:
            self.emit({"type": "ERROR", "message": f"Connection failed: {error}"})
        finally:
            self.writer = None
            if writer:
                writer.close()
            self.emit({"type": "DISCONNECTED"})
            if writer:
                try:
                    await asyncio.wait_for(writer.wait_closed(), 1)
                except (OSError, asyncio.TimeoutError):
                    pass

    async def discover(self):
        try:
            address, port, room, locked = await asyncio.to_thread(find_room)
        except OSError as error:
            self.emit({"type": "DISCOVERY_ERROR", "message": str(error)})
        else:
            self.emit({"type": "ROOM", "address": address, "port": port, "room": room, "locked": locked})

    def answer(self, question_id, option):
        if self.writer and not self.writer.is_closing():
            try:
                self.writer.write(packet("ANSWER", id=question_id, option=option))
            except OSError:
                self.writer.close()


class PlayerWindow:
    def __init__(self, root, plaintext):
        self.root = root
        self.plaintext = plaintext
        self.events = queue.Queue()
        self.network = BackgroundLoop()
        self.connection = PlayerConnection(self.events.put)
        self.name = None
        self.current = None
        self.last_answered = ""
        self.deadline = 0
        self.can_answer = False
        self.join_pending = False
        self.discover_pending = False
        setup(root, "CN Quiz | Player", "860x620")
        self.main = ttk.Frame(root, padding=22)
        self.main.pack(fill="both", expand=True)
        block(self.main, text="CN Quiz · Player", style="Title.TLabel").pack(anchor="w")
        self.status = tk.StringVar(self.root, value="Plaintext practice on this laptop" if plaintext else "Join a quiz on your LAN")
        block(self.main, self.status, wraplength=770).pack(anchor="w", pady=(4, 16))
        self.build_join()
        self.build_game()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll()

    def build_join(self):
        self.join_area = ttk.Frame(self.main)
        self.join_area.pack(fill="x")
        self.display_name = tk.StringVar(self.root)
        self.address = tk.StringVar(self.root, value="127.0.0.1")
        self.port = tk.StringVar(self.root, value=str(TCP_PORT))
        for row, (label, variable) in enumerate((("Name", self.display_name), ("Host IP", self.address), ("TCP port", self.port))):
            ttk.Label(self.join_area, text=label).grid(row=row, column=0, sticky="w", pady=6, padx=(0, 12))
            ttk.Entry(self.join_area, textvariable=variable, width=29).grid(row=row, column=1, sticky="w")
        self.join = ttk.Button(self.join_area, text="Join", style="Accent.TButton", command=self.join_room)
        self.join.grid(row=3, column=1, sticky="w", pady=10)
        self.find = ttk.Button(self.join_area, text="Find on LAN", command=self.discover)
        if not self.plaintext:
            self.find.grid(row=3, column=2, sticky="w", padx=10)

    def build_game(self):
        self.game_area = ttk.Frame(self.main)
        self.play_area = ttk.Frame(self.game_area)
        self.play_area.pack(side="left", fill="both", expand=True, padx=(0, 16))
        self.side_area = ttk.Frame(self.game_area, width=295)

        self.game_heading = tk.StringVar(self.root)
        self.timer_text = tk.StringVar(self.root)
        self.question_text = tk.StringVar(self.root)
        self.feedback = tk.StringVar(self.root)
        block(self.play_area, self.game_heading, style="Heading.TLabel").pack(anchor="w")
        block(self.play_area, self.timer_text).pack(anchor="w", pady=(6, 8))
        block(self.play_area, self.question_text, style="Heading.TLabel", wraplength=440).pack(anchor="w")
        self.options_area = ttk.Frame(self.play_area)
        self.choice = tk.StringVar(self.root)
        self.choices = []
        for letter in "ABCD":
            radio = ttk.Radiobutton(self.options_area, variable=self.choice, value=letter)
            radio.pack(anchor="w", fill="x")
            self.choices.append(radio)
        self.submit = ttk.Button(self.options_area, text="Submit Answer", style="Accent.TButton", command=self.submit_answer)
        self.submit.pack(anchor="w", pady=8)
        block(self.play_area, self.feedback, wraplength=430).pack(anchor="w", pady=(12, 0))

        self.previous = tk.StringVar(self.root)
        self.rank = tk.StringVar(self.root)
        block(self.side_area, text="Leaderboard", style="Heading.TLabel").pack(anchor="w")
        block(self.side_area, self.rank).pack(anchor="w", pady=(4, 8))
        self.board = scoreboard(self.side_area)
        self.board.pack(fill="x")
        block(self.side_area, self.previous, wraplength=280).pack(anchor="w", pady=(10, 0))

    def join_room(self):
        name, address = self.display_name.get().strip(), self.address.get().strip()
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.status.set("Enter a TCP port from 1 to 65535.")
            return
        if not name or not address:
            self.status.set("Enter your name and the host IP.")
            return
        if self.plaintext and address != "127.0.0.1":
            self.status.set("Use 127.0.0.1 for the plaintext practice run.")
            return
        self.status.set(f"Connecting to {address}:{port}…")
        self.join_pending = True
        self.buttons()
        self.network.submit(self.connection.connect(address, port, name, self.plaintext))

    def discover(self):
        self.status.set("Looking for a quiz host…")
        self.discover_pending = True
        self.buttons()
        self.network.submit(self.connection.discover())

    def buttons(self):
        busy = self.join_pending or self.discover_pending
        self.join.state(["disabled"] if busy else ["!disabled"])
        self.find.state(["disabled"] if busy else ["!disabled"])

    def answer_buttons(self):
        controls = [self.submit, *self.choices]
        for control in controls:
            control.state(["!disabled"] if self.can_answer else ["disabled"])

    def submit_answer(self):
        if self.can_answer and self.choice.get():
            self.can_answer = False
            self.answer_buttons()
            self.status.set("Sending answer…")
            self.network.call(self.connection.answer, self.current, self.choice.get())
        elif self.can_answer:
            self.status.set("Select an option before submitting.")

    def wait_for_host(self):
        self.current = None
        self.last_answered = ""
        self.can_answer = False
        self.game_heading.set("Waiting for the host to start")
        for item in (self.timer_text, self.question_text, self.feedback, self.rank, self.previous):
            item.set("")
        fill_board(self.board, [])
        self.options_area.pack_forget()
        self.side_area.pack_forget()

    def show_question(self, message):
        self.current = message["id"]
        self.deadline = time.monotonic_ns() + message["seconds"] * 1_000_000_000
        self.game_heading.set(f"Question {message['number']} of {message['total']}")
        self.question_text.set(message["text"])
        self.feedback.set("")
        self.choice.set("")
        for letter, widget, text in zip("ABCD", self.choices, message["options"]):
            label = f"{letter}. {text}"
            widget.config(text=label)
        self.options_area.pack(anchor="w", fill="x", pady=(8, 0))
        if message["number"] == 1:
            self.side_area.pack_forget()
        else:
            self.side_area.pack(side="right", anchor="n")
            self.previous.set(self.last_answered or "No answered questions yet.")
        self.can_answer = True
        self.answer_buttons()
        self.status.set("Choose an option, then submit.")
        self.tick()

    def show_result(self, message):
        self.current = None
        self.can_answer = False
        self.answer_buttons()
        self.timer_text.set("")
        result = message["feedback"]
        if result["chosen"] is None:
            feedback = "No answer · +0 points"
        elif result["base"]:
            feedback = f"Correct · +{result['points']} points (100 correct + {result['bonus']} speed bonus)"
        else:
            feedback = "Incorrect · +0 points"
        chosen = result["chosen"] or "—"
        summary = f"Q{message['number']} · You chose {chosen} · Correct option {message['correct']}\n{feedback}"
        if result["chosen"] is not None:
            self.last_answered = summary
        self.feedback.set(summary)
        self.previous.set("")
        self.side_area.pack(side="right", anchor="n")
        self.update_standings(message["standings"])
        self.status.set("Question closed. Waiting for the host.")

    def update_standings(self, rows):
        fill_board(self.board, rows, self.name)
        mine = next((row for row in rows if row["name"] == self.name), None)
        self.rank.set(f"Your score: {mine['score']}  ·  Rank: {mine['rank']}" if mine else "")

    def handle(self, event):
        kind = event["type"]
        if kind == "JOIN_OK":
            self.name = event["name"]
            self.join_pending = False
            self.join_area.pack_forget()
            self.game_area.pack(fill="both", expand=True)
            self.status.set(f"{event['room']}  ·  Joined as {self.name}")
            self.wait_for_host()
        elif kind == "DISCONNECTED":
            if self.name:
                self.status.set("Disconnected from the host.")
            self.name = None
            self.join_pending = False
            self.wait_for_host()
            self.game_area.pack_forget()
            self.join_area.pack(fill="x")
            self.buttons()
        elif kind == "ROOM":
            self.discover_pending = False
            self.address.set(event["address"])
            self.port.set(event["port"])
            state = "Room locked" if event["locked"] else "Ready to join"
            self.status.set(f"Found {event['room']} · {state}")
            self.buttons()
        elif kind in ("ERROR", "DISCOVERY_ERROR"):
            self.status.set(event["message"])
            if kind == "DISCOVERY_ERROR":
                self.discover_pending = False
                self.buttons()
        elif kind == "QUESTION":
            self.show_question(event)
        elif kind == "ANSWER_STATUS" and event["id"] == self.current:
            status = event["status"]
            if status in ("accepted", "duplicate"):
                self.status.set("Answer submitted. Your result appears when the question closes.")
            elif status == "closed":
                self.status.set("This question has closed.")
            else:
                self.can_answer = seconds_left(self.deadline) > 0
                self.answer_buttons()
                self.status.set("Answer rejected. Check your selection.")
        elif kind == "QUESTION_RESULT":
            self.show_result(event)
        elif kind == "GAME_OVER":
            self.game_heading.set("Quiz complete")
            self.status.set(f"Winner(s): {', '.join(event['winners'])}")
            self.update_standings(event["standings"])
        elif kind == "LOBBY_RESET":
            self.status.set("A new lobby is open.")
            self.wait_for_host()

    def tick(self):
        if self.current is not None:
            remaining = seconds_left(self.deadline)
            self.timer_text.set(f"{remaining} s left")
            if not remaining and self.can_answer:
                self.can_answer = False
                self.answer_buttons()

    def poll(self):
        while True:
            try:
                self.handle(self.events.get_nowait())
            except queue.Empty:
                break
        self.tick()
        self.poll_id = self.root.after(75, self.poll)

    def close(self):
        self.root.after_cancel(self.poll_id)
        self.network.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo-plaintext", action="store_true")
    args = parser.parse_args()
    root = tk.Tk()
    PlayerWindow(root, args.demo_plaintext)
    root.mainloop()

if __name__ == "__main__":
    main()
