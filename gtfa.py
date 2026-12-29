#!/usr/bin/env python3
"""GTFA v2 - GitHub Tools Full Akses for Termux/Linux.

Contact owner: t.me/flood1233
Requirements: requests, rich
"""
from __future__ import annotations

import base64
import json
import os
import posixpath
import re
import shutil
import sys
import time
import webbrowser
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("Dependency belum terpasang: requests\nInstall: pip install requests")
    raise SystemExit(1)

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.prompt import Confirm, Prompt
    from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn
    from rich.table import Table
    from rich.text import Text
    from rich import box
except ImportError:
    print("Dependency belum terpasang: rich\nInstall: pip install rich")
    raise SystemExit(1)

APP_NAME = "GTFA"  # ASCII-safe HTTP User-Agent
APP_DISPLAY_NAME = "GTFA — GitHub Tools Full Akses"
APP_VERSION = "2.0.0"
OWNER_CONTACT = "t.me/flood1233"
API_ROOT = "https://api.github.com"
API_VERSION = "2026-03-10"
CONFIG_PATH = Path.home() / ".gtfa.json"
REQUEST_TIMEOUT = (12, 90)
MAX_FILE_BYTES = 90 * 1024 * 1024       # margin below GitHub's 100 MB blob API limit
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024
MAX_ZIP_FILES = 5000
MAX_TREE_FILES = 90000
DEFAULT_IGNORE = [".git", "__pycache__", ".venv", "venv", "node_modules", ".idea", ".pytest_cache", ".env", "*.pem", "*.key", "id_rsa", "id_ed25519"]

console = Console()


# ------------------------------- UI / helpers -------------------------------
def pause(label: str = "Tekan Enter untuk melanjutkan") -> None:
    try:
        Prompt.ask(f"\n[dim]{label}[/dim]", default="")
    except (EOFError, KeyboardInterrupt):
        pass


def pretty_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def safe_api_message(response: requests.Response) -> Any:
    try:
        data = response.json()
        if isinstance(data, dict):
            return data.get("message") or data
        return data
    except (ValueError, json.JSONDecodeError):
        return (response.text or f"HTTP {response.status_code}")[:500]


def normalize_repo_path(value: str, allow_empty: bool = False) -> str:
    """Validate a GitHub path; always return a relative POSIX path."""
    raw = (value or "").strip().replace("\\", "/")
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("Path tidak boleh kosong.")
    if raw.startswith("/") or "\x00" in raw:
        raise ValueError("Path harus relatif dan tidak boleh mengandung karakter NUL.")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValueError("Path tidak valid: segmen '..' tidak diizinkan.")
    if any(part in (".", "..") for part in parts):
        raise ValueError("Path tidak valid.")
    return "/".join(parts)


def is_ignored_relative_path(relative_path: Path, patterns: Sequence[str]) -> bool:
    import fnmatch
    return any(pattern == part or fnmatch.fnmatch(part, pattern)
               for part in relative_path.parts for pattern in patterns)


def local_path_from_repo(root: Path, repo_path: str) -> Path:
    """Resolve a repository path under root without allowing path traversal."""
    safe = normalize_repo_path(repo_path)
    root_resolved = root.expanduser().resolve()
    candidate = root_resolved
    for part in PurePosixPath(safe).parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError(f"Komponen tujuan adalah symbolic link; menolak menulis ke sana: {candidate}")
    target = candidate.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"Path dari repo keluar dari folder tujuan: {repo_path}")
    return target


def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        console.print(f"[yellow]Config tidak bisa dibaca ({exc}). Menggunakan konfigurasi baru.[/yellow]")
        return {}


def save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        CONFIG_PATH.chmod(0o600)
    except OSError:
        pass


def ensure_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "token": "", "owner": "", "repo": "", "branch": "main",
        "pages_branch": "gh-pages", "commit_message": "Update via GTFA",
        "sync_ignore": DEFAULT_IGNORE.copy(), "request_timeout": 90,
    }
    for key, value in defaults.items():
        cfg.setdefault(key, value)
    # Environment token is preferred when present, and is not written to disk.
    env_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if env_token:
        cfg["token"] = env_token
    return cfg


def config_setup(cfg: Dict[str, Any], initial: bool = False) -> Dict[str, Any]:
    console.print(Panel(
        "Masukkan Personal Access Token GitHub dengan izin [bold]Contents: Read and write[/bold].\n"
        "GitHub Pages memerlukan izin Pages: Read and write serta Administration: Read and write.\n"
        "Token disimpan lokal dengan permission file terbatas (600).\n"
        "Folder upload otomatis mengabaikan .env dan file private-key umum.",
        title="GTFA • Setup", border_style="cyan"
    ))
    token = Prompt.ask("GitHub PAT", password=True, default=cfg.get("token", "") if not os.environ.get("GITHUB_TOKEN") else "")
    owner = Prompt.ask("Owner / username", default=cfg.get("owner", ""))
    repo = Prompt.ask("Nama repository", default=cfg.get("repo", ""))
    branch = Prompt.ask("Branch utama", default=cfg.get("branch", "main"))
    pages_branch = Prompt.ask("Branch GitHub Pages", default=cfg.get("pages_branch", "gh-pages"))
    commit_message = Prompt.ask("Default commit message", default=cfg.get("commit_message", "Update via GTFA"))
    updated = {
        **cfg,
        "token": token.strip() if token.strip() else cfg.get("token", ""),
        "owner": owner.strip(), "repo": repo.strip(),
        "branch": branch.strip() or "main",
        "pages_branch": pages_branch.strip() or "gh-pages",
        "commit_message": commit_message.strip() or "Update via GTFA",
    }
    save_config(updated)
    return updated


# ------------------------------ GitHub API -----------------------------------
class GitHubClient:
    def __init__(self, token: str, timeout: int = REQUEST_TIMEOUT[1]):
        if not token:
            raise ValueError("GitHub token belum diatur.")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        })
        self.timeout = (REQUEST_TIMEOUT[0], max(15, int(timeout)))

    def request(self, method: str, endpoint: str, **kwargs) -> requests.Response:
        url = endpoint if endpoint.startswith("https://") else API_ROOT + endpoint
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise RuntimeError(f"Koneksi ke GitHub gagal: {exc}") from exc
        if response.status_code == 401:
            raise RuntimeError("Token tidak valid atau sudah kedaluwarsa (HTTP 401).")
        if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
            reset = response.headers.get("X-RateLimit-Reset", "")
            raise RuntimeError(f"GitHub API rate limit habis. Reset timestamp: {reset or 'tidak tersedia'}.")
        return response

    def json(self, method: str, endpoint: str, expected: Sequence[int] = (200,), **kwargs) -> Any:
        response = self.request(method, endpoint, **kwargs)
        if response.status_code not in expected:
            raise RuntimeError(f"GitHub API HTTP {response.status_code}: {safe_api_message(response)}")
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"Respons GitHub bukan JSON yang valid (HTTP {response.status_code}).") from exc

    def repo_ep(self, owner: str, repo: str, suffix: str = "") -> str:
        base = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
        return base + suffix

    def test_auth(self) -> str:
        data = self.json("GET", "/user")
        return str(data.get("login", "unknown"))

    def repo_info(self, owner: str, repo: str) -> Dict[str, Any]:
        return self.json("GET", self.repo_ep(owner, repo))

    def list_repos(self, max_pages: int = 10) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            data = self.json("GET", "/user/repos", params={"per_page": 100, "page": page, "sort": "updated"})
            if not isinstance(data, list):
                break
            result.extend(data)
            if len(data) < 100:
                break
        return result

    def get_ref(self, owner: str, repo: str, branch: str) -> Dict[str, Any]:
        encoded_branch = quote(branch, safe="")
        return self.json("GET", self.repo_ep(owner, repo, f"/git/ref/heads/{encoded_branch}"))

    def create_branch(self, owner: str, repo: str, new_branch: str, source_branch: str) -> Dict[str, Any]:
        source = self.get_ref(owner, repo, source_branch)
        sha = source["object"]["sha"]
        return self.json("POST", self.repo_ep(owner, repo, "/git/refs"), expected=(201,),
                         json={"ref": f"refs/heads/{new_branch}", "sha": sha})

    def list_branches(self, owner: str, repo: str) -> List[Dict[str, Any]]:
        return self.json("GET", self.repo_ep(owner, repo, "/branches"), params={"per_page": 100})

    def get_commit(self, owner: str, repo: str, sha: str) -> Dict[str, Any]:
        return self.json("GET", self.repo_ep(owner, repo, f"/git/commits/{quote(sha, safe='')}"))

    def get_tree(self, owner: str, repo: str, branch: str) -> Tuple[str, str, List[Dict[str, Any]]]:
        ref = self.get_ref(owner, repo, branch)
        commit_sha = ref["object"]["sha"]
        commit = self.get_commit(owner, repo, commit_sha)
        tree_sha = commit["tree"]["sha"]
        data = self.json("GET", self.repo_ep(owner, repo, f"/git/trees/{quote(tree_sha, safe='')}"), params={"recursive": "1"})
        tree = data.get("tree", [])
        if data.get("truncated"):
            raise RuntimeError("Tree repository terlalu besar dan respons GitHub terpotong. Gunakan Git clone untuk repo sebesar ini.")
        if len(tree) > MAX_TREE_FILES:
            raise RuntimeError(f"Jumlah item tree melebihi batas aman {MAX_TREE_FILES}.")
        return commit_sha, tree_sha, tree

    def create_blob(self, owner: str, repo: str, raw: bytes) -> str:
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"Ukuran file {pretty_size(len(raw))} melewati batas aman {pretty_size(MAX_FILE_BYTES)}.")
        content = base64.b64encode(raw).decode("ascii")
        data = self.json("POST", self.repo_ep(owner, repo, "/git/blobs"), expected=(201,),
                         json={"content": content, "encoding": "base64"})
        return data["sha"]

    def get_blob(self, owner: str, repo: str, sha: str) -> bytes:
        data = self.json("GET", self.repo_ep(owner, repo, f"/git/blobs/{quote(sha, safe='')}"))
        content = data.get("content", "")
        if data.get("encoding") != "base64":
            raise RuntimeError("GitHub mengembalikan encoding blob yang tidak didukung.")
        return base64.b64decode(content)

    def commit_tree(self, owner: str, repo: str, branch: str, entries: List[Dict[str, Any]], message: str) -> str:
        if not entries:
            raise ValueError("Tidak ada perubahan untuk di-commit.")
        base_commit_sha, base_tree_sha, _ = self.get_tree(owner, repo, branch)
        new_tree = self.json("POST", self.repo_ep(owner, repo, "/git/trees"), expected=(201,),
                             json={"base_tree": base_tree_sha, "tree": entries})
        commit = self.json("POST", self.repo_ep(owner, repo, "/git/commits"), expected=(201,),
                           json={"message": message, "tree": new_tree["sha"], "parents": [base_commit_sha]})
        # Non-force update prevents silently overwriting a commit made by another client.
        self.json("PATCH", self.repo_ep(owner, repo, f"/git/refs/heads/{quote(branch, safe='')}"), expected=(200,),
                  json={"sha": commit["sha"], "force": False})
        return commit["sha"]

    def get_contents(self, owner: str, repo: str, path: str, branch: str) -> Any:
        suffix = "/contents" + ("/" + quote(path, safe="/") if path else "")
        return self.json("GET", self.repo_ep(owner, repo, suffix), params={"ref": branch})

    def pages_status(self, owner: str, repo: str) -> Dict[str, Any]:
        return self.json("GET", self.repo_ep(owner, repo, "/pages"))


# -------------------------- Repository operations ---------------------------
def current_repo(cfg: Dict[str, Any]) -> Tuple[str, str, str]:
    owner = str(cfg.get("owner", "")).strip()
    repo = str(cfg.get("repo", "")).strip()
    branch = str(cfg.get("branch", "main")).strip() or "main"
    if not owner or not repo:
        raise ValueError("Owner/repository belum diatur. Buka menu konfigurasi.")
    return owner, repo, branch


def make_client(cfg: Dict[str, Any]) -> GitHubClient:
    return GitHubClient(str(cfg.get("token", "")), int(cfg.get("request_timeout", 90)))


def get_tree_index(client: GitHubClient, owner: str, repo: str, branch: str) -> Tuple[str, str, Dict[str, Dict[str, Any]]]:
    commit_sha, tree_sha, tree = client.get_tree(owner, repo, branch)
    return commit_sha, tree_sha, {item.get("path", ""): item for item in tree if item.get("type") == "blob"}


def commit_upload_entries(
    client: GitHubClient, owner: str, repo: str, branch: str,
    sources: Iterable[Tuple[str, Any, int]], message: str, description: str = "upload"
) -> None:
    """Upload a group of files through Git blobs + one Git tree/commit."""
    prepared: List[Tuple[str, Any, int]] = []
    seen = set()
    for repo_path, provider, mode in sources:
        safe = normalize_repo_path(repo_path)
        if safe in seen:
            raise ValueError(f"Ada path duplikat pada daftar upload: {safe}")
        # Git cannot keep a blob and a directory at the same path in one tree.
        for other in seen:
            if safe.startswith(other + "/") or other.startswith(safe + "/"):
                raise ValueError(f"Konflik struktur path di daftar upload: '{safe}' dan '{other}'.")
        seen.add(safe)
        prepared.append((safe, provider, mode))
    if not prepared:
        console.print("[yellow]Tidak ada file yang bisa di-upload.[/yellow]")
        return
    if len(prepared) > MAX_TREE_FILES:
        raise ValueError(f"Jumlah file terlalu banyak (maksimum {MAX_TREE_FILES}).")

    # Detect exact overwrites and file<->directory path conflicts before creating blobs.
    _, _, existing = get_tree_index(client, owner, repo, branch)
    prepared_paths = {path for path, _, _ in prepared}
    conflicts = set()
    for new_path in prepared_paths:
        for old_path in existing:
            if (old_path == new_path or new_path.startswith(old_path + "/")
                    or old_path.startswith(new_path + "/")):
                conflicts.add(old_path)
    if conflicts:
        console.print(f"[yellow]{len(conflicts)} path lama akan tertimpa atau dihapus agar struktur tujuan valid.[/yellow]")
        for path in sorted(conflicts)[:12]:
            console.print(f"  • {path}")
        if len(conflicts) > 12:
            console.print(f"  • ... dan {len(conflicts) - 12} path lainnya")
        if not Confirm.ask("Lanjutkan perubahan path tersebut?", default=False):
            console.print("[cyan]Upload dibatalkan.[/cyan]")
            return

    tree_entries: List[Dict[str, Any]] = []
    # Exact path overwrites are replaced by the uploaded blob below. Ancestor/descendant
    # file conflicts must be explicitly deleted to avoid silently losing old content.
    for old_path in sorted(conflicts - prepared_paths):
        item = existing[old_path]
        tree_entries.append({"path": old_path, "mode": item.get("mode", "100644"), "type": "blob", "sha": None})

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(),
                  "[progress.percentage]{task.percentage:>3.0f}%", TimeElapsedColumn(), console=console) as progress:
        task = progress.add_task(f"Membuat blob ({description})...", total=len(prepared))
        for repo_path, provider, mode in prepared:
            raw = provider() if callable(provider) else provider
            if not isinstance(raw, (bytes, bytearray)):
                raise TypeError(f"Data file tidak valid untuk {repo_path}.")
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError(f"{repo_path} berukuran {pretty_size(len(raw))}; batas aman {pretty_size(MAX_FILE_BYTES)}.")
            blob_sha = client.create_blob(owner, repo, bytes(raw))
            tree_entries.append({"path": repo_path, "mode": "100755" if mode else "100644", "type": "blob", "sha": blob_sha})
            progress.advance(task)
    commit_sha = client.commit_tree(owner, repo, branch, tree_entries, message)
    console.print(f"[green]Berhasil upload {len(prepared)} file dalam satu commit.[/green]")
    console.print(f"[dim]Commit: {commit_sha}[/dim]")


def folder_sources(folder: Path, target_base: str, include_folder_name: bool, ignore: Sequence[str]) -> Tuple[List[Tuple[str, Any, int]], int, int]:
    folder = folder.expanduser().resolve()
    root_name = folder.name
    base = normalize_repo_path(target_base, allow_empty=True)
    sources: List[Tuple[str, Any, int]] = []
    total_bytes = 0
    for path in sorted(folder.rglob("*")):
        try:
            rel = path.relative_to(folder)
        except ValueError:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        if is_ignored_relative_path(rel, ignore):
            continue
        pieces = list(rel.parts)
        if include_folder_name:
            pieces.insert(0, root_name)
        if base:
            pieces.insert(0, base)
        repo_path = normalize_repo_path("/".join(pieces))
        stat = path.stat()
        if stat.st_size > MAX_FILE_BYTES:
            raise ValueError(f"File terlalu besar: {path} ({pretty_size(stat.st_size)}).")
        total_bytes += stat.st_size
        if total_bytes > MAX_ZIP_TOTAL_BYTES:
            raise ValueError(f"Total folder melebihi batas aman {pretty_size(MAX_ZIP_TOTAL_BYTES)}.")
        sources.append((repo_path, lambda p=path: p.read_bytes(), bool(stat.st_mode & 0o111)))
        if len(sources) > MAX_ZIP_FILES:
            raise ValueError(f"Folder memiliki lebih dari {MAX_ZIP_FILES} file.")
    return sources, total_bytes, len(sources)


def op_upload_file(cfg: Dict[str, Any], branch_override: Optional[str] = None, local_path_value: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    raw_path = local_path_value or Prompt.ask("Path file lokal (contoh: /sdcard/file.txt)")
    local = Path(raw_path).expanduser()
    if not local.exists() or not local.is_file():
        console.print("[red]File lokal tidak ditemukan.[/red]")
        return
    if local.stat().st_size > MAX_FILE_BYTES:
        console.print(f"[red]File melewati batas aman {pretty_size(MAX_FILE_BYTES)}.[/red]")
        return
    default_remote = local.name
    remote = normalize_repo_path(Prompt.ask("Path tujuan di repo", default=default_remote))
    console.print(Panel(f"Lokal: {local}\nRepo: {owner}/{repo}\nBranch: {branch}\nTarget: {remote}\nUkuran: {pretty_size(local.stat().st_size)}"))
    if not Confirm.ask("Upload file ini?", default=True):
        return
    message = Prompt.ask("Commit message", default=cfg.get("commit_message", "Update via GTFA"))
    commit_upload_entries(client, owner, repo, branch, [(remote, lambda: local.read_bytes(), bool(local.stat().st_mode & 0o111))], message)


def op_upload_folder(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    local = Path(Prompt.ask("Path folder lokal (contoh: /sdcard/projek)")).expanduser()
    if not local.exists() or not local.is_dir():
        console.print("[red]Folder lokal tidak ditemukan.[/red]")
        return
    include = Confirm.ask(f"Sertakan nama folder '{local.name}' di repo?", default=True)
    target = Prompt.ask("Folder tujuan di repo (kosong = root)", default="").strip()
    try:
        sources, total, count = folder_sources(local, target, include, cfg.get("sync_ignore", DEFAULT_IGNORE))
    except (OSError, ValueError) as exc:
        console.print(f"[red]Tidak bisa menyiapkan folder: {exc}[/red]")
        return
    if not sources:
        console.print("[yellow]Folder tidak memiliki file yang bisa di-upload (folder kosong memang tidak disimpan Git).[/yellow]")
        return
    table = Table(box=box.ROUNDED, show_header=False)
    table.add_column("Properti", style="cyan")
    table.add_column("Nilai")
    table.add_row("Folder lokal", str(local))
    table.add_row("Struktur", f"{'Dengan' if include else 'Tanpa'} nama folder '{local.name}'")
    table.add_row("Tujuan repo", target or "/ (root)")
    table.add_row("Jumlah file", str(count))
    table.add_row("Total ukuran", pretty_size(total))
    table.add_row("Branch", branch)
    console.print(table)
    if not Confirm.ask("Lanjutkan upload seluruh folder dalam satu commit?", default=True):
        return
    message = Prompt.ask("Commit message", default=cfg.get("commit_message", "Upload folder via GTFA"))
    commit_upload_entries(client, owner, repo, branch, sources, message, "folder")


def zip_file_sources(archive_path: Path, target_base: str, include_archive_name: bool) -> Tuple[List[Tuple[str, Any, int]], int]:
    archive_path = archive_path.expanduser().resolve()
    base = normalize_repo_path(target_base, allow_empty=True)
    sources: List[Tuple[str, Any, int]] = []
    seen = set()
    total_uncompressed = 0
    with zipfile.ZipFile(archive_path, "r") as archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError(f"ZIP memiliki {len(infos)} file; batas {MAX_ZIP_FILES} file.")
        if not infos:
            raise ValueError("ZIP tidak memiliki file.")

        normalized: List[Tuple[zipfile.ZipInfo, List[str], int]] = []
        for info in infos:
            # Unix file type 0120000 means symbolic link. Never materialize symlinks.
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if (unix_mode & 0o170000) == 0o120000:
                raise ValueError(f"ZIP berisi symbolic link yang ditolak: {info.filename}")
            internal = normalize_repo_path(info.filename)
            if info.flag_bits & 0x1:
                raise ValueError(f"File ZIP terenkripsi tidak didukung: {info.filename}")
            if info.file_size > MAX_FILE_BYTES:
                raise ValueError(f"File di ZIP terlalu besar: {info.filename} ({pretty_size(info.file_size)}).")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                raise ValueError(f"Total hasil ekstrak melebihi batas {pretty_size(MAX_ZIP_TOTAL_BYTES)}.")
            if info.file_size > 0 and info.compress_size > 0 and info.file_size / info.compress_size > 200:
                raise ValueError(f"Rasio kompresi terlalu tinggi (kemungkinan ZIP bomb): {info.filename}")
            normalized.append((info, list(PurePosixPath(internal).parts), unix_mode))

        # ZIP tertentu sudah berisi satu folder pembungkus dengan nama sama seperti
        # nama ZIP (contoh site.zip -> site/index.html). Hindari path site/site/... .
        same_named_wrapper = bool(include_archive_name) and all(
            len(parts) > 1 and parts[0] == archive_path.stem for _, parts, _ in normalized
        )

        for info, original_parts, unix_mode in normalized:
            pieces = original_parts[1:] if same_named_wrapper else original_parts
            if include_archive_name:
                pieces.insert(0, archive_path.stem)
            if base:
                pieces.insert(0, base)
            repo_path = normalize_repo_path("/".join(pieces))
            if repo_path in seen:
                raise ValueError(f"Path duplikat di dalam ZIP: {repo_path}")
            seen.add(repo_path)
            # Capture member name and archive path safely; open archive anew for each reader.
            member_name = info.filename
            def read_member(path=archive_path, name=member_name):
                with zipfile.ZipFile(path, "r") as zf, zf.open(name, "r") as stream:
                    return stream.read(MAX_FILE_BYTES + 1)
            mode_executable = bool(unix_mode & 0o111)
            sources.append((repo_path, read_member, mode_executable))
    return sources, total_uncompressed


def op_upload_zip(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    archive = Path(Prompt.ask("Path file ZIP lokal (contoh: /sdcard/projek.zip)")).expanduser()
    if not archive.exists() or not archive.is_file() or not zipfile.is_zipfile(archive):
        console.print("[red]File tidak ditemukan atau bukan ZIP yang valid.[/red]")
        return
    console.print(Panel(f"ZIP: {archive}\nUkuran arsip: {pretty_size(archive.stat().st_size)}\nRepo: {owner}/{repo} • {branch}"))
    extract = Confirm.ask("Ekstrak isi ZIP dan upload file-file di dalamnya?", default=True)
    if not extract:
        if archive.stat().st_size > MAX_FILE_BYTES:
            console.print(f"[red]File ZIP melewati batas aman {pretty_size(MAX_FILE_BYTES)}.[/red]")
            return
        remote = normalize_repo_path(Prompt.ask("Path tujuan ZIP di repo", default=archive.name))
        if not Confirm.ask(f"Upload ZIP sebagai satu file: {remote}?", default=True):
            return
        message = Prompt.ask("Commit message", default=cfg.get("commit_message", "Upload ZIP via GTFA"))
        commit_upload_entries(client, owner, repo, branch,
                              [(remote, lambda: archive.read_bytes(), False)], message, "file ZIP")
        return
    include_name = Confirm.ask(f"Sertakan nama arsip '{archive.stem}' sebagai folder induk?", default=True)
    target = Prompt.ask("Folder tujuan di repo (kosong = root)", default="").strip()
    try:
        sources, total = zip_file_sources(archive, target, include_name)
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError) as exc:
        console.print(f"[red]ZIP ditolak/tidak bisa dibaca: {exc}[/red]")
        return
    console.print(Panel(
        f"Mode: ekstrak lalu upload\nStruktur: {'dengan' if include_name else 'tanpa'} folder '{archive.stem}'\n"
        f"Tujuan: {target or '/ (root)'}\nJumlah file: {len(sources)}\nTotal hasil ekstrak: {pretty_size(total)}\n"
        "Semua file akan masuk dalam satu commit."
    ))
    if not Confirm.ask("Lanjutkan upload hasil ekstrak ZIP?", default=True):
        return
    message = Prompt.ask("Commit message", default=cfg.get("commit_message", f"Upload {archive.name}"))
    commit_upload_entries(client, owner, repo, branch, sources, message, "hasil ekstrak ZIP")


def op_list(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    path = normalize_repo_path(Prompt.ask("Path folder repo (kosong = root)", default=""), allow_empty=True)
    data = client.get_contents(owner, repo, path, branch)
    items = data if isinstance(data, list) else [data]
    table = Table(title=f"{owner}/{repo} • {branch} • {path or '/'}", box=box.ROUNDED)
    table.add_column("Nama")
    table.add_column("Tipe")
    table.add_column("Ukuran", justify="right")
    table.add_column("Path", overflow="fold")
    for item in sorted(items, key=lambda x: (x.get("type") != "dir", x.get("name", "").lower())):
        table.add_row(str(item.get("name", "-")), str(item.get("type", "-")),
                      pretty_size(int(item.get("size") or 0)) if item.get("type") == "file" else "-",
                      str(item.get("path", "-")))
    console.print(table)


def op_download(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    target = normalize_repo_path(Prompt.ask("Path file/folder di repo"))
    _, _, index = get_tree_index(client, owner, repo, branch)
    is_file = target in index
    prefix = target + "/"
    paths = [p for p in index if p.startswith(prefix)] if not is_file else [target]
    if not paths:
        console.print("[red]Path tidak ditemukan atau folder tidak berisi file.[/red]")
        return
    total_remote_size = sum(int(index[p].get("size") or 0) for p in paths)
    if total_remote_size > MAX_ZIP_TOTAL_BYTES or any(int(index[p].get("size") or 0) > MAX_FILE_BYTES for p in paths):
        raise ValueError(f"Folder melebihi batas download aman {pretty_size(MAX_ZIP_TOTAL_BYTES)} atau memiliki file di atas {pretty_size(MAX_FILE_BYTES)}.")
    if is_file:
        if int(index[target].get("size") or 0) > MAX_FILE_BYTES:
            raise ValueError(f"File melebihi batas download aman {pretty_size(MAX_FILE_BYTES)}; gunakan Git clone untuk file besar.")
        default_local = Path(target).name
        local = Path(Prompt.ask("Simpan file sebagai", default=default_local)).expanduser()
        if local.exists() and not Confirm.ask(f"{local} sudah ada. Timpa?", default=False):
            return
        blob = client.get_blob(owner, repo, index[target]["sha"])
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(blob)
        console.print(f"[green]File tersimpan: {local} ({pretty_size(len(blob))})[/green]")
        return
    mode = Prompt.ask("Format download: [1] folder biasa [2] ZIP", choices=["1", "2"], default="1")
    default_name = Path(target).name
    destination = Path(Prompt.ask("Lokasi tujuan", default=f"./{default_name}" if mode == "1" else f"./{default_name}.zip")).expanduser()
    if destination.exists() and not Confirm.ask(f"{destination} sudah ada. Lanjutkan/overwrite?", default=False):
        return
    if mode == "1" and destination.exists() and not destination.is_dir():
        raise ValueError(f"Lokasi tujuan sudah ada tetapi bukan folder: {destination}")
    if mode == "2" and destination.exists() and destination.is_dir():
        raise ValueError(f"Lokasi ZIP sudah ada tetapi berupa folder: {destination}")
    if mode == "2":
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(),
                          "[progress.percentage]{task.percentage:>3.0f}%", console=console) as progress:
                task = progress.add_task("Mengunduh dan membuat ZIP...", total=len(paths))
                for repo_path in paths:
                    safe_rel = normalize_repo_path(repo_path[len(prefix):])
                    raw = client.get_blob(owner, repo, index[repo_path]["sha"])
                    archive.writestr(safe_rel, raw)
                    progress.advance(task)
        console.print(f"[green]Folder berhasil diunduh sebagai ZIP: {destination}[/green]")
    else:
        destination.mkdir(parents=True, exist_ok=True)
        with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(),
                      "[progress.percentage]{task.percentage:>3.0f}%", console=console) as progress:
            task = progress.add_task("Mengunduh folder...", total=len(paths))
            for repo_path in paths:
                safe_rel = repo_path[len(prefix):]
                local = local_path_from_repo(destination, safe_rel)
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(client.get_blob(owner, repo, index[repo_path]["sha"]))
                progress.advance(task)
        console.print(f"[green]Folder berhasil diunduh ke: {destination}[/green]")


def op_delete(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    target = normalize_repo_path(Prompt.ask("Path file/folder repo yang ingin dihapus"))
    _, _, index = get_tree_index(client, owner, repo, branch)
    if target in index:
        chosen = [target]
    else:
        chosen = [path for path in index if path.startswith(target + "/")]
    if not chosen:
        console.print("[red]File/folder tidak ditemukan.[/red]")
        return
    console.print(f"[yellow]Akan menghapus {len(chosen)} file dari {target}.[/yellow]")
    for item in chosen[:10]:
        console.print(f"  • {item}")
    if len(chosen) > 10:
        console.print(f"  • ... dan {len(chosen) - 10} file lainnya")
    if not Confirm.ask("Hapus seluruh item di atas? Tindakan ini membuat commit baru.", default=False):
        return
    message = Prompt.ask("Commit message", default=f"Delete {target}")
    entries = [{"path": p, "mode": index[p].get("mode", "100644"), "type": "blob", "sha": None} for p in chosen]
    sha = client.commit_tree(owner, repo, branch, entries, message)
    console.print(f"[green]Berhasil menghapus {len(chosen)} file. Commit: {sha}[/green]")


def op_rename(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    old = normalize_repo_path(Prompt.ask("Path asal file/folder"))
    new = normalize_repo_path(Prompt.ask("Path tujuan baru"))
    if old == new or new.startswith(old + "/") or old.startswith(new + "/"):
        console.print("[red]Path tujuan tidak valid karena sama atau saling bertumpuk dengan path asal.[/red]")
        return
    _, _, index = get_tree_index(client, owner, repo, branch)
    is_file = old in index
    source_paths = [old] if is_file else [p for p in index if p.startswith(old + "/")]
    if not source_paths:
        console.print("[red]Path asal tidak ditemukan.[/red]")
        return
    destination_paths = [new] if is_file else [new + p[len(old):] for p in source_paths]
    source_set = set(source_paths)
    # For a directory move, consider the entire destination subtree. Extra files there
    # are removed as part of replacement, so they must be explicitly disclosed.
    destination_existing = [p for p in index
                            if (p == new or p.startswith(new + "/") or new.startswith(p + "/"))
                            and p not in source_set]
    if destination_existing:
        console.print(f"[yellow]Tujuan berisi {len(destination_existing)} file yang akan tertimpa/dihapus.[/yellow]")
        for p in destination_existing[:12]:
            console.print(f"  • {p}")
        if len(destination_existing) > 12:
            console.print(f"  • ... dan {len(destination_existing) - 12} file lainnya")
        if not Confirm.ask("Ganti seluruh isi tujuan dengan file dari sumber?", default=False):
            return
    console.print(f"Akan memindahkan {len(source_paths)} file: {old} -> {new}")
    if not Confirm.ask("Lanjutkan rename/move?", default=False):
        return
    message = Prompt.ask("Commit message", default=f"Rename {old} to {new}")
    changes: Dict[str, Dict[str, Any]] = {}
    for p in destination_existing:
        item = index[p]
        changes[p] = {"path": p, "mode": item.get("mode", "100644"), "type": "blob", "sha": None}
    for source_path in source_paths:
        item = index[source_path]
        destination_path = new if is_file else new + source_path[len(old):]
        changes[destination_path] = {"path": destination_path, "mode": item.get("mode", "100644"), "type": "blob", "sha": item["sha"]}
        changes[source_path] = {"path": source_path, "mode": item.get("mode", "100644"), "type": "blob", "sha": None}
    sha = client.commit_tree(owner, repo, branch, list(changes.values()), message)
    console.print(f"[green]Rename/move berhasil dalam satu commit. {sha}[/green]")


# ------------------------------- Branch tools -------------------------------
def op_switch_repo(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    mode = Prompt.ask("Pilih repo: [1] ketik owner/repo [2] pilih dari daftar", choices=["1", "2"], default="2")
    if mode == "1":
        entered = Prompt.ask("Owner/repo")
        if "/" not in entered:
            raise ValueError("Format harus owner/repo.")
        owner, repo = [p.strip() for p in entered.split("/", 1)]
    else:
        repos = client.list_repos()
        if not repos:
            console.print("[yellow]Tidak ada repository yang dapat diakses.[/yellow]")
            return
        table = Table(title="Repository yang bisa diakses", box=box.SIMPLE)
        table.add_column("#", justify="right")
        table.add_column("Repository")
        table.add_column("Visibility")
        table.add_column("Default branch")
        for i, item in enumerate(repos, 1):
            table.add_row(str(i), item.get("full_name", ""), "Private" if item.get("private") else "Public", item.get("default_branch", ""))
        console.print(table)
        number = int(Prompt.ask(f"Nomor repo (1-{len(repos)})"))
        if number < 1 or number > len(repos):
            raise ValueError("Nomor pilihan di luar daftar.")
        selected = repos[number - 1]
        owner = selected["owner"]["login"]
        repo = selected["name"]
        cfg["branch"] = selected.get("default_branch") or cfg.get("branch", "main")
    info = client.repo_info(owner, repo)
    cfg["owner"], cfg["repo"] = owner, repo
    chosen_branch = cfg.get("branch") or info.get("default_branch") or "main"
    try:
        client.get_ref(owner, repo, chosen_branch)
    except RuntimeError as branch_error:
        if "HTTP 404" not in str(branch_error) and "Not Found" not in str(branch_error):
            raise
        chosen_branch = info.get("default_branch") or "main"
    cfg["branch"] = chosen_branch
    save_config(cfg)
    console.print(f"[green]Repo aktif: {owner}/{repo} • branch {cfg['branch']}[/green]")


def op_switch_branch(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    branches = client.list_branches(owner, repo)
    if not branches:
        console.print("[yellow]Repository belum memiliki branch yang bisa ditampilkan.[/yellow]")
        return
    table = Table(title=f"Branches • {owner}/{repo}", box=box.SIMPLE)
    table.add_column("#")
    table.add_column("Nama")
    table.add_column("Protected")
    for i, branch in enumerate(branches, 1):
        table.add_row(str(i), branch.get("name", ""), str(branch.get("protected", False)))
    console.print(table)
    selected = Prompt.ask("Masukkan nama branch yang ingin dijadikan aktif", default=cfg.get("branch", "main"))
    client.get_ref(owner, repo, selected)
    cfg["branch"] = selected
    save_config(cfg)
    console.print(f"[green]Branch aktif sekarang: {selected}[/green]")


def op_create_branch(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, current = current_repo(cfg)
    new_branch = Prompt.ask("Nama branch baru").strip()
    forbidden = set(" ~^:?*[\\")
    if (not new_branch or new_branch.startswith("refs/") or ".." in new_branch
            or new_branch.endswith(("/", ".", ".lock")) or new_branch.startswith("/")
            or "@{" in new_branch or any(ch in forbidden for ch in new_branch)):
        raise ValueError("Nama branch tidak valid menurut aturan Git refs.")
    source = Prompt.ask("Buat dari branch", default=current)
    if Confirm.ask(f"Buat branch '{new_branch}' dari '{source}' dan langsung aktifkan?", default=True):
        client.create_branch(owner, repo, new_branch, source)
        cfg["branch"] = new_branch
        save_config(cfg)
        console.print(f"[green]Branch {new_branch} dibuat dan diaktifkan.[/green]")


# ------------------------------- GitHub Pages -------------------------------
def pages_request(client: GitHubClient, method: str, owner: str, repo: str, payload: Optional[Dict[str, Any]] = None,
                  expected: Sequence[int] = (200,)) -> Any:
    endpoint = client.repo_ep(owner, repo, "/pages")
    if payload is not None:
        return client.json(method, endpoint, expected=expected, json=payload)
    return client.json(method, endpoint, expected=expected)


def save_pages_configuration(client: GitHubClient, owner: str, repo: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Create Pages when disabled; update it when already configured."""
    try:
        client.pages_status(owner, repo)
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc) and "Not Found" not in str(exc):
            raise
        return pages_request(client, "POST", owner, repo, payload, expected=(201, 202))
    return pages_request(client, "PUT", owner, repo, payload, expected=(204,))


def ensure_branch(client: GitHubClient, owner: str, repo: str, branch: str, base_branch: str) -> None:
    try:
        client.get_ref(owner, repo, branch)
        return
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc) and "Not Found" not in str(exc):
            raise
    client.create_branch(owner, repo, branch, base_branch)
    console.print(f"[green]Branch '{branch}' berhasil dibuat dari '{base_branch}'.[/green]")


def op_pages_status(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    data = client.pages_status(owner, repo)
    table = Table(title=f"GitHub Pages • {owner}/{repo}", box=box.ROUNDED)
    table.add_column("Properti", style="cyan")
    table.add_column("Nilai")
    source = data.get("source") or {}
    for key, value in [
        ("URL", data.get("html_url")), ("Status", data.get("status")),
        ("Source branch", source.get("branch")), ("Source path", source.get("path")),
        ("Custom domain", data.get("cname")), ("HTTPS", data.get("https_enforced")),
    ]:
        table.add_row(key, str(value if value is not None else "-"))
    console.print(table)


def op_pages_create(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, base_branch = current_repo(cfg)
    pages_branch = Prompt.ask("Branch untuk Pages", default=cfg.get("pages_branch", "gh-pages"))
    ensure_branch(client, owner, repo, pages_branch, base_branch)
    index_path = Prompt.ask("Path file utama", default="index.html")
    index_path = normalize_repo_path(index_path)
    page_title = Prompt.ask("Judul website", default=f"{repo} • GitHub Pages")
    html = (
        "<!doctype html>\n<html lang=\"id\">\n<head>\n"
        "  <meta charset=\"utf-8\">\n  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"  <title>{page_title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</title>\n"
        "  <style>body{font:16px system-ui,sans-serif;max-width:760px;margin:12vh auto;padding:24px;line-height:1.6}"
        "a{color:#0969da}</style>\n</head>\n<body>\n"
        f"  <h1>{page_title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</h1>\n"
        f"  <p>Website ini dibuat melalui {APP_NAME}.</p>\n"
        f"  <p><a href=\"https://github.com/{owner}/{repo}\">Lihat repository</a></p>\n"
        f"  <p>Owner contact: <a href=\"https://t.me/flood1233\">{OWNER_CONTACT}</a></p>\n"
        "</body>\n</html>\n"
    ).encode("utf-8")
    if not Confirm.ask(f"Buat/update {index_path} dan aktifkan Pages dari {pages_branch}:/ ?", default=True):
        return
    message = Prompt.ask("Commit message", default=f"Initialize GitHub Pages for {repo}")
    commit_upload_entries(client, owner, repo, pages_branch, [(index_path, html, False)], message, "GitHub Pages")
    payload = {"source": {"branch": pages_branch, "path": "/"}}
    save_pages_configuration(client, owner, repo, payload)
    status = client.pages_status(owner, repo)
    console.print(f"[green]GitHub Pages berhasil dikonfigurasi. URL: {status.get('html_url', 'cek status Pages')}[/green]")
    cfg["pages_branch"] = pages_branch
    save_config(cfg)


def op_pages_configure(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, base_branch = current_repo(cfg)
    branch = Prompt.ask("Source branch", default=cfg.get("pages_branch", "gh-pages"))
    path = Prompt.ask("Source folder", choices=["/", "/docs"], default="/")
    ensure_branch(client, owner, repo, branch, base_branch)
    domain = Prompt.ask("Custom domain (kosong = tidak digunakan)", default="").strip()
    payload: Dict[str, Any] = {"source": {"branch": branch, "path": path}}
    if domain:
        if "/" in domain or " " in domain:
            raise ValueError("Format custom domain tidak valid.")
        payload["cname"] = domain
    save_pages_configuration(client, owner, repo, payload)
    cfg["pages_branch"] = branch
    save_config(cfg)
    status = client.pages_status(owner, repo)
    console.print(f"[green]Konfigurasi Pages tersimpan. URL: {status.get('html_url', 'cek status Pages')}[/green]")


def op_pages_edit(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    branch = Prompt.ask("Branch Pages", default=cfg.get("pages_branch", "gh-pages"))
    path = normalize_repo_path(Prompt.ask("Path file yang diedit", default="index.html"))
    _, _, index = get_tree_index(client, owner, repo, branch)
    item = index.get(path)
    if not item:
        console.print("[red]File tidak ditemukan di branch tersebut.[/red]")
        return
    current = client.get_blob(owner, repo, item["sha"]).decode("utf-8", errors="replace")
    preview = current[:1000] + ("\n...[preview dipotong]" if len(current) > 1000 else "")
    console.print(Panel(preview, title=f"Preview {path}"))
    if not Confirm.ask("Edit isi file ini?", default=False):
        return
    console.print("[cyan]Masukkan isi baru. Akhiri dengan satu baris __END__. Isi kosong akan ditolak.[/cyan]")
    lines: List[str] = []
    while True:
        line = Prompt.ask("")
        if line == "__END__":
            break
        lines.append(line)
    updated = "\n".join(lines)
    if not updated.strip():
        console.print("[yellow]Isi baru kosong. Tidak ada perubahan.[/yellow]")
        return
    if updated == current:
        console.print("[yellow]Tidak ada perubahan pada file.[/yellow]")
        return
    backup_path = normalize_repo_path(f".gtfa-backups/{path}.bak")
    if backup_path == path:
        raise ValueError("Path backup bertabrakan dengan file utama.")
    if backup_path in index and not Confirm.ask(f"Backup {backup_path} sudah ada. Timpa backup lama?", default=False):
        return
    if not Confirm.ask(f"Simpan backup lama ke {backup_path} lalu update {path}?", default=True):
        return
    message = Prompt.ask("Commit message", default=f"Edit {path}")
    commit_upload_entries(client, owner, repo, branch,
        [(backup_path, current.encode("utf-8"), False), (path, updated.encode("utf-8"), False)],
        message, "edit Pages + backup")


def op_pages_add(cfg: Dict[str, Any]) -> None:
    branch = Prompt.ask("Branch Pages tujuan", default=cfg.get("pages_branch", "gh-pages"))
    choice = Prompt.ask("Tambah: [1] file [2] folder [3] ZIP", choices=["1", "2", "3"], default="1")
    if choice == "1":
        op_upload_file(cfg, branch_override=branch)
    elif choice == "2":
        op_upload_folder(cfg, branch_override=branch)
    else:
        op_upload_zip(cfg, branch_override=branch)


def op_pages_rebuild(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    client.json("POST", client.repo_ep(owner, repo, "/pages/builds"), expected=(201, 202))
    console.print("[green]Permintaan rebuild GitHub Pages berhasil dikirim.[/green]")


def op_pages_delete(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    console.print("[yellow]Ini akan menonaktifkan konfigurasi GitHub Pages, bukan menghapus file website di repo.[/yellow]")
    if not Confirm.ask("Yakin nonaktifkan GitHub Pages?", default=False):
        return
    client.json("DELETE", client.repo_ep(owner, repo, "/pages"), expected=(204,))
    console.print("[green]Konfigurasi GitHub Pages dihapus.[/green]")
    pages_branch = cfg.get("pages_branch", "gh-pages")
    if Confirm.ask(f"Hapus branch '{pages_branch}' juga? Ini akan menghapus seluruh riwayat branch tersebut.", default=False):
        client.json("DELETE", client.repo_ep(owner, repo, f"/git/refs/heads/{quote(pages_branch, safe='')}"), expected=(204,))
        console.print(f"[green]Branch {pages_branch} dihapus.[/green]")


def op_pages_preview(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, _ = current_repo(cfg)
    try:
        data = client.pages_status(owner, repo)
    except RuntimeError as exc:
        console.print(f"[yellow]Pages belum aktif atau tidak bisa diakses: {exc}[/yellow]")
        return
    url = data.get("html_url")
    if not url:
        console.print("[yellow]URL Pages belum tersedia.[/yellow]")
        return
    console.print(f"[cyan]{url}[/cyan]")
    if Confirm.ask("Buka URL di browser?", default=True):
        webbrowser.open(url)
    if Confirm.ask("Ambil preview HTML teks (maks 1.000 karakter)?", default=False):
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        console.print(Panel(response.text[:1000] + ("\n...[dipotong]" if len(response.text) > 1000 else "")))


def op_backup_branch(cfg: Dict[str, Any], branch_override: Optional[str] = None) -> None:
    client = make_client(cfg)
    owner, repo, branch = current_repo(cfg)
    branch = branch_override or branch
    destination = Path(Prompt.ask("Folder tujuan backup", default=f"./{owner}_{repo}_{branch}_backup")).expanduser()
    if destination.exists() and not destination.is_dir():
        raise ValueError(f"Lokasi backup sudah ada tetapi bukan folder: {destination}")
    if destination.exists() and any(destination.iterdir()) and not Confirm.ask(f"{destination} tidak kosong. Tetap tulis backup ke sana?", default=False):
        return
    _, _, index = get_tree_index(client, owner, repo, branch)
    if not index:
        console.print("[yellow]Branch tidak memiliki file.[/yellow]")
        return
    total_bytes = sum(int(item.get("size") or 0) for item in index.values())
    if total_bytes > MAX_ZIP_TOTAL_BYTES or any(int(item.get("size") or 0) > MAX_FILE_BYTES for item in index.values()):
        raise ValueError(f"Backup melebihi batas aman {pretty_size(MAX_ZIP_TOTAL_BYTES)} atau memiliki file di atas {pretty_size(MAX_FILE_BYTES)}.")
    destination.mkdir(parents=True, exist_ok=True)
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(),
                  "[progress.percentage]{task.percentage:>3.0f}%", TimeElapsedColumn(), console=console) as progress:
        task = progress.add_task("Backup branch...", total=len(index))
        for repo_path, item in index.items():
            local = local_path_from_repo(destination, repo_path)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(client.get_blob(owner, repo, item["sha"]))
            progress.advance(task)
    console.print(f"[green]Backup selesai: {destination} ({len(index)} file).[/green]")


# -------------------------- Auto-sync (stdlib) -------------------------------
def snapshot_folder(root: Path, ignore: Sequence[str]) -> Dict[str, Tuple[int, int]]:
    snapshot: Dict[str, Tuple[int, int]] = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            rel = path.relative_to(root)
            if is_ignored_relative_path(rel, ignore):
                continue
            st = path.stat()
            snapshot[rel.as_posix()] = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return snapshot


def dev_auto_sync(cfg: Dict[str, Any]) -> None:
    client = make_client(cfg)
    owner, repo, default_branch = current_repo(cfg)
    local = Path(Prompt.ask("Folder lokal yang dipantau", default="./")).expanduser().resolve()
    if not local.is_dir():
        console.print("[red]Folder tidak ditemukan.[/red]")
        return
    branch = Prompt.ask("Branch tujuan sync", default=default_branch)
    target = normalize_repo_path(Prompt.ask("Folder tujuan repo (kosong = root)", default=""), allow_empty=True)
    interval = int(Prompt.ask("Interval pemeriksaan (detik)", default="3"))
    interval = max(2, min(interval, 60))
    ignore = cfg.get("sync_ignore", DEFAULT_IGNORE)
    console.print(Panel(f"Auto-sync aktif\nLokal: {local}\nRepo: {owner}/{repo}\nBranch: {branch}\nTujuan: {target or '/'}\nInterval: {interval}s\nCtrl+C untuk berhenti."))
    previous = snapshot_folder(local, ignore)
    if Confirm.ask("Upload semua file yang sudah ada sebelum mulai memantau?", default=False):
        sources, _, _ = folder_sources(local, target, False, ignore)
        if sources:
            commit_upload_entries(client, owner, repo, branch, sources, f"Initial sync from {local.name}", "initial sync")
    try:
        while True:
            time.sleep(interval)
            current = snapshot_folder(local, ignore)
            added_or_changed = [p for p, meta in current.items() if previous.get(p) != meta]
            removed = [p for p in previous if p not in current]
            try:
                if added_or_changed:
                    entries = []
                    for rel in added_or_changed:
                        local_file = local / Path(rel)
                        if not local_file.is_file():
                            continue
                        repo_path = normalize_repo_path(f"{target}/{rel}" if target else rel)
                        raw = local_file.read_bytes()
                        blob_sha = client.create_blob(owner, repo, raw)
                        entries.append({"path": repo_path, "mode": "100755" if local_file.stat().st_mode & 0o111 else "100644", "type": "blob", "sha": blob_sha})
                    if entries:
                        commit_sha = client.commit_tree(owner, repo, branch, entries, f"Auto-sync {len(entries)} file(s)")
                        console.print(f"[green]Sync upload: {len(entries)} file(s) • {commit_sha[:8]}[/green]")
                if removed:
                    _, _, index = get_tree_index(client, owner, repo, branch)
                    entries = []
                    for rel in removed:
                        repo_path = normalize_repo_path(f"{target}/{rel}" if target else rel)
                        item = index.get(repo_path)
                        if item:
                            entries.append({"path": repo_path, "mode": item.get("mode", "100644"), "type": "blob", "sha": None})
                    if entries:
                        commit_sha = client.commit_tree(owner, repo, branch, entries, f"Auto-sync delete {len(entries)} file(s)")
                        console.print(f"[yellow]Sync hapus: {len(entries)} file(s) • {commit_sha[:8]}[/yellow]")
                previous = current
            except Exception as exc:
                console.print(f"[red]Auto-sync gagal pada siklus ini: {exc}. Akan mencoba lagi pada siklus berikutnya.[/red]")
    except KeyboardInterrupt:
        console.print("\n[cyan]Auto-sync dihentikan.[/cyan]")


# --------------------------------- Menus --------------------------------------
def show_header(cfg: Dict[str, Any]) -> None:
    owner = cfg.get("owner") or "-"
    repo = cfg.get("repo") or "-"
    branch = cfg.get("branch") or "main"
    console.print(Panel(
        f"[bold cyan]{APP_DISPLAY_NAME}[/bold cyan] [dim]v{APP_VERSION}[/dim]\n"
        f"Repo: [bold]{owner}/{repo}[/bold]   Branch: [bold]{branch}[/bold]\n"
        f"Owner contact: [link=https://t.me/flood1233]{OWNER_CONTACT}[/link]",
        border_style="cyan"
    ))


def action(label: str, fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except (KeyboardInterrupt, EOFError):
        console.print("\n[yellow]Operasi dibatalkan.[/yellow]")
    except Exception as exc:
        console.print(f"[red]Operasi gagal: {exc}[/red]")


def pages_menu(cfg: Dict[str, Any]) -> None:
    while True:
        console.clear()
        owner, repo = cfg.get("owner", "-"), cfg.get("repo", "-")
        console.print(Panel(f"GitHub Pages • {owner}/{repo}\n[1] Setup otomatis + index.html\n[2] Konfigurasi source branch/folder/custom domain\n[3] Lihat status Pages\n[4] Preview / buka website\n[5] Rebuild / deploy ulang\n[6] Backup branch Pages\n[7] Tambah file/folder/ZIP ke Pages\n[8] Edit file Pages (backup otomatis)\n[9] Nonaktifkan Pages\n[0] Kembali", title="Pages Manager", border_style="cyan"))
        choice = Prompt.ask("Pilih", choices=[str(i) for i in range(10)], default="0")
        if choice == "0":
            return
        functions = {"1": op_pages_create, "2": op_pages_configure, "3": op_pages_status,
                    "4": op_pages_preview, "5": op_pages_rebuild, "7": op_pages_add,
                    "8": op_pages_edit, "9": op_pages_delete}
        if choice == "6":
            action("backup", op_backup_branch, cfg, cfg.get("pages_branch", "gh-pages"))
        else:
            action("pages", functions[choice], cfg)
        pause()


def dev_menu(cfg: Dict[str, Any]) -> None:
    while True:
        console.clear()
        console.print(Panel("[1] Backup seluruh branch aktif\n[2] Auto-sync folder lokal ke GitHub\n[0] Kembali", title="Developer Tools"))
        choice = Prompt.ask("Pilih", choices=["0", "1", "2"], default="0")
        if choice == "0":
            return
        if choice == "1":
            action("backup", op_backup_branch, cfg)
        elif choice == "2":
            action("auto-sync", dev_auto_sync, cfg)
        pause()


def change_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    token = Prompt.ask("GitHub PAT (kosong = pertahankan token)", password=True, default="")
    if token.strip():
        cfg["token"] = token.strip()
    cfg["owner"] = Prompt.ask("Owner", default=cfg.get("owner", "")).strip()
    cfg["repo"] = Prompt.ask("Repository", default=cfg.get("repo", "")).strip()
    cfg["branch"] = Prompt.ask("Branch aktif", default=cfg.get("branch", "main")).strip() or "main"
    cfg["pages_branch"] = Prompt.ask("Branch Pages", default=cfg.get("pages_branch", "gh-pages")).strip() or "gh-pages"
    cfg["commit_message"] = Prompt.ask("Default commit message", default=cfg.get("commit_message", "Update via GTFA"))
    save_config(cfg)
    return cfg


def main_menu_loop() -> None:
    cfg = ensure_config(load_config())
    if not cfg.get("token") or not cfg.get("owner") or not cfg.get("repo"):
        cfg = config_setup(cfg, initial=True)
    client = make_client(cfg)
    try:
        login = client.test_auth()
        repo_info = client.repo_info(cfg["owner"], cfg["repo"])
        try:
            client.get_ref(cfg["owner"], cfg["repo"], cfg.get("branch", "main"))
        except RuntimeError as branch_error:
            if "HTTP 404" not in str(branch_error) and "Not Found" not in str(branch_error):
                raise
            default_branch = repo_info.get("default_branch") or "main"
            console.print(f"[yellow]Branch '{cfg.get('branch')}' tidak ditemukan. Menggunakan default branch '{default_branch}'.[/yellow]")
            cfg["branch"] = default_branch
            save_config(cfg)
    except Exception as exc:
        console.print(f"[red]Autentikasi/akses repository gagal: {exc}[/red]")
        if Confirm.ask("Buka pengaturan dan masukkan ulang token/repo?", default=True):
            cfg = config_setup(cfg)
            save_config(cfg)
            client = make_client(cfg)
            login = client.test_auth()
            client.repo_info(cfg["owner"], cfg["repo"])
        else:
            return
    console.print(f"[green]Terhubung sebagai @{login}.[/green]")
    pause()

    while True:
        console.clear()
        show_header(cfg)
        menu = (
            "[bold]UPLOAD[/bold]\n"
            "[1] Upload file\n[2] Upload folder (pilih sertakan nama folder / isi saja)\n[3] Upload ZIP (upload ZIP / ekstrak lalu upload)\n\n"
            "[bold]REPOSITORY[/bold]\n"
            "[4] Lihat isi repo\n[5] Download file/folder (folder atau ZIP)\n[6] Hapus file/folder\n[7] Rename / move file/folder\n\n"
            "[bold]REPO & BRANCH[/bold]\n"
            "[8] Ganti repository\n[9] Ganti branch aktif\n[10] Buat branch baru\n[11] GitHub Pages Manager\n[12] Developer Tools (backup / auto-sync)\n[13] Pengaturan token & konfigurasi\n[0] Keluar"
        )
        console.print(Panel(menu, title="Main Menu", border_style="cyan"))
        choice = Prompt.ask("Pilih menu", choices=[str(i) for i in range(14)], default="0")
        if choice == "0":
            console.print("[cyan]Sampai jumpa![/cyan]")
            return
        actions = {
            "1": op_upload_file, "2": op_upload_folder, "3": op_upload_zip,
            "4": op_list, "5": op_download, "6": op_delete, "7": op_rename,
            "8": op_switch_repo, "9": op_switch_branch, "10": op_create_branch,
        }
        if choice in actions:
            action("menu", actions[choice], cfg)
        elif choice == "11":
            pages_menu(cfg)
        elif choice == "12":
            dev_menu(cfg)
        elif choice == "13":
            cfg = change_config(cfg)
            # Validate the new credentials immediately instead of failing later.
            try:
                active_client = make_client(cfg)
                active_client.test_auth()
                active_repo = active_client.repo_info(cfg["owner"], cfg["repo"])
                try:
                    active_client.get_ref(cfg["owner"], cfg["repo"], cfg["branch"])
                except RuntimeError as branch_error:
                    if "HTTP 404" not in str(branch_error) and "Not Found" not in str(branch_error):
                        raise
                    cfg["branch"] = active_repo.get("default_branch") or "main"
                    save_config(cfg)
                    console.print(f"[yellow]Branch aktif diperbarui ke {cfg['branch']}.[/yellow]")
                console.print("[green]Konfigurasi dan akses berhasil divalidasi.[/green]")
            except Exception as exc:
                console.print(f"[red]Konfigurasi tersimpan tetapi validasi gagal: {exc}[/red]")
        pause()


def main() -> int:
    console.clear()
    console.print(Panel.fit(
        f"[bold cyan]{APP_DISPLAY_NAME} v{APP_VERSION}[/bold cyan]\n"
        "Repository manager untuk Termux / Linux\n"
        f"Owner contact: [link=https://t.me/flood1233]{OWNER_CONTACT}[/link]",
        border_style="cyan"
    ))
    try:
        main_menu_loop()
        return 0
    except KeyboardInterrupt:
        console.print("\n[cyan]Program dihentikan.[/cyan]")
        return 0
    except EOFError:
        console.print("\n[yellow]Input ditutup. Program keluar.[/yellow]")
        return 0
    except Exception as exc:
        console.print(f"[red]Fatal error: {exc}[/red]")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
