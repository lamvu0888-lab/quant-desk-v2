"""Exercise the release launcher generator without installing or registering a host.

Windows runs use cmd.exe, temporary files, a synthetic extension origin and
one framed status request. Run on an isolated host with port 8775 free.
No Chrome, PAD, website, registry or trading account is needed.
"""
from pathlib import Path, PureWindowsPath
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / 'companion'
sys.path.insert(0, str(HERE))
import host
import register

ORIGIN = "chrome-extension://" + "a" * 32 + "/"
STATUS = {"v": 1, "request": 1, "op": "status"}


class GeneratorTests(unittest.TestCase):
    def test_chrome_arguments_pass_as_one_unchanged_tail(self):
        path = PureWindowsPath
        raw = register.launcher_bytes(path(r"C:\Python test\python.exe"),
                                      path(r"C:\Mock host\companion"))
        self.assertEqual(raw, b'@echo off\r\n"C:\\Python test\\python.exe" -E -s -B '
                             b'"C:\\Mock host\\companion\\host.py" %*\r\n')

    def test_paths_must_stay_local_and_literal(self):
        exe = PureWindowsPath("C:/Python/python.exe")
        for root in ("//share/host", "C:/A%TEMP%", "C:/A&B", "C:/A!B", "C:/A^B", "C:/A|B"):
            with self.subTest(root=root), self.assertRaises(SystemExit):
                register.launcher_bytes(exe, PureWindowsPath(root))

    def test_status_frame(self):
        frame = host.packet(STATUS)
        self.assertEqual(host.recv(io.BytesIO(frame)), STATUS)


@unittest.skipUnless(sys.platform == "win32", "Requires Windows cmd.exe and Windows host entrypoint")
class ChromeLaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="QD mock launcher ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.local = self.folder / "Mock Local Data"
        self.local.mkdir()
        self.cmd = self.folder / "launch.cmd"
        for name in ("host.py", "core.py"):
            shutil.copyfile(HERE / name, self.folder / name)
        # Only this disposable directory contains the synthetic host manifest.
        (self.folder / "com.quantdesk.padlab.json").write_text(
            json.dumps({"allowed_origins": [ORIGIN]}), encoding="utf8")
        self.cmd.write_bytes(register.launcher_bytes(Path(sys.executable).resolve(), self.folder))

    def invoke(self, args):
        # The unquoted equals sign must reach cmd.exe just as it does from Chrome.
        # This command line is built only from the fixed cases in this file.
        shell = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        line = f'"{shell}" /d /v:off /s /c ""{self.cmd}" {args}"'
        return subprocess.run(line, executable=str(shell), cwd=self.folder,
                              env={**os.environ, "LOCALAPPDATA": str(self.local)},
                              input=host.packet(STATUS), capture_output=True, timeout=12)

    def test_legacy_launcher_reproduces_truncation(self):
        # Exercise the old two-parameter reconstruction against the same host.
        old = self.cmd.read_bytes().replace(b'%*', b'"%~1" "%~2"')
        self.cmd.write_bytes(old)
        result = self.invoke(ORIGIN + " --parent-window=0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"ValueError: INVALID", result.stderr)
        self.assertFalse(result.stdout)

    def test_valid_launches_return_exactly_one_clean_status(self):
        for flag in (" --parent-window=0", " --parent-window=123456",
                     ' "--parent-window=0"', ""):
            with self.subTest(flag=flag):
                result = self.invoke(ORIGIN + flag)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                stream = io.BytesIO(result.stdout)
                response = host.recv(stream)
                self.assertEqual(stream.read(), b"")
                self.assertEqual({k: response[k] for k in STATUS}, STATUS)
                self.assertEqual(response["status"]["queue"], 0)
                self.assertFalse(response["status"]["pad"])
                self.assertFalse(response["status"]["terminal"])
                self.assertIsNone(response["status"]["latest"])
                self.assertFalse((self.local / "QuantDeskPAD" / "pad.key").exists())

    def test_invalid_launches_rejected_before_startup(self):
        for invalid in ("chrome-extension://" + "b" * 32 + "/ --parent-window=0",
                        ORIGIN + " --parent-window", ORIGIN + " --parent-window=abc",
                        ORIGIN + " --parent-window=-1", ORIGIN + " --parent-window=0 extra"):
            with self.subTest(invalid=invalid):
                result = self.invoke(invalid)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"ValueError: INVALID", result.stderr)
                self.assertFalse(result.stdout)
                self.assertFalse((self.local / "QuantDeskPAD").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
