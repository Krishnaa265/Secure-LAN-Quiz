import math
import tkinter as tk
from tkinter import font, ttk

BACKGROUND = "#eef2f7"
INK = "#172a43"
ACCENT = "#285be8"


def setup(root, title, size):
    root.title(title)
    root.geometry(size)
    root.minsize(690, 520)
    root.configure(background=BACKGROUND)
    style = ttk.Style(root)
    style.theme_use("clam")
    families = set(font.families(root))
    family = next((name for name in ("Segoe UI", "DejaVu Sans", "Arial") if name in families), "sans-serif")
    style.configure(".", font=(family, 11), foreground=INK)
    style.configure("TFrame", background=BACKGROUND)
    style.configure("TLabel", background=BACKGROUND)
    style.configure("Title.TLabel", font=(family, 25, "bold"))
    style.configure("Heading.TLabel", font=(family, 14, "bold"))
    style.configure("Accent.TButton", background=ACCENT, foreground="white", padding=(10, 6))
    style.map("Accent.TButton", background=[("disabled", "#687794"), ("active", "#204ac2")])
    style.configure("TRadiobutton", background=BACKGROUND, padding=(4, 7))
    style.configure("Treeview", rowheight=27)
    style.configure("Treeview.Heading", font=(family, 10, "bold"))


def block(parent, textvariable=None, text="", style="TLabel", wraplength=550):
    return ttk.Label(
        parent, text=text, textvariable=textvariable, style=style,
        wraplength=wraplength, justify="left"
    )


def seconds_left(deadline):
    import time
    return max(0, math.ceil((deadline - time.monotonic_ns()) / 1_000_000_000))


def scoreboard(parent):
    table = ttk.Treeview(parent, columns=("rank", "name", "points"), show="headings", height=6)
    for column, title, width in (("rank", "Rank", 55), ("name", "Player", 150), ("points", "Score", 65)):
        table.heading(column, text=title)
        table.column(column, width=width, minwidth=45, stretch=column == "name")
    table.tag_configure("self", background="#d9e5ff")
    table.tag_configure("offline", foreground="#626d80")
    return table


def fill_board(table, rows, local_name=None):
    table.delete(*table.get_children())
    for row in rows:
        name = row["name"]
        tag = "self" if name == local_name else "" if row["connected"] else "offline"
        if not row["connected"]:
            name += " (left)"
        table.insert("", tk.END, values=(row["rank"], name, row["score"]), tags=(tag,))
