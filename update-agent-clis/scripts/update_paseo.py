#!/usr/bin/env python3
"""Check Paseo Desktop on macOS. --queue stages an upgrade and waits for idle."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

APP = Path("/Applications/Paseo.app")
CLI = APP / "Contents/Resources/bin/paseo"
CACHE = Path.home() / "Library/Caches/agent-cli-maintenance"
LOG = Path.home() / "Library/Logs/Paseo/skill-update.log"
REPO = "getpaseo/paseo"
BUNDLE = "sh.paseo.desktop"
TEAM = "99ZMJMKU9Y"
LABEL = "local.agent-cli-maintenance.paseo"


def run(*args, timeout=60):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def version(app):
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    require(info["CFBundleIdentifier"] == BUNDLE, "Unexpected bundle identifier")
    return info["CFBundleShortVersionString"]


def numbers(v):
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v), "Expected stable x.y.z")
    return tuple(map(int, v.split(".")))


def verify(app, expected):
    require(not app.is_symlink() and version(app) == expected, "Unexpected app version")
    rule = f'anchor apple generic and identifier "{BUNDLE}" and certificate leaf[subject.OU] = "{TEAM}"'
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + rule, app, timeout=180)
    run("/usr/sbin/spctl", "-a", "-t", "exec", app, timeout=120)
    require(run(app / "Contents/Resources/bin/paseo", "--version") == expected,
            "Bundled CLI version mismatch")


def latest():
    data = json.loads(run("gh", "api", "--hostname", "github.com", f"repos/{REPO}/releases/latest"))
    require(not data["draft"] and not data["prerelease"], "Expected stable release")
    tag = data["tag_name"]
    require(tag.startswith("v"), "Unexpected tag")
    v = tag[1:]
    numbers(v)
    arch = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
    name = f"Paseo-{v}-{arch}.zip"
    asset = next(a for a in data["assets"] if a["name"] == name)
    require(asset["browser_download_url"] == f"https://github.com/{REPO}/releases/download/{tag}/{name}",
            "Unexpected release URL")
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", asset.get("digest") or ""), "Missing SHA-256")
    return v, asset


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def download(asset, archive):
    size = asset["size"]
    url = asset["browser_download_url"]
    if archive.is_file() and digest(archive) == asset["digest"]:
        return
    # Public release assets only. Never send gh credentials to a download host.
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        def part(i):
            start, end = i * size // 12, (i + 1) * size // 12 - 1
            path = Path(tmp) / str(i)
            length = end - start + 1
            for route in (["--noproxy", "*"], [], ["--noproxy", "*"]):
                try:
                    code = run("/usr/bin/curl", "-q", "-fsSL", "--proto", "=https",
                               "--connect-timeout", "12", "--max-time", "240", *route,
                               "--max-filesize", str(length), "-r", f"{start}-{end}",
                               "-o", path, "-w", "%{http_code}", url, timeout=250)
                    if code == "206" and path.stat().st_size == length:
                        return path
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    continue
            raise RuntimeError(f"Failed to download range {start}-{end}")

        joined = Path(tmp) / "joined.zip"
        with ThreadPoolExecutor(8) as pool, joined.open("wb") as out:
            for chunk in pool.map(part, range(12)):
                with chunk.open("rb") as src:
                    shutil.copyfileobj(src, out)
        require(digest(joined) == asset["digest"], "SHA-256 mismatch")
        joined.replace(archive)


def cli(*args):
    return json.loads(run(CLI, *args, "--json", timeout=15))


def idle():
    # Include provider jobs in other workspaces and background work.
    if cli("terminal", "ls", "--all") != []:
        return False
    agents = cli("ls", "--global", "--background")
    return isinstance(agents, list) and all(
        a["status"] in ("idle", "closed", "error") and
        not a.get("waitingOn") and (a.get("backgroundWork") or {}).get("count", 0) == 0
        for a in agents
    )


def running():
    return any(line.strip() == str(APP / "Contents/MacOS/Paseo")
               for line in run("/bin/ps", "-ax", "-o", "comm=").splitlines())


def exchange(other):
    # macOS RENAME_SWAP exchanges the two bundles atomically on one volume.
    lib = ctypes.CDLL(None, use_errno=True)
    if lib.renamex_np(os.fsencode(APP), os.fsencode(other), 2):
        n = ctypes.get_errno()
        raise OSError(n, os.strerror(n))


def healthy(v):
    status = cli("status")
    return (status.get("desktopManaged") is True and status.get("connectedDaemon") == "reachable"
            and status.get("daemonVersion") == v)


def install(old, new, staged):
    require(numbers(new) > numbers(old), "Refusing downgrade or reinstall")
    verify(staged, new)
    settings = Path.home() / "Library/Application Support/Paseo/desktop-settings.json"
    if settings.exists():
        daemon = json.loads(settings.read_text()).get("settings", {}).get("daemon", {})
        require(not daemon.get("keepRunningAfterQuit"), "Daemon configured to outlive the app")
    require(APP.stat().st_dev == staged.stat().st_dev and os.access(APP.parent, os.W_OK),
            "Need writable Applications directory on the staging volume")
    print(time.ctime(), "Waiting for two idle checks", old, "->", new, flush=True)
    deadline = time.monotonic() + 6 * 3600
    while time.monotonic() < deadline:
        if running() and healthy(old) and idle():
            time.sleep(15)
            if running() and healthy(old) and idle():
                break
        time.sleep(20)
    else:
        raise RuntimeError("Busy for six hours, installation deferred")
    require(version(APP) == old, "Installed version changed while waiting")
    print(time.ctime(), "Requesting normal quit", flush=True)
    run("/usr/bin/osascript", "-l", "JavaScript", "-e",
        'ObjC.import("AppKit"); '
        f'const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("{BUNDLE}"); '
        'if (Number(apps.count) !== 1 || ObjC.unwrap(apps.firstObject.bundleURL.path) !== "/Applications/Paseo.app") '
        'throw Error("Unexpected Paseo instance"); apps.firstObject.terminate')
    for _ in range(90):
        if not running():
            break
        time.sleep(1)
    require(not running(), "Paseo did not quit, leaving installation intact")
    try:
        require(version(APP) == old, "Another updater changed Paseo on quit")
        exchange(staged)
        try:
            verify(APP, new)
        except Exception:
            exchange(staged)
            raise
    finally:
        run("/usr/bin/open", "-g", APP)
    for _ in range(45):
        time.sleep(2)
        try:
            if healthy(new):
                print(time.ctime(), "Verified app, CLI and daemon", new, "backup", staged, flush=True)
                (staged.parent / "Paseo.zip").unlink(missing_ok=True)
                return
        except (subprocess.SubprocessError, ValueError):
            pass
    raise RuntimeError(f"Daemon not verified. Previous app retained at {staged}")


def queue(old, new, asset):
    folder = CACHE / f"paseo-{new}"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = folder / "Paseo.zip"
    download(asset, archive)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        run("/usr/bin/ditto", "-x", "-k", archive, tmp, timeout=180)
        staged = Path(tmp) / APP.name
        verify(staged, new)
        target = folder / APP.name
        if target.exists():
            verify(target, new)
        else:
            staged.rename(target)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    # A transient job in the GUI domain survives the parent Paseo session.
    # No KeepAlive and no plist in LaunchAgents: never repeat on exit or login.
    job = {
        "Label": f"{LABEL}.{os.getpid()}",
        "RunAtLoad": True,
        "KeepAlive": False,
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
        "ProgramArguments": ["/usr/bin/python3", "-I", "-u", str(Path(__file__).resolve()),
                             "--worker", old, new],
    }
    plist = folder / "install.plist"
    plist.write_bytes(plistlib.dumps(job))
    run("/bin/launchctl", "bootstrap", f"gui/{os.getuid()}", plist)
    print(job["Label"])
    print("Queued after idle. Check", LOG)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--queue", action="store_true")
    mode.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        old, new = args.worker
        numbers(new)
        with (CACHE / "install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            install(old, new, CACHE / f"paseo-{new}" / APP.name)
        return
    old = version(APP)
    new, asset = latest()
    print(f"Paseo Desktop {old}, latest stable {new}", flush=True)
    if args.queue and numbers(new) > numbers(old):
        verify(APP, old)
        queue(old, new, asset)


if __name__ == "__main__":
    main()
