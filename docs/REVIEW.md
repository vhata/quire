# Reviewing changes

Every change to Quire's code gets a review from someone who did not write
it before its pull request is marked ready. The author's own checks and a
green [check gate](CHECK-GATE.md) do not replace this. The review is
recorded on the pull request so it can be read later.

## What needs a review

- **Code:** anything under `bin/`, `prompt/`, `journal-hooks/`, `.githooks/`,
  `tools/` and `.github/`, plus `shell.sh`, `setup`, `check` and the tests.
  `prompt/README.md` is the one exception; it is documentation.
  [JOURNAL.md](../JOURNAL.md) and `new-quire/` count as code too, because
  agents carry out their instructions. These get the full review below.
- **A coordinator's own work:** code the coordinator wrote, and any commit it
  added or amended on another author's branch.
- **Documentation and notes about how the project is run:** none, and no pull
  request. A commit that changes only these files may go straight to `main`:
  [AGENTS.md](../AGENTS.md), `README.md`, `prompt/README.md`, anything under
  `docs/` and [TODO.md](../TODO.md). Run `./check` first, because GitHub runs
  it on pull requests only. It does not check links or commands in the
  guides, so check those by hand, and check each claim against the code.
  When authors work in parallel the coordinator pushes it.
- **Documentation changed with code:** reviewed with that code, in its pull
  request. An entry whose work is being done leaves `TODO.md` in the change
  that does the work, not in a commit of its own.
- **Anything not named above** counts as code.

## The order of work

1. The author works on one branch in its own worktree, runs `./check` and
   opens a draft pull request. When authors work in parallel they report to
   the coordinator, who opens it. The description follows
   [the template](../.github/pull_request_template.md): why, what changed,
   validation. It becomes the commit message when the pull request is
   squashed, so rewrite it whole when the change is revised.
2. A reviewer who did not write the change follows the brief below. One
   reviewer may cover several unrelated pull requests.
3. The author fixes confirmed findings on the same branch. The reviewer, or a
   fresh one, checks each fix against the original failure.
4. The coordinator, or the author when working alone, posts the reviewer's
   verdict and findings as a comment on the pull request, unchanged, and adds
   what was done about each finding.
5. The pull request is marked ready. It goes back to draft if the diff the
   review covered changes.

Merging stays with the maintainer. A review by an agent never authorises a
merge.

A reviewer who starts fixing code has become an author of that part, and
that part needs a different reviewer. If no reviewer is available, say so in
a comment and leave the pull request as a draft.

## Reviewer brief

Give the reviewer the branch, the commit range and the description. Do not
give it your own conclusions about whether the change is correct.

```markdown
Review branch <branch> (commits <base>..<head>) against this description:
<description>

You did not write this change. Read the full diff and enough surrounding
code to judge it. Read the contracts and invariants in docs/ARCHITECTURE.md
that the change touches.

Verify the description's claims yourself:
- Reproduce the behaviour the change says it fixes, on the base commit, in a
  disposable journal.
- Run `./check` on the head commit and read the output. "Before committing"
  in AGENTS.md has the macOS setting, and docs/CHECK-GATE.md says how a
  worktree finds the check tools.
- For each new test, break the code it covers and confirm the test fails.
  Do that in a scratch copy or a throwaway worktree.
- Where the change says behaviour is unchanged, check that on an input the
  author did not use.

Look for correctness bugs, missing error handling, changes beyond the TODO
entries named in the title, behaviour changes the description and guides do
not mention, and tests that would pass with the bug present.

Do not change the branch, push or comment on the pull request. Report a verdict
(approve, approve with nits, changes needed), each finding with its
location, a failure scenario and evidence, the claims you verified and how,
and anything you could not check.
```

Match the depth to the risk. Changes to the secret checks, the capture path
or anything that runs code from a journal deserve a reviewer who tries to
get past them. Use synthetic tokens built at run time, as the tests do.

## Recording the review

Post one comment on the pull request when the review and any fixes are
done. Keep it out of the description.

```markdown
## Review

Reviewed by <agent or person> at <commit>: <verdict>.

Verified: <claims rechecked and how>.

Findings: <count>. <Each one: fixed in <commit>, or the reason it stands>.

Not checked: <gaps, such as Linux or a live tracker>.
```

Write the comment from the review itself. If a later commit changes
reviewed code, add a new comment for the new commit instead of editing the
old one.

## Working in parallel

- Give each author one branch and one worktree, and decide which files each
  one owns before they start. Two authors editing the same script produce
  conflicts that the second one to merge has to resolve.
- The coordinator pushes branches and opens pull requests. Authors commit
  locally and report what they changed.
- Authors working at the same time do not pick ids for new `TODO.md`
  entries. They describe the entry in their report, or write it with the
  placeholder id `Q?`, and the coordinator numbers it before the branch is
  pushed. Otherwise two branches choose the same next id.
- Branches that are open at the same time conflict once the first one is
  squash-merged, whenever both touch neighbouring lines. Changes that
  remove adjacent `TODO.md` entries or add to the same paragraph of a guide
  do. Each branch that conflicts then needs `main` merged in, the conflicts
  resolved, a fresh `./check` and a new CI run, one branch at a time. Plan
  for that when splitting work, and keep each change's edits to shared
  files small.
- Stacked pull requests cost more again: squash-merging the parent makes
  the child conflict in the same way. Retarget the child to `main`
  (`gh pr edit <n> --base main`) before the parent's branch is deleted.
  Deleting a branch that an open pull request is based on can close that
  pull request, and it cannot be reopened while its base is gone. Prefer
  independent branches unless the changes truly depend on each other.
- Keep worktrees that live inside the checkout under `.claude/worktrees/`
  at its root. Git ignores that directory and the main checkout's `./check`
  skips it, so one author's unfinished files cannot fail another's gate. A
  worktree anywhere else inside the checkout is scanned as part of it. Run
  `./check` inside each worktree to check its own files.
- Remove a branch's worktree once its pull request has merged.

## Auditing the codebase

An audit looks for defects across the code instead of reviewing one change.

- Reproduce each finding in a disposable journal before recording it. Say so
  in the entry when a finding is reasoned from the code only.
- Record findings as entries under **Bugs and security** in `TODO.md`, most
  severe first. Name the date and the commit that was audited in that
  section's description, so a later audit can start from what changed since.
- Findings are a list of known defects, not a licence to fix them in passing.
  Each fix is its own reviewed change that names the entry it resolves.
