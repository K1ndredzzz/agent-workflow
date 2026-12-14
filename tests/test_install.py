"""Installation and symlink contracts for install.sh."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.helpers import IsolatedDispatchCase, WORKFLOW_ROOT

SKILL_ROSTER = (
    "grill", "spec", "slice", "dispatch", "diagnose", "research", "retro",
    "handoff", "create-verify", "sharpen", "reframe", "bro", "in-your-own-words",
)


def metadata_lines(path: Path) -> list[str]:
    """Keep indentation and strip comments in the repository's simple metadata format."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for raw in lines if (line := re.sub(r"(^|\s)#.*", "", raw).rstrip())]


def field_lines(lines: list[str], key: str) -> list[str]:
    """Count duplicates even when a key has extra space before its colon."""
    return [line for line in lines if line.partition(":")[0].rstrip() == key]


class TestSkillMetadata(unittest.TestCase):
    def field(self, lines: list[str], key: str) -> str:
        matches = field_lines(lines, key)
        self.assertEqual(len(matches), 1, f"Expected one {key} field")
        self.assertTrue(matches[0].startswith(f"{key}: "), matches[0])
        return matches[0].partition(":")[2].strip()

    def test_skill_frontmatter_requires_explicit_invocation(self) -> None:
        for skill in SKILL_ROSTER:
            with self.subTest(skill=skill):
                lines = metadata_lines(WORKFLOW_ROOT / "skills" / skill / "SKILL.md")
                self.assertEqual(lines[:1], ["---"])
                self.assertIn("---", lines[1:])
                fields = lines[1:lines.index("---", 1)]
                self.assertEqual(self.field(fields, "name"), skill)
                description = self.field(fields, "description")
                self.assertNotIn(description, {"null", "Null", "NULL", "~"})
                self.assertTrue(description.strip("\"' \t"))
                self.assertEqual(self.field(fields, "disable-model-invocation"), "true")

    def test_openai_policy_requires_explicit_invocation(self) -> None:
        for skill in SKILL_ROSTER:
            with self.subTest(skill=skill):
                lines = metadata_lines(WORKFLOW_ROOT / "skills" / skill / "agents/openai.yaml")
                self.assertNotIn("---", lines[1:])
                self.assertEqual(field_lines(lines, "policy"), ["policy:"])
                policy = []
                for line in lines[lines.index("policy:") + 1:]:
                    if not line[0].isspace():
                        break
                    self.assertRegex(line, r"^ +\S", "Use spaces to indent policy fields")
                    policy.append(line)
                fields = textwrap.dedent("\n".join(policy)).splitlines()
                self.assertEqual(self.field(fields, "allow_implicit_invocation"), "false")


class TestInstall(IsolatedDispatchCase):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.sandbox / "source"
        shutil.copytree(WORKFLOW_ROOT, self.source, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.agent = self.sandbox / "agent-skills"
        self.codex = self.sandbox / "codex-skills"

    def install(self, **overrides: Path | str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, AGENT_SKILLS_DIR=str(self.agent), CODEX_SKILLS_DIR=str(self.codex),
                   AGY_PLUGINS_DIR=str(self.sandbox / "agy-plugins"), CODEX_AGENTS_MD=str(self.sandbox / "AGENTS.md"),
                   BIN_TARGET=str(self.sandbox / "agent-dispatch"))
        env.update({key: str(value) for key, value in overrides.items()})
        return subprocess.run([self.source / "install.sh"], env=env, capture_output=True, text=True)

    def test_missing_skill_sources_fail_before_installation(self) -> None:
        for filename in ("SKILL.md", "agents/openai.yaml"):
            path = self.source / "skills/in-your-own-words" / filename
            with self.subTest(filename=filename):
                contents = path.read_bytes()
                path.unlink()
                result = self.install()
                path.write_bytes(contents)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(path), result.stderr)
                self.assertFalse(self.agent.exists())
                self.assertFalse(self.codex.exists())

    def test_displaced_skills_use_default_or_configured_external_backups(self) -> None:
        custom = {
            "AGENT_SKILLS_BACKUP_DIR": self.sandbox / "saved/agent",
            "CODEX_SKILLS_BACKUP_DIR": self.sandbox / "saved/codex",
        }
        hosts = ((self.agent, "AGENT_SKILLS_BACKUP_DIR"), (self.codex, "CODEX_SKILLS_BACKUP_DIR"))
        for overrides in ({}, custom):
            with self.subTest(overrides=overrides):
                for root, _ in hosts:
                    local = root / "dispatch"
                    local.unlink(missing_ok=True)
                    local.mkdir(parents=True)
                    (local / "SKILL.md").write_text(root.name, encoding="utf-8")
                self.install(**overrides).check_returncode()
                for root, key in hosts:
                    backup_dir = overrides.get(key, root.with_suffix(".bak"))
                    backups = list(backup_dir.glob("dispatch.bak.*"))
                    self.assertEqual(len(backups), 1)
                    self.assertEqual((backups[0] / "SKILL.md").read_text(encoding="utf-8"), root.name)
                    self.assertEqual((root / "dispatch").resolve(), self.source / "skills/dispatch")
                    self.assertEqual({p.name for p in root.iterdir()}, set(SKILL_ROSTER))

    def test_trailing_slashes_keep_default_backups_beside_skill_roots(self) -> None:
        for key, suffix in (("AGENT_SKILLS_DIR", "/"), ("CODEX_SKILLS_DIR", "///")):
            with self.subTest(key=key):
                root = self.sandbox / key / "skills"
                (root / "dispatch").mkdir(parents=True)
                result = self.install(**{key: f"{root}{suffix}"})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((root / "dispatch").resolve(), self.source / "skills/dispatch")
                self.assertEqual(len(list((root.parent / "skills.bak").glob("dispatch.bak.*"))), 1)

    def test_unsafe_skill_backup_paths_fail_before_any_moves(self) -> None:
        for root in (self.agent, self.codex):
            (root / "grill").mkdir(parents=True)
        for root in (self.agent, self.codex, self.source / "skills"):
            alias = self.sandbox / f"{root.name}-alias"
            alias.symlink_to(root)
            for key in ("AGENT_SKILLS_BACKUP_DIR", "CODEX_SKILLS_BACKUP_DIR"):
                for path in (root, root / "nested", alias / "nested"):
                    with self.subTest(key=key, path=path):
                        result = self.install(**{key: path})
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(key, result.stderr)
                        for host in (self.agent, self.codex):
                            self.assertEqual(list(host.iterdir()), [host / "grill"])
                            self.assertFalse((host / "grill").is_symlink())

    def test_unusable_backup_directory_stops_install_only_when_needed(self) -> None:
        blocker = self.sandbox / "file"
        blocker.touch()
        bad = blocker / "backups"
        self.install(AGENT_SKILLS_BACKUP_DIR=bad, CODEX_SKILLS_BACKUP_DIR=bad).check_returncode()
        local_skills = (self.agent / "grill", self.codex / "dispatch")
        for path in local_skills:
            path.unlink()
            path.mkdir()
            (path / "SKILL.md").write_text("local", encoding="utf-8")
        for key in ("CODEX_SKILLS_BACKUP_DIR", "AGENT_SKILLS_BACKUP_DIR"):
            with self.subTest(key=key):
                result = self.install(**{key: bad})
                self.assertNotEqual(result.returncode, 0)
                for path in local_skills:
                    self.assertEqual((path / "SKILL.md").read_text(encoding="utf-8"), "local")
                self.assertIn(key, result.stderr)

    def test_install_sh_preserves_unrelated_skills_and_backs_up_real_agents_md(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src_copy = self.source
            ag_skills = d / "agent_skills"
            ag_plugins = d / "agy_plugins"
            cx_skills = d / "codex_skills"
            cx_agents = d / "codex" / "AGENTS.md"
            bin_dst = d / "bin" / "agent-dispatch"
            (ag_skills / "my-custom-skill").mkdir(parents=True)
            (ag_skills / "my-custom-skill" / "SKILL.md").write_text("keep me", encoding="utf-8")
            (ag_skills / "my-grill").symlink_to(src_copy / "skills" / "grill")
            (cx_skills / "custom").mkdir(parents=True)
            (cx_skills / "custom" / "SKILL.md").write_text("keep me", encoding="utf-8")
            (ag_plugins / "unrelated-plugin").mkdir(parents=True)
            (ag_plugins / "unrelated-plugin" / "plugin.json").write_text('{"name":"unrelated"}\n', encoding="utf-8")
            (ag_plugins / "agent-workflow").mkdir(parents=True)
            (ag_plugins / "agent-workflow" / "plugin.json").write_text(
                '{"name":"agent-workflow","displayName":"Old Workflow Plugin"}\n', encoding="utf-8"
            )
            (ag_plugins / "agent-workflow" / "custom.txt").write_text("backup plugin", encoding="utf-8")
            cx_agents.parent.mkdir(parents=True)
            cx_agents.write_text("custom real AGENTS.md", encoding="utf-8")

            env = os.environ.copy()
            env.update(
                {
                    "AGENT_SKILLS_DIR": str(ag_skills),
                    "AGY_PLUGINS_DIR": str(ag_plugins),
                    "CODEX_SKILLS_DIR": str(cx_skills),
                    "CODEX_AGENTS_MD": str(cx_agents),
                    "BIN_TARGET": str(bin_dst),
                }
            )
            env.pop("AGY_PLUGINS_BACKUP_DIR", None)
            subprocess.run([str(src_copy / "install.sh")], check=True, env=env, capture_output=True)
            roots = (ag_skills, cx_skills)
            for root in roots:
                for skill in SKILL_ROSTER:
                    link = root / skill
                    self.assertTrue(link.is_symlink(), link)
                    self.assertEqual(link.resolve(), src_copy / "skills" / skill)
            self.assertEqual(cx_agents.resolve(), src_copy / "codex/AGENTS.md")
            self.assertEqual(bin_dst.resolve(), src_copy / "bin/agent-dispatch")
            initial_links = {p: p.lstat().st_ino for root in roots for p in root.iterdir()}
            plugin_inode = (ag_plugins / "agent-workflow").lstat().st_ino
            subprocess.run([str(src_copy / "install.sh")], check=True, env=env, capture_output=True)
            self.assertEqual(initial_links, {p: p.lstat().st_ino for root in roots for p in root.iterdir()})
            self.assertEqual((ag_plugins / "agent-workflow").lstat().st_ino, plugin_inode)
            self.assertEqual((ag_skills / "my-grill").resolve(), src_copy / "skills" / "grill")
            # Unrelated skill and plugin preserved!
            self.assertTrue((ag_skills / "my-custom-skill" / "SKILL.md").is_file())
            self.assertEqual((cx_skills / "custom" / "SKILL.md").read_text(encoding="utf-8"), "keep me")
            self.assertTrue((ag_plugins / "unrelated-plugin" / "plugin.json").is_file())
            # Global Antigravity rules plugin linked and conflicting plugin moved OUTSIDE auto-discovery dir!
            self.assertEqual((ag_plugins / "agent-workflow").resolve(), src_copy / "agy" / "plugin")
            self.assertTrue((ag_plugins / "agent-workflow" / "rules" / "AGENTS.md").is_file())
            self.assertEqual(list(ag_plugins.glob("*.bak.*")), [], "Plugin backup must NOT remain inside AGY_PLUGINS_DIR!")
            plugin_bak_root = d / "plugins.bak"
            plugin_backups = list(plugin_bak_root.glob("agent-workflow.bak.*"))
            self.assertEqual(len(plugin_backups), 1)
            self.assertEqual(
                json.loads((plugin_backups[0] / "plugin.json").read_text(encoding="utf-8"))["displayName"],
                "Old Workflow Plugin",
            )
            self.assertEqual((plugin_backups[0] / "custom.txt").read_text(encoding="utf-8"), "backup plugin")
            # Conflicting symlink to an old checkout is also moved out of AGY_PLUGINS_DIR into plugins.bak!
            old_checkout = d / "old_checkout_plugin"
            old_checkout.mkdir()
            (old_checkout / "plugin.json").write_text('{"name":"agent-workflow","displayName":"Relocated"}\n', encoding="utf-8")
            (ag_plugins / "agent-workflow").unlink()
            (ag_plugins / "agent-workflow").symlink_to(old_checkout)
            subprocess.run([str(src_copy / "install.sh")], check=True, env=env, capture_output=True)
            self.assertEqual(list(ag_plugins.glob("*.bak.*")), [])
            self.assertEqual((ag_plugins / "agent-workflow").resolve(), src_copy / "agy" / "plugin")
            self.assertEqual(len(list(plugin_bak_root.glob("agent-workflow.bak.*"))), 2)
            # Setting AGY_PLUGINS_BACKUP_DIR inside AGY_PLUGINS_DIR fails closed!
            bad_env = dict(env, AGY_PLUGINS_BACKUP_DIR=str(ag_plugins / "nested-bak"))
            bad_res = subprocess.run([str(src_copy / "install.sh")], env=bad_env, capture_output=True, text=True)
            self.assertNotEqual(bad_res.returncode, 0)
            # Real AGENTS.md backed up, not destroyed!
            backups = list(cx_agents.parent.glob("AGENTS.md.bak.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "custom real AGENTS.md")

    def test_installer_resolves_script_and_registry_aliases(self) -> None:
        source = self.source
        script = self.sandbox / "relink"
        script.symlink_to(source / "install.sh")
        agent_skills = self.sandbox / "agent-skills"
        agent_skills.symlink_to(source / "skills")
        agy_plugins = self.sandbox / "agy-plugins"
        worker_skills = self.sandbox / "worker-skills"
        worker_skills.mkdir()
        relative = worker_skills / "research"
        relative.symlink_to("../source/skills/research")
        inode = relative.lstat().st_ino
        dispatch = worker_skills / "dispatch"
        dispatch.symlink_to("../source/skills/dispatch")
        dispatch_inode = dispatch.lstat().st_ino
        env = dict(os.environ, AGENT_SKILLS_DIR=str(agent_skills), AGY_PLUGINS_DIR=str(agy_plugins),
                   CODEX_SKILLS_DIR=str(worker_skills), CODEX_AGENTS_MD=str(self.sandbox / "AGENTS.md"),
                   BIN_TARGET=str(self.sandbox / "agent-dispatch"))
        subprocess.run([str(script)], env=env, check=True, capture_output=True)
        self.assertTrue((agent_skills / "dispatch/SKILL.md").is_file())
        self.assertFalse((source / "skills/dispatch").is_symlink())
        self.assertTrue(dispatch.is_symlink())
        self.assertEqual(dispatch.lstat().st_ino, dispatch_inode)
        self.assertEqual(relative.lstat().st_ino, inode)
        self.assertEqual((agy_plugins / "agent-workflow").resolve(), source / "agy/plugin")
        self.assertEqual((self.sandbox / "agent-dispatch").resolve(), source / "bin/agent-dispatch")
        self.assertFalse(list(source.rglob("*.bak.*")))

        # Both rosters cannot be installed into the same physical directory.
        env["CODEX_SKILLS_DIR"] = str(source / "skills")
        conflict = subprocess.run([str(script)], env=env, capture_output=True)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertTrue((agent_skills / "dispatch/SKILL.md").is_file())
