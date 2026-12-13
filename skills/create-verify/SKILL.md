---
name: create-verify
description: Build a project-local skill for verifying an app through real user journeys.
disable-model-invocation: true
---

# Create Verify

Interview the codebase first. Read its entry points, run instructions, fixtures, and existing verification tools to answer these questions. Ask the user about gaps that affect the workflow.

- **Surface** Which browser, desktop, CLI, or API interface do users interact with, and which journeys matter most?
- **Launch** What command starts the app, what does it need, and how can you tell it is ready?
- **Drive** What available tools can perform the same actions a user takes?
- **Observe** What visible results establish success or failure, and how can they be captured?
- **Isolate** What ports, accounts, fixtures, and data paths keep runs separate from shared or production resources?

Write `.agents/skills/verify-<app>/SKILL.md` with `name` and `description` frontmatter and instructions that work in Antigravity and Codex. Add `features/README.md` to index the top 3–5 user-facing journeys in separate Markdown files under `features/`. Give each journey its prerequisites, user actions, and expected observable result. Put the shared procedure in `SKILL.md` and have each journey use it.

- **Launch** Start an isolated instance using the repo's normal entry point. Record the instance address or path and the identifiers needed to clean up resources created by this run.
- **Doctor** Check required tools and fixtures, confirm the selected driver can reach the intended instance, and report missing prerequisites or failed readiness checks.
- **Drive** Follow a selected journey through the actual user interface and compare what happens with the expected result.
- **Empirical Evidence** Filter sensitive values from stdout and stderr before writing command output to any file or log. Mask sensitive fields before capturing screenshots or recording traces. Save the resulting evidence with the journey result outside paths scheduled for removal.
- **Cleanup** On success or failure, tear down only the instances and resources created by the run. Verify the proof artifacts still exist and give their paths.

Before handing off, follow the generated skill end to end on an isolated instance with a representative journey. Confirm the expected result, cleanup, and the evidence's availability after cleanup. Fix gaps and rerun until the workflow is proven, or report the concrete blocker and the evidence collected.
