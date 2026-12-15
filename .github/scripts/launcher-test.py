#!/usr/bin/env python3
"""Native launcher fixtures: argument forwarding, Termux env isolation, and installer checks."""

import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENV_KEYS = (
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "SSL_CERT_FILE",
    "GODEBUG",
    "ANTIGRAVITY_AGENTAPI_EXE",
    "ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "SHELL",
    "BASH_ENV",
    "ENV",
    "TMPDIR",
)


class LauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix="agy-launcher-", dir=os.getenv("TMPDIR"))
        cls.addClassCleanup(cls.workspace.cleanup)
        cls.root = Path(cls.workspace.name)
        compiler = os.environ.get("CC") or shutil.which("clang")
        if not compiler:
            raise RuntimeError("Native Termux clang is required")

        cls.launcher = cls.root / "launcher"
        subprocess.run(
            [
                compiler,
                "-std=gnu11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-o",
                str(cls.launcher),
                str(ROOT / "lib/agy_helper.c"),
            ],
            check=True,
        )

        recorder = cls.root / "recorder.c"
        recorder.write_text(
            "#include <stdio.h>\n"
            "#include <stdlib.h>\n"
            "int main(int argc, char **argv) {\n"
            "    const char *names[] = {KEYS};\n"
            '    printf("%d%c", argc, 0);\n'
            '    for (int i = 0; i < argc; i++) printf("%s%c", argv[i], 0);\n'
            "    for (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); i++) {\n"
            "        const char *value = getenv(names[i]);\n"
            '        printf("%s%c", value ? value : "<unset>", 0);\n'
            "    }\n"
            '    const char *status = getenv("FIXTURE_EXIT");\n'
            "    return status ? atoi(status) : 0;\n"
            "}\n".replace("KEYS", ", ".join('"' + key + '"' for key in ENV_KEYS)),
            encoding="utf-8",
        )
        cls.recorder = cls.root / "recorder"
        subprocess.run([compiler, "-o", str(cls.recorder), str(recorder)], check=True)

        cls.preload_stub = cls.root / "preload.so"
        subprocess.run(
            [compiler, "-shared", "-x", "c", "/dev/null", "-o", str(cls.preload_stub)],
            check=True,
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="case with spaces ", dir=self.root)
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name)
        self.home = self.case / "home"
        self.home.mkdir()
        self.prefix = self.case / "prefix"
        self.bin = self.prefix / "bin"
        self.bin.mkdir(parents=True)
        (self.prefix / "libexec").mkdir()
        (self.prefix / "lib").mkdir()
        (self.prefix / "lib/libtermux-exec.so").write_text("stub", encoding="utf-8")
        self.payload = self.bin / "agy.bin"
        self.resolver = self.prefix / "etc/resolv.conf"
        self.resolver.parent.mkdir(parents=True)
        self.resolver.write_text("nameserver 127.0.0.1\n", encoding="utf-8")
        self.command = self.bin / "agy"
        shutil.copy2(self.launcher, self.command)

        self.env = os.environ.copy()
        for name in list(self.env):
            if name.startswith("AGY_") or name.startswith("FIXTURE_"):
                self.env.pop(name)
        self.env.update(
            HOME=str(self.home),
            PREFIX=str(self.prefix),
            SHELL=str(self.bin / "bash"),
            TERMUX_VERSION="fixture",
            LD_PRELOAD=str(self.preload_stub),
            LD_LIBRARY_PATH=str(self.case),
            GODEBUG="fixture",
        )

    def executable(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.recorder, path)

    def run_launcher(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [str(self.command), *args],
            env=self.env,
            capture_output=True,
            timeout=10,
        )

    def invoke(self, *args: str, status: int = 0) -> tuple[list[str], dict[str, str]]:
        result = self.run_launcher(*args)
        self.assertEqual(result.returncode, status, result.stderr.decode())
        fields = result.stdout.decode().split("\0")
        argc = int(fields[0])
        env = dict(zip(ENV_KEYS, fields[argc + 1 : -1]))
        self.assertEqual(env["SSL_CERT_FILE"], str(self.prefix / "etc/tls/cert.pem"))
        self.assertEqual(env["GODEBUG"], "netdns=cgo")
        self.assertEqual(env["ANTIGRAVITY_AGENTAPI_EXE"], str(self.command))
        self.assertEqual(env["ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP"], "true")
        self.assertEqual(env["GIT_DISCOVERY_ACROSS_FILESYSTEM"], "1")
        self.assertEqual(env["SHELL"], str(self.prefix / "libexec/agy/termux-shell"))
        self.assertEqual(env["BASH_ENV"], str(self.prefix / "libexec/agy/termux-shell-env"))
        self.assertEqual(env["ENV"], str(self.prefix / "libexec/agy/termux-shell-env"))
        self.assertEqual(env["LD_PRELOAD"], "<unset>")
        self.assertEqual(env["LD_LIBRARY_PATH"], "<unset>")
        return fields[1 : argc + 1], env

    def test_launches_native_payload_and_forwards_args(self):
        self.executable(self.payload)
        forwarded = ["--version", "two words", "", "quote'\"", "line\nbreak"]
        args, _ = self.invoke(*forwarded)
        self.assertEqual(args, ["agy", *forwarded])
        self.assertTrue((self.prefix / "libexec/agy/termux-shell").is_file())
        self.assertTrue((self.prefix / "libexec/agy/termux-shell-env").is_file())
        self.assertTrue((self.bin / "agentapi").is_file())

    def test_missing_payload_fails_cleanly(self):
        result = self.run_launcher("--version")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing Antigravity binary", result.stderr.decode())

    def test_update_help_intercepted_without_resolver(self):
        self.resolver.unlink()
        result = self.run_launcher("update", "--help")
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertIn("AGY_AUTO_UPDATE", result.stdout.decode())

    def test_missing_resolver_is_auto_generated_when_etc_writable(self):
        self.resolver.unlink()
        self.executable(self.payload)
        args, _ = self.invoke("--version")
        self.assertEqual(args, ["agy", "--version"])
        self.assertTrue(self.resolver.exists())

    def test_missing_resolver_fails_when_etc_missing(self):
        self.resolver.unlink()
        self.resolver.parent.rmdir()
        self.executable(self.payload)
        result = self.run_launcher("--version")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing resolver configuration", result.stderr.decode())

    def test_installer_prerequisites_and_legacy_cleanup(self):
        fixture = self.case / "install-fixture"
        fixture.write_text(f"#!{shutil.which('bash')}\nprintf '1.5.31-fixture\\n'\n", encoding="utf-8")
        fixture.chmod(0o755)
        stat_fix = self.case / "libtermux-stat-fix.so"
        stat_fix.write_text("stub", encoding="utf-8")
        archive = self.case / "release.tar.gz"
        with tarfile.open(archive, "w:gz") as release:
            release.add(fixture, arcname="agy")
            release.add(fixture, arcname="agy.bin")
            release.add(stat_fix, arcname="libtermux-stat-fix.so")

        probes = self.case / "probes"
        probes.mkdir()
        pkg = probes / "pkg"
        pkg.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
        pkg.chmod(0o755)

        scenarios = (
            (True, 0),
            (False, 1),
        )
        for index, (ca, status) in enumerate(scenarios):
            with self.subTest(ca=ca):
                prefix = self.case / f"install-{index}"
                (prefix / "bin").mkdir(parents=True)
                (prefix / "etc/tls").mkdir(parents=True)
                (prefix / "etc/resolv.conf").write_text("nameserver 127.0.0.1\n", encoding="utf-8")
                (prefix / "lib").mkdir(parents=True)
                (prefix / "lib/libtermux-exec.so").write_text("stub", encoding="utf-8")
                (prefix / "bin/agy.va39").write_text("legacy", encoding="utf-8")
                for tool in ("termux-open-url", "rg", "git"):
                    self.executable(prefix / "bin" / tool)
                if ca:
                    (prefix / "etc/tls/cert.pem").write_text("fixture CA", encoding="utf-8")

                env = self.env | {
                    "PREFIX": str(prefix),
                    "AGY_INSTALL_URL": archive.as_uri(),
                    "AGY_INSTALL_SKIP_LAUNCH": "1",
                    "PATH": str(probes) + os.pathsep + str(prefix / "bin") + os.pathsep + self.env["PATH"],
                }
                result = subprocess.run(
                    ["bash", str(ROOT / "install.sh")],
                    env=env,
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(
                    result.returncode,
                    status,
                    result.stdout.decode() + result.stderr.decode(),
                )
                if status == 0:
                    self.assertEqual((prefix / "bin/agy").read_bytes(), fixture.read_bytes())
                    self.assertEqual((prefix / "bin/agy.bin").read_bytes(), fixture.read_bytes())
                    self.assertFalse((prefix / "bin/agy.va39").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
