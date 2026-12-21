# One prompt for several quires

Configure each journal independently. A single refresh builds a snapshot of local counts for use in a shell prompt.

## Configure a journal

Give each journal a short label in `quire.toml` at its root. To start with local counts only, run the following from `~/src/quire` for an existing journal.

```bash
./prompt/install ~/garden gdn
```

The installer creates only [the configuration](quire.toml.example) and refuses to replace an existing file. Ignore `.cache/` in the journal's Git settings. All prompt code stays in Quire.

## Refresh counts

Run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden` to update `.cache/quire/counts`. Inspect the [cache fields](../docs/ARCHITECTURE.md#prompt-cache) with `cat ~/garden/.cache/quire/counts`.

## Settings

Each section of `quire.toml` defines one badge. Labels start with a lowercase letter and can contain lowercase letters and digits. The default `path = "."` reads the journal containing the file. For multiple badges, use a different `path` in each section. Relative paths use the configuration directory. You can also use `~/` or an absolute path. Keep credentials out of this file.

The worker records the requested visibility (`always`, `local` or `attention`) in the cache and skips entries set to `off`.

Run `~/.venv/default/bin/python -B prompt/test_prompt.py` from `~/src/quire` for offline checks.
