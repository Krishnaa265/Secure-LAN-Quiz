# LAN Multiplayer Quiz Application

A secure, LAN-based multiplayer quiz application written in Python using `tkinter` for the user interface and `asyncio` for networking.

## Features

- **LAN Discovery**: Automatic room discovery over UDP broadcasts.
- **Secure Communication**: TLS-encrypted TCP connections between host and players.
- **Game Mechanics**:
  - Lobby locking.
  - Timed questions loaded from `questions.json`.
  - Scoring system with speed bonuses.
  - Rejection of duplicate or stale answers.
  - Real-time leaderboard and winner calculation.
- **Automated Testing**: Includes a smoke test suite for verifying game mechanics and network security.

## Project Structure

- `server.py` & `host.py`: Core game logic, question loading, scoring, and host GUI.
- `player.py`: Player interface for joining rooms, submitting answers, and viewing scoreboards.
- `network.py`: TCP/TLS networking and UDP discovery handlers.
- `make_cert.py`: OpenSSL certificate generation utility for secure connections.
- `ui.py`: Shared UI components and scoreboard layouts.
- `questions.json`: Quiz question database.
- `smoke_test.py`: Automated test suite.

## Getting Started

### Prerequisites
- Python 3.x
- `tkinter`
- OpenSSL (for certificate generation)

### Setup & Running

1. **Generate Certificates**:
   ```bash
   python make_cert.py
