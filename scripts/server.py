"""Lightweight local HTTP server for Mc-Saves-Library enabling live overrides, soft delete, and save import."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from build_archive import apply_overrides_and_rebuild_html, load_config, resolve_saves_dir, soft_delete_save
from save_importer import ImportBusyError, ImportJobManager, scan_import_candidates


def load_overrides(overrides_path: Path) -> dict:
    if overrides_path.is_file():
        try:
            return json.loads(overrides_path.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    return {"uuid_aliases": {}, "saves": {}}


def save_overrides(overrides_path: Path, data: dict) -> None:
    tmp = overrides_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(overrides_path)


def pick_folder_dialog() -> str:
    """Open a native OS folder picker in a short-lived subprocess so Tk never runs on an HTTP worker thread."""
    code = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "sys.stdout.reconfigure(encoding='utf-8')\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "try:\n"
        "    path = filedialog.askdirectory(title='选择 Minecraft 存档文件夹')\n"
        "    print(path or '', end='')\n"
        "finally:\n"
        "    root.destroy()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=300,
    )
    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or "无法打开系统文件夹选择对话框"
        raise RuntimeError(err)
    return (proc.stdout or "").strip()


class ArchiveHTTPServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address,
        handler_class,
        *,
        project_root: Path,
        import_manager: ImportJobManager | None = None,
    ):
        self.project_root = Path(project_root).resolve()
        self.dist_dir = self.project_root / "dist"
        self.overrides_path = self.project_root / "user_overrides.json"
        self.data_lock = threading.Lock()
        self.import_manager = import_manager or ImportJobManager(self.project_root, data_lock=self.data_lock)
        super().__init__(server_address, handler_class)


class ArchiveHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        server: ArchiveHTTPServer = kwargs.get("server") or args[2]
        super().__init__(*args, directory=str(server.dist_dir), **kwargs)

    @property
    def ctx(self) -> ArchiveHTTPServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, format, *args):
        if "/api/" in str(args[0]):
            super().log_message(format, *args)

    def _send_json(self, obj: dict, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/status":
            delete_dir = (self.ctx.project_root / "delete").resolve()
            saves_dir_str = ""
            same_drive = False
            try:
                cfg = load_config(self.ctx.project_root)
                saves_dir = resolve_saves_dir(self.ctx.project_root, cfg).resolve()
                saves_dir_str = str(saves_dir)
                same_drive = saves_dir.drive.lower() == delete_dir.drive.lower()
            except Exception:
                pass
            return self._send_json({
                "server": True,
                "version": "0.5",
                "saves_dir": saves_dir_str,
                "delete_dir": str(delete_dir),
                "same_drive": same_drive,
            })
        if parsed.path == "/api/overrides":
            with self.ctx.data_lock:
                return self._send_json(load_overrides(self.ctx.overrides_path))
        if parsed.path == "/api/data":
            with self.ctx.data_lock:
                data_file = self.ctx.dist_dir / "data.json"
                if data_file.is_file():
                    raw = data_file.read_bytes()
                else:
                    raw = None
            if raw is not None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            return self._send_json({"error": "data.json missing"}, 404)
        if parsed.path == "/api/import/status":
            return self._send_json({"ok": True, "job": self.ctx.import_manager.get_status()})
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(body_raw.decode("utf-8"))
        except Exception as e:
            return self._send_json({"error": f"invalid JSON: {e}"}, 400)

        if parsed.path == "/api/overrides":
            with self.ctx.data_lock:
                ov = {
                    "uuid_aliases": body.get("uuid_aliases", {}),
                    "saves": body.get("saves", {}),
                }
                save_overrides(self.ctx.overrides_path, ov)
                data = apply_overrides_and_rebuild_html(self.ctx.project_root)
            return self._send_json({"ok": True, "overrides": ov, "data": data})

        if parsed.path == "/api/saves/delete":
            save_id = body.get("save_id")
            if not isinstance(save_id, str) or not save_id.strip():
                return self._send_json({"error": "missing save_id"}, 400)
            with self.ctx.data_lock:
                try:
                    result = soft_delete_save(self.ctx.project_root, save_id)
                except ValueError as e:
                    return self._send_json({"error": str(e)}, 400)
                except (KeyError, FileNotFoundError) as e:
                    return self._send_json({"error": str(e)}, 404)
                except Exception as e:
                    return self._send_json({"error": f"移动存档失败：{e}"}, 500)
            return self._send_json(result)

        if parsed.path == "/api/import/pick-folder":
            try:
                selected = pick_folder_dialog()
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)
            return self._send_json({
                "ok": True,
                "path": selected,
                "cancelled": not bool(selected),
            })

        if parsed.path == "/api/import/scan":
            src_path = body.get("path", "")
            try:
                candidates = scan_import_candidates(src_path, self.ctx.project_root)
            except ValueError as e:
                return self._send_json({"error": str(e)}, 400)
            except Exception as e:
                return self._send_json({"error": f"扫描目录失败：{e}"}, 500)
            normalized = (
                candidates[0]["source_path"]
                if len(candidates) == 1 and candidates[0].get("source_path")
                else str(Path(str(src_path).strip().strip('"').strip("'")).resolve())
            )
            return self._send_json({
                "ok": True,
                "source_path": normalized,
                "candidates": candidates,
            })

        if parsed.path == "/api/import/start":
            items = body.get("items", [])
            try:
                job = self.ctx.import_manager.start_job(items)
            except ImportBusyError as e:
                return self._send_json({"error": str(e)}, 409)
            except ValueError as e:
                return self._send_json({"error": str(e)}, 400)
            except Exception as e:
                return self._send_json({"error": f"启动导入任务失败：{e}"}, 500)
            return self._send_json({"ok": True, "job": job}, status=202)

        return self._send_json({"error": "unknown endpoint"}, 404)


def create_server(
    project_root: Path = PROJECT_ROOT,
    port: int = 8765,
    import_manager: ImportJobManager | None = None,
) -> ArchiveHTTPServer:
    return ArchiveHTTPServer(
        ("127.0.0.1", port),
        ArchiveHandler,
        project_root=project_root,
        import_manager=import_manager,
    )


def main():
    port = 8765
    server = create_server(PROJECT_ROOT, port=port)
    print(f"[Mc-Saves-Library] Server running at http://127.0.0.1:{port} (serving {server.dist_dir})")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
