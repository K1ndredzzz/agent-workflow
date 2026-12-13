---
name: sharpen
description: Rewrite a task with the sources, methods, and evidence an expert would use.
disable-model-invocation: true
---

# Sharpen

Keep the user's goal, constraints, and deliverable. Use these four questions to deepen the task.

1. What step would a top practitioner take that the user has yet to ask for?
2. What is the rawest available source material? Look for original data, the implementation, a spec, or firsthand observations.
3. Which concrete methods and tools fit this task, and where should they be applied?
4. What independent external proof would check the result? State what a reference implementation, published benchmark, or outside measurement would validate.

Return a rewritten prompt that incorporates the strongest additions. Direct the agent to prototype choices that an experiment can settle and recommend an option based on the observed results. Leave choices about taste, priorities, or product trade-offs to the user.
