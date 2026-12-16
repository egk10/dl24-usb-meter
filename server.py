#!/usr/bin/env python3
"""Serve public/ and store CSV uploads from the DL24 meter page.

The client never chooses the filename. A valid X-Session header keeps one
file per browser session (uploads are merged into it); without it, each POST
gets a new timestamped name.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HOST = os.environ.get("DL24_HOST", "127.0.0.1")
DATA_DIR = Path(os.environ.get("DL24_DATA_DIR", "~/dl24-data")).expanduser().resolve()
PUBLIC_DIR = Path(__file__).resolve().parent / "public"

MAX_BYTES = 20 * 1024 * 1024
SESSION_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
NAME_RE = re.compile(r"^dl24-\d{8}-\d{6}\.csv$")
SESSIONS_NAME = "sessions.json"

_lock = threading.Lock()
_sessions: dict[str, str] = {}


def _load_port() -> int:
    raw = os.environ.get("DL24_PORT", "8765")
    try:
        port = int(raw)
    except ValueError:
        raise SystemExit(f"DL24_PORT inválida: {raw}") from None
    if not 1 <= port <= 65535:
        raise SystemExit(f"DL24_PORT inválida: {raw}")
    return port


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _load_sessions() -> None:
    path = DATA_DIR / SESSIONS_NAME
    _sessions.clear()
    if not path.is_file():
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(raw, dict):
        return
    stored = raw.get("sessions")
    if not isinstance(stored, dict):
        return
    for key, value in stored.items():
        if (
            isinstance(key, str)
            and isinstance(value, str)
            and SESSION_RE.fullmatch(key)
            and NAME_RE.fullmatch(value)
            and _inside(DATA_DIR / value, DATA_DIR)
        ):
            _sessions[key] = value


def _save_sessions() -> None:
    path = DATA_DIR / SESSIONS_NAME
    payload = json.dumps({"sessions": _sessions}, indent=2).encode("utf-8")
    tmp = DATA_DIR / ".sessions.json.tmp"
    tmp.write_bytes(payload)
    os.replace(tmp, path)


def _fresh_name() -> str:
    now = datetime.now()
    taken = set(_sessions.values())
    for extra in range(24 * 3600):
        stamp = (now + timedelta(seconds=extra)).strftime("%Y%m%d-%H%M%S")
        name = f"dl24-{stamp}.csv"
        if name not in taken and not (DATA_DIR / name).exists():
            return name
    raise RuntimeError("sem nome livre para o CSV")


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = DATA_DIR / f".{path.name}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _parse_csv(data: bytes) -> tuple[list[str], list[dict[str, str]]] | None:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if not header:
        return None
    # The page ends each row with a comma, so rows may carry one extra empty field.
    rows = [dict(zip(header, row)) for row in reader if any(row)]
    return header, rows


def _merge_csv(old: bytes, new: bytes) -> bytes:
    """Union of rows keyed by the first column (time); the new upload wins.

    Output is newest first: the new rows, then older rows the page no longer holds.
    Rows with the same time inside one upload are all kept (time has 1 s resolution).
    """
    old_csv, new_csv = _parse_csv(old), _parse_csv(new)
    if old_csv is None or new_csv is None:
        return new
    old_header, old_rows = old_csv
    new_header, new_rows = new_csv
    key = new_header[0]
    if old_header[0] != key:
        return new
    header = new_header + [h for h in old_header if h not in new_header]
    seen = {row.get(key) for row in new_rows}
    rows = new_rows + [row for row in old_rows if row.get(old_header[0]) not in seen]
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row.get(h, "") for h in header])
    return out.getvalue().encode("utf-8")


def store_csv(data: bytes, session: str | None) -> str:
    """Write CSV bytes. session, when set, merges into that session's file."""
    with _lock:
        existing: bytes | None = None
        if session:
            name = _sessions.get(session)
            if name is None or not NAME_RE.fullmatch(name):
                name = _fresh_name()
                _sessions[session] = name
                _save_sessions()
            else:
                try:
                    existing = (DATA_DIR / name).read_bytes()
                except OSError:
                    existing = None
        else:
            name = _fresh_name()
        if existing:
            data = _merge_csv(existing, data)
        _atomic_write(DATA_DIR / name, data)
        return name


def list_csvs() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    root = DATA_DIR.resolve()
    for entry in root.iterdir():
        if entry.is_symlink() or not entry.is_file() or not NAME_RE.fullmatch(entry.name):
            continue
        resolved = entry.resolve()
        if not _inside(resolved, root):
            continue
        stat = resolved.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        rows.append({"name": entry.name, "size": stat.st_size, "mtime": mtime})
    rows.sort(key=lambda row: str(row["mtime"]), reverse=True)
    return rows


def resolve_csv(name: str) -> Path | None:
    if not NAME_RE.fullmatch(name):
        return None
    root = DATA_DIR.resolve()
    path = root / name
    # Never follow a symlink planted under a name we would otherwise trust.
    if path.is_symlink() or not path.is_file() or not _inside(path, root):
        return None
    return path


class Handler(SimpleHTTPRequestHandler):
    server_version = "DL24HTTP"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/files":
            self._send_json(200, {"ok": True, "files": list_csvs()})
            return
        if path.startswith("/api/files/"):
            self._download(path[len("/api/files/") :])
            return
        if path.startswith("/api/"):
            self._send_json(404, {"ok": False, "error": "não encontrado"})
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/upload":
            self._upload()
            return
        if path.startswith("/api/"):
            self._send_json(404, {"ok": False, "error": "não encontrado"})
            return
        self.send_error(404)

    def _upload(self) -> None:
        ctype = self.headers.get("Content-Type", "")
        media = ctype.split(";", 1)[0].strip().lower()
        if media != "text/csv":
            self.close_connection = True
            self._send_json(415, {"ok": False, "error": "Content-Type deve ser text/csv"})
            return

        session_raw = self.headers.get("X-Session")
        session: str | None = None
        if session_raw is not None and session_raw.strip() != "":
            session = session_raw.strip()
            if not SESSION_RE.fullmatch(session):
                self.close_connection = True
                self._send_json(400, {"ok": False, "error": "X-Session inválido"})
                return

        length_hdr = self.headers.get("Content-Length")
        if length_hdr is None:
            self.close_connection = True
            self._send_json(411, {"ok": False, "error": "Content-Length obrigatório"})
            return
        try:
            length = int(length_hdr)
        except ValueError:
            self.close_connection = True
            self._send_json(400, {"ok": False, "error": "Content-Length inválido"})
            return
        if length < 1:
            self.close_connection = True
            self._send_json(400, {"ok": False, "error": "CSV vazio"})
            return
        if length > MAX_BYTES:
            self.close_connection = True
            self._send_json(413, {"ok": False, "error": "CSV acima de 20 MB"})
            return

        data = self.rfile.read(length)
        if len(data) != length:
            self._send_json(400, {"ok": False, "error": "corpo incompleto"})
            return

        try:
            name = store_csv(data, session)
        except OSError as exc:
            self._send_json(500, {"ok": False, "error": f"falha ao gravar: {exc.strerror or exc}"})
            return
        self._send_json(200, {"ok": True, "file": name})

    def _download(self, raw_name: str) -> None:
        # The only accepted name is the one the server minted. No decoding:
        # percent-escapes and extra segments never become a real path.
        if not NAME_RE.fullmatch(raw_name):
            self._send_json(400, {"ok": False, "error": "nome inválido"})
            return
        path = resolve_csv(raw_name)
        if path is None:
            self._send_json(404, {"ok": False, "error": "arquivo não encontrado"})
            return
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            self._send_json(404, {"ok": False, "error": "arquivo não encontrado"})
            return
        with os.fdopen(fd, "rb") as handle:
            data = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{raw_name}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}", flush=True)


class Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    port = _load_port()
    if not PUBLIC_DIR.is_dir():
        raise SystemExit(f"diretório public/ não encontrado: {PUBLIC_DIR}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _load_sessions()
    httpd = Server((HOST, port), Handler)
    print(f"servindo http://{HOST}:{port}/  csv em {DATA_DIR}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("encerrando", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
