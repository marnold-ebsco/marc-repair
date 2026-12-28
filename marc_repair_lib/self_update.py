"""Update check (and optional self-update) for an install.sh installation.

An install.sh install has no `.git`; it records the commit it was built from
in `.marc_repair_install_info` / `.marc_repair_install_version` next to
marc_repair.py. At the start of a run this module compares that commit with
the latest on GitHub:

  * default: print a one-line notice when a newer commit exists (never an
    error -- no network, a git checkout or an unknown install just stays
    silent). At an interactive terminal it also asks "Update now? [y/N]" and
    on yes proceeds as --self-update; non-interactive runs only print;
  * `--self-update`: fetch install.sh at the newest commit, run it against
    this install, then re-launch the same command line with the new code
    (a running Python process can't safely swap its own modules, so it
    restarts rather than carrying on).

A git checkout is never touched: update it with git.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.request

REPO = "marnold-ebsco/marc-repair"
#: Set in the re-launched process so a failed update can't loop forever.
GUARD_ENV = "MARC_REPAIR_SELF_UPDATED"
_TIMEOUT = 5


def base_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def venv_built_version(prefix: str | None = None) -> tuple[int, int] | None:
    """major.minor the running venv was built with, from pyvenv.cfg.

    None when not in a venv, or pyvenv.cfg is missing/unreadable/unparseable.
    """
    try:
        if prefix is None:
            if sys.prefix == sys.base_prefix:
                return None
            prefix = sys.prefix
        text = _read(os.path.join(prefix, "pyvenv.cfg"))
        for line in text.splitlines():
            key, sep, val = line.partition("=")
            if sep and key.strip() in ("version", "version_info"):
                parts = val.strip().split(".")
                return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return None


def rebuild_command() -> str:
    return f"{os.path.join(base_dir(), 'install.sh')} --dir {base_dir()} --recreate-venv"


def venv_mismatch_message(
    prefix: str | None = None, running: tuple[int, int] | None = None
) -> str | None:
    """Message when the venv was built for another Python minor version."""
    try:
        built = venv_built_version(prefix)
        if built is None:
            return None
        now = running or (sys.version_info[0], sys.version_info[1])
        if built == now:
            return None
        return (
            f"this venv was built with Python {built[0]}.{built[1]} but is now "
            f"running Python {now[0]}.{now[1]} (the python3 alias moved), so its "
            f"installed packages are not visible. Rebuild it with: "
            f"{rebuild_command()}"
        )
    except Exception:
        return None


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def installed_commit(base: str) -> tuple[str, str]:
    """(sha, ref) recorded by install.sh; ("", "main") when there is no record."""
    info: dict[str, str] = {}
    for line in _read(os.path.join(base, ".marc_repair_install_info")).splitlines():
        key, sep, value = line.partition("=")
        if sep:
            info[key.strip()] = value.strip()
    sha = info.get("sha") or _read(os.path.join(base, ".marc_repair_install_version")).strip()
    return sha, info.get("ref") or "main"


def latest_commit(ref: str) -> str | None:
    """Newest commit SHA of `ref` on GitHub, or None when it can't be reached."""
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/commits/{ref}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "marc_repair"},
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.load(resp)["sha"]
    except Exception:  # noqa: BLE001 - offline, rate-limited, bad JSON: all "unknown"
        return None


def commit_date(sha: str) -> str:
    """YYYY-MM-DD the commit was made, or "" when it can't be looked up."""
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/commits/{sha}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "marc_repair"},
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.load(resp)["commit"]["committer"]["date"][:10]
    except Exception:  # noqa: BLE001 - the date is decoration; never fail on it
        return ""


def _label(sha: str) -> str:
    """Short sha, plus ", committed <date>" when the date is known."""
    date = commit_date(sha)
    return f"{sha[:12]}, committed {date}" if date else sha[:12]


def check(base: str | None = None) -> tuple[str, str, str] | None:
    """(installed sha, latest sha, ref) when a newer commit exists, else None."""
    base = base or base_dir()
    if os.path.exists(os.path.join(base, ".git")):
        return None
    local, ref = installed_commit(base)
    if not local:
        return None
    remote = latest_commit(ref)
    if remote and remote != local:
        return local, remote, ref
    return None


def run_installer(base: str, remote_sha: str, ref: str) -> bool:
    """Download install.sh at `remote_sha` and run it against `base`."""
    url = f"https://raw.githubusercontent.com/{REPO}/{remote_sha}/install.sh"
    tmp = None
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            script = resp.read()
        with tempfile.NamedTemporaryFile("wb", suffix=".sh", delete=False) as fh:
            fh.write(script)
            tmp = fh.name
        cmd = ["bash", tmp, "--dir", base, "--ref", ref]
        interp = _read(os.path.join(base, ".marc_repair_interpreter")).strip()
        if interp in ("cpython", "pypy"):
            cmd += ["--interpreter", interp]
        return subprocess.run(cmd, check=False).returncode == 0
    except Exception as exc:  # noqa: BLE001
        print(f"self-update failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def _interactive() -> bool:
    """True when a person can answer a prompt (stdin and stderr are terminals)."""
    try:
        return sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def _ask_update() -> bool:
    """Ask "Update now? [y/N]" on stderr; anything but y/yes (or EOF) is no."""
    try:
        print("Update now? [y/N] ", end="", file=sys.stderr, flush=True)
        return input().strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        return False


def handle(args, argv: list[str] | None) -> None:
    """Run at startup. Prints the notice, or updates and re-launches (never returns
    in that case). Any problem is a warning and the run continues as-is."""
    if os.environ.get(GUARD_ENV):
        return
    want_update = getattr(args, "self_update", False)
    if not (want_update or getattr(args, "update_check", True)):
        return
    base = base_dir()
    if os.path.exists(os.path.join(base, ".git")):
        if want_update:
            print("--self-update: this is a git checkout; update it with git pull",
                  file=sys.stderr)
        return
    local, ref = installed_commit(base)
    if not local:
        return
    remote = latest_commit(ref)
    if remote is None:
        print("update check skipped (GitHub unreachable)", file=sys.stderr)
        return
    if remote == local:
        print(f"marc_repair is up to date ({_label(local)})", file=sys.stderr)
        return
    if not want_update:
        if _interactive():
            print(f"update available: {local[:12]} -> {remote[:12]} ({ref})",
                  file=sys.stderr)
            want_update = _ask_update()
            if not want_update:
                print("continuing with the installed version", file=sys.stderr)
                return
        else:
            print(
                f"update available: {local[:12]} -> {remote[:12]} ({ref}); "
                "re-run with --self-update to install it and continue",
                file=sys.stderr,
            )
            return
    print(f"updating {local[:12]} -> {remote[:12]} ...", file=sys.stderr)
    if not run_installer(base, remote, ref):
        print("self-update failed; continuing with the installed version", file=sys.stderr)
        print(
            "if Python was recently upgraded, the venv may need rebuilding: "
            + rebuild_command(),
            file=sys.stderr,
        )
        return
    rest = [a for a in (sys.argv[1:] if argv is None else argv) if a != "--self-update"]
    os.environ[GUARD_ENV] = "1"
    print("update installed; restarting the run", file=sys.stderr)
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, os.path.join(base, "marc_repair.py"), *rest])
