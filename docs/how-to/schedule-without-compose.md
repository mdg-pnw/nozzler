# Schedule without Docker Compose

Docker Compose with `CRON_SCHEDULE` is the simplest setup (see the [tutorial](../tutorials/getting-started.md)). Use one of these instead if you would rather let the host's cron do the scheduling.

## Option A: host cron with plain Python

Install the one dependency and put the script somewhere permanent:

```bash
sudo mkdir -p /opt/nozzler && sudo cp nozzler.py /opt/nozzler/
pip install Pillow
```

Add a crontab line (`crontab -e`):

```cron
# Mon and Thu at 10:17
17 10 * * 1,4  /usr/bin/python3 /opt/nozzler/nozzler.py 192.168.1.50 --tls --webhook-url https://ha.local/api/webhook/printer >> /var/log/nozzler.log 2>&1
```

Cron runs commands with an almost empty environment and does not read `.env` files. Either pass every setting as an option, as above, or load the file at the start of the line:

```cron
17 10 * * 1,4  set -a; . /opt/nozzler/.env; set +a; /usr/bin/python3 /opt/nozzler/nozzler.py >> /var/log/nozzler.log 2>&1
```

Cron schedules use the host's time zone.

## Option B: host cron with a one-shot container

Build the image once:

```bash
docker build -t nozzler .
```

Then have cron start a container that prints once and exits:

```cron
17 10 * * 1,4  docker run --rm --env-file /opt/nozzler/.env -e CRON_SCHEDULE= nozzler >> /var/log/nozzler.log 2>&1
```

`-e CRON_SCHEDULE=` keeps the container in run-once mode even if the shared `.env` sets a schedule. Without it, the container would start its own scheduler and never exit.

## Using the exit code

Both options exit with Nozzler's [exit codes](../reference/configuration.md#exit-codes): 0 for success, 2 when the printer needs attention, 3 when it is unreachable, 4 when the job failed. Cron mails output to the user if mail is set up. A wrapper script can also act on the code, for example:

```bash
#!/bin/sh
/usr/bin/python3 /opt/nozzler/nozzler.py "$@"
rc=$?
[ "$rc" -eq 3 ] && logger -t nozzler "printer unreachable"
exit "$rc"
```
