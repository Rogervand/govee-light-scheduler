# Govee Light Scheduler

A Home Assistant integration that lights Govee lights from a calendar. Each night it looks at your event calendar, picks the matching Govee snapshot, turns the lights on at the right time, and turns them off again. Nights with no event get a default snapshot.

## What it does

- Reads the list of snapshots saved for your device straight from the Govee API.
- Reads events from any Home Assistant calendar, such as a Google Calendar named **Light Control**.
- Matches events to rules you set up in Home Assistant. Each rule has:
  - **Event title contains**: text to look for in the event title, not case sensitive ("Lions" matches "Lions vs Packers").
  - **Snapshot**: chosen from a dropdown of your Govee snapshots.
  - **Days before / days after**: how long before and after the event to show it.
  - **Priority**: when several rules apply on one night, the lowest number wins. On a tie, the shorter display wins, so a one-day game beats a two-week holiday.
  - **On time / off time** (optional): overrides the defaults for that rule.
- Uses a default snapshot and default on/off times on other nights.

Times can be `HH:MM` (24-hour), `sunset`, `sunrise`, or an offset in minutes such as `sunset-15` or `sunrise+30`. An off time earlier than the on time means the next morning, so `01:00` turns the lights off after midnight.

## Requirements

- A Govee API key. In the Govee Home app: Profile → Settings → Apply for API Key.
- At least one snapshot saved for the device in the Govee app.
- A calendar entity in Home Assistant. For Google Calendar, set up Home Assistant's built-in **Google Calendar** integration first; the Light Control calendar then appears as `calendar.light_control`.

## Install with HACS

1. HACS → ⋮ → **Custom repositories** → add this repository's URL, category **Integration**.
2. Install **Govee Light Scheduler** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → Govee Light Scheduler.
4. Enter the API key, choose the lights, then choose the calendar, default snapshot and default times.

## Set up rules

Settings → Devices & services → Govee Light Scheduler → **Configure**:

- **Defaults**: calendar, default snapshot, default on and off times.
- **Add / Edit / Delete event rules**.

Rules are stored by snapshot name. If you rename or delete a snapshot in the Govee app, the rule falls back to the default snapshot and the *Tonight's event* sensor shows a warning in its `last_error` attribute. Press **Refresh snapshots and calendar** after changing snapshots in the Govee app.

## Entities

| Entity | What it shows or does |
|---|---|
| Tonight's event | The calendar event in control tonight, or `Default`. Attributes show the rule, priority, last action and last error. |
| Tonight's snapshot | The snapshot that will be used. |
| Lights on / Lights off | When the lights switch on and off tonight. |
| Rules | Number of rules. The `rules` attribute lists every rule (sorted by priority) and whether its snapshot still exists in Govee; other attributes show the calendar and defaults. |
| Automatic schedule | Turn off to stop the scheduled on/off actions. The buttons still work. |
| Apply tonight's snapshot | Turns the lights on now with tonight's snapshot. |
| Turn lights off | Turns the lights off now. |
| Refresh snapshots and calendar | Re-reads snapshots from Govee and re-plans tonight. |

## Show all rules on a dashboard

Add a Markdown card:

```yaml
type: markdown
title: Light rules
content: >
  | Event | Snapshot | Before | After | Priority | On | Off |
  |---|---|---|---|---|---|---|
  {% for r in state_attr('sensor.eave_lights_rules', 'rules') -%}
  | {{ r.match }} | {{ r.snapshot }}{{ ' ⚠️' if r.snapshot_in_govee == false }} | {{ r.days_before }} | {{ r.days_after }} | {{ r.priority }} | {{ r.on_time or 'default' }} | {{ r.off_time or 'default' }} |
  {% endfor %}

  Default: {{ state_attr('sensor.eave_lights_rules', 'default_snapshot') }},
  {{ state_attr('sensor.eave_lights_rules', 'default_on_time') }} to
  {{ state_attr('sensor.eave_lights_rules', 'default_off_time') }}
```

Replace `sensor.eave_lights_rules` if your device has a different name. ⚠️ marks a snapshot that no longer exists in Govee.

## How the schedule runs

- Every day at noon, and whenever the settings change, it plans tonight and sets the on and off timers.
- At the on time it reads the calendar again, so an event added during the afternoon still counts.
- It doesn't re-apply the snapshot between the on and off times. If someone changes the lights in the Govee app, they stay that way until the off time. A settings change mid-evening takes effect the next night, or right away if you press **Apply tonight's snapshot**.
- If Home Assistant restarts between the on and off times, the lights are left as they are and still switch off at the off time.

## Development

```
pip install -r requirements_test.txt
pytest
```
