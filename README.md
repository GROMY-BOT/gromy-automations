# Home Automation System

A self-hosted household assistant for macOS. People message it over iMessage, it answers from data gathered by scheduled collectors, and everything is managed from a web console.

> **Shared for reference.** This is an anonymised snapshot, and it does **not run as published**. Configuration, credentials, data and several modules are left out. All names, places and addresses are placeholders.

## Features

- **Messaging bot:** commands and plain-English questions over iMessage.
- **Layered understanding:** keyword and fuzzy matching first, with Google Gemini only for what they cannot resolve.
- **Web console:** contacts and permissions, events, files, messaging, NAS, downloads, credentials, usage and system controls.
- **Family events:** manual, spreadsheet and AI-assisted entry, reminders, attachments and Outlook calendar sync.
- **Family files:** a document library with access rules and retrieval by message.
- **Home and network:** Meraki Wi-Fi control, eWeLink devices, NAS monitoring and fan schedules, Plex and put.io.
- **Sport:** Formula 1 schedules, results and live snapshots, plus broadcast subscriptions.
- **Operations:** health checks, alerts, a morning report, log aggregation, backups and token allowances.

## How it works

```mermaid
flowchart LR
    U[iMessage] --> B[Bot] --> O[Orchestrator]
    O -->|known command| H[Command handlers]
    O -->|free text| G[Gemini]
    C[Collectors] --> S[(State files)]
    S --> H
    S --> G
    H --> R[Reply]
    G --> R
    W[Watchdog] -.checks.-> S
```

A message passes through up to four levels:

| Level | What happens |
|---|---|
| L1 | Keyword match to a command |
| L2 | Fuzzy and natural-language matching |
| L3 | Gemini extracts the intent, without receiving household data |
| L4 | Gemini answers using a data package limited to what the sender may see |

## Design choices

- **Collectors and the bot are decoupled.** Collectors write state files, and readers check their age before trusting them.
- **Health means fresh, valid data,** not merely that a script ran.
- **Access is per contact,** including which data sources the AI may use and how far up the levels a message may go.
- **Secrets are held in one place,** a local credentials file that is not part of this repository.

## Layout

| Folder | Contents |
|---|---|
| `orchestrator/` | Message routing and intent matching |
| `commands/` | Command handlers |
| `collectors/` | Network, smart home, media, NAS and sport data |
| `delivery/` | iMessage, queue, reminders, calendar and email |
| `messages/` | Broadcast and alert builders |
| `shared/` | Common libraries, AI clients and stores |
| `watchdog/` | Health checks, backups and reports |
| `webadmin2/` | Web console (FastAPI) |
| `online-agent/` | Status sync to Cloudflare |

## Built with

Python and FastAPI, SQLite, macOS `launchd` and Messages, a small Swift OCR helper, Google Gemini, Microsoft Graph, and Cloudflare.

## Not included

School, personal and work calendar, fixtures, train, timetable, holiday and some reminder modules, along with all configuration, state and images. Some remaining code imports or refers to them.

The meeting transcriber and telemetry server are published separately.

## Licence

MIT. See [LICENSE](LICENSE).
