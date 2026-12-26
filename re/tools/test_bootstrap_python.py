#!/usr/bin/env python3
"""Verify the Windows Python bootstrap entry against loopback only. No external downloads."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "build_support" / "bootstrap_python.ps1"
BUILD_CMD = ROOT / "build.cmd"
GITIGNORE = ROOT / ".gitignore"
SHELL = shutil.which("powershell.exe") or shutil.which("pwsh")
ARCHIVE_NAME = "python-3.14.11-embed-amd64.zip"
PINNED_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
PYTHON_EXE_BYTES = b"MZ-gw2-bootstrap-test-python-3.14.11"
DATA = b"verified test archive"


def make_test_zip(include_python=True):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        if include_python:
            zf.writestr("python.exe", PYTHON_EXE_BYTES)
        zf.writestr("python314._pth", "python314.zip\n.\n")
    return buf.getvalue()


ZIP_DATA = make_test_zip(include_python=True)
ZIP_SHA256 = hashlib.sha256(ZIP_DATA).hexdigest()


def ps_cmd(*args):
    cmd = [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive"]
    if os.name == "nt" or Path(SHELL).name.lower().startswith("powershell"):
        cmd.extend(["-ExecutionPolicy", "Bypass"])
    cmd.extend(args)
    return cmd


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path == "/timeout":
            time.sleep(4)
            return
        if self.path == "/missing":
            self.send_error(404)
            return
        self.send_response(200)
        if self.path == "/truncated":
            self.send_header("Content-Length", str(len(ZIP_DATA)))
            self.end_headers()
            self.wfile.write(ZIP_DATA[: max(1, len(ZIP_DATA) // 3)])
            return
        self.end_headers()
        if self.path == "/stall":
            self.wfile.write(DATA[:2])
            time.sleep(4)
        elif self.path == "/trickle":
            for byte in DATA:
                try:
                    self.wfile.write(bytes([byte]))
                except OSError:  # The client closed the timed-out stream.
                    break
                time.sleep(0.2)
        elif self.path == "/ok":
            self.wfile.write(DATA)
        elif self.path == "/ok.zip":
            self.wfile.write(ZIP_DATA)
        else:
            self.wfile.write(b"wrong content")


class BootstrapContract(unittest.TestCase):
    """Static path and safety contract checks that run even without PowerShell."""

    def test_paths_and_repo_root_alignment(self):
        ps_text = SCRIPT.read_text(encoding="utf-8")
        cmd_text = BUILD_CMD.read_text(encoding="utf-8")
        ignore_text = GITIGNORE.read_text(encoding="utf-8")

        # The player tools live one level below the repository root.
        self.assertIn("$root = Split-Path -Parent $ScriptRoot", ps_text)
        self.assertIn("Join-Path $root '.gw2-build'", ps_text)
        self.assertIn("[string]$RepoRoot", ps_text)
        self.assertIn("[string]$WorkDir", ps_text)
        self.assertIn(PINNED_SHA256, ps_text)
        self.assertIn(ARCHIVE_NAME, ps_text)

        # build.cmd, bootstrap_python.ps1, and .gitignore must agree on root .gw2-build.
        self.assertIn(r'set "GW2_PYTHON=.gw2-build\python-3.14.11\python.exe"', cmd_text)
        self.assertIn(r'-File "build_support\bootstrap_python.ps1" -WorkDir "%CD%\.gw2-build"', cmd_text)
        self.assertIn("/.gw2-build/", ignore_text)
        self.assertIn(r'build_support\build_client.py', cmd_text)
        self.assertIn('$here/build_support/build_client.py', (ROOT / "build.sh").read_text(encoding="utf-8"))

    def test_idempotency_and_non_destructive_conflict_guards(self):
        ps_text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("Local Python already prepared", ps_text)
        self.assertIn("incomplete or corrupt", ps_text)
        self.assertIn("Conflicting file exists at Python install path", ps_text)
        # Never auto-delete $installDir, $downloads, or $zip on conflict/failure.
        for forbidden in (
            "Remove-Item -LiteralPath $installDir",
            "Remove-Item -LiteralPath $downloads",
            "Remove-Item -LiteralPath $zip",
            "Remove-Item -LiteralPath $Zip",
            "Remove-Item -LiteralPath $WorkDir",
        ):
            self.assertNotIn(forbidden, ps_text)


@unittest.skipUnless(SHELL, "requires Windows PowerShell or pwsh")
class Bootstrap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="测试 Python & 构建 ")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "仓库 & repo"
        self.script = self.repo / "build_support" / "bootstrap_python.ps1"
        self.script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SCRIPT, self.script)
        self.work = self.repo / ".gw2-build"
        self.downloads = self.work / "downloads"
        self.root_zip = self.downloads / ARCHIVE_NAME
        self.python_dir = self.work / "python-3.14.11"
        self.python_exe = self.python_dir / "python.exe"
        self.re_work = self.repo / "re" / ".gw2-build"

        self.zip = Path(tmp.name) / "python.zip"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def base_env(self, *, offline=False, extra=None):
        env = dict(os.environ)
        env.pop("GW2_PYTHON", None)
        env["NO_PROXY"] = "127.0.0.1"
        env["GW2_OFFLINE"] = "1" if offline else ""
        if extra:
            env.update(extra)
        return env

    def download(self, *paths, offline=False, success=True):
        base = f"http://127.0.0.1:{self.server.server_port}"
        env = self.base_env(
            offline=offline,
            extra={
                "GW2_TEST_CACHE": str(self.zip),
                "GW2_TEST_URLS": ",".join(base + path for path in paths),
                "GW2_TEST_HASH": hashlib.sha256(DATA).hexdigest(),
            },
        )
        result = subprocess.run(
            ps_cmd(
                "-Command",
                ". ./build_support/bootstrap_python.ps1; "
                "Get-PythonZip $env:GW2_TEST_CACHE $env:GW2_TEST_HASH "
                "($env:GW2_TEST_URLS -split ',') -IdleSeconds 1 -TotalSeconds 2",
            ),
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=18,
            errors="replace",
        )
        self.assertEqual(result.returncode == 0, success, result.stdout)
        self.assertFalse(list(self.zip.parent.glob("*.part")))
        return result.stdout

    def run_file_entry(
        self,
        *paths,
        offline=False,
        success=True,
        sha256=ZIP_SHA256,
        extra_args=(),
        cwd=None,
    ):
        base = f"http://127.0.0.1:{self.server.server_port}"
        args = [
            "-File",
            str(self.script),
            "-Sha256",
            sha256,
            "-IdleSeconds",
            "1",
            "-TotalSeconds",
            "2",
        ]
        if paths:
            args.extend(["-Sources", ",".join(base + path for path in paths)])
        args.extend(extra_args)
        result = subprocess.run(
            ps_cmd(*args),
            cwd=cwd or self.repo,
            env=self.base_env(offline=offline),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=25,
            errors="replace",
        )
        self.assertEqual(result.returncode == 0, success, result.stdout)
        self.assertFalse(self.re_work.exists(), f"unexpected {self.re_work} created\n{result.stdout}")
        return result.stdout

    def test_fallback_and_cache(self):
        self.zip.write_bytes(b"broken cache")
        sources = ["/timeout", "/stall", "/trickle", "/missing", "/bad", "/ok"]
        log = self.download(*sources, "/unused")
        self.assertEqual(self.server.requests, sources)
        for reason in ("No response", "No data", "Download exceeded", "404", "checksum mismatch"):
            self.assertIn(reason, log)
        self.assertEqual(self.zip.read_bytes(), DATA)
        self.download("/unused")
        self.download("/unused", offline=True)
        self.assertEqual(self.server.requests, sources)

    def test_fail_closed(self):
        self.download("/bad", "/missing", success=False)
        self.assertFalse(self.zip.exists())
        self.download("/ok", offline=True, success=False)
        self.zip.write_bytes(b"bad cache")
        self.download("/ok", offline=True, success=False)
        self.assertEqual(self.server.requests, ["/bad", "/missing"])

    def test_file_entry_cold_loopback_download_and_rerun_idempotency(self):
        sources = ["/timeout", "/stall", "/trickle", "/missing", "/bad", "/ok.zip"]
        log = self.run_file_entry(*sources, "/unused")
        self.assertEqual(self.server.requests, sources)
        for reason in ("No response", "No data", "Download exceeded", "404", "checksum mismatch"):
            self.assertIn(reason, log)
        self.assertTrue(self.python_exe.is_file())
        self.assertEqual(self.python_exe.read_bytes(), PYTHON_EXE_BYTES)
        self.assertEqual(self.root_zip.read_bytes(), ZIP_DATA)
        self.assertFalse(list(self.downloads.glob("*.part")))
        self.assertFalse(self.re_work.exists())

        # Repeated runs (online and offline) must stay idempotent without touching network.
        self.server.requests.clear()
        rerun_log = self.run_file_entry("/unused")
        self.assertIn("already prepared", rerun_log)
        self.run_file_entry("/unused", offline=True)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(self.python_exe.read_bytes(), PYTHON_EXE_BYTES)

    def test_file_entry_root_zip_offline_first_run(self):
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.root_zip.write_bytes(ZIP_DATA)
        self.run_file_entry("/ok.zip", offline=True)
        self.assertEqual(self.server.requests, [])
        self.assertTrue(self.python_exe.is_file())
        self.assertEqual(self.python_exe.read_bytes(), PYTHON_EXE_BYTES)
        self.assertFalse(self.re_work.exists())

    def test_legacy_entry_offline(self):
        self.script = self.repo / "re" / "tools" / "bootstrap_python.ps1"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "re/tools/bootstrap_python.ps1", self.script)
        self.downloads.mkdir(parents=True)
        self.root_zip.write_bytes(ZIP_DATA)
        self.run_file_entry("/unused", offline=True, cwd=self.repo.parent)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(self.python_exe.read_bytes(), PYTHON_EXE_BYTES)

    def test_file_entry_checksum_failure_preserves_cache(self):
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.root_zip.write_bytes(b"corrupt user zip")
        self.run_file_entry("/ok.zip", offline=True, success=False)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(self.root_zip.read_bytes(), b"corrupt user zip")
        self.assertFalse(self.python_dir.exists())

        self.run_file_entry("/bad", "/missing", success=False)
        self.assertEqual(self.server.requests, ["/bad", "/missing"])
        self.assertEqual(self.root_zip.read_bytes(), b"corrupt user zip")
        self.assertFalse(self.python_dir.exists())
        self.assertFalse(list(self.downloads.glob("*.part")))

    def test_file_entry_interrupted_retry(self):
        # Simulate an interrupted prior attempt with a truncated response and leftover temp artifacts.
        self.downloads.mkdir(parents=True, exist_ok=True)
        stale_part = self.downloads / f"{ARCHIVE_NAME}.interrupted.part"
        stale_part.write_bytes(b"partial")
        stale_tmp = self.work / "python-interrupted"
        stale_tmp.mkdir(parents=True, exist_ok=True)

        self.run_file_entry("/truncated", success=False)
        self.assertFalse(self.root_zip.exists())
        self.assertFalse(self.python_dir.exists())

        self.run_file_entry("/ok.zip", success=True)
        self.assertTrue(self.python_exe.is_file())
        self.assertEqual(self.python_exe.read_bytes(), PYTHON_EXE_BYTES)
        self.assertFalse(self.re_work.exists())

    def test_file_entry_corrupt_or_conflicting_install_dir_never_deletes_user_files(self):
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.root_zip.write_bytes(ZIP_DATA)
        self.python_dir.mkdir(parents=True, exist_ok=True)
        sentinel = self.python_dir / "keep.txt"
        sentinel.write_text("user data", encoding="utf-8")

        log = self.run_file_entry("/ok.zip", offline=True, success=False)
        self.assertIn(re.sub(r"\s+", "", str(self.python_dir)), re.sub(r"\s+", "", log))
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "user data")

        shutil.rmtree(self.python_dir)
        self.python_dir.write_text("blocking file", encoding="utf-8")
        log = self.run_file_entry("/ok.zip", offline=True, success=False)
        self.assertIn(re.sub(r"\s+", "", str(self.python_dir)), re.sub(r"\s+", "", log))
        self.assertEqual(self.python_dir.read_text(encoding="utf-8"), "blocking file")

    def test_file_entry_explicit_workdir_and_reporoot(self):
        custom_work = self.repo.parent / "自定义 & work"
        custom_downloads = custom_work / "downloads"
        custom_downloads.mkdir(parents=True, exist_ok=True)
        (custom_downloads / ARCHIVE_NAME).write_bytes(ZIP_DATA)
        self.run_file_entry(
            "/ok.zip",
            offline=True,
            extra_args=("-WorkDir", str(custom_work)),
            cwd=self.repo.parent,
        )
        self.assertEqual(
            (custom_work / "python-3.14.11" / "python.exe").read_bytes(),
            PYTHON_EXE_BYTES,
        )
        self.assertFalse(self.work.exists())
        self.assertFalse(self.re_work.exists())

        custom_root = self.repo.parent / "自定义 & root"
        custom_root_downloads = custom_root / ".gw2-build" / "downloads"
        custom_root_downloads.mkdir(parents=True, exist_ok=True)
        (custom_root_downloads / ARCHIVE_NAME).write_bytes(ZIP_DATA)
        self.run_file_entry(
            "/ok.zip",
            offline=True,
            extra_args=("-RepoRoot", str(custom_root)),
            cwd=self.repo.parent,
        )
        self.assertEqual(
            (custom_root / ".gw2-build" / "python-3.14.11" / "python.exe").read_bytes(),
            PYTHON_EXE_BYTES,
        )
        self.assertFalse(self.work.exists())
        self.assertFalse(self.re_work.exists())


if __name__ == "__main__":
    unittest.main()
