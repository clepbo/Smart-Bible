"""Running up to four instances (profiles), like BibleShow:

* each instance has its own settings file (``--profile N``);
* a second copy of the same profile just brings the running one forward;
* instances 2-4 can be *connected*: they follow what instance 1 shows
  (reference, page, freeze, hide, highlight), each on its own displays,
  versions and themes;
* desktop shortcuts per profile, and "start with Windows".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

APP_KEY = "SmartBible"


def server_name(profile: int) -> str:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return f"{APP_KEY}-{user}-{profile}"


def ping_running(profile: int) -> bool:
    """If this profile is already running, ask it to come forward. Returns True if it was."""
    sock = QLocalSocket()
    sock.connectToServer(server_name(profile))
    if not sock.waitForConnected(300):
        return False
    sock.write(b'{"cmd": "activate"}\n')
    sock.flush()
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


class InstanceServer(QObject):
    """Listens for this profile. Instance 1 also broadcasts its live state."""

    activate = Signal()

    def __init__(self, profile: int, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        name = server_name(profile)
        if not self.server.listen(name):
            QLocalServer.removeServer(name)  # stale after a crash
            self.server.listen(name)
        self.server.newConnection.connect(self._connection)
        self.clients: list[QLocalSocket] = []
        self.last = b""

    def _connection(self) -> None:
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            self.clients.append(sock)
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self.clients.remove(s) if s in self.clients else None)
            if self.last:
                sock.write(self.last)

    def _read(self, sock: QLocalSocket) -> None:
        for line in bytes(sock.readAll()).splitlines():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("cmd") == "activate":
                self.activate.emit()

    def broadcast(self, state: dict) -> None:
        self.last = (json.dumps(state) + "\n").encode("utf-8")
        for sock in list(self.clients):
            sock.write(self.last)
            sock.flush()


class FollowClient(QObject):
    """Instances 2-4 in connected mode: receive instance 1's live state."""

    state = Signal(dict)
    connected_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sock = QLocalSocket(self)
        self.sock.readyRead.connect(self._read)
        self.sock.connected.connect(self._on_connected)
        self.sock.disconnected.connect(self._on_disconnected)
        self.retry = QTimer(self, interval=3000, timeout=self._connect)
        self._buf = b""

    def _on_connected(self) -> None:
        self.connected_changed.emit(True)

    def _on_disconnected(self) -> None:
        self.connected_changed.emit(False)

    def start(self) -> None:
        self._connect()
        self.retry.start()

    def stop(self) -> None:
        self.retry.stop()
        self.sock.abort()

    def is_connected(self) -> bool:
        return self.sock.state() == QLocalSocket.ConnectedState

    def _connect(self) -> None:
        if self.sock.state() == QLocalSocket.UnconnectedState:
            self.sock.connectToServer(server_name(1))

    def _read(self) -> None:
        self._buf += bytes(self.sock.readAll())
        *lines, self._buf = self._buf.split(b"\n")
        for line in lines:
            try:
                self.state.emit(json.loads(line))
            except ValueError:
                pass


# ---------------------------------------------------------------- launching


def launch_command(profile: int) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--profile", str(profile)]
    return [sys.executable, "-m", "smartbible", "--profile", str(profile)]


def open_instance(profile: int) -> None:
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008  # DETACHED_PROCESS
    subprocess.Popen(launch_command(profile), close_fds=True, **kwargs)


def create_desktop_shortcut(profile: int) -> Path:
    cmd = launch_command(profile)
    desktop = Path.home() / "Desktop"
    desktop.mkdir(exist_ok=True)
    title = "Smart Bible" if profile <= 1 else f"Smart Bible {profile}"
    if sys.platform == "win32":
        link = desktop / f"{title}.lnk"
        args = subprocess.list2cmdline(cmd[1:])
        script = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK);"
            "$s.TargetPath=$env:TARGET;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:WORKDIR;$s.Save()"
        )
        env = dict(os.environ, LINK=str(link), TARGET=cmd[0], ARGS=args, WORKDIR=str(Path(cmd[0]).parent))
        subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, check=True, capture_output=True, timeout=30)
        return link
    link = desktop / f"{title.replace(' ', '-').lower()}.desktop"
    link.write_text(
        "[Desktop Entry]\nType=Application\n"
        f"Name={title}\nExec={subprocess.list2cmdline(cmd)}\nTerminal=false\n",
        encoding="utf-8",
    )
    link.chmod(0o755)
    return link


def set_start_with_windows(on: bool, profile: int) -> None:
    if sys.platform != "win32":
        return
    import winreg

    name = "Smart Bible" if profile <= 1 else f"Smart Bible {profile}"
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
    try:
        if on:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, subprocess.list2cmdline(launch_command(profile)))
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)
