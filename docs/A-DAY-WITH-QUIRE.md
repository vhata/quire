# A day with Quire

It's spring. You're getting the garden ready and want to remember where you left off yesterday. This walkthrough uses the [garden journal created by hand](../README.md#by-hand) and its [Bash command](../README.md#open-a-journal).

## Find your next action

```console
$ garden pick 1
1. [planting] Measure the beds
```

`planting` tells you which project owns the action. Open the journal in your usual editor and you'll find these files.

```text
garden/
├── NOW.md                  Focus and up to five priorities across projects
├── inbox.md                Thoughts waiting to be sorted
└── projects/
    └── planting/
        ├── README.md       Goal and current state
        ├── TODO.md         Actions, things you're waiting on and things to watch
        └── notes.md        Decisions, reasons and useful details
```

Use `garden now` when you want your chosen priorities. Use `garden pick` when you want ideas. It samples any line starting with `- [ ] ` in project TODOs, including actions under `## Later`.

## Capture an interruption

On your way to measure the beds, you remember something else. Run this from whatever directory you're in.

```console
$ garden dump 'Check the seed trays'
Committed inbox.md locally (1 waiting for triage)
```

Quire adds `- Check the seed trays` under today's date in `~/garden/inbox.md` and commits that file. Keep sensitive details out of captures. The text also appears in Git history.

`garden todo` still shows only “Measure the beds”. You can decide later whether the new thought is a task, a note or something to discard.

## Sort the inbox

You decide the trays need attention today. If you've [set up an agent](../README.md#work-with-an-agent), run `garden triage` and agree on where the item belongs. The agent is instructed to commit the approved changes together.

To do it by hand, remove the bullet from `inbox.md` and add it as an unchecked action under `## Now` in `projects/planting/TODO.md`. Check the result.

```console
$ garden todo planting

=== planting ===

## Now

- [ ] Measure the beds
- [ ] Check the seed trays
```

Make it a priority by adding `2. Check the seed trays` under `## Up next` in `NOW.md`. This shortlist is maintained separately, so you can choose a few actions from several projects.

Save the three edits together. These commands assume only the walkthrough edits are present in the named files.

```bash
git -C ~/garden diff -- inbox.md projects/planting/TODO.md NOW.md
git -C ~/garden commit --only -m 'Planting: Plan a seed tray check' -- inbox.md projects/planting/TODO.md NOW.md
```

## Finish the task

After checking the trays, remove the action from both `TODO.md` and `NOW.md`. Update the planting README with the current state. If you decided to move the trays to a sunnier spot, record why in `notes.md`. Review and commit the changes together.

```bash
git -C ~/garden diff -- NOW.md projects/planting/{README,TODO,notes}.md
git -C ~/garden commit --only -m 'Planting: Finish the seed tray check' -- NOW.md projects/planting/{README,TODO,notes}.md
```

Tomorrow, `garden now` will still point you to the beds. When you have several projects, you can ask an agent to [refresh your priorities](../README.md#work-with-an-agent) with `garden morning`. Inbox sorting stays separate.

See the [journal conventions](../JOURNAL.md) for how to track requests, date facts and archive finished projects.
