---
name: handoff
description: Save a concise, redacted conversation handoff for a fresh session or a switch between Antigravity and Codex.
disable-model-invocation: true
---

# Handoff

Summarize the current conversation so a fresh agent can pick up the work. Treat any arguments as the next session's focus. Include the goal, relevant worktree and branch, decisions and their rationale, current progress, open questions, and the next action. Reference existing specs, Linear issues, ADRs, commits, diffs, and PRs by path, ID, or URL in place of copying their contents.

Start with the date and time in UTC. Tell the next agent that the claims reflect the state at that time and that they must check live branches, PRs, and issues before acting. Mark any uncertainty that was already present at write time.

Include a `Suggested Skills` section naming the available skills that fit the next actions and why. Use the destination host's invocation style when known, such as `/skill-name` in Antigravity or `$skill-name` in Codex. For a fresh session on an unspecified host, give the skill names.

Redact secrets and sensitive personal details from the draft, including credentials in links and commands, before saving it. Use the first usable directory from `$TMPDIR` and `/tmp` whose resolved path is outside the workspace. Write a new, private Markdown file with the timestamp in its name and report its path. If neither directory qualifies, report the blocker.
