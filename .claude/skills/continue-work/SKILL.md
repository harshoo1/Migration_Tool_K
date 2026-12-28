---
name: continue-work
description: Pick up this project where the last developer stopped. Use when asked to continue, to do the next task, what is next, where the project stands, or at the start of work with no specific request.
---

# Continue the work

1. Read `docs/STATUS.md` and `docs/TASKS.md`. Run `git fetch` and look at `git log --oneline -10 origin/main` and `git branch -r`: a branch named after a task means someone is on it.
2. If the user named no task, propose the first free one in `docs/TASKS.md` in one or two sentences, then start on it unless they object.
3. Create the branch `task/<number>-<short-name>` from `origin/main` and push it straight away, so that others see the task is taken. Follow the skill `add-rule` if the task is a conversion rule.
4. When done, in the same branch:
   - remove the task from `docs/TASKS.md`, and add any new work you found, with what you know about it
   - update `docs/STATUS.md`: numbers, what is proven and what is not
   - write lasting lessons and decisions in `docs/DECISIONS.md`
5. Stopping halfway? Write what is done, what is left and what you learned under the task in `docs/TASKS.md`, commit and push.
6. Tell the user what was proven, how, and what was not checked.
