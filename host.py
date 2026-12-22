import argparse
import logging
import queue
import tkinter as tk
from concurrent.futures import TimeoutError as FutureTimeout
from tkinter import messagebox, ttk

from network import BackgroundLoop, TCP_PORT, UDP_PORT, host_tls, lan_ip
from server import QuizServer, load_questions
from ui import block, fill_board, scoreboard, seconds_left, setup


class HostWindow:
    def __init__(self, root, questions, port, tls):
        self.root = root
        self.events = queue.Queue()
        self.network = BackgroundLoop()
        self.server = QuizServer(questions, self.events.put)
        self.state = None
        self.poll_id = None
        self.tls = tls is not None
        self.address = lan_ip() if self.tls else "127.0.0.1"
        self.startup = self.network.submit(self.server.listen(
            "0.0.0.0" if self.tls else "127.0.0.1", port, tls,
            discovery_port=UDP_PORT if self.tls else None
        ))

        setup(root, "CN Quiz | Host", "850x640")
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill="both", expand=True)
        block(frame, text="CN Quiz · Host", style="Title.TLabel").pack(anchor="w")
        self.connection = tk.StringVar(self.root, value="Starting server…")
        block(frame, self.connection).pack(anchor="w", pady=(4, 14))

        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x")
        self.lock = ttk.Button(toolbar, text="Lock Room", command=lambda: self.network.call(self.server.toggle_lock))
        self.lock.pack(side="left")
        ttk.Label(toolbar, text="Questions").pack(side="left", padx=(14, 6))
        self.count = tk.StringVar(self.root, value=str(min(3, len(questions))))
        self.question_count = ttk.Spinbox(toolbar, from_=1, to=len(questions), width=4, textvariable=self.count)
        self.question_count.pack(side="left")
        self.start = ttk.Button(toolbar, text="Start Quiz", command=self.start_quiz, style="Accent.TButton")
        self.start.pack(side="left", padx=8)
        self.end = ttk.Button(toolbar, text="End Question", command=lambda: self.network.call(self.server.close_question))
        self.end.pack(side="left", padx=3)
        self.next = ttk.Button(toolbar, text="Next Question", command=lambda: self.network.call(self.server.next_question))
        self.next.pack(side="left", padx=3)
        self.new = ttk.Button(toolbar, text="New Game", command=lambda: self.network.call(self.server.reset))
        self.new.pack(side="left", padx=3)
        for button in (self.lock, self.start, self.end, self.next, self.new):
            button.state(["disabled"])

        panel = ttk.Frame(frame)
        panel.pack(fill="both", expand=True, pady=(18, 0))
        game = ttk.Frame(panel)
        game.pack(side="left", fill="both", expand=True, padx=(0, 18))
        self.heading = tk.StringVar(self.root, value="Lobby")
        self.details = tk.StringVar(self.root)
        self.question = tk.StringVar(self.root)
        self.outcome = tk.StringVar(self.root)
        block(game, self.heading, style="Heading.TLabel", wraplength=390).pack(anchor="w")
        block(game, self.details, wraplength=390).pack(anchor="w", pady=8)
        block(game, self.question, wraplength=390).pack(anchor="w", pady=(4, 12))
        block(game, self.outcome, wraplength=390).pack(anchor="w")

        roster = ttk.Frame(panel)
        roster.pack(side="right", fill="both")
        self.roster_heading = tk.StringVar(self.root, value="Players")
        block(roster, self.roster_heading, style="Heading.TLabel").pack(anchor="w", pady=(0, 8))
        self.board = scoreboard(roster)
        self.board.pack(fill="both", expand=True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll()

    def start_quiz(self):
        try:
            count = int(self.count.get())
            if not 1 <= count <= len(self.server.questions):
                raise ValueError
        except ValueError:
            messagebox.showerror("Question count", f"Enter a number from 1 to {len(self.server.questions)}.")
            return
        self.network.call(self.server.start, count)

    def update(self, snapshot):
        self.state = snapshot
        phase, standings = snapshot["phase"], snapshot["standings"]
        discovery = "UDP discovery ready" if snapshot["discovery"] else "Manual join"
        mode = "TLS" if self.tls else "Plaintext localhost demo"
        self.connection.set(f"{self.address}:{snapshot['port']}  ·  {mode}  ·  {discovery}")
        self.lock.config(text="Unlock Room" if snapshot["locked"] else "Lock Room")
        for button, enabled in (
            (self.lock, phase == "lobby"), (self.start, phase == "lobby" and bool(standings)),
            (self.end, phase == "question"), (self.next, phase == "between"), (self.new, phase == "final"),
            (self.question_count, phase == "lobby")
        ):
            button.state(["!disabled"] if enabled else ["disabled"])
        connected = sum(row["connected"] for row in standings)
        self.roster_heading.set(f"Players · {connected} connected")
        fill_board(self.board, standings)
        question = snapshot["question"]
        if question:
            self.heading.set(f"Question {snapshot['index'] + 1} of {snapshot['total']}")
            choices = "\n".join(f"{label}. {text}" for label, text in zip("ABCD", question.options))
            self.question.set(f"{question.text}\n\n{choices}")
        else:
            self.heading.set("Lobby")
            self.question.set("")
        self.outcome.set("")
        if phase == "lobby":
            self.details.set("Room locked" if snapshot["locked"] else "Room open for joining")
        elif phase == "question":
            self.tick()
        else:
            result = snapshot["result"]
            self.details.set(f"Question closed · {result['reason']}")
            counts = "   ".join(f"{option}: {count}" for option, count in result["counts"].items())
            self.outcome.set(f"Correct option: {result['correct']}\nResponses  {counts}")
            if phase == "final":
                winners = ", ".join(row["name"] for row in standings if row["rank"] == 1)
                self.heading.set("Quiz complete")
                self.outcome.set(f"{self.outcome.get()}\n\nWinner(s): {winners}")

    def tick(self):
        state = self.state
        if state and state["phase"] == "question":
            self.details.set(f"{seconds_left(state['deadline'])} s left  ·  "
                             f"{state['submitted']} of {state['expected']} submitted")

    def poll(self):
        self.poll_id = None
        if self.startup.done() and self.startup.exception():
            messagebox.showerror("Server failed to start", str(self.startup.exception()))
            self.close()
            return
        while True:
            try:
                self.update(self.events.get_nowait())
            except queue.Empty:
                break
        self.tick()
        self.poll_id = self.root.after(100, self.poll)

    def close(self):
        if self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
        try:
            self.network.submit(self.server.close()).result(timeout=2)
        except (OSError, FutureTimeout):
            pass
        self.network.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=TCP_PORT)
    parser.add_argument("--demo-plaintext", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        questions = load_questions()
        tls = None if args.demo_plaintext else host_tls()
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\nFor secure mode on the host, run python make_cert.py first.\n")
    root = tk.Tk()
    HostWindow(root, questions, args.port, tls)
    root.mainloop()


if __name__ == "__main__":
    main()
