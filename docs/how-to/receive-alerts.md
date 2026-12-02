# Receive alerts

Nozzler sends a webhook when the printer needs attention. Set the URL and format in `.env`, then pick the recipe for your receiver below.

```
WEBHOOK_URL=https://...
WEBHOOK_FORMAT=generic      # generic, discord or ntfy
```

By default you get alerts for problems only. To also hear about successful prints or low ink:

```
NOTIFY_SUCCESS=true
NOTIFY_WARNINGS=true
```

The full list of events and payload fields is in the [webhooks reference](../reference/webhooks.md).

## Home Assistant

1. Create an automation with a **Webhook** trigger. Pick a webhook ID, for example `nozzler`, and allow `POST`. Leave "Only accessible from the local network" on, since Nozzler runs on your LAN.
2. Point Nozzler at it:

   ```
   WEBHOOK_URL=http://homeassistant.local:8123/api/webhook/nozzler
   WEBHOOK_FORMAT=generic
   ```

3. Use the payload in the automation through `trigger.json`. For example, a notification action:

   ```yaml
   triggers:
     - trigger: webhook
       webhook_id: nozzler
       allowed_methods: [POST]
       local_only: true
   actions:
     - action: notify.mobile_app_your_phone
       data:
         title: "Printer: {{ trigger.json.event | replace('_', ' ') }}"
         message: "{{ trigger.json.message }}"
   ```

   To act only on paper-outs, add a condition: `{{ trigger.json.event == 'paper_out' }}`.

## Node-RED

Use built-in nodes only:

1. **http in** node: method `POST`, URL `/nozzler`.
2. **http response** node wired to it, so Nozzler gets a quick `200`.
3. **switch** node on `msg.payload.event`, with one output per event you care about (`paper_out`, `printer_error`, `printer_unreachable`, `print_failed`).
4. Wire each output to whatever should happen: a Home Assistant **action** node (notify, turn on a light), an email node, and so on. `msg.payload.message` holds a ready-made sentence for the notification body.

Point Nozzler at the flow:

```
WEBHOOK_URL=http://nodered.local:1880/nozzler
WEBHOOK_FORMAT=generic
```

## Discord

1. In the channel's settings, open **Integrations** > **Webhooks** > **New Webhook** and copy its URL.
2. Configure Nozzler:

   ```
   WEBHOOK_URL=https://discord.com/api/webhooks/...
   WEBHOOK_FORMAT=discord
   ```

Messages arrive as an embed from "Nozzler", colored red for problems, yellow for warnings and green for success, with the printer model, state, reasons and ink levels.

## ntfy

```
WEBHOOK_URL=https://ntfy.sh/your-private-topic
WEBHOOK_FORMAT=ntfy
```

Use a hard-to-guess topic name on the public ntfy.sh server, or your own ntfy server. Problems arrive at high priority, so they can break through Do Not Disturb if you allow that in the ntfy app.

## Test your setup

Trigger a real alert with no printer at that address, without touching your settings file:

```bash
docker compose exec nozzler python /app/nozzler.py 192.0.2.1 --timeout 3
```

`192.0.2.1` is a reserved address that never answers, so this sends a `printer_unreachable` alert through your configured webhook. For a paper-out alert, take the paper out and run a print, as in the [tutorial](../tutorials/getting-started.md#6-set-up-alerts-and-test-one-for-real).
