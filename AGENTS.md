# Developing Quire

Quire keeps related projects in a Git journal. Keep shared tools here and
let each journal own its notes, history and local instructions.

Read [README.md](README.md) for the project goals. Follow [TODO.md](TODO.md)
for ready and blocked work. When an item lands, remove it and include its ID
in the commit message.

## Working agreements

- Keep journal files readable with ordinary shell tools. Use Bash and the
  Python 3.14 standard library for the shared toolkit.
- Make each change independently usable. Include its tests and documentation
  in the same commit and inspect the diff before committing.
- Test with disposable journals. Keep personal notes and credentials out of
  examples and tests.
- Use the configured Git identity and leave publishing to the user.

## Keeping this current

When you learn something that cost you more than a few minutes to work out — a
workaround, a platform quirk, an assumption that turned out wrong — write it into
this file before you finish, under the heading it belongs to. The next session
starts where you stopped, not where you started.
