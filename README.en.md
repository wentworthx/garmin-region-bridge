[简体中文](README.md) | [English](README.en.md)

# Garmin Region Bridge (Unofficial)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Platform: macOS](https://img.shields.io/badge/Platform-macOS-lightgrey.svg)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Expo SDK 58](https://img.shields.io/badge/Expo_SDK-58-000020.svg)](https://expo.dev/)

Copy activities from your Garmin China (CN) account to your Garmin International (INTL)
account, then let Garmin INTL's own account-level Strava connection carry them into
Strava. The tool only handles the **CN → INTL FIT transfer**; it never calls the Strava
API.

> **In short:** An unofficial, macOS-first bridge that copies your own Garmin CN
> activities to Garmin INTL as original FIT files. Enable Garmin INTL's Strava
> connection if you want those activities in Strava. Not affiliated with Garmin or
> Strava. Use at your own risk.

> [!WARNING]
> This project uses unofficial Garmin endpoints. It may violate Garmin's Terms of
> Service and can lead to rate limits, restrictions, or account bans. Use it only with
> **your own accounts**, start with a dry run, keep request rates low, and accept the
> risk yourself.

## Why This Exists

Garmin CN and Garmin INTL are separate data silos. Many people record activities with
Garmin CN but connect Strava to Garmin INTL, so the activities never show up on Strava.
This project was built to close that gap:

1. Download the original FIT file for your own Garmin CN activity.
2. Upload that FIT file to your own Garmin INTL account.
3. Connect Strava on the Garmin INTL side and let its account-level sync carry the
   activity over.

The project does not bypass Garmin login, share accounts, proxy other people's data, or
write to Strava.

## Architecture

![Garmin Region Bridge architecture: Garmin CN / INTL, local bridge, REST API, Expo Go, and Strava](docs/images/architecture.svg)

- **Garmin CN / Garmin INTL**: two separate regional accounts. Login tokens stay on the
  local machine.
- **bridge CLI**: lists activities, downloads FIT files, deduplicates, uploads, verifies
  by reading back, and writes to SQLite.
- **Local SQLite**: `sync.sqlite3` stores sync state; `garmin.db` stores the local data
  layer.
- **Local REST API**: listens on `127.0.0.1` by default and uses Bearer authentication.
- **Expo Go**: optional client that reaches the API over the local network.
- **Strava**: not in the tool's direct data path; handled by Garmin INTL's account-level
  integration.

## Data Flow

![Data flow: login, fetch the CN list, download FIT, write SQLite, upload to INTL, App query / response, and Strava sync](docs/images/data-flow.svg)

## Features

- Separate CN and INTL logins; tokens are written with `0600` permissions and never
  committed to the repository.
- CN activity listing, field inspection, and single-activity FIT verification.
- Batch and incremental sync: SQLite deduplication, retries, pacing between activities,
  and JSON reports.
- Pre-upload deduplication by start time; post-upload read-back and comparison of
  distance, duration, heart rate, and other core fields.
- launchd background service: daily schedule, single-instance lock, pause/resume, and a
  status file.
- Local REST API and OpenAPI contract: activities, laps, records, daily metrics, sync
  status, and schedule management.
- Local data layer: `garmin.db` caches activities, laps, records, and daily health
  metrics.
- Analysis report, CSV export, and a Jupyter Notebook template.
- Backup and restore scripts (SQLite online backup; restore unpacks to staging by
  default).
- Expo Go client: Overview, Activities, Activity Detail, Sync, and Settings.
- Read-only health metric probing and a bidirectional sync design / `bidir-plan` dry run
  (disabled by default).

## Repository Layout

| Path | Contents |
|---|---|
| [bridge/](bridge/README.md) | Python CLI, REST API, launchd service, data layer, analysis scripts |
| [app/](app/README.md) | Expo (React Native) client |
| [docs/](docs/) | Backup/restore security notes, bidirectional sync design, migration notes |
| [docs/images/](docs/images/README.md) | Screenshot and redaction notes |
| [scripts/](scripts/) | `backup.sh` / `restore.sh` |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution guide |
| [SECURITY.md](SECURITY.md) | Security reporting process |
| [CHANGELOG.md](CHANGELOG.md) | Changelog |

## Screenshots

Screenshots come from the author's own test data. Activity names, locations, activity
IDs, account details, and tokens have been removed; aggregate values, average heart
rate, and heart-rate curves are retained.

<table cellspacing="0" cellpadding="8">
  <tr>
    <td align="center" valign="top" width="250">
      <a href="docs/images/overview.png"><img src="docs/images/overview.png" width="250" alt="Overview: weekly volume and strength training"></a><br>
      <sub>Overview · Weekly volume and strength training</sub>
    </td>
    <td align="center" valign="top" width="250">
      <a href="docs/images/activities.png"><img src="docs/images/activities.png" width="250" alt="Activities: strength training and average heart rate"></a><br>
      <sub>Activities · Strength training and average HR</sub>
    </td>
    <td align="center" valign="top" width="250">
      <a href="docs/images/activity-detail.png"><img src="docs/images/activity-detail.png" width="250" alt="Activity detail: duration, average heart rate, and heart-rate curve"></a><br>
      <sub>Activity Detail · HR curve and record points</sub>
    </td>
  </tr>
  <tr>
    <td align="center" valign="top" width="250">
      <a href="docs/images/sync.png"><img src="docs/images/sync.png" width="250" alt="Sync: date range, schedule, and success status"></a><br>
      <sub>Sync · Date range and schedule</sub>
    </td>
    <td align="center" valign="top" width="250">
      <a href="docs/images/settings.jpg"><img src="docs/images/settings.jpg" width="250" alt="Settings: Base URL redacted and token empty"></a><br>
      <sub>Settings · Base URL and token</sub>
    </td>
    <td align="center" valign="top" width="250"></td>
  </tr>
</table>

> Screenshots must not contain activity names, locations, activity IDs, GPS data,
> account details, tokens, or LAN IP addresses; health data is limited to approved
> aggregate values, average heart rate, and heart-rate curves.

## Quick Start

### Requirements

- macOS (the service scripts use launchd; the CLI itself is cross-platform).
- [uv](https://docs.astral.sh/uv/): required for the backend install.
- Python **3.12+**, with **3.13** recommended.
- Node.js **22.13+**: only needed for the Expo app.
- Your own Garmin CN and Garmin INTL accounts.
- For Strava: connect Strava inside your Garmin INTL account; this project does not
  handle Strava authorization.

### 1. Install the Backend

```bash
git clone <YOUR_FORK_URL> garmin-region-bridge
cd garmin-region-bridge/bridge
uv venv .venv --python 3.13
source .venv/bin/activate
uv pip install -r requirements.txt
python garmin_bridge.py doctor
```

### 2. Log In to Both Regions

```bash
python garmin_bridge.py login --region cn
python garmin_bridge.py login --region intl
```

Passwords and MFA codes are entered interactively in the terminal only; they do not
enter shell history or the repository.

### 3. Dry Run First, Then Sync

```bash
# Preview only; no upload
python garmin_bridge.py verify --days 30 --type running --dry-run \
  --report ./reports/dry-run.json

# Small real upload
python garmin_bridge.py sync --days 30 --full --type running --limit 3 \
  --delay 3 --report ./reports/sync-batch.json
```

Once that looks right, widen the window. Stop on 429/401 and do not retry in a tight
loop.

### 4. Optional: Background Service and API

```bash
# Still in bridge/
./service/install.sh

# Listens on 127.0.0.1 by default
./api/install.sh

# For phone access on the LAN, explicitly bind (trusted LAN only)
GARMIN_BRIDGE_API_HOST=0.0.0.0 ./api/install.sh
```

### 5. Optional: Expo Go App

```bash
cd ../app
npm install
npx expo start --lan
```

Scan the QR code with Expo Go on an iPhone or iPad. Allow Local Network access on the
first connection.

### 6. Optional: View in Strava

Connect Strava under Connected Apps in your Garmin INTL account and let Garmin INTL
perform the account-level sync. This tool does not upload to Strava or change Strava
privacy or deduplication settings.

## Security and Privacy

- Credentials are entered interactively on the local machine only; tokens live in
  `~/.garmin-bridge/`, with directory permissions `0700` and file permissions `0600`.
- The repository contains no tokens, `api-token`, FIT files, databases, logs, reports,
  or real activity data.
- The API listens on `127.0.0.1` by default; LAN access requires `--lan` or
  `GARMIN_BRIDGE_API_HOST`.
- CORS is off by default; only explicitly configured origins are allowed, and `*` is
  rejected.
- Reports redact `deviceId`, FIT serial numbers, and GPS positions, but still contain
  activity summaries; review them before sharing.
- Report security issues privately as described in [SECURITY.md](SECURITY.md); do not
  post sensitive data publicly.

## Limitations and Risks

- **Unofficial endpoints**: uses the same non-public endpoints as Garmin's web and
  mobile clients; fields and behavior can change at any time.
- **Terms of Service**: automated access may violate Garmin's Terms of Service (ToS).
- **Account risk**: high request rates, repeated logins, or bulk uploads may lead to
  throttling, restrictions, or account bans.
- **Own accounts only**: do not use it with someone else's account, shared accounts,
  commercial scraping, or bulk data collection.
- **No affiliation**: this project is not affiliated with, authorized by, or endorsed by
  Garmin Ltd. or Strava, Inc.
- **Trademarks**: Garmin is a trademark of Garmin Ltd.; Strava is a trademark of Strava,
  Inc.
- No guarantee of data integrity, field consistency, or service availability; start with
  a dry run and keep your own backups.
- Strava sync is handled by Garmin INTL's account-level integration; this project does
  not control its delay, deduplication, or privacy settings.

## Contributing

Issues and pull requests are welcome. Please read:

- [CONTRIBUTING.md](CONTRIBUTING.md)
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- [SECURITY.md](SECURITY.md)
- [CHANGELOG.md](CHANGELOG.md)

Before posting, remove tokens, real activity IDs and names, GPS data, heart-rate/HRV and
sleep values, device serial numbers, and other personal information.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

## At a Glance

**What it is.** An unofficial, macOS-first bridge that copies your own Garmin CN
activities to Garmin INTL as original FIT files. If you enable Garmin INTL's own Strava
connection, those activities can then reach Strava through Garmin's account-level
integration. This project never calls the Strava API.

**Quick start.** Install `uv`, Python 3.12+ (3.13 recommended), and Node 22.13+ for the
app. Run `cd bridge && uv venv .venv --python 3.13`, install `requirements.txt`, log in
to both regions, and start with a dry run before any upload. See
[bridge/README.md](bridge/README.md) and [app/README.md](app/README.md).

**Risk.** Uses unofficial Garmin endpoints. May violate Garmin's Terms of Service and can
result in account restrictions or bans. Use only with your own accounts and at your own
risk. Not affiliated with Garmin Ltd. or Strava, Inc. Garmin is a trademark of Garmin
Ltd.; Strava is a trademark of Strava, Inc.

**License.** MIT. See [LICENSE](LICENSE). Contributions are welcome under
[CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
