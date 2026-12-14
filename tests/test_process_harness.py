"""Behavioral tests for the L2 process runtime."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_dispatch import config, git_ops, harness, models, process
from tests.helpers import IsolatedDispatchCase, WORKFLOW_ROOT, _git, _write_exec

PEM_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
PEM_END = "-----END " + "PRIVATE KEY-----"


class TestProcessRuntime(IsolatedDispatchCase):
    def test_run_cmd_bounded_buffer_caps_memory_while_streaming_full_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            out_log = d / "out.log"
            # Generate 16KB of numbered lines with a patched 2KB DISPLAY_OUTPUT_CAP
            code = "for i in range(400):\n    print(f'line-{i:04d}-' + 'x' * 32)\n"
            with mock.patch.object(config, "DISPLAY_OUTPUT_CAP", 2048):
                res = process.run_cmd(
                    [sys.executable, "-B", "-c", code],
                    cwd=d,
                    cap_output=True,
                    stdout_path=out_log,
                )
            self.assertIn("...[truncated]...", res.stdout)
            self.assertIn("line-0000-", res.stdout)
            self.assertIn("line-0399-", res.stdout)
            self.assertLessEqual(len(res.stdout), 2500)
            # Full un-truncated output still streamed to disk log
            self.assertEqual(len(out_log.read_text(encoding="utf-8").splitlines()), 400)

    def test_api_key_headers_are_redacted_in_streamed_logs(self) -> None:
        token = "opaque" + "-synthetic!value"
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            for header in ("X-API-Key", "x-goog-api-key", "X-Api-kEy"):
                event = {"request": {"headers": {header: token}}, "status": "ok"}
                plain = f"Request header: {header}: {token}"
                with contextlib.ExitStack() as stack:
                    writer = process.RedactedLog(folder / "log", stack)
                    writer.write((plain + "\n" + json.dumps(event) + "\n").encode())
                self.assertNotIn(token, (folder / "log").read_text())

    def test_streamed_logs_redact_credentials_before_persistence_and_on_timeout(self) -> None:
        bearer = "invented-only-example"
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"UNIT_API_KEY": "synthetic-opaque-value"}):
            d = Path(td)
            payload = f"Bearer {bearer}\n{os.environ['UNIT_API_KEY']}\n{PEM_BEGIN}\nexample-key-body\n{PEM_END}\n"
            code = ("import os,sys,time\nfor line in sys.stdin.buffer:\n"
                    " for fd in (1,2):\n  os.write(fd,line[:5]); os.write(fd,line[5:])\n")
            for timeout in (False, True):
                args = [sys.executable, "-B", "-c", code + ("time.sleep(10)" if timeout else "")]
                kw = dict(stdin_text=payload, cwd=d, stdout_path=d / "out", stderr_path=d / "err",
                          timeout=0.5 if timeout else 5)
                if timeout:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        process.run_cmd(args, **kw)
                else:
                    process.run_cmd(args, **kw)
                for file in (d / "out", d / "err"):
                    body = file.read_text()
                    self.assertIn("<REDACTED_SECRET>", body)
                    for secret in (bearer, "example-key-body", os.environ["UNIT_API_KEY"]):
                        self.assertNotIn(secret, body)

    def test_child_git_config_cannot_inherit_auth_rewrites_or_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / ".gitconfig").write_text('[url "https://fictional-token@invalid.example/"]\n    insteadOf = local:!\n')
            with mock.patch.dict(os.environ, {"HOME": td, "AGENT_DISPATCH_CACHE_ROOT": str(d / "cache"),
                                               "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": "fictional-token",
                                               "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_TRACE": "1"}):
                env = process.build_child_env()
            self.assertFalse({"GIT_CONFIG_COUNT", "GIT_CONFIG_VALUE_0", "GIT_TRACE"} & env.keys())
            self.assertEqual(Path(env["GIT_CONFIG_GLOBAL"]).read_text(), "")
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")

    def test_child_env_stripping_isolated_without_polluting_os_environ(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(
                os.environ,
                {
                    "AGENT_DISPATCH_CACHE_ROOT": td,
                    "LINEAR_API_KEY": "synthetic-linear-credential",
                    "GH_TOKEN": "synthetic-gh-credential",
                    "GITHUB_TOKEN": "synthetic-github-credential",
                    "SSH_AUTH_SOCK": "/tmp/fake-ssh.sock",
                    "CODEX_SUB2API_API_KEY": "sub2api_test_key",
                },
            ):
                child_env = process.build_child_env(role="child")
                self.assertEqual(child_env["AGENT_DISPATCH_CHILD"], "1")
                self.assertEqual(child_env["GIT_TERMINAL_PROMPT"], "0")
                self.assertTrue(child_env["GH_CONFIG_DIR"].startswith(td))
                for k in ("LINEAR_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "CODEX_SUB2API_API_KEY"):
                    self.assertNotIn(k, child_env)
                codex_env = process.build_child_env(role="codex")
                self.assertIn("CODEX_SUB2API_API_KEY", codex_env)
                self.assertNotIn("LINEAR_API_KEY", codex_env)
                self.assertNotIn("GH_TOKEN", codex_env)
                self.assertNotIn("SSH_AUTH_SOCK", codex_env)

    def test_probe_env_keeps_profiles_without_credentials_or_cache_writes(self) -> None:
        private = {
            "LINEAR_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "CODEX_SUB2API_API_KEY", "SSH_AUTH_SOCK",
            "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_COUNT", "GIT_TRACE", "GIT_ASKPASS",
            "CODEX_THREAD_ID", "CODEX_SANDBOX", "CODEX_CI",
        }
        profile = str(self.sandbox / "pi-profile")
        with mock.patch.dict(os.environ, dict.fromkeys(private, "synthetic"), PI_CODING_AGENT_DIR=profile):
            env = process.build_child_env(role="probe")
        self.assertFalse((self.sandbox / "cache").exists())
        self.assertFalse(private & env.keys())
        self.assertEqual(env["HOME"], str(self.sandbox))
        self.assertEqual(env["PI_CODING_AGENT_DIR"], profile)
        self.assertEqual(env["AGENT_DISPATCH_CHILD"], "1")
        self.assertEqual(env["GH_CONFIG_DIR"], os.devnull)
        self.assertEqual({k: v for k, v in env.items() if k.startswith("GIT_")}, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        })

    def test_codex_host_session_is_stripped_from_child_roles(self) -> None:
        session = {"CODEX_THREAD_ID": "parent-thread", "CODEX_SANDBOX": "1", "CODEX_CI": "1"}
        key = "synthetic-codex-model-credential"
        with mock.patch.dict(os.environ, {**session, "CODEX_SUB2API_API_KEY": key}):
            for role in ("child", "codex"):
                with self.subTest(role=role):
                    env = process.build_child_env(role=role)
                    self.assertFalse(session.keys() & env.keys())
                    self.assertEqual(env.get("CODEX_SUB2API_API_KEY"), key if role == "codex" else None)
            orchestrator = process.build_child_env(role="orchestrator")
            self.assertEqual({name: orchestrator[name] for name in session}, session)

    def test_redacted_log_json_truncated_pem_does_not_drop_subsequent_lines(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "stream.log"
            payload = (
                json.dumps({"type": "tool_result", "output": f"{PEM_BEGIN}\nMIIE_secret_body"}) + "\n"
                + json.dumps({"type": "thread.started", "thread_id": "11111111-2222-3333-4444-555555555555"}) + "\n"
                + "plain line after json\n"
            )
            with contextlib.ExitStack() as stack:
                logger = process.RedactedLog(log_path, stack)
                logger.write(payload.encode("utf-8"))
                logger.write(b"")
            written = log_path.read_text(encoding="utf-8")
            self.assertNotIn("MIIE_secret_body", written)
            self.assertIn("<REDACTED_SECRET>", written)
            self.assertIn("11111111-2222-3333-4444-555555555555", written)
            self.assertIn("plain line after json", written)

    def test_truncation_preserves_pem_redaction_and_bounds_unterminated_lines(self) -> None:
        # Make the opening delimiter land in the discarded middle of the raw display buffer.
        padding = "ordinary diagnostic\n" * 20
        payload = f"{padding}{PEM_BEGIN}\n" + "synthetic-pem-body\n" * 20 + f"{PEM_END}\nfinished\n"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "verify.log"
            with mock.patch.object(config, "DISPLAY_OUTPUT_CAP", 256):
                result = process.run_cmd(
                    [sys.executable, "-B", "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
                    stdin_text=payload, stdout_path=path,
                )
            for output in (path.read_text(), result.stdout):
                self.assertNotIn("synthetic-pem-body", output)
                self.assertIn("finished", output)
            with contextlib.ExitStack() as stack, mock.patch.object(process.RedactedLog, "line_limit", 64):
                sink = process.RedactedLog(path, stack)
                for _ in range(100):
                    sink.write(b"x" * 32)
                    self.assertLessEqual(len(sink.pending), 64)
                sink.write(b"-----BE")
                sink.write(b"GIN PRIVATE KEY-----\nsynthetic-pem-body\n-----END PRIVATE KEY-----\nfinished\n")
                sink.write(b"")
            self.assertNotIn("synthetic-pem-body", path.read_text())
            self.assertIn("oversized diagnostic line omitted", path.read_text())
            self.assertIn("finished", path.read_text())

            # Oversized CERTIFICATE block or oversized JSON containing a truncated PRIVATE KEY header
            # must NOT permanently poison in_pem and drop subsequent lines!
            with contextlib.ExitStack() as stack, mock.patch.object(process.RedactedLog, "line_limit", 64):
                sink = process.RedactedLog(path, stack)
                sink.write(b"x" * 70 + b"-----BEGIN CERTIFICATE-----\nkept after cert\n")
                sink.write(b'{"type":"tool","out":"' + b"y" * 70 + PEM_BEGIN.encode() + b'\\nsecret"}\n')
                sink.write(b'{"type":"thread.started","thread_id":"aaaa-bbbb"}\n')
                sink.write(b"")
            logged = path.read_text()
            self.assertIn("kept after cert", logged)
            self.assertIn("aaaa-bbbb", logged)

    def test_oversized_broken_json_hides_following_plain_pem_lines(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "verify.log"
            with contextlib.ExitStack() as stack:
                sink = process.RedactedLog(log, stack)
                sink.write(b'{"error":"' + b"x" * sink.line_limit)
                sink.write(b"-----BEGIN PRIV")
                sink.write(b"ATE KEY-----\n")
                sink.write(b"onlySyntheticBodyData\n-----END PRIVATE KEY-----\nsafe diagnostic\n")
            self.assertNotIn("onlySyntheticBodyData", log.read_text())
            self.assertIn("safe diagnostic", log.read_text())

    def test_run_cmd_replaces_invalid_utf8(self) -> None:
        # Non-UTF-8 subprocess output MUST NOT raise UnicodeDecodeError!
        res_bin = process.run_cmd([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xffabc')"], env_role="orchestrator")
        self.assertEqual(res_bin.returncode, 0)
        self.assertIn("abc", res_bin.stdout)

    def test_git_cmd_disables_host_integrations(self) -> None:
        command = [
            "git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=",
            "-c", "core.quotePath=false", "--no-pager",
        ]
        self.assertEqual(process.git_cmd("status"), command + ["status"])
        self.assertEqual(
            process.git_cmd("diff", "--name-only", attr_source="HEAD"),
            command + ["--attr-source=HEAD", "diff", "--name-only"],
        )

    def test_atomic_write_replaces_the_file_and_hashes_the_new_contents(self) -> None:
        target = self.sandbox / "checkpoints" / "latest.json"
        process.atomic_write_text(target, "previous")
        old_file = self.sandbox / "previous"
        old_file.hardlink_to(target)
        process.atomic_write_text(target, "abc")

        self.assertEqual(old_file.read_text(encoding="utf-8"), "previous")
        self.assertEqual(target.read_text(encoding="utf-8"), "abc")
        digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        self.assertEqual(process.sha256_file(target), digest)
        self.assertEqual(process.sha256_text("abc"), digest)

    def test_shutdown_interrupts_contended_file_lock(self) -> None:
        path = Path(os.environ["AGENT_DISPATCH_CACHE_ROOT"]) / "verify.lock"
        self.addCleanup(process.reset_shutdown)
        self.assertFalse(process.is_locked(path))
        with process.file_lock(path):
            self.assertTrue(process.is_locked(path))
            with self.assertRaisesRegex(RuntimeError, "already locked"):
                with process.file_lock(path, blocking=False):
                    self.fail("nonblocking waiter acquired the lock")
            process.request_shutdown(signal.SIGTERM)
            with self.assertRaises(SystemExit) as raised:
                with process.file_lock(path):
                    self.fail("shutdown waiter acquired the lock")
            self.assertEqual(raised.exception.code, 128 + signal.SIGTERM)
        self.assertFalse(process.is_locked(path))

    def test_all_shutdown_signals_during_child_registration_reap_the_process(self) -> None:
        # Deliver the signal after Popen starts the child and before the runner can register it.
        probe = """
import os
import signal
import subprocess
import sys
from unittest import mock

from agent_dispatch import process

process.install_signal_handlers()
signum = int(sys.argv[1])
popen = subprocess.Popen
pids = []

def interrupt_after_spawn(*args, **kwargs):
    child = popen(*args, **kwargs)
    pids.append(child.pid)
    os.kill(os.getpid(), signum)
    return child

with mock.patch.object(subprocess, "Popen", side_effect=interrupt_after_spawn):
    try:
        process.run_cmd([sys.executable, "-B", "-c", "import time; time.sleep(4)"])
    except (SystemExit, KeyboardInterrupt) as exc:
        assert process.is_shutdown_requested() and pids
        if signum == signal.SIGINT:
            assert isinstance(exc, KeyboardInterrupt)
        else:
            assert isinstance(exc, SystemExit) and exc.code == 128 + signum
        try:
            os.kill(pids[0], 0)
        except ProcessLookupError:
            sys.exit(0)
sys.exit(1)
"""
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(sig=sig):
                child = subprocess.run(
                    [sys.executable, "-B", "-c", probe, str(sig.value)],
                    cwd=WORKFLOW_ROOT, capture_output=True, text=True, timeout=6,
                )
                self.assertEqual(child.returncode, 0, child.stderr)


class TestGitOps(IsolatedDispatchCase):
    def test_worktree_owner_and_repository_lock_identity(self) -> None:
        repo = self.sandbox / "repo"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        _git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "commit", "--allow-empty", "-m", "base")

        worktree, branch, base = git_ops.prepare_worktree(repo, "TST-1", "main", issue_uuid="issue-1")
        self.assertEqual(branch, "feat/tst-1")
        self.assertEqual(base, _git(repo, "rev-parse", "HEAD"))
        self.assertEqual(git_ops.canonical_repo_identity(repo), git_ops.canonical_repo_identity(worktree))
        self.assertEqual(git_ops.ticket_lock_path(repo, "issue-1"), git_ops.ticket_lock_path(worktree, "issue-1"))
        repo_key = git_ops.repo_cache_key(repo)
        self.assertEqual(worktree, self.sandbox / "cache" / "worktrees" / repo_key / "TST-1")
        self.assertEqual(git_ops.read_worktree_lock_owner(repo, repo_key, worktree), ("issue-1", branch, {}, ""))
        self.assertEqual(git_ops.prepare_worktree(repo, "TST-1", "main", issue_uuid="issue-1"),
                         (worktree, branch, base))
        with self.assertRaisesRegex(RuntimeError, "Worktree ownership mismatch"):
            git_ops.prepare_worktree(repo, "TST-1", "main", issue_uuid="other-issue")


    def test_parse_github_remote_urls(self) -> None:
        # 5. GitHub URL parser handles SSH-over-443 & trailing .git/
        self.assertEqual(
            git_ops.parse_github_owner_repo_url("ssh://git@ssh.github.com:443/K1ndredzzz/agent-workflow.git/"),
            "K1ndredzzz/agent-workflow",
        )
        self.assertEqual(
            git_ops.parse_github_owner_repo_url("https://github.com/K1ndredzzz/agent-workflow.git/"),
            "K1ndredzzz/agent-workflow",
        )
        self.assertIsNone(git_ops.parse_github_owner_repo_url("git@github-work:org/repo.git"))

    def test_dirty_docs_allows_behind_origin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bare = Path(td) / "origin.git"
            repo = Path(td) / "demo"
            _git(Path(td), "init", "--bare", "-b", "main", str(bare))
            _git(Path(td), "clone", str(bare), str(repo))
            _git(repo, "config", "user.email", "t@example.com")
            _git(repo, "config", "user.name", "T")
            (repo / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "init")
            _git(repo, "push", "-u", "origin", "main")

            # Simulate docs PR merged on origin/main while local main is behind -> MUST NOT flag dirty docs!
            other = Path(td) / "other"
            _git(Path(td), "clone", str(bare), str(other))
            _git(other, "config", "user.email", "t@example.com")
            _git(other, "config", "user.name", "T")
            (other / "GLOSSARY.md").write_text("# Glossary v2\n", encoding="utf-8")
            _git(other, "add", "GLOSSARY.md")
            _git(other, "commit", "-m", "docs PR")
            _git(other, "push", "origin", "main")
            _git(repo, "fetch", "origin", "main")
            self.assertEqual(git_ops.check_dirty_docs_in_main_repo(repo, "main"), [])


class TestModelDiscovery(IsolatedDispatchCase):
    def setUp(self) -> None:
        super().setUp()
        self.codex_home = self.sandbox / "codex"
        self.codex_home.mkdir()
        self.bin = self.sandbox / "bin"
        self.bin.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home), "PATH": str(self.bin)}))

    def write_catalog(self, name: str, output: str, *, exit_code: int = 0) -> None:
        _write_exec(self.bin / name, f"#!{sys.executable}\nprint({output!r})\nraise SystemExit({exit_code})\n")

    def write_transient_catalogs(self) -> None:
        for name, row in (("opencode", "openai/gpt-8.1-astra"), ("pi", "azure gpt-8.0-sol")):
            _write_exec(self.bin / name, f"""#!{sys.executable}
from pathlib import Path
calls = Path(__file__).with_suffix(".calls")
with calls.open("a") as log:
    print("probe", file=log)
if len(calls.read_text().splitlines()) > 1:
    raise SystemExit(1)
print({row!r})
""")

    def assert_single_probe_per_harness(self) -> None:
        for name in ("opencode", "pi"):
            self.assertEqual((self.bin / f"{name}.calls").read_text(), "probe\n")

    def test_literal_overrides_do_not_start_optional_harnesses(self) -> None:
        self.write_transient_catalogs()
        worker, reviewer = models.resolve_worker_and_reviewer("codex:gpt-7.1-astra", "agy:neon")
        self.assertEqual(worker.label, "codex:gpt-7.1-astra")
        self.assertEqual(reviewer.label, "agy:gemini-4-neon-xhigh")
        self.assertEqual(list(self.bin.glob("*.calls")), [])

    def test_pair_uses_one_live_snapshot_for_both_roles(self) -> None:
        self.write_transient_catalogs()
        worker, reviewer = models.resolve_worker_and_reviewer()
        self.assertEqual(worker.label, "codex:gpt-8.1-astra@xhigh")
        self.assertEqual(reviewer.label, "codex:gpt-8.0-sol@xhigh")
        self.assert_single_probe_per_harness()

    def test_standalone_uses_one_snapshot_for_default_worker_and_reviewer(self) -> None:
        self.write_transient_catalogs()
        reviewer = models.resolve_standalone_reviewer()
        self.assertEqual(reviewer.label, "codex:gpt-8.0-sol@xhigh")
        self.assert_single_probe_per_harness()

    def test_inventory_reuses_live_catalogs_for_all_defaults(self) -> None:
        self.write_transient_catalogs()
        with mock.patch.dict(os.environ, AGENT_DISPATCH_WORKER="pi:sol"):
            inventory = models.discover_models()
        self.assertEqual(inventory["defaults"], {
            "worker": "pi:azure/gpt-8.0-sol@xhigh",
            "reviewer": "codex:gpt-8.1-astra@xhigh",
            "standalone_reviewer": "codex:gpt-8.1-astra@xhigh",
        })
        self.assert_single_probe_per_harness()

    def test_standalone_reviewer_override_is_independent_of_worker_settings(self) -> None:
        with mock.patch.dict(os.environ, AGENT_DISPATCH_WORKER="unknown", AGENT_DISPATCH_REVIEWER="agy:neon"):
            self.assertEqual(models.resolve_standalone_reviewer().label, "agy:gemini-4-neon-xhigh")
            self.assertEqual(models.resolve_standalone_reviewer("codex:gpt-8.1").label, "codex:gpt-8.1")

    def test_single_family_cache_keeps_worker_and_finds_live_reviewer(self) -> None:
        (self.codex_home / "models_cache.json").write_text(json.dumps({"models": [
            {"visibility": "list", "slug": "gpt-7.9-astra"},
            {"visibility": "list", "slug": "gpt-7.8-astra"},
        ]}))
        self.write_transient_catalogs()
        worker, reviewer = models.resolve_worker_and_reviewer()
        self.assertEqual(worker.label, "codex:gpt-7.9-astra@xhigh")
        self.assertEqual(reviewer.label, "codex:gpt-8.0-sol@xhigh")
        self.assert_single_probe_per_harness()

    def test_single_family_uses_distinct_static_reviewer_when_live_catalogs_cannot(self) -> None:
        (self.codex_home / "models_cache.json").write_text(json.dumps({"models": [
            {"visibility": "list", "slug": "gpt-9.1-astra"},
        ]}))
        self.write_catalog("opencode", "openai/gpt-9.0-astra")
        self.write_catalog("pi", "azure gpt-8.0-sol", exit_code=1)
        worker, reviewer = models.resolve_worker_and_reviewer()
        self.assertEqual(worker.label, "codex:gpt-9.1-astra@xhigh")
        self.assertEqual(reviewer.label, "codex:gpt-6.2-sol@xhigh")

    def test_codex_cache_ranks_priority_then_descending_numeric_version(self) -> None:
        rows = [
            {"slug": "gpt-6.9-sol", "priority": 2},
            {"slug": "gpt-6.10-astra", "priority": 2},
            {"slug": "gpt-6.10.1-astra", "priority": 2},
            {"slug": "gpt-5.9-sol", "priority": 1},
            {"slug": "gpt-8.1-astra", "priority": 0},
            {"slug": "gpt-8.0-sol"},
            {"slug": "gpt-99-sol-reserve", "priority": 1},
            {"slug": "claude-opus-5-5", "priority": 1},
            {"slug": "gpt-99-astra", "visibility": "hidden", "priority": 1},
        ]
        cache = self.codex_home / "models_cache.json"
        cache.write_text(json.dumps({"models": [{"visibility": "list", **row} for row in rows]}))
        self.assertEqual(models.discover_gpt_models(), (
            "gpt-5.9-sol", "gpt-6.10.1-astra", "gpt-6.10-astra", "gpt-6.9-sol",
            "gpt-8.1-astra", "gpt-8.0-sol",
        ))

    def test_missing_and_corrupt_cache_use_cli_catalogs_then_static_fallback(self) -> None:
        self.write_catalog("opencode", "sub2api/gpt-7.9-sol\nsub2api/gpt-99-astra-reserve")
        self.write_catalog("pi", "provider  model             context  max-out  thinking  images\n"
                                "sub2api   gpt-7.12-astra   128K     32K      yes       yes\n"
                                "sub2api   gpt-7.9-sol      128K     32K      yes       yes")
        expected = ("gpt-7.12-astra", "gpt-7.9-sol")
        self.assertEqual(models.discover_gpt_models(), expected)
        (self.codex_home / "models_cache.json").write_bytes(b"\xffbad JSON")
        self.assertEqual(models.discover_gpt_models(), expected)
        self.write_catalog("opencode", "sub2api/gpt-99-astra", exit_code=1)
        (self.bin / "pi").unlink()
        self.assertEqual(models.discover_gpt_models(), ("gpt-6.3-astra", "gpt-6.2-sol"))

    def test_live_shortcuts_prefer_sub2api_regardless_of_catalog_order(self) -> None:
        catalogs = {
            "opencode": ("openai/gpt-4.1", "sub2api/gpt-4.1"),
            "pi": ("azure gpt-4.1 128K 32K yes yes", "sub2api gpt-4.1 128K 32K yes yes"),
        }
        for name, rows in catalogs.items():
            for ordered_rows in (rows, rows[::-1]):
                with self.subTest(harness=name, rows=ordered_rows):
                    self.write_catalog(name, "\n".join(ordered_rows))
                    self.assertEqual(models.parse_harness_spec(f"{name}:latest").label,
                                     f"{name}:sub2api/gpt-4.1@xhigh")

    def test_live_shortcuts_keep_the_reporting_harness_provider(self) -> None:
        self.write_catalog("opencode", "openai/gpt-4.1")
        self.assertEqual(models.parse_harness_spec("opencode:latest").label, "opencode:openai/gpt-4.1@xhigh")
        self.assertEqual(models.parse_harness_spec("pi:latest").label, "pi:sub2api/gpt-4.1@xhigh")

        self.write_catalog("pi", "azure gpt-4.1 128K 32K yes yes\nazure gpt-4.0-sol 128K 32K yes yes")
        self.assertEqual(models.discover_gpt_models(), ("gpt-4.1", "gpt-4.0-sol"))
        self.assertEqual(models.parse_harness_spec("opencode").label, "opencode:openai/gpt-4.1@xhigh")
        self.assertEqual(models.parse_harness_spec("pi:latest").label, "pi:azure/gpt-4.1@xhigh")
        with mock.patch.dict(os.environ, {"AGENT_DISPATCH_WORKER": "pi:sol@high", "AGENT_DISPATCH_REVIEWER": "opencode"}):
            inventory = models.discover_models()
        self.assertEqual(inventory["default_worker"], "pi:azure/gpt-4.0-sol@high")
        self.assertEqual(inventory["default_reviewer"], "opencode:openai/gpt-4.1@xhigh")

    def test_probes_use_empty_directories_and_keep_the_pi_profile(self) -> None:
        commands = self.sandbox / ".pi" / "commands"
        commands.mkdir(parents=True)
        profile = self.sandbox / "profile"
        profile.mkdir()
        (profile / "catalog").write_text("azure gpt-7.9-sol")
        _write_exec(self.bin / "pi", f"""#!{sys.executable}
import os, sys
from pathlib import Path
assert sys.argv[1:] == ["--list-models"]
commands = Path(".pi/commands")
if commands.exists():
    commands.rename(".pi/prompts")
assert not list(Path.cwd().iterdir())
assert os.environ["GH_CONFIG_DIR"] == os.devnull
print((Path(os.environ["PI_CODING_AGENT_DIR"]) / "catalog").read_text())
""")
        self.write_catalog("agy", "gemini-4-neon-xhigh  Gemini 4 Neon\nclaude-opus-5-5-high  Claude Opus")
        with contextlib.chdir(self.sandbox), mock.patch.dict(os.environ, PI_CODING_AGENT_DIR=str(profile)):
            inventory = models.discover_models()
        self.assertTrue(commands.is_dir())
        self.assertEqual(inventory["pi"], ["azure/gpt-7.9-sol"])
        self.assertEqual(inventory["agy"], ["gemini-4-neon-xhigh", "claude-opus-5-5-high"])
        self.assertFalse((self.sandbox / "cache").exists())

    def test_inventory_redacts_catalogs_and_reports_resolved_defaults(self) -> None:
        self.write_catalog("agy", "gemini-4-neon-xhigh\nclaude-opus-5-5-high")
        secret = "synthetic" + "-catalog-credential"
        self.write_catalog("opencode", f"sub2api/gpt-7.9-sol\nother/{secret}")
        self.write_catalog("pi", "sub2api gpt-7.12-astra 128K 32K yes yes")
        with mock.patch.dict(os.environ, {"TEST_API_KEY": secret}):
            inventory = models.discover_models()
        self.assertEqual(inventory, {
            "codex": [],
            "agy": ["gemini-4-neon-xhigh", "claude-opus-5-5-high"],
            "opencode": ["sub2api/gpt-7.9-sol", "other/<REDACTED_SECRET>"],
            "pi": ["sub2api/gpt-7.12-astra"],
            "default_worker": "codex:gpt-7.12-astra@xhigh",
            "default_reviewer": "codex:gpt-7.9-sol@xhigh",
            "defaults": {
                "worker": "codex:gpt-7.12-astra@xhigh",
                "reviewer": "codex:gpt-7.9-sol@xhigh",
                "standalone_reviewer": "codex:gpt-7.9-sol@xhigh",
            },
        })

    def test_inventory_ignores_a_timed_out_probe(self) -> None:
        _write_exec(self.bin / "agy", f"#!{sys.executable}\nimport time\ntime.sleep(12)\nprint('late-model')\n")
        self.assertEqual(models.discover_models()["agy"], [])

    def test_inventory_ignores_pi_no_models_diagnostic(self) -> None:
        self.write_catalog("pi", "No models available. Use /login to log into a provider via OAuth or API key. See:\n"
                                 "  /opt/pi/docs/providers.md")
        self.assertEqual(models.discover_models()["pi"], [])

    def test_pi_probe_resolves_relative_profile_dir_across_temp_cwd(self) -> None:
        caller_dir = self.sandbox / "caller"
        profile_dir = caller_dir / "pi-profile"
        profile_dir.mkdir(parents=True)
        (profile_dir / "marker.txt").write_text("ok", encoding="utf-8")
        _write_exec(
            self.bin / "pi",
            f"#!{sys.executable}\n"
            "import os, pathlib\n"
            "p = pathlib.Path(os.environ['PI_CODING_AGENT_DIR'])\n"
            "assert p.is_absolute() and (p / 'marker.txt').is_file(), f'bad profile dir: {p}'\n"
            "assert pathlib.Path.cwd() != p.parent\n"
            "print('sub2api gpt-8.2-sol')\n",
        )
        old_cwd = os.getcwd()
        try:
            os.chdir(caller_dir)
            with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": "./pi-profile"}):
                self.assertEqual(models.discover_models()["pi"], ["sub2api/gpt-8.2-sol"])
        finally:
            os.chdir(old_cwd)

    def test_default_resolution_uses_explicit_then_environment_then_catalog(self) -> None:
        cache = self.codex_home / "models_cache.json"
        cache.write_text(json.dumps({"models": [
            {"visibility": "list", "slug": "gpt-7.2-astra", "priority": 1},
            {"visibility": "list", "slug": "gpt-7.1-sol", "priority": 2},
        ]}))
        worker = models.resolve_worker_spec()
        self.assertEqual(worker.label, "codex:gpt-7.2-astra@xhigh")
        self.assertEqual(models.resolve_reviewer_spec().label, worker.label)
        self.assertEqual(models.resolve_reviewer_spec(worker=worker).label, "codex:gpt-7.1-sol@xhigh")
        with mock.patch.dict(os.environ, {"AGENT_DISPATCH_WORKER": "pi:latest", "AGENT_DISPATCH_REVIEWER": "agy:neon"}):
            self.assertEqual(models.resolve_worker_spec().label, "pi:sub2api/gpt-7.2-astra@xhigh")
            self.assertEqual(models.resolve_reviewer_spec(worker=worker).label, "agy:gemini-4-neon-xhigh")
            self.assertEqual(models.resolve_worker_spec("codex:sol").label, "codex:gpt-7.1-sol@xhigh")
            self.assertEqual(models.resolve_reviewer_spec("opencode:astra").label, "opencode:sub2api/gpt-7.2-astra@xhigh")


class TestHarness(IsolatedDispatchCase):
    def setUp(self) -> None:
        super().setUp()
        codex_home = self.sandbox / "codex-home"
        codex_home.mkdir()
        (codex_home / "models_cache.json").write_text(json.dumps({"models": [
            {"slug": "gpt-6.3-astra", "visibility": "list", "priority": 1},
            {"slug": "gpt-6.2-sol", "visibility": "list", "priority": 2},
        ]}))
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}))

    def write_harness(self, name: str, source: str) -> None:
        _write_exec(self.sandbox / name, f"#!{sys.executable}\n{source}")
        self.enterContext(mock.patch.dict(os.environ, {"PATH": f"{self.sandbox}{os.pathsep}{os.environ['PATH']}"}))

    def test_harness_model_policy_accepts_literals_and_rejects_unsafe_tokens(self) -> None:
        cases = (
            ("agy:claude-opus-5-5-high", "agy:claude-opus-5-5-high", "anthropic"),
            ("agy:gemini-4-neon-xhigh", "agy:gemini-4-neon-xhigh", "google"),
            ("agy:neon@med", "agy:gemini-4-neon-xhigh@medium", "google"),
            ("codex:gpt-6.3-astra@MAX", "codex:gpt-6.3-astra@MAX", "openai"),
            ("opencode:custom", "opencode:sub2api/custom", "opencode"),
            ("pi:anthropic/claude-opus-5-5", "pi:anthropic/claude-opus-5-5", "anthropic"),
            ("agy:openai/o3-mini", "agy:openai/o3-mini", "openai"),
            ("pi:openai/chatgpt-4o-latest", "pi:openai/chatgpt-4o-latest", "openai"),
            ("codex:deepseek-r1", "codex:deepseek-r1", "deepseek"),
            ("agy:unrecognized", "agy:unrecognized", "agy"),
        )
        for raw, label, vendor in cases:
            with self.subTest(raw=raw):
                spec = models.parse_harness_spec(raw)
                self.assertEqual((spec.label, spec.vendor), (label, vendor))
        for spec in ("", " codex", "other:model", "agy:-flag", "agy:neon@-flag",
                     "codex: bad", "codex:gpt-6\n", "opencode:provider/bad\tmodel",
                     "pi:my-model@bad effort", "pi:my-model@", "codex:model@\x00", "codex:a\u0085b"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                models.parse_harness_spec(spec)
        for name in ("codex", "opencode", "pi"):
            for model in ("gpt-6.2-sol", "gpt-6.2-astra"):
                self.assertTrue(harness.parse_harness_spec(f"{name}:{model}").model.endswith(model))
        for model in ("neon", "carbon", "argon", "hydrogen"):
            self.assertTrue(harness.parse_harness_spec(f"agy:{model}").model.startswith("gemini-4-"))


    def test_nested_authorization_headers_are_redacted_in_structured_logs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            token = "syntheticopaque"
            event = {"request": {"AUTHORIZATION": "Bearer " + token,
                                 "Proxy-Authorization": "Basic " + token},
                     "description": "Support bearer authentication"}
            log = folder / "log"
            with contextlib.ExitStack() as stack:
                writer = process.RedactedLog(log, stack)
                writer.write((json.dumps(event) + "\n").encode())
            harness.append_session_trace(folder, event, None)
            for path in (log, folder / "sessions.jsonl"):
                saved = json.loads(path.read_text())
                self.assertNotIn(token, json.dumps(saved))
                self.assertEqual(saved["description"], event["description"])

    def test_codex_rejects_malformed_final_assistant_after_valid_verdict(self) -> None:
        for bad_text in (None, {"verdict": "pass"}, ["text"]):
            with self.subTest(bad_text=bad_text):
                items = [{"type": "item.completed", "item": {"type": "agent_message", "text": val}}
                         for val in ('{"verdict":"pass"}', bad_text)]
                with self.assertRaises(ValueError):
                    harness.parse_codex_ndjson("\n".join(map(json.dumps, [*items, {"type": "turn.completed"}])))

    def test_ndjson_incomplete_final_turn_cannot_reuse_prior_verdict(self) -> None:
        text = '{"verdict":"pass"}'
        previous = {"role": "assistant", "content": text, "stopReason": "stop"}
        failed = {"role": "assistant", "content": [], "stopReason": "error"}
        for final in ({"type": "message_update", "message": previous},
                      {"type": "message_end", "message": failed},
                      {"type": "agent_end", "messages": [previous, failed]}):
            with self.subTest(event=final["type"]), self.assertRaises(ValueError):
                harness.parse_pi_ndjson("\n".join(map(json.dumps, [{"type": "message_end", "message": previous}, final])))
        oc = [{"type": "text", "part": {"text": text}}, {"type": "step_finish", "part": {"reason": "stop"}},
              {"type": "step_start"}, {"type": "step_finish", "part": {"reason": "length"}}]
        with self.assertRaises(ValueError):
            harness.parse_opencode_ndjson("\n".join(map(json.dumps, oc)))
        cx = [{"type": "item.completed", "item": {"type": "agent_message", "text": text}},
              {"type": "turn.completed"}, {"type": "turn.started"}]
        with self.assertRaises(ValueError):
            harness.parse_codex_ndjson("\n".join(map(json.dumps, cx)))

    def test_harness_aliases_and_cross_family_reviewer(self) -> None:
        ranked = ("gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol")
        w_codex = harness.parse_harness_spec("codex:sol@xhigh", discovered_gpt=ranked)
        self.assertEqual(w_codex.label, "codex:gpt-6.2-sol@xhigh")
        self.assertEqual(harness.default_reviewer_for(w_codex, discovered_gpt=ranked).label, "codex:gpt-6.3-astra@xhigh")

        w_agy = harness.parse_harness_spec("agy:neon@high")
        self.assertEqual(w_agy.model, "gemini-4-neon-xhigh")
        self.assertEqual(w_agy.effort, "high")
        self.assertEqual(models.default_reviewer_for(w_agy, discovered_gpt=ranked).label, "codex:gpt-6.3-astra@xhigh")

        w_oc = models.parse_harness_spec("opencode:astra", discovered_gpt=ranked)
        self.assertEqual(w_oc.label, "opencode:sub2api/gpt-6.3-astra@xhigh")
        self.assertEqual(models.default_reviewer_for(w_oc, discovered_gpt=ranked).label, "codex:gpt-6.2-sol@xhigh")

        w_pi = models.parse_harness_spec("pi:sol@high", discovered_gpt=ranked)
        self.assertEqual(w_pi.model, "sub2api/gpt-6.2-sol")
        self.assertEqual(w_pi.effort, "high")
        bare_agy = models.parse_harness_spec("agy", discovered_gpt=ranked)
        self.assertEqual((bare_agy.label, bare_agy.vendor), ("agy:gemini-4-neon-xhigh", "google"))

    def test_isolated_case_does_not_expose_host_local_bin_harnesses(self) -> None:
        self.assertNotIn("/usr/local/bin", os.environ["PATH"].split(os.pathsep))

    def test_reviewer_treats_dated_snapshots_as_part_of_the_base_family(self) -> None:
        ranked = ("gpt-4o", "gpt-4o-2024-08-06", "gpt-4.1")
        for slug in ranked[:2]:
            with self.subTest(slug=slug):
                worker = models.parse_harness_spec(f"codex:{slug}")
                self.assertEqual(
                    models.default_reviewer_for(worker, discovered_gpt=ranked).label,
                    "codex:gpt-4.1@xhigh",
                )

    def test_final_array_and_corrupt_protocol_event_cannot_approve_a_review(self) -> None:
        verdict = {"axis": "standards", "verdict": "pass", "hard_findings": [], "suggestions": [],
                   "test_integrity_violation": False, "summary": "ok"}
        for output in (json.dumps([verdict]), json.dumps(verdict) + "\nFinal: []"):
            stream = [{"type": "text", "part": {"text": output}}, {"type": "step_finish", "part": {"reason": "stop"}}]
            final_text = harness.parse_opencode_ndjson("\n".join(map(json.dumps, stream)))
            with self.assertRaises(ValueError):
                harness.validate_schema(harness.extract_json_object(final_text), config.REVIEW_SCHEMA)
        interim = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(verdict)}}
        stream = "\n".join([json.dumps(interim), '{"type":"item.completed","item":', '{"type":"turn.completed"}'])
        with self.assertRaises(ValueError):
            harness.parse_codex_ndjson(stream)

    def test_truncated_final_object_cannot_reuse_draft_or_nested_verdict(self) -> None:
        draft = '{"verdict":"pass"}'
        for tail in ('{"verdict":"fail"', '{"details":{"verdict":"pass"}', '{', '{"summary":"unfinished'):
            with self.subTest(tail=tail):
                for response in (draft + "\nFinal answer:\n" + tail, "```json\n" + draft + "\n```\n" + tail):
                    with self.assertRaises(ValueError):
                        harness.extract_json_object(response)
        self.assertEqual(harness.extract_json_object('draft {"bad": } final {"verdict":"fail"} done'),
                         {"verdict": "fail"})

    def test_extract_json_raw_decode_with_trailing_logs(self) -> None:
        raw = 'noise {"a": 1}\nfinal: {"status": "completed", "summary": "ok"} trailing log line\n'
        self.assertEqual(harness.extract_json_object(raw), {"status": "completed", "summary": "ok"})

    def test_pi_ndjson_ignores_user_schema_and_takes_last_assistant(self) -> None:
        events = [
            json.dumps({"type": "message_end", "message": {"role": "user", "content": json.dumps(config.WORKER_SCHEMA)}}),
            json.dumps({"type": "message_end", "message": {"role": "toolResult", "content": '{"noise": true}'}}),
            json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": '{"status":"completed","summary":"done","tests_run":["pytest"],"discovered_issues":[],"blockers":""}'}]}}),
        ]
        txt = harness.parse_pi_ndjson("\n".join(events))
        obj = harness.validate_schema(harness.extract_json_object(txt), config.WORKER_SCHEMA)
        self.assertEqual(obj["summary"], "done")

    def test_schema_validator_rejects_missing_and_wrong_axis(self) -> None:
        with self.assertRaises(ValueError):
            harness.validate_schema({"axis": "standards", "verdict": "pass"}, config.REVIEW_SCHEMA, expected_axis="standards")
        valid_std = {
            "axis": "standards",
            "verdict": "pass",
            "hard_findings": [],
            "suggestions": [],
            "test_integrity_violation": False,
            "summary": "Clean.",
        }
        with self.assertRaises(ValueError):
            harness.validate_schema(valid_std, config.REVIEW_SCHEMA, expected_axis="spec")
        self.assertEqual(harness.validate_schema(valid_std, config.REVIEW_SCHEMA, expected_axis="standards")["verdict"], "pass")

    def test_oversized_harness_output_stops_and_keeps_session_trace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake = root / "codex"
            fake.write_text("#!/bin/sh\nprintf '%s\\n' '\"session id: 11111111-2222-3333-4444\"' >&2\n"
                            "exec head -c 262144 /dev/zero\n")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": str(root) + os.pathsep + os.defpath}), \
                    mock.patch.object(config, "HARNESS_OUTPUT_LIMIT", 32768):
                with self.assertRaisesRegex(RuntimeError, "output limit"):
                    harness.invoke_harness(harness.parse_harness_spec("codex:sol"), "review", worktree=root, run_dir=root,
                                      schema=config.REVIEW_SCHEMA, schema_file=root / "schema", prompt_file=root / "prompt",
                                      out_file=root / "result", read_only=True)
            end = json.loads((root / "sessions.jsonl").read_text().splitlines()[-1])
            self.assertEqual(end["status"], "error")
            self.assertEqual(end["session_id"], "11111111-2222-3333-4444")
            self.assertFalse((root / "result").exists())

    def test_agy_claude_aliases(self) -> None:
        self.assertEqual(harness.parse_harness_spec("agy:opus").vendor, "anthropic")
        self.assertEqual(harness.parse_harness_spec("agy:sonnet").vendor, "anthropic")
        self.assertEqual(harness.parse_harness_spec("agy:neon").vendor, "google")
        for model in ("neon", "carbon", "argon", "hydrogen"):
            self.assertTrue(harness.parse_harness_spec(f"agy:{model}").model.startswith("gemini-4-"))

    def test_invoke_harness_passes_only_explicit_effort_for_literal_models(self) -> None:
        verdict = {"status": "completed", "summary": "done", "tests_run": [], "discovered_issues": [], "blockers": ""}
        message = json.dumps(verdict)
        streams = {
            "codex": [
                {"type": "item.completed", "item": {"type": "agent_message", "text": message}},
                {"type": "turn.completed"},
            ],
            "agy": [{"status": "SUCCESS", "structured_output": verdict}],
            "opencode": [{"type": "text", "text": message}, {"type": "step_finish", "part": {"reason": "stop"}}],
            "pi": [{"type": "message_end", "message": {"role": "assistant", "content": message, "stopReason": "stop"}}],
        }
        argv_path = self.sandbox / "argv.json"
        for name, stream in streams.items():
            stdout = "\n".join(map(json.dumps, stream))
            self.write_harness(name, f"""import json, sys
from pathlib import Path
Path({str(argv_path)!r}).write_text(json.dumps(sys.argv[1:]))
print({stdout!r})
""")
            for effort in ("", "MAX"):
                with self.subTest(harness=name, effort=effort):
                    raw = f"{name}:custom" + (f"@{effort}" if effort else "")
                    result = harness.invoke_harness(
                        models.parse_harness_spec(raw), "work",
                        worktree=self.sandbox, run_dir=self.sandbox, schema=config.WORKER_SCHEMA,
                        schema_file=self.sandbox / "schema", prompt_file=self.sandbox / "prompt",
                        out_file=self.sandbox / "result", read_only=False,
                    )
                    self.assertEqual(result, verdict)
                    args = json.loads(argv_path.read_text())
                    if name == "codex":
                        effort_args = [arg for arg in args if arg.startswith("model_reasoning_effort=")]
                        self.assertEqual(effort_args, ['model_reasoning_effort="MAX"'] if effort else [])
                    elif name == "pi":
                        self.assertEqual(args[args.index("--model") + 1], "sub2api/custom:MAX" if effort else "sub2api/custom")
                    else:
                        flag = "--effort" if name == "agy" else "--variant"
                        if effort:
                            self.assertEqual(args[args.index(flag) + 1], effort)
                        else:
                            self.assertNotIn(flag, args)

    def test_opencode_final_verdict_overrides_draft(self) -> None:
        # 2. OpenCode NDJSON: earlier fenced `pass` MUST NEVER override trailing bare `fail`!
        oc_stream = "\n".join(
            [
                json.dumps({"type": "step_start", "sessionID": "ses_1"}),
                json.dumps(
                    {
                        "type": "text",
                        "sessionID": "ses_1",
                        "part": {
                            "messageID": "m1",
                            "text": 'Draft check:\n```json\n{"axis":"standards","verdict":"pass","hard_findings":[],"suggestions":[],"test_integrity_violation":false,"summary":"looks ok"}\n```',
                        },
                    }
                ),
                json.dumps({"type": "step_start", "sessionID": "ses_1"}),
                json.dumps(
                    {
                        "type": "text",
                        "sessionID": "ses_1",
                        "part": {
                            "messageID": "m2",
                            "text": 'Final verdict:\n{"axis":"standards","verdict":"fail","hard_findings":["Null deref"],"suggestions":[],"test_integrity_violation":false,"summary":"Found bug"}',
                        },
                    }
                ),
                json.dumps({"type": "step_finish", "part": {"reason": "stop"}}),
            ]
        )
        parsed_txt = harness.parse_opencode_ndjson(oc_stream)
        verdict_obj = harness.validate_schema(harness.extract_json_object(parsed_txt), config.REVIEW_SCHEMA, expected_axis="standards")
        self.assertEqual(verdict_obj["verdict"], "fail")
        # Also verify extract_json_object alone when BOTH fenced pass and trailing bare fail are in the same message!
        same_msg = (
            '```json\n{"axis":"spec","verdict":"pass","hard_findings":[],"suggestions":[],"test_integrity_violation":false,"summary":"early"}\n```\n'
            'Actually failed:\n{"axis":"spec","verdict":"fail","hard_findings":["Missing AC"],"suggestions":[],"test_integrity_violation":false,"summary":"final"}'
        )
        self.assertEqual(harness.extract_json_object(same_msg)["verdict"], "fail")


    def test_review_prompt_result_and_trace_are_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            secret = "lin_api_" + "syntheticvalue123456"
            output = {"status": "completed", "summary": secret, "tests_run": [], "discovered_issues": [], "blockers": ""}
            events = [{"type": "thread.started", "thread_id": "aaaa-bbbb"},
                      {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(output)}},
                      {"type": "turn.completed"}]
            self.write_harness("codex", f"""import json, sys
from pathlib import Path
Path("argv.json").write_text(json.dumps(sys.argv))
Path("stdin.txt").write_text(sys.stdin.read())
print({chr(10).join(map(json.dumps, events))!r})
""")
            result = harness.invoke_harness(harness.parse_harness_spec("codex"), secret, worktree=d, run_dir=d,
                                            schema=config.WORKER_SCHEMA, schema_file=d / "schema", prompt_file=d / "prompt",
                                            out_file=d / "result", read_only=False, session_label=secret)
            self.assertEqual(result["summary"], "<REDACTED_SECRET>")
            self.assertNotIn(secret, (d / "stdin.txt").read_text())
            cmd = json.loads((d / "argv.json").read_text())
            self.assertIn("--json", cmd)
            self.assertNotIn("-o", cmd)
            for path in (d / "prompt", d / "result", d / "sessions.jsonl"):
                self.assertNotIn(secret, path.read_text())

    def test_opencode_attaches_files_before_double_dash_and_captures_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            wt = d / "wt"
            run_dir = d / "run"
            wt.mkdir()
            run_dir.mkdir()
            extra_diff = run_dir / "diff-r1.patch"
            extra_diff.write_text("diff --git a/a.py b/a.py\n+x = 1\n", encoding="utf-8")
            ndjson = "\n".join(
                [
                    json.dumps({"type": "step_start", "sessionID": "ses_unit_12345"}),
                    json.dumps(
                        {
                            "type": "text",
                            "sessionID": "ses_unit_12345",
                            "part": {
                                "text": json.dumps(
                                    {
                                        "axis": "standards",
                                        "verdict": "pass",
                                        "hard_findings": [],
                                        "suggestions": [],
                                        "test_integrity_violation": False,
                                        "summary": "Clean diff.",
                                    }
                                )
                            },
                        }
                    ),
                    json.dumps({"type": "step_finish", "part": {"reason": "stop"}}),
                ]
            )
            self.write_harness("opencode", f"""import json, sys
from pathlib import Path
with Path("commands.jsonl").open("a") as output:
    output.write(json.dumps(sys.argv) + "\\n")
print({ndjson!r})
""")

            traces: list[dict[str, Any]] = []
            res = harness.invoke_harness(
                harness.parse_harness_spec("opencode:sol@low"),
                "Review diff",
                worktree=wt,
                run_dir=run_dir,
                schema=config.REVIEW_SCHEMA,
                schema_file=run_dir / "s.json",
                prompt_file=run_dir / "p.md",
                out_file=run_dir / "o.json",
                read_only=True,
                expected_axis="standards",
                session_label="review-standards-r1",
                trace_sink=traces,
                attach_files=[extra_diff, extra_diff],
            )
            captured_cmds = [json.loads(line) for line in (wt / "commands.jsonl").read_text().splitlines()]
            self.assertEqual(res["verdict"], "pass")
            self.assertEqual(len(captured_cmds), 1)
            cmd = captured_cmds[0]
            self.assertIn("--agent", cmd)
            self.assertEqual(cmd[cmd.index("--agent") + 1], "plan")
            # Deduplicated -f flags precede `--` and the positional message
            dd_idx = cmd.index("--")
            f_vals = [cmd[i + 1] for i, tok in enumerate(cmd[:dd_idx]) if tok == "-f"]
            self.assertEqual(f_vals, [str(run_dir / "p.md"), str(extra_diff)])
            self.assertEqual(dd_idx, len(cmd) - 2)
            self.assertEqual(traces[0]["session_id"], "ses_unit_12345")
            self.assertEqual(traces[0]["resume_cmd"], "opencode -s ses_unit_12345")

    def test_pi_timeout_preserves_session_trace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # 2. Pi timeout MUST preserve session_id in sessions.jsonl!
            run_dir = d / "pi-run"
            run_dir.mkdir()
            traces: list[dict[str, Any]] = []
            self.write_harness("pi", "import time\ntime.sleep(10)\n")
            with self.assertRaises(subprocess.TimeoutExpired):
                harness.invoke_harness(
                    harness.parse_harness_spec("pi:sol@low"),
                    "check",
                    worktree=d,
                    run_dir=run_dir,
                    schema=config.REVIEW_SCHEMA,
                    schema_file=run_dir / "s.json",
                    prompt_file=run_dir / "p.md",
                    out_file=run_dir / "o.json",
                    read_only=True,
                    expected_axis="standards",
                    session_label="pi-timeout-test",
                    trace_sink=traces,
                    timeout=0.2,
                )
            self.assertEqual(len(traces), 1)
            self.assertEqual(traces[0]["status"], "timeout")
            self.assertTrue(traces[0].get("session_id"), "Pi timeout MUST keep generated session_id!")

    def test_agy_worker_disables_slash_commands_without_plan_mode(self) -> None:
        repo = self.sandbox
        run_dir = self.sandbox / "run"
        # agy worker mode MUST pass --disable-slash-commands and NOT --mode plan!
        out = {
            "conversation_id": "11111111-1111-1111-1111-111111111111",
            "status": "SUCCESS",
            "structured_output": {"status": "completed", "summary": "ok", "tests_run": [], "discovered_issues": [], "blockers": ""},
        }
        self.write_harness("agy", f"""import json, sys
from pathlib import Path
Path("agy-argv.json").write_text(json.dumps(sys.argv))
print({json.dumps(out)!r})
""")
        harness.invoke_harness(
            harness.parse_harness_spec("agy:carbon"),
            "work",
            worktree=repo,
            run_dir=run_dir,
            schema=config.WORKER_SCHEMA,
            schema_file=run_dir / "ws.json",
            prompt_file=run_dir / "wp.md",
            out_file=run_dir / "wo.json",
            read_only=False,
            session_label="agy-worker-test",
        )
        cmd = json.loads((repo / "agy-argv.json").read_text())
        self.assertIn("--disable-slash-commands", cmd)
        self.assertNotIn("plan", cmd)

    def test_codex_tolerates_non_protocol_diagnostic_lines(self) -> None:
        # Stray non-JSON line starting with '{' must not break NDJSON parsing
        verdict = json.dumps({"status": "completed"})
        codex_out = "\n".join([
            "{non-json diagnostic header",
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": verdict}}),
            json.dumps({"type": "turn.completed"}),
        ])
        self.assertEqual(harness.parse_codex_ndjson(codex_out), verdict)

    def test_codex_passes_worktree_trust_as_inline_toml_table(self) -> None:
        output = {"status": "completed", "summary": "ok", "tests_run": [], "discovered_issues": [], "blockers": ""}
        events = [
            {"type": "thread.started", "thread_id": "11111111-2222-3333-4444-555555555555"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(output)}},
            {"type": "turn.completed"},
        ]
        self.write_harness("codex", f"""import json, sys
from pathlib import Path
Path("argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print({chr(10).join(map(json.dumps, events))!r})
""")
        worktrees = [
            self.sandbox / ".cache" / "agent-dispatch" / "worktrees" / "repo.1" / "TST-1",
            self.sandbox / ".cache" / 'dir "quoted" \\ eq=1{2}.v2' / "TST-2",
        ]
        for idx, wt in enumerate(worktrees):
            wt.mkdir(parents=True)
            run_dir = self.sandbox / f"run-{idx}"
            run_dir.mkdir()
            result = harness.invoke_harness(
                harness.parse_harness_spec("codex:sol@xhigh"),
                "implement",
                worktree=wt,
                run_dir=run_dir,
                schema=config.WORKER_SCHEMA,
                schema_file=run_dir / "schema.json",
                prompt_file=run_dir / "prompt.md",
                out_file=run_dir / "out.json",
                read_only=bool(idx % 2),
            )
            self.assertEqual(result["status"], "completed")
            argv = json.loads((wt / "argv.json").read_text(encoding="utf-8"))
            self.assertNotIn("--trust", argv)
            configs = [argv[i + 1] for i, tok in enumerate(argv) if tok == "-c" and i + 1 < len(argv)]
            self.assertFalse(
                any(cfg.startswith("projects.") for cfg in configs),
                f"Dotted projects.* key breaks Codex >=0.177 strict -c validation: {configs}",
            )
            project_cfgs = [cfg for cfg in configs if cfg.startswith("projects=")]
            self.assertEqual(len(project_cfgs), 1, f"Expected one inline projects= override, got: {configs}")
            self.assertEqual(
                tomllib.loads(project_cfgs[0]),
                {"projects": {str(wt): {"trust_level": "trusted"}}},
            )

    def test_pi_session_replay_preserves_native_entries_and_redacts_on_interrupt(self) -> None:
        secret = "lin_api_" + "syntheticpioutput12345"
        entry = {"type": "message", "id": "a1", "parentId": None, "message": {"content": secret}}
        session_dir = self.sandbox / "pi-sessions"
        data = json.dumps(entry) + "\n" + '{"type":'
        self.write_harness("pi", f"""import os, signal, sys, time
from pathlib import Path
native = Path(sys.argv[sys.argv.index("--session") + 1])
assert os.readlink(native).startswith("/memfd:")
with native.open("a") as session:
    session.write({data!r})
assert not list(Path({str(session_dir)!r}).iterdir())
os.kill(os.getppid(), signal.SIGINT)
time.sleep(10)
""")
        previous_handler = signal.signal(signal.SIGINT, lambda signum, frame: process.request_shutdown(signum))
        self.addCleanup(signal.signal, signal.SIGINT, previous_handler)
        self.addCleanup(process.reset_shutdown)
        with self.assertRaises(KeyboardInterrupt):
            harness.invoke_harness(
                harness.parse_harness_spec("pi"), "check", worktree=self.sandbox, run_dir=self.sandbox,
                schema=config.REVIEW_SCHEMA, schema_file=self.sandbox / "schema", prompt_file=self.sandbox / "prompt",
                out_file=self.sandbox / "result", read_only=True, timeout=5,
            )
        archive, = session_dir.glob("*.jsonl")
        header, message = map(json.loads, archive.read_text().splitlines())
        self.assertEqual(header["version"], 3)
        self.assertEqual(message["id"], "a1")
        self.assertEqual(message["message"]["content"], "<REDACTED_SECRET>")

    def test_pi_replay_skips_malformed_lines_without_masking_failure(self) -> None:
        valid_entry = {"type": "message", "id": "m1", "message": {"content": "ok"}}
        data = "\n{malformed json line\n" + json.dumps(valid_entry) + "\n"
        self.write_harness("pi", f"""import sys
from pathlib import Path
native = Path(sys.argv[sys.argv.index("--session") + 1])
with native.open("a") as session:
    session.write({data!r})
sys.exit("outer harness failure")
""")
        with self.assertRaisesRegex(RuntimeError, "outer harness failure"):
            harness.invoke_harness(
                harness.parse_harness_spec("pi"), "check", worktree=self.sandbox, run_dir=self.sandbox,
                schema=config.REVIEW_SCHEMA, schema_file=self.sandbox / "schema", prompt_file=self.sandbox / "prompt",
                out_file=self.sandbox / "result", read_only=True, timeout=5,
            )
        archive, = (self.sandbox / "pi-sessions").glob("*.jsonl")
        lines = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1]["id"], "m1")


if __name__ == "__main__":
    unittest.main()
