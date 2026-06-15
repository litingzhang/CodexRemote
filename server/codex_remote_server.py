#!/usr/bin/env python3
"""HTTP bridge and web UI for Codex Remote."""

from __future__ import annotations

import argparse
import difflib
import json
import mimetypes
import os
import signal
import shlex
import subprocess
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


TEXT_EXTENSIONS = {
    ".c",
    ".cc",
    ".cfg",
    ".conf",
    ".cpp",
    ".cs",
    ".css",
    ".go",
    ".gradle",
    ".h",
    ".hpp",
    ".html",
    ".java",
    ".js",
    ".json",
    ".kt",
    ".kts",
    ".lock",
    ".log",
    ".md",
    ".mjs",
    ".py",
    ".rs",
    ".sh",
    ".sql",
    ".swift",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}


def now_ms() -> int:
    return int(time.time() * 1000)


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class CodexTask:
    def __init__(
        self,
        task_id: str,
        prompt: str,
        project_root: Path,
        config: dict[str, Any],
        options: dict[str, Any],
    ) -> None:
        self.id = task_id
        self.prompt = prompt
        self.project_root = project_root
        self.config = config
        self.options = options
        self.status = "queued"
        self.exit_code: int | None = None
        self.started_at = now_ms()
        self.finished_at = 0
        self.output = ""
        self.command: list[str] = []
        self.messages: list[dict[str, Any]] = []
        self.activity: list[dict[str, Any]] = []
        if prompt:
            self.messages.append({"role": "user", "content": prompt, "time": self.started_at})
        self._lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None

    def start(self) -> None:
        thread = threading.Thread(target=self._run, name=f"codex-task-{self.id}", daemon=True)
        thread.start()

    def _run(self) -> None:
        try:
            command = build_codex_command(
                str(self.config.get("codex_bin", "codex")),
                self.project_root,
                self.prompt,
                self.options,
            )
            self.command = command
            with self._lock:
                self.status = "running"
                self._append("$ " + shlex.join(command) + "\n\n")

            self._process = subprocess.Popen(
                command,
                cwd=self.project_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            assert self._process.stdout is not None
            for line in self._process.stdout:
                with self._lock:
                    self._append_codex_line(line)
            exit_code = self._process.wait()
            with self._lock:
                if self.status != "cancelled":
                    self.exit_code = exit_code
                    self.status = "succeeded" if exit_code == 0 else "failed"
                    self.finished_at = now_ms()
        except FileNotFoundError:
            with self._lock:
                self.status = "failed"
                self.exit_code = 127
                self.finished_at = now_ms()
                self._append("codex command not found. Set codex_bin in config.json.\n")
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.status = "failed"
                self.exit_code = 1
                self.finished_at = now_ms()
                self._append(f"{type(exc).__name__}: {exc}\n")

    def _append(self, text: str) -> None:
        self.output += text
        limit = int(self.config.get("max_task_output_bytes", 200000))
        encoded = self.output.encode("utf-8")
        if len(encoded) > limit:
            self.output = encoded[-limit:].decode("utf-8", errors="replace")

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "prompt": self.prompt,
                "exit_code": self.exit_code,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "output": self.output,
                "command": self.command,
                "messages": self.messages,
                "activity": self.activity[-80:],
            }

    def cancel(self) -> dict[str, Any]:
        process: subprocess.Popen[str] | None
        with self._lock:
            if self.status in {"succeeded", "failed", "cancelled"}:
                return self.as_dict()
            self.status = "cancelled"
            self.finished_at = now_ms()
            self.exit_code = -15
            self._append("\n任务已取消。\n")
            self.activity.append({"kind": "cancelled", "text": "任务已取消", "time": now_ms()})
            process = self._process

        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except Exception:
                process.terminate()

            def kill_later() -> None:
                time.sleep(3)
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    except Exception:
                        process.kill()

            threading.Thread(target=kill_later, daemon=True).start()
        return self.as_dict()

    def _append_codex_line(self, line: str) -> None:
        parsed = parse_codex_line(line)
        self._append(parsed["display"])
        message = parsed.get("message")
        if isinstance(message, dict):
            self.messages.append(message)
        activity = parsed.get("activity")
        if isinstance(activity, dict):
            self.activity.append(activity)


def format_codex_line(line: str) -> str:
    return str(parse_codex_line(line)["display"])


def parse_codex_line(line: str) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        text = line.rstrip()
        if not text:
            return {"display": ""}
        return {
            "display": line,
            "activity": {"kind": "log", "text": text, "time": now_ms()},
        }

    event_type = str(event.get("type") or event.get("event") or "event")
    item = event.get("item")
    if isinstance(item, dict):
        item_type = str(item.get("type") or "")
        text = item.get("text") or item.get("message") or item.get("content")
        if item_type in {"agent_message", "assistant_message"} and isinstance(text, str) and text:
            return {
                "display": text.rstrip() + "\n",
                "message": {"role": "assistant", "content": text.rstrip(), "time": now_ms()},
                "activity": {"kind": event_type, "text": "assistant message", "time": now_ms()},
            }
        if item_type in {"user_message", "user"} and isinstance(text, str) and text:
            return {
                "display": text.rstrip() + "\n",
                "message": {"role": "user", "content": text.rstrip(), "time": now_ms()},
                "activity": {"kind": event_type, "text": "user message", "time": now_ms()},
            }
        if item_type in {"exec_command", "tool_call", "command"}:
            command = item.get("command") or item.get("cmd") or item.get("name") or item_type
            return {
                "display": json.dumps(event, ensure_ascii=False) + "\n",
                "activity": {"kind": item_type, "text": str(command), "time": now_ms()},
            }

    message = event.get("message") or event.get("text") or event.get("content")
    if event_type in {"agent_message", "assistant_message"} and isinstance(message, str) and message:
        return {
            "display": message.rstrip() + "\n",
            "message": {"role": "assistant", "content": message.rstrip(), "time": now_ms()},
            "activity": {"kind": event_type, "text": "assistant message", "time": now_ms()},
        }
    if isinstance(message, str) and message:
        return {
            "display": message.rstrip() + "\n",
            "activity": {"kind": event_type, "text": message.rstrip(), "time": now_ms()},
        }
    return {
        "display": json.dumps(event, ensure_ascii=False) + "\n",
        "activity": {"kind": event_type, "text": compact_event_text(event), "time": now_ms()},
    }


def compact_event_text(event: dict[str, Any]) -> str:
    event_type = str(event.get("type") or event.get("event") or "event")
    if event_type == "turn.completed":
        usage = event.get("usage")
        if isinstance(usage, dict):
            input_tokens = usage.get("input_tokens")
            output_tokens = usage.get("output_tokens")
            return f"turn completed · in {input_tokens} / out {output_tokens}"
    if event_type == "thread.started":
        return f"thread {event.get('thread_id', '')}".strip()
    return event_type


class CodexRemoteServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], config: dict[str, Any]) -> None:
        super().__init__(address, CodexRemoteHandler)
        self.config = config
        self.tasks: dict[str, CodexTask] = {}
        self.tasks_lock = threading.Lock()
        self.web_root = Path(__file__).resolve().parent / "web"


class CodexRemoteHandler(BaseHTTPRequestHandler):
    server: CodexRemoteServer

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def _handle(self, method: str) -> None:
        try:
            parsed = urlparse(self.path)
            path_parts = [unquote(part) for part in parsed.path.split("/") if part]
            query = parse_qs(parsed.query)

            if method == "GET" and self._is_static_route(path_parts):
                self._serve_static(parsed.path)
                return

            self._require_auth()

            if method == "GET" and path_parts == ["health"]:
                self._json({"name": "Codex Remote Server", "time": now_ms()})
                return

            if method == "GET" and path_parts == ["projects"]:
                projects = sorted(str(name) for name in self.server.config.get("projects", {}).keys())
                self._json({"projects": projects})
                return

            if len(path_parts) < 2 or path_parts[0] != "projects":
                raise ApiError(HTTPStatus.NOT_FOUND, "unknown endpoint")

            project_name = path_parts[1]
            project_root = self._project_root(project_name)
            rest = path_parts[2:]

            if method == "GET" and rest == ["files"]:
                self._json(self._list_files(project_root, single_query(query, "path")))
                return

            if method == "GET" and rest == ["file"]:
                self._json(self._read_file(project_root, single_query(query, "path")))
                return

            if method == "POST" and rest == ["file"]:
                payload = self._read_json()
                self._write_file(project_root, str(payload.get("path", "")), str(payload.get("content", "")))
                self._json({"ok": True})
                return

            if method == "GET" and rest == ["changes"]:
                self._json(self._changes(project_root))
                return

            if method == "GET" and rest == ["diff"]:
                self._json({"diff": self._diff(project_root, single_query(query, "path"))})
                return

            if method == "GET" and rest == ["diff-view"]:
                self._json(self._diff_view(project_root, single_query(query, "path")))
                return

            if method == "POST" and rest == ["codex", "tasks"]:
                payload = self._read_json()
                options = payload.get("options", {})
                if not isinstance(options, dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "options must be an object")
                self._json(self._start_task(project_root, str(payload.get("prompt", "")), options))
                return

            if method == "GET" and len(rest) == 3 and rest[0:2] == ["codex", "tasks"]:
                self._json(self._get_task(rest[2]))
                return

            if method == "POST" and len(rest) == 4 and rest[0:2] == ["codex", "tasks"] and rest[3] == "cancel":
                self._json(self._cancel_task(rest[2]))
                return

            raise ApiError(HTTPStatus.NOT_FOUND, "unknown endpoint")
        except ApiError as exc:
            self._json({"error": exc.message}, exc.status)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _is_static_route(self, path_parts: list[str]) -> bool:
        if not path_parts:
            return True
        return path_parts[0] not in {"health", "projects"}

    def _serve_static(self, request_path: str) -> None:
        if request_path in {"", "/"}:
            relative = "index.html"
        else:
            relative = unquote(request_path).lstrip("/")
        candidate = (self.server.web_root / relative).resolve()
        try:
            candidate.relative_to(self.server.web_root)
        except ValueError:
            raise ApiError(HTTPStatus.FORBIDDEN, "static path escapes web root")

        if not candidate.exists() or not candidate.is_file():
            candidate = self.server.web_root / "index.html"
        data = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix == ".webmanifest":
            content_type = "application/manifest+json"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if candidate.name in {"index.html", "app.js", "styles.css", "sw.js"}:
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        self.wfile.write(data)

    def _require_auth(self) -> None:
        expected = str(self.server.config.get("token", ""))
        if not expected:
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "server token is not configured")
        header = self.headers.get("Authorization", "")
        if header != f"Bearer {expected}":
            raise ApiError(HTTPStatus.UNAUTHORIZED, "invalid token")

    def _project_root(self, project_name: str) -> Path:
        projects = self.server.config.get("projects", {})
        if project_name not in projects:
            raise ApiError(HTTPStatus.NOT_FOUND, f"unknown project: {project_name}")
        root = Path(projects[project_name]).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise ApiError(HTTPStatus.NOT_FOUND, f"project path does not exist: {root}")
        return root

    def _safe_path(self, project_root: Path, relative: str) -> Path:
        cleaned = relative.strip()
        if cleaned.startswith("/"):
            cleaned = cleaned[1:]
        target = (project_root / cleaned).resolve()
        try:
            target.relative_to(project_root)
        except ValueError as exc:
            raise ApiError(HTTPStatus.FORBIDDEN, "path escapes project root") from exc
        return target

    def _list_files(self, project_root: Path, relative: str) -> dict[str, Any]:
        directory = self._safe_path(project_root, relative)
        if not directory.exists():
            raise ApiError(HTTPStatus.NOT_FOUND, "directory not found")
        if not directory.is_dir():
            raise ApiError(HTTPStatus.BAD_REQUEST, "path is not a directory")

        items = []
        for child in sorted(directory.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
            if child.name in {".git", ".gradle", "node_modules", "build", "dist", "target"}:
                continue
            try:
                stat = child.stat()
            except OSError:
                continue
            rel = child.relative_to(project_root).as_posix()
            items.append(
                {
                    "name": child.name,
                    "path": rel,
                    "directory": child.is_dir(),
                    "size": stat.st_size,
                    "modified": int(stat.st_mtime * 1000),
                }
            )

        rel_dir = "" if directory == project_root else directory.relative_to(project_root).as_posix()
        parent = None
        if directory != project_root:
            parent_path = directory.parent
            parent = "" if parent_path == project_root else parent_path.relative_to(project_root).as_posix()
        return {"path": rel_dir, "parent": parent, "items": items}

    def _read_file(self, project_root: Path, relative: str) -> dict[str, Any]:
        target = self._safe_path(project_root, relative)
        if not target.exists():
            raise ApiError(HTTPStatus.NOT_FOUND, "file not found")
        if not target.is_file():
            raise ApiError(HTTPStatus.BAD_REQUEST, "path is not a file")

        max_bytes = int(self.server.config.get("max_file_bytes", 1048576))
        size = target.stat().st_size
        if size > max_bytes:
            raise ApiError(HTTPStatus.PAYLOAD_TOO_LARGE, f"file is larger than {max_bytes} bytes")
        data = target.read_bytes()
        if b"\x00" in data[:4096]:
            raise ApiError(HTTPStatus.BAD_REQUEST, "binary files are not editable")
        try:
            content = data.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            content = data.decode("latin-1")
            encoding = "latin-1"
        return {"path": relative, "content": content, "encoding": encoding, "editable": is_text_file(target)}

    def _write_file(self, project_root: Path, relative: str, content: str) -> None:
        target = self._safe_path(project_root, relative)
        if target.exists() and not target.is_file():
            raise ApiError(HTTPStatus.BAD_REQUEST, "path is not a file")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def _changes(self, project_root: Path) -> dict[str, Any]:
        branch = run_git(project_root, ["branch", "--show-current"], allow_failure=True).strip()
        status = run_git(project_root, ["status", "--short"], allow_failure=True)
        files = []
        for line in status.splitlines():
            if not line:
                continue
            code = line[:2].strip() or line[:2]
            path = line[3:] if len(line) > 3 else line
            old_path = ""
            if " -> " in path:
                old_path, path = path.split(" -> ", 1)
            files.append({"status": code, "path": path, "old_path": old_path})
        summary = "工作区干净" if not files else f"{len(files)} 个文件有修改"
        return {"branch": branch, "summary": summary, "files": files}

    def _diff(self, project_root: Path, relative: str) -> str:
        if relative:
            self._safe_path(project_root, relative)
            path_args = ["--", relative]
        else:
            path_args = []

        unstaged = run_git(project_root, ["diff", *path_args], allow_failure=True)
        staged = run_git(project_root, ["diff", "--cached", *path_args], allow_failure=True)
        if unstaged or staged:
            return join_nonempty([staged, unstaged])

        # Untracked files have no git diff. Return a compact preview for text files.
        if relative:
            target = self._safe_path(project_root, relative)
            if target.exists() and target.is_file() and is_text_file(target):
                data = target.read_text(encoding="utf-8", errors="replace")
                return f"未跟踪文件预览: {relative}\n\n{data[:12000]}"
        return ""

    def _diff_view(self, project_root: Path, relative: str) -> dict[str, Any]:
        relative = relative.strip()
        if not relative:
            raise ApiError(HTTPStatus.BAD_REQUEST, "path is required")
        self._safe_path(project_root, relative)

        change = self._find_change(project_root, relative)
        old_relative = str(change.get("old_path") or relative)
        if old_relative:
            self._safe_path(project_root, old_relative)

        max_bytes = int(self.server.config.get("max_file_bytes", 1048576))
        old_bytes = git_file_bytes(project_root, "HEAD", old_relative)
        new_bytes = worktree_file_bytes(project_root, relative)
        if len(old_bytes) > max_bytes or len(new_bytes) > max_bytes:
            raise ApiError(HTTPStatus.PAYLOAD_TOO_LARGE, f"file is larger than {max_bytes} bytes")

        if is_binary(old_bytes) or is_binary(new_bytes):
            return {
                "path": relative,
                "old_path": old_relative if old_relative != relative else "",
                "status": change.get("status", ""),
                "binary": True,
                "message": "二进制文件无法生成可视化对比",
                "hunks": [],
            }

        old_text = old_bytes.decode("utf-8", errors="replace")
        new_text = new_bytes.decode("utf-8", errors="replace")
        return {
            "path": relative,
            "old_path": old_relative if old_relative != relative else "",
            "status": change.get("status", ""),
            "binary": False,
            "old_label": "HEAD",
            "new_label": "工作区",
            "hunks": build_side_by_side_diff(old_text, new_text),
        }

    def _find_change(self, project_root: Path, relative: str) -> dict[str, Any]:
        for item in self._changes(project_root).get("files", []):
            if item.get("path") == relative:
                return item
        return {"status": "", "path": relative}

    def _start_task(self, project_root: Path, prompt: str, options: dict[str, Any]) -> dict[str, Any]:
        prompt = prompt.strip()
        mode = str(options.get("mode", "exec") or "exec")
        custom_args = str(options.get("custom_args", "") or "").strip()
        if not prompt and mode not in {"review", "custom"}:
            raise ApiError(HTTPStatus.BAD_REQUEST, "prompt is required")
        if mode == "custom" and not custom_args:
            raise ApiError(HTTPStatus.BAD_REQUEST, "custom args are required")
        task_id = uuid.uuid4().hex[:12]
        task = CodexTask(task_id, prompt, project_root, self.server.config, options)
        with self.server.tasks_lock:
            self.server.tasks[task_id] = task
        task.start()
        return task.as_dict()

    def _get_task(self, task_id: str) -> dict[str, Any]:
        with self.server.tasks_lock:
            task = self.server.tasks.get(task_id)
        if task is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
        return task.as_dict()

    def _cancel_task(self, task_id: str) -> dict[str, Any]:
        with self.server.tasks_lock:
            task = self.server.tasks.get(task_id)
        if task is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
        return task.cancel()

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        body = self.rfile.read(length).decode("utf-8")
        try:
            value = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid json") from exc
        if not isinstance(value, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "json body must be an object")
        return value

    def _json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def single_query(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key)
    if not values:
        return ""
    return values[0]


def is_text_file(path: Path) -> bool:
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return True
    if path.name in {"Dockerfile", "Makefile", "README", "LICENSE", ".gitignore"}:
        return True
    return False


def run_git(project_root: Path, args: list[str], allow_failure: bool = False) -> str:
    command = ["git", *args]
    completed = subprocess.run(
        command,
        cwd=project_root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0 and not allow_failure:
        raise ApiError(HTTPStatus.BAD_REQUEST, completed.stderr.strip() or "git command failed")
    if completed.returncode != 0:
        return completed.stderr.strip()
    return completed.stdout


def join_nonempty(parts: list[str]) -> str:
    return "\n".join(part for part in parts if part)


def build_codex_command(codex_bin: str, project_root: Path, prompt: str, options: dict[str, Any]) -> list[str]:
    mode = str(options.get("mode", "exec") or "exec")
    if mode not in {"exec", "resume", "review", "custom"}:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unsupported codex mode: {mode}")

    if mode == "custom":
        custom_args = shlex.split(str(options.get("custom_args", "") or ""))
        if not custom_args:
            raise ApiError(HTTPStatus.BAD_REQUEST, "custom args are required")
        command = [codex_bin, *custom_args]
        raw_args = str(options.get("raw_args", "") or "").strip()
        if raw_args:
            command.extend(shlex.split(raw_args))
        if prompt:
            command.append(prompt)
        return command

    command = [codex_bin]
    command.extend(codex_global_args(options, mode=mode, project_root=project_root))
    command.append("exec")
    if mode == "resume":
        command.append("resume")
    elif mode == "review":
        command.append("review")

    command.extend(codex_exec_common_args(options, mode=mode, project_root=project_root))

    if mode == "exec":
        command.extend(codex_exec_args(options))
    elif mode == "resume":
        command.extend(codex_resume_args(options))
    elif mode == "review":
        command.extend(codex_review_args(options))

    raw_args = str(options.get("raw_args", "") or "").strip()
    if raw_args:
        command.extend(shlex.split(raw_args))

    if prompt:
        command.append(prompt)
    return command


def codex_global_args(options: dict[str, Any], mode: str, project_root: Path) -> list[str]:
    args: list[str] = []
    model = clean_option(options.get("model"))
    if model:
        args.extend(["--model", model])

    if mode == "exec":
        profile = clean_option(options.get("profile"))
        if profile:
            args.extend(["--profile", profile])

        profile_v2 = clean_option(options.get("profile_v2"))
        if profile_v2:
            args.extend(["--profile-v2", profile_v2])

        sandbox = clean_option(options.get("sandbox"))
        if sandbox:
            if sandbox not in {"read-only", "workspace-write", "danger-full-access"}:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid sandbox")
            args.extend(["--sandbox", sandbox])

        approval = clean_option(options.get("approval"))
        if approval:
            if approval not in {"untrusted", "on-failure", "on-request", "never"}:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid approval policy")
            args.extend(["--ask-for-approval", approval])
        else:
            args.extend(["--ask-for-approval", "never"])

        local_provider = clean_option(options.get("local_provider"))
        if truthy(options.get("oss")):
            args.append("--oss")
        if local_provider:
            if local_provider not in {"lmstudio", "ollama"}:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid local provider")
            args.extend(["--local-provider", local_provider])

        for value in clean_list(options.get("add_dirs")):
            args.extend(["--add-dir", safe_project_path(project_root, value, must_exist=True)])

        if truthy(options.get("search")):
            args.append("--search")

    for value in clean_list(options.get("config_overrides")):
        args.extend(["--config", value])

    for value in clean_list(options.get("enable_features")):
        args.extend(["--enable", value])

    for value in clean_list(options.get("disable_features")):
        args.extend(["--disable", value])

    if truthy(options.get("strict_config")):
        args.append("--strict-config")

    return args


def codex_exec_common_args(options: dict[str, Any], mode: str, project_root: Path) -> list[str]:
    args: list[str] = ["--json"]
    if mode == "exec":
        args.extend(["--cd", str(project_root)])
        color = clean_option(options.get("color"))
        if color:
            if color not in {"always", "never", "auto"}:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid color")
            args.extend(["--color", color])

    if mode in {"exec", "resume"}:
        for value in clean_list(options.get("images")):
            args.extend(["--image", safe_project_path(project_root, value, must_exist=True)])

    output_schema = clean_option(options.get("output_schema"))
    if output_schema:
        args.extend(["--output-schema", safe_project_path(project_root, output_schema, must_exist=True)])

    output_last_message = clean_option(options.get("output_last_message"))
    if output_last_message:
        args.extend(["--output-last-message", safe_project_path(project_root, output_last_message, must_exist=False)])

    bool_flags = [
        ("dangerously_bypass_approvals_and_sandbox", "--dangerously-bypass-approvals-and-sandbox"),
        ("dangerously_bypass_hook_trust", "--dangerously-bypass-hook-trust"),
        ("skip_git_repo_check", "--skip-git-repo-check"),
        ("ephemeral", "--ephemeral"),
        ("ignore_user_config", "--ignore-user-config"),
        ("ignore_rules", "--ignore-rules"),
    ]
    for key, flag in bool_flags:
        if truthy(options.get(key)):
            args.append(flag)

    return args


def codex_exec_args(_options: dict[str, Any]) -> list[str]:
    return []


def codex_resume_args(options: dict[str, Any]) -> list[str]:
    args: list[str] = []
    session_id = clean_option(options.get("session_id"))
    if truthy(options.get("resume_last")):
        args.append("--last")
    if truthy(options.get("resume_all")):
        args.append("--all")
    if session_id:
        args.append(session_id)
    return args


def codex_review_args(options: dict[str, Any]) -> list[str]:
    args: list[str] = []
    if truthy(options.get("review_uncommitted")):
        args.append("--uncommitted")
    review_base = clean_option(options.get("review_base"))
    if review_base:
        args.extend(["--base", review_base])
    review_commit = clean_option(options.get("review_commit"))
    if review_commit:
        args.extend(["--commit", review_commit])
    review_title = clean_option(options.get("review_title"))
    if review_title:
        args.extend(["--title", review_title])
    return args


def clean_option(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = value.replace("\r\n", "\n").replace(",", "\n").split("\n")
    elif isinstance(value, list):
        items = value
    else:
        raise ApiError(HTTPStatus.BAD_REQUEST, "expected a list or newline separated string")
    return [str(item).strip() for item in items if str(item).strip()]


def truthy(value: Any) -> bool:
    return value is True or str(value).lower() in {"1", "true", "yes", "on"}


def safe_project_path(project_root: Path, value: str, must_exist: bool) -> str:
    raw = value.strip()
    if not raw:
        raise ApiError(HTTPStatus.BAD_REQUEST, "path value is required")
    target = Path(raw).expanduser()
    if not target.is_absolute():
        target = project_root / target
    target = target.resolve()
    try:
        target.relative_to(project_root)
    except ValueError as exc:
        raise ApiError(HTTPStatus.FORBIDDEN, f"path escapes project root: {value}") from exc
    if must_exist and not target.exists():
        raise ApiError(HTTPStatus.NOT_FOUND, f"path does not exist: {value}")
    return str(target)


def git_file_bytes(project_root: Path, revision: str, relative: str) -> bytes:
    if not relative:
        return b""
    completed = subprocess.run(
        ["git", "show", f"{revision}:{relative}"],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        return b""
    return completed.stdout


def worktree_file_bytes(project_root: Path, relative: str) -> bytes:
    target = (project_root / relative).resolve()
    try:
        target.relative_to(project_root)
    except ValueError:
        return b""
    if not target.exists() or not target.is_file():
        return b""
    return target.read_bytes()


def is_binary(data: bytes) -> bool:
    return b"\x00" in data[:4096]


def build_side_by_side_diff(old_text: str, new_text: str) -> list[dict[str, Any]]:
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    rows: list[dict[str, Any]] = []
    old_no = 1
    new_no = 1

    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        while old_no < old_start + 1:
            old_no += 1
        while new_no < new_start + 1:
            new_no += 1

        if tag == "equal":
            for index in range(old_start, old_end):
                rows.append(
                    {
                        "kind": "equal",
                        "old_no": old_no,
                        "new_no": new_no,
                        "old": old_lines[index],
                        "new": new_lines[new_no - 1] if new_no - 1 < len(new_lines) else old_lines[index],
                    }
                )
                old_no += 1
                new_no += 1
        elif tag == "delete":
            for index in range(old_start, old_end):
                rows.append(
                    {
                        "kind": "delete",
                        "old_no": old_no,
                        "new_no": "",
                        "old": old_lines[index],
                        "new": "",
                    }
                )
                old_no += 1
        elif tag == "insert":
            for index in range(new_start, new_end):
                rows.append(
                    {
                        "kind": "insert",
                        "old_no": "",
                        "new_no": new_no,
                        "old": "",
                        "new": new_lines[index],
                    }
                )
                new_no += 1
        elif tag == "replace":
            count = max(old_end - old_start, new_end - new_start)
            for offset in range(count):
                old_index = old_start + offset
                new_index = new_start + offset
                has_old = old_index < old_end
                has_new = new_index < new_end
                rows.append(
                    {
                        "kind": "replace",
                        "old_no": old_no if has_old else "",
                        "new_no": new_no if has_new else "",
                        "old": old_lines[old_index] if has_old else "",
                        "new": new_lines[new_index] if has_new else "",
                    }
                )
                if has_old:
                    old_no += 1
                if has_new:
                    new_no += 1

    return group_diff_rows(rows)


def group_diff_rows(rows: list[dict[str, Any]], context: int = 3) -> list[dict[str, Any]]:
    changed = [index for index, row in enumerate(rows) if row["kind"] != "equal"]
    if not changed:
        return [{"header": "没有内容差异", "rows": rows[: min(len(rows), 80)]}]

    ranges: list[tuple[int, int]] = []
    start = max(changed[0] - context, 0)
    end = min(changed[0] + context + 1, len(rows))
    for index in changed[1:]:
        next_start = max(index - context, 0)
        next_end = min(index + context + 1, len(rows))
        if next_start <= end:
            end = max(end, next_end)
        else:
            ranges.append((start, end))
            start, end = next_start, next_end
    ranges.append((start, end))

    hunks = []
    for start, end in ranges:
        old_no = first_line_number(rows[start:end], "old_no")
        new_no = first_line_number(rows[start:end], "new_no")
        hunks.append({"header": f"@@ -{old_no} +{new_no} @@", "rows": rows[start:end]})
    return hunks


def first_line_number(rows: list[dict[str, Any]], key: str) -> int:
    for row in rows:
        value = row.get(key)
        if isinstance(value, int):
            return value
    return 0


def load_config(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if "projects" not in config or not isinstance(config["projects"], dict):
        raise SystemExit("config must contain a projects object")
    return config


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Codex Remote HTTP server")
    parser.add_argument("--config", default="config.json", help="Path to server config JSON")
    args = parser.parse_args()

    config_path = Path(args.config).expanduser().resolve()
    config = load_config(config_path)
    host = str(config.get("host", "127.0.0.1"))
    port = int(config.get("port", 8765))
    server = CodexRemoteServer((host, port), config)

    def shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(f"Codex Remote Server listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
