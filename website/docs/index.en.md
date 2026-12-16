---
title: Taylis
description: A self-hosted team chat for research labs and small teams
hide:
  - navigation
  - toc
---

<div class="hero" markdown>

![Taylis icon](assets/logo.png){ .hero-icon }

# Taylis

<p class="tagline">A self-hosted team chat for research labs and small teams</p>

[Download](#download){ .md-button .md-button--primary data-download-hero="1" }
[Run a server](self-hosting/index.md){ .md-button }
[GitHub](https://github.com/kanotown/taylis){ .md-button }

</div>

Taylis is a workspace for university research labs. Alongside channels, threads, direct messages and search, it has
the tools a lab uses every day: who is in the lab now, weekly reports and who has handed them in, students' work logs,
announcements that ask for acknowledgement, deadlines, tasks and calendars, a drive for the lab's files with photo
albums, and equipment lending.

You run the server yourself. Messages and files are stored on that server, and your organisation manages the
conversation history. There are apps for Windows, macOS, iOS and Android, and a browser client.

<div class="screens" markdown>
![The desktop app: the icon rail of places, the sidebar, a channel and a thread open on the right (demo data)](assets/screens/web-overview.webp){ .full }
</div>

<div class="screens" markdown>
![Home on iPhone (demo data)](assets/screens/ios-home.jpg){ .phone }
![A conversation on iPhone (demo data)](assets/screens/ios-conversation.jpg){ .phone }
![A poll on iPhone (demo data)](assets/screens/ios-poll.jpg){ .phone }
</div>

<small>All screenshots show fictional demo data. The apps can be shown in Japanese, English or Simplified Chinese (Settings → Display → Language).</small>

## Highlights

<div class="grid cards" markdown>

-   :material-forum-outline:{ .lg } **Channels, DMs and threads**

    ---

    Public and private channels, direct and group messages, threads, mentions, reactions and pins. Your read
    position is synchronised between your computer and your phone.

-   :material-server-outline:{ .lg } **Self-hosted**

    ---

    One server with Docker Compose. All state lives in two places, PostgreSQL and a directory of files, and backup and
    restore scripts are included.

-   :material-check-decagram-outline:{ .lg } **Sync and push notifications**

    ---

    The server decides the message order, a retried send never creates a duplicate, and clients fetch what they
    missed after a reconnect. Push notifications go through APNs (iOS) and FCM (Android).

-   :material-magnify:{ .lg } **Japanese and English search**

    ---

    Full-text search with PostgreSQL + PGroonga, filtered by sender, channel and date.

-   :material-calendar-check-outline:{ .lg } **Tools for a lab**

    ---

    Docs (a wiki with databases), polls and scheduling, calendars, tasks and boards, deadlines, canvases, personal
    "times" channels, workflows, bookings for shared equipment, and an attendance board.

-   :material-harddisk:{ .lg } **Drive and photo albums**

    ---

    Lab, channel and personal drives for large files, with versions, share links for people outside the lab and
    search inside PDF and Office files. Files posted in a channel land in its drive; event photos become albums.

-   :material-package-variant-closed:{ .lg } **Equipment lending**

    ---

    A ledger of laptops, cameras and books that members borrow and return themselves, with due-date reminders,
    a teacher's permission check, CSV import and QR labels.

-   :material-shield-account-outline:{ .lg } **Administration and import**

    ---

    Invitation links, sign-in with your organisation's Google accounts, guests, reports and blocking, in-app
    account deletion, and importers for Slack, Mattermost and Notion exports.

</div>

## Download { #download }

To use Taylis you need your organisation's Taylis server and an account created by its administrator. There is no
public sign-up in the apps.

<div class="download" markdown data-others-label="Other devices">

[:fontawesome-brands-apple: Download for macOS](https://github.com/kanotown/taylis/releases/latest/download/Taylis-macOS.dmg){ .md-button .md-button--primary data-os="mac" }
[:fontawesome-brands-windows: Download for Windows](https://github.com/kanotown/taylis/releases/latest/download/Taylis-Windows-setup.exe){ .md-button .md-button--primary data-os="windows" }
[:fontawesome-brands-app-store-ios: App Store (iPhone, iPad)](https://apps.apple.com/app/id6816679366){ .md-button data-os="ios" }
[:fontawesome-brands-google-play: Google Play (Android)](https://play.google.com/store/apps/details?id=jp.chikuwachat.android){ .md-button data-os="android" }

</div>

<small>The macOS app runs on Apple silicon and Intel Macs. The Windows app is for 64-bit Windows 10 and 11. Earlier versions and the `.msi` for administrators are on [the GitHub releases](https://github.com/kanotown/taylis/releases).</small>

| App | How to get it |
| --- | --- |
| Windows / macOS | Download the installer with the buttons above. New versions can be installed from within the app ([Install the apps](start/install.md)). |
| iOS / iPadOS | Install it from [the App Store](https://apps.apple.com/app/id6816679366). |
| Android | Install it from [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android). |
| Browser | Nothing to install: open your server's URL (for example `https://chat.example.com/`). |

To run your own server, see the [self-hosting quick start](self-hosting/quickstart.md). The source code is on
[GitHub (kanotown/taylis)](https://github.com/kanotown/taylis) under the Apache License 2.0.

!!! note "No support guarantee"
    Taylis is developed for the author's own use and published as-is. Issues and pull requests are welcome, but
    there is no promise of support, fixes or a roadmap.

The rest of this site (user guide, admin guide, how it works) is in Japanese; the
[design documents](https://github.com/kanotown/taylis/tree/main/docs) on GitHub are mostly in Japanese too.
