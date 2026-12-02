# Run a print on demand

Use this when Nozzler is already running under Docker Compose and you want a print, a status check, or a preview right now, without waiting for the schedule.

## Print now

```bash
docker compose exec nozzler python /app/nozzler.py
```

This runs one print inside the running container, exactly like a scheduled run, using the settings from your `.env`.

## Variations

Add options to override `.env` for that one run. Any option in the [configuration reference](../reference/configuration.md) works.

```bash
# Check the printer and build the page; no print, no webhook
docker compose exec nozzler python /app/nozzler.py --dry-run -v

# Paper, ink and error check only
docker compose exec nozzler python /app/nozzler.py --status-only

# Try the photo page once (needs UNSPLASH_ACCESS_KEY)
docker compose exec nozzler python /app/nozzler.py --pattern photo

# Heavier pattern, e.g. after you spot gaps in the nozzle grid
docker compose exec nozzler python /app/nozzler.py --pattern full
```

## Preview the page without printing

Save the generated page inside the container, then copy it out:

```bash
docker compose exec nozzler python /app/nozzler.py --dry-run --save-pattern /tmp/preview.jpg
docker compose cp nozzler:/tmp/preview.jpg .
```

The file type follows the format Nozzler picks for your printer (usually JPEG). Add `--format image/jpeg` if you want a JPEG regardless.

## Where the output goes

The output of an `exec` run appears in your terminal. It does not show up in `docker compose logs`, which only shows the scheduler's own runs.

## Make it shorter with an alias

```bash
alias nozzle='docker compose -f ~/nozzler/docker-compose.yml exec nozzler python /app/nozzler.py'
```

Change the path to wherever your `docker-compose.yml` lives. Then, from any directory:

```bash
nozzle --dry-run
```

## Why not restart the container or use `docker compose run`?

- **Restarting** only prints if `RUN_ON_START=true`, and it also resets the scheduler.
- **`docker compose run --rm nozzler`** starts a second container. Its scheduler sees `CRON_SCHEDULE` and starts its own loop instead of printing once. It works if you add `-e CRON_SCHEDULE=`, which is why the [tutorial](../tutorials/getting-started.md) uses it before the main container is up.
