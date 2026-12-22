# Taylis

[日本語](README.ja.md)

Taylis is a self-hosted workspace for university research labs: one server the lab runs itself, and native clients
for Windows, macOS, iOS and Android plus a browser client. Alongside channels, threads and direct messages it has the
tools a lab uses every day: who is in the lab now, weekly reports and who has handed them in, students' work logs,
announcements that ask for acknowledgement, deadlines, tasks and calendars, a drive for the lab's files and photos,
and equipment lending.

**Documentation: <https://kanotown.github.io/taylis/>** (user guide, admin guide, self-hosting; mostly in Japanese,
with an English top page and self-hosting quick start). Its source is in [website/](website/).

(Formerly "ChikuwaChat"; internal identifiers such as bundle IDs, package names and the `chikuwachat://` URL scheme
keep the old name.)

> **No support guarantee.** Taylis is developed for the author's own use and published as-is. Issues and pull
> requests are welcome, but there is no promise of support, fixes, or a roadmap. See [CONTRIBUTING.md](CONTRIBUTING.md).

<p>
  <img src="docs/images/chat.png" alt="Taylis desktop app: a channel with a thread open, reactions and unread channels in the sidebar (demo data)" width="75%">
  <img src="docs/images/iphone-chat.png" alt="A channel on iPhone (demo data)" width="21.5%">
</p>

## Features

For research labs:

<p>
  <img src="docs/images/desktop.png" alt="Taylis desktop app: the attendance board, who is in the lab, on campus, off campus or gone home (demo data)" width="75%">
  <img src="docs/images/lab/widgets.jpg" alt="Taylis widgets on an iPhone Home Screen: today's events and deadlines, unread messages, attendance (demo data)" width="21.5%">
</p>

- Attendance board: in the lab, on campus, off campus or gone home with one tap; who is in the lab at a glance, also
  from a Home Screen widget; counts per room for labs on several campuses
- Weekly reports: a thread every week that shows who has handed in their report before the deadline
- Times: each student's work log channel, all in one feed, followed by their supervisor; join every times you are not in with one button
- Acknowledgement requests: important announcements with a confirm button, and who has not read them yet
- Deadlines with countdowns, tasks, and a calendar with recurring events and iCal; a new channel event is announced
  in the channel
- Bookings by the hour and a queue for shared equipment and software seats
- Equipment lending: members borrow and return the lab's laptops, cameras and books themselves, with due-date
  reminders, a teacher's permission check, CSV import / export and printable QR labels
- A roster with years and supervisors (mentions such as `@m1`)
- Home Screen widgets (iOS and Android) for attendance, unread messages and today's events and deadlines

| Attendance board | Weekly reports | Times (work logs) | Acknowledgements |
| :---: | :---: | :---: | :---: |
| <img src="docs/images/lab/attendance.jpg" alt="Attendance board: who is in the lab, on campus, off campus or gone home (demo data)" width="160"> | <img src="docs/images/lab/weekly-report.jpg" alt="A weekly-report thread with the submission count and deadline (demo data)" width="160"> | <img src="docs/images/lab/times.jpg" alt="The Times feed: students' work logs in one list (demo data)" width="160"> | <img src="docs/images/lab/acknowledge.jpg" alt="Announcements with an acknowledge button and the count of members who confirmed (demo data)" width="160"> |

Chat and workspace (pictured at the top):

- Public and private channels, direct messages and group DMs (on the desktop and the web, a list of recent DMs with search beside the icon rail)
- On the desktop and the web, each person places every page in the icon rail, the sidebar or under “More”;
  administrators set the workspace's default places. A page's link (right-click → Copy link) opens it from a
  message, in the phone apps too, and the channel list folds to the rail on any screen
- A one-line notice in the channel when someone joins or is added; new accounts join the default channels, so
  everyone sees who arrived
- Administrators can merge channels into one: their members, guests too, move over, and the merged channels are
  archived with their history
- Threads, reactions, mentions, editing and deletion, unread state synchronised across devices
- Reliable delivery: server-side ordering, idempotent sends, catch-up after reconnects (WebSocket + REST,
  [docs/SYNC_PROTOCOL.md](docs/SYNC_PROTOCOL.md))
- Push notifications through APNs (iOS) and FCM (Android), sent from a transactional outbox; servers without
  their own keys can send a fixed-text push to the official apps through an open relay (trial)
- Japanese and English full-text search (PostgreSQL + PGroonga), a search tab on phones, people search for new DMs
- File attachments in S3-compatible object storage (versitygw by default); videos (and, on desktop, audio) play in
  place, animated GIFs play on phones too
- Drive: lab, channel and personal drives with resumable uploads of large files, versions, share links for people
  outside the lab and search inside PDF and Office files
- Files posted in a channel are kept in its drive automatically; files over the attachment limit go there and are
  posted as a link
- Photo albums on drive folders: a grid by date taken, slideshows, HEIC support, and share links that give out only
  reduced-size photos (no location) by default
- Canvas documents, a wiki, workflows, custom emoji and stickers
- Optional sign-in with Google (the organisation's accounts, and invited people's personal accounts for alumni) and
  Sign in with Apple on iPhone / iPad
- Invitations, recovery links and guest accounts; guests can themselves join the channels an administrator opens to
  guests, and an administrator can merge an account that joined with an invite into the person's old (imported)
  account
- Several workspaces (servers) in one client, each with its own theme colour (six palettes, and a black dark mode on
  phones)
- Importers for Mattermost and Slack exports, and a scheduled sync from Notion (daily or hourly)
- Recording and transcription on iPhone / iPad: meetings are transcribed on the device (the audio never leaves it)
  and posted to the conversation
- Optional AI bot: answers mentions, private summaries, questions over past messages, meeting minutes from a
  transcript
- AI jobs: anyone asks a bot in their own words, once or daily / weekly / monthly; the answer arrives in their DM with the bot or in a channel, and a job may also make tasks, events and reminders
- AI scheduled tasks such as a weekly digest of new papers, which channel members can set up too; the papers can also go into a Docs database (or only there, without posting), classified with its own options, and on desktop and web the rail's "Related work" gathers those databases and their tasks
  ([docs/AI.md](docs/AI.md))
- A gate for members' own websites on another server (such as Hugo weekly reports): only people with a Taylis account can read them, and each owner opens their site to everyone with one switch, or sends a share link to one person without an account ([docs/SITE_GATE.md](docs/SITE_GATE.md))
- Backup and restore scripts, automatic deployment from a release tag

Every feature is described on the documentation site: [Features](https://kanotown.github.io/taylis/features/)
(in Japanese).

## Architecture

A modular monolith: **FastAPI** (Python) + **PostgreSQL** with **PGroonga** + **versitygw** (S3-compatible object
storage), deployed with Docker Compose behind Caddy (or an existing reverse proxy). No Redis, Kafka or Kubernetes;
the real-time event bus is an interface so it can be replaced if the server ever needs to scale out.
Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```
server/         FastAPI server (modular monolith)
apps/desktop/   Desktop client (Tauri 2 + React + TypeScript, Windows / macOS); the same bundle is served as the
                browser client (infra/web.Dockerfile)
apps/ios/       iOS client (Swift / SwiftUI)
apps/android/   Android client (Kotlin / Jetpack Compose)
apps/shared/    Data shared by the clients and the server (emoji table, error texts, test vectors) and generators
infra/          Docker Compose, Caddy, deployment and operations
openapi/        OpenAPI and WebSocket event schemas generated from the code
docs/           Design documents (mostly in Japanese)
```

## Self-hosting quick start

You need a Linux server (2 vCPU / 4 GB RAM or more) with Docker Engine and the compose plugin, and a DNS name pointing
at it with ports 80 and 443 open.

```sh
git clone https://github.com/kanotown/taylis.git /srv/chikuwachat
cd /srv/chikuwachat/infra
cp .env.example .env && chmod 600 .env     # fill in SECRET_KEY, POSTGRES_PASSWORD, S3_SECRET_KEY, CHAT_DOMAIN
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app python -m app.cli create-admin --username admin
```

Then open `https://<CHAT_DOMAIN>/` in a browser, or enter that URL in a desktop or mobile client. Backups, restores,
push notification setup (APNs / FCM), running behind an existing reverse proxy, automatic deployment and imports are
described in [infra/README.md](infra/README.md).

To try Taylis with fictional data first, [infra/demo/README.md](infra/demo/README.md) runs a demo workspace
("Taylis Demo Lab") on your machine with one more command (`python -m app.cli seed-demo`).

## Clients

| Client | Stack | Notes |
| --- | --- | --- |
| Browser | React (served by the server) | `https://<CHAT_DOMAIN>/` |
| Desktop | Tauri 2 + React | Windows and macOS from [the releases](https://github.com/kanotown/taylis/releases/latest); in-app updates |
| iOS | SwiftUI | [App Store](https://apps.apple.com/app/id6816679366); push via APNs; build with Xcode ([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)) |
| Android | Jetpack Compose | [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android); push via FCM; build with Gradle |

Every client talks to the server through the same API ([openapi/openapi.json](openapi/openapi.json)).

## Development

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): toolchain, check commands, building forks
- [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md): milestones; open items in [docs/BACKLOG.md](docs/BACKLOG.md)
- [CLAUDE.md](CLAUDE.md) / [AGENTS.md](AGENTS.md): the project's engineering principles

| Design document | Topic |
| --- | --- |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Overall structure, modules, process model, error classes, design decisions |
| [DATA_MODEL.md](docs/DATA_MODEL.md) | Tables, IDs and sequences, invariants |
| [SYNC_PROTOCOL.md](docs/SYNC_PROTOCOL.md) | REST + WebSocket synchronisation, reconnects, idempotency, read state |
| [PUSH_NOTIFICATIONS.md](docs/PUSH_NOTIFICATIONS.md) | APNs / FCM, handling duplicated, dropped or delayed pushes |
| [SECURITY.md](docs/SECURITY.md) | Authentication, authorisation, attachments, deployment |
| [WORKSPACES.md](docs/WORKSPACES.md) | Several workspaces (servers) in one client |

**What operators can see**: private channels and DMs cannot be read in the apps by admins who are not members, but
anyone with access to the server, the database or the backups can technically read every message. Tell your users,
and consider who should hold the admin and server roles ([docs/LAB.md](docs/LAB.md) J).

## Security

Please report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License

The source code is licensed under the [Apache License 2.0](LICENSE). Bundled third-party data is listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The name "Taylis" and the squirrel icon / logo are **not** covered by the Apache License: forks must use another name
and icon. See [TRADEMARKS.md](TRADEMARKS.md) and [NOTICE](NOTICE).
