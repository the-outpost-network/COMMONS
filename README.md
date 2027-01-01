# COMMONS

A community-owned, locally hosted operating system for sharing resources and self-governance. It was first built for the Outpost community.

## Design principles

The rules COMMONS is built to, and that changes to it should keep.

### Runtime and hosting

- **On-premise, offline-capable runtime:** application services must run on community-owned hardware and remain usable without an internet connection after downloading and verifying necessary images, packages, and model weights during installation.

- **No hosted runtime dependencies:** no hosted AI APIs, external authentication, telemetry, analytics, error reporting, CDN scripts, styles, fonts, or other third-party runtime calls. Frontend assets must be included. The runtime model configuration must set `HF_HUB_OFFLINE=1`.

- **Network boundary:** only Caddy may publish host port 443, and only LiveKit the two ports for a call's video and sound (TCP 7881, UDP 7882). App, Matrix, bot, and model services must not publish host ports. Internal service traffic belongs on the Docker `internal: true` network. The model server must never be directly reachable from the LAN.

- **No public exposure:** use HTTPS on the local network and WireGuard for remote access. Do not port-forward the application to the public internet.

- **Supported footprint:** target Python 3.12 and modest x86 hardware with 8 GB RAM and no GPU. Keep images and dependencies compatible with arm64/Raspberry Pi 5.

### Security and data protection

- Every service runs as a non-root user with a read-only root filesystem. It has explicit tmpfs for writable temporary paths, all Linux capabilities dropped, `no-new-privileges`, memory and process limits, and a health check. No privileged containers or Docker socket mounts are allowed.

- Pin container images by SHA-256 digest and Python dependencies with lockfiles and hashes. Verify model weights against a recorded SHA-256 checksum.

- Never commit `.env`, secrets, signing keys, real member data, model weights, or production data. Store tokens as hashes where possible; never log secrets or include them in model prompts.

- Members sign in using their Matrix account (accounts are created with single-use admin invites; every account is a member; COMMONS does not store passwords). Use server-side sessions, CSRF protection, secure cookies, rate limits, and explicit server-side authorization checks on every protected route and internal API.

- Validate inputs, use parameterized database operations, escape rendered user data, and apply a strict Content Security Policy. Treat member messages and model outputs as untrusted.

- Collect only necessary personal information. Protect the host disk and maintain encrypted backups along with a tested restore process before handling real community data.

- The signed decision record is append-only. No updates or deletions to its rows are allowed. Each state change and its audit entry must be committed atomically.

### Product and architecture

- **Tailored to the community:** categories, units, thresholds, spaces, roles, voting rules, and badge rules are stored in the database, seeded from `community.yaml`. Do not hard-code Outpost-specific values in Python constants.

- **Small, open models only:** use a model with openly available weights and a training recipe from a research or public interest lab. Do not use models from Meta/Llama, Google/Gemma, Alibaba/Qwen, Microsoft/Phi, or Mistral. The planned default is SmolLM3-3B, served by `llama.cpp` `llama-server`. Forecasting will use Holt smoothing instead of an LLM.

- **The model decides what to do; code does it as the member:** the model works through a fixed set of tools with typed arguments. Each tool acts only as the member who is writing, through the same service functions and permission checks as the web, and code writes every fact a tool returns. No URL fetching, secret access, or access to unrelated members' data. Member text never goes into the system prompt.

- **Matrix is the messenger:** a self-hosted Synapse homeserver with Matrix Authentication Service (MAS), federation off, and a `mautrix-python` bot. The bot has no database access; it calls the app's internal API, and the app enforces the sending member's permissions.

- **One service path for writes:** web and Matrix callers use the same service-layer functions and permission checks. Record the acting member and channel (`web`, `matrix`, or `sensor`) for attributed actions.

- **Events, not polling:** services publish events after successful writes. SSE clients and the bot subscribe. Maintain one app worker while using the in-process event bus.

- **A Base and features:** `app/base/` holds what every COMMONS has (members, sign-in, the decision log, the community settings, the chat assistant, the pages' frame). Each feature is a folder of its own with its code, tables and templates: `notifications`, `resources`, `forecast`, `rentals`, `calendar`, `voting` and `badges`. The Base never imports a feature: a feature adds itself through its `feature.py` (pages, menu entries, background jobs, chat tools, sections of `community.yaml` and of other pages; see `app/base/features.py`). A feature uses another only for a documented link. `tests/test_boundaries.py` checks both. Each feature can be switched off with the community setting `feature.<name>` set to false: it then shows no pages, answers no chat requests and sends no messages, and its tables and history stay.

- **English UI and bot replies:** UI and bot strings are in `app/i18n/en.py`.

- **Governance stays structured:** proposals include a question and clear options, followed by member voting and a recorded result. No discussion threads, comments, or forums. Ballots are secret, can be changed until closing, and limited to one current vote per member/proposal.

### Data invariants

- Resource levels come from ledger entries, never edited as standalone balances.

- Resource entries can be edited by their author for 15 minutes; further changes are corrections connected to the original.

- Rentals of the same thing cannot overlap; PostgreSQL enforces this with an exclusion constraint.

- Categories and spaces with history are archived instead of deleted.

- Store timestamps in UTC and display them in `Europe/Stockholm`. Parse chat dates as day.month.year (for example, `01.12.26`).

- Votes have one current row per proposal/member; changing a vote is a one-way process.

- Decision-log verification checks contiguous sequence numbers, canonical hashes, previous-hash links, signatures, anchors, and tally replay.

- Every model change requires a new Alembic migration; do not modify a merged migration.

## Requirements

- Python 3.12

- [uv](https://docs.astral.sh/uv/getting-started/installation/) for the locked Python environment

- Git and Make

- Docker Engine with the Docker Compose plugin for container deployment (not necessary for local checks)

On macOS with Homebrew, install uv with `brew install uv`. On macOS or Linux, use the standalone installer:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Open a new terminal if necessary, then check that the tools are available:

```sh
python3.12 --version

uv --version

git --version

make --version
```

## Set up the development environment

Clone the repository and install the exact versions from `uv.lock`:

```sh
git clone https://github.com/the-outpost-network/commons.git

cd commons

uv sync --locked --all-groups --no-install-project
```

`uv sync` creates `.venv` and installs runtime and development dependencies, including Ruff, pytest, pip-audit, and Bandit. Use `uv run` to execute a command in this environment:

```sh
uv run --locked --no-sync ruff check .

uv run --locked --no-sync pytest

uv run --locked --no-sync python scripts/preflight.py .

uv run --locked --no-sync pip-audit

uv run --locked --no-sync bandit -r app bot
```

The preflight check will exit with an error if it finds an `ERROR`; warnings will not cause a failure. Live-LLM tests are excluded by default and need a running local model server.

Equivalent Make targets are available after installing the dependencies:

```sh
make lint

make test

make preflight

make audit
```

## Run the stack

Everything operates from the single `docker-compose.yml` on one box. Docker Engine and the Compose plugin are required.

| Service | What it is |

|---|---|

| `caddy` | Edge proxy with TLS, port 443: the only way to the web pages and APIs |

| `matrix` | Synapse homeserver, federation off |

| `mas` | Matrix Authentication Service: accounts, login, tokens |

| `postgres` | PostgreSQL 17 with separate databases and roles for COMMONS, Synapse, and MAS |

| `app` | COMMONS: web pages, internal API, chat assistant |

| `llm` | SmolLM3-3B in llama.cpp, internal network only |

| `bot` | Matrix bot `@commons`, forwards chat to the app |

| `livekit` | Passes video and sound between the people in a call, ports 7881 (TCP) and 7882 (UDP) |
| `call-access` | Element's lk-jwt-service: lets only members of a chat room into its calls |
| `egress` | Allowlist proxy, the only way out (push to `matrix.org`, SMHI weather) |

The deployment uses `commons.theoutpost.network` as the permanent Matrix server name and web hostname, plus `matrix.commons.theoutpost.network` for Synapse and `auth.commons.theoutpost.network` for MAS. The script `scripts/update_dns.sh` sets A records for these three hosts in the delegated deSEC zone `commons.theoutpost.network`. Personal developer domains should not be used as the deployment or Matrix server name.

**First start** (`make init` preserves existing files when re-run after a successful initialization; Docker Engine must be running since it uses the pinned MAS image to create MAS keys):

```bash
make init # app + Synapse/MAS bootstrap secrets and local config

make fetch-model # the model (1.9 GB), checked against deploy/models.sha256

scripts/update_dns.sh # set DNS to the detected LAN IP (or pass an IP)

docker compose up -d --build matrix mas postgres # the bot account needs MAS running

scripts/bot_token.sh # create bot account/token; requires Matrix and MAS running

COMMONS_TLS=desec COMMONS_HOSTS=commons.theoutpost.network \

COMMONS_MATRIX_HOST=matrix.commons.theoutpost.network \

COMMONS_AUTH_HOST=auth.commons.theoutpost.network make up

make bootstrap-admin NAME=yourname # your Matrix account + the first COMMONS admin
```

`make init` handles both pre-start Matrix setup scripts. It creates the Synapse/MAS/PostgreSQL secrets and configuration under `secrets/matrix/`, and sets up the COMMONS MAS admin client. You do not need to run `scripts/synapse_trial_init.py` or `scripts/commons_admin_client.py` separately. Python dependencies must already be installed, and Docker must be ready to generate MAS keys with the pinned image. If initialization fails partway through, examine the reported files before retrying; the scripts do not overwrite partially generated files by design.

For remote testing over Tailscale, first install and sign in to Tailscale. Then run `scripts/update_dns.sh "$(tailscale ip -4)"`. Alternatively, use the automatic LAN-IP detection mentioned above, or provide the server's LAN IPv4 address directly, like this: `scripts/update_dns.sh 192.168.1.20`. The token in `secrets/desec_token` must give access to the delegated `commons.theoutpost.network` zone. If you receive a deSEC HTTP 404 error, the requested zone is not available for that token; check that the token has access to that exact zone. Do not paste or share the token.

**Matrix server name is permanent.** Set up `commons.theoutpost.network` before starting Synapse for the first time. Matrix IDs will take the form of `@name:commons.theoutpost.network`. If Synapse has already initialized a database with a different server name, stop and back it up before proceeding. Changing the YAML file alone will not migrate existing Matrix accounts or rooms. If you have already run `scripts/synapse_trial_init.py` but Synapse hasn’t started yet, refresh the generated MAS URLs while keeping its secrets by running `.venv/bin/python scripts/synapse_trial_init.py --refresh-hostnames`.

Running `make init` also creates the app secrets and copies the `community.yaml` and `.env` example files. You cannot create the bot access token until MAS is running, so do this in the previous step. The app generates the local decision-log signing key on its first start (`/data/keys`, mode 0600; make sure to back it up). Upon first start, the app also checks `community.yaml` and seeds the community configuration into the database, recording each section in the decision log. If there is an issue with the file, the app refuses to start and lists problems with their locations (e.g., `resource_categories[1] (firewood).unit: is required`). After this, the database becomes the source of truth, and editing `community.yaml` won’t change anything. After bootstrapping the bot, use `make up`, `make logs`, and `make down` (with the same three variables) to start, monitor, and stop the stack. The `make up` command will not start if a required secret or the model is missing.

`secrets/`, `community.yaml`, and `.env` are ignored by git. Compose mounts secrets as read-only at `/run/secrets/<name>`, not as environment variables. The app refuses to start if any secret is missing or empty. On a Linux host, run `sudo chown 10001:10001 secrets/*` once after `make init` since the containers run as uid 10001. Docker Desktop on macOS does not require this.

**Certificates** (`COMMONS_TLS`, details in [docs/SECURITY.md](docs/SECURITY.md)):

- **`desec`: Let's Encrypt, trusted by every phone and Element X.** Requires a deSEC token for the zone in `secrets/desec_token` (`pbpaste > secrets/desec_token && chmod 600 secrets/desec_token`).

- **`internal`: Caddy's own CA, fully offline.** Members install the root certificate ([docs/phone-certificate-setup.md](docs/phone-certificate-setup.md)). Element X does not accept it, so it is utilized only as a fallback. Start with `COMMONS_HOSTS=<ip> COMMONS_DEFAULT_SNI=<ip> DESEC_TOKEN_FILE=/dev/null make up`, then export the certificate with `scripts/caddy_ca.sh commons-root.crt`.

Checks can be performed with: `scripts/check_caddy.sh commons.theoutpost.network` (TLS and headers), and `scripts/check_login_limit.sh matrix.commons.theoutpost.network` (login rate limit).

**Backups:** Every night, `scripts/backup.sh` (via a systemd timer) saves the three databases, the decision-log signing key, media, the bot's keys, Caddy's certificates, and `secrets/` to a second disk, all encrypted with `age` using public keys whose private halves never reside on the box. Fourteen backups are kept, and a failure message goes out to every admin. Use `scripts/restore.sh` to restore a backup to a fresh clone. For setup, the step-by-step restore process and the drill log, see [docs/BACKUP.md](docs/BACKUP.md).

**Usage report:** `make usage-report` generates anonymous counts from the running box as Markdown (use `FORMAT=csv` for CSV; `SINCE=YYYY-MM-DD` excludes setup and test days). It uses a read-only database transaction, does not include demo data, and outputs no names, Matrix IDs, or notes. Undone entries and cancelled rentals do not count as usage.

**Demo data:** `make seed-demo` rebuilds the separate `commons_demo` database with three days of made-up use, written through the actual services and with its own signing key (the running app container must be built from this version). It uses the resources, things to rent and vote types from `community.yaml`: readings and use of every resource (one close to its warning level, a corrected typo and an undone double entry), rentals past and ahead, and three votes (one passed, one cancelled, one still open). Three days are too few for a forecast. Members are fictional unless a git-ignored `demo-members.json` lists real users: `[{"localpart": "ana", "name": "Ana", "roles": ["admin", "board"]}]`. To show it, start the stack with `COMMONS_ENV=demo COMMONS_DB_NAME=commons_demo COMMONS_DATA_DIR=/data/demo make up`, and mark it as demo data. The app will not accept any other combination of mode and database, and the usage report will not include this database. The open vote works like a real one: the bot reminds members who haven't voted on the closing day (with `demo-members.json`, that messages real accounts) and it closes on its own. Decision-log entries are signed during seeding, so `/log` shows the seeding time for them.

**Hardening:** Only Caddy publishes a port. Every other service is on the `internal` network, which has no route out; only `egress` also connects to `outbound`. All services operate as non-root users with read-only root filesystems, dropped capabilities, `no-new-privileges`, and limited memory and processes; registry images are pinned by digest.

## Accounts and members

Each member has one account: their Matrix account. **Every account on our homeserver is a COMMONS member,** with no other way in: federation is off, and signing up requires a single-use invite code from an admin. A new account joins the first time it signs in to COMMONS or writes to the bot. It gets the role its invite gave; an account that first writes to the bot, before signing in to the dashboard, starts as `member`.

The dashboard features "Sign in with Matrix" (OAuth with MAS). COMMONS does not store passwords, only the identities of members and their roles.

**Roles and rights.** A role is a named set of rights, for example "board", and each right is one thing a role may do, for example "vote". COMMONS asks for the right, never for the role's name, so what each role may do is data, not code. Four roles exist from the start:

| Role | May at the start |
|---|---|
| `member` | log resources, rent, propose a vote, vote |
| `board` | what a member may, and cancel a vote |
| `admin` | everything: also manage members, settings, resources and things to rent, fix others' entries, change others' rentals |
| `visitor` | log resources and rent; the role ends by itself on its date |

There is no page yet to change what a role may do.

**First admin.** In a fresh install, `make bootstrap-admin NAME=yourname` creates the Matrix account in MAS (you set the password in the MAS prompt) and makes it the first COMMONS admin. Use `MAS_ACCOUNT=existing` if the Matrix account already exists. This command will not work once COMMONS has an active admin, and it verifies that before touching MAS.

**Inviting someone.** Sign in as an admin, go to **Manage members** (`/admin/members`), and click on **Create invite** (you can include an optional note like "for Nora"). Choose the role the new account gets; for a visitor, also the last day of their stay. Send the link to the person; it appears only once, works once, and expires after 24 hours (`COMMONS_INVITE_HOURS`). The link leads directly to MAS's "Create an account" page, where they can choose their username and password, and the invite code is filled in automatically (COMMONS provides it to MAS in a short-lived cookie; MAS's registration-token page is replaced by our version in `deploy/mas/`, which submits it). MAS then signs them in to COMMONS. The code is also visible to the admin for someone who signs up through Element's "Create account" screen. No email is required. Unused invites can be retracted on the same page.

**Managing members.** Through **Manage members**, admins can grant or revoke roles and deactivate or reactivate members. Nobody loses their last role: deactivate them instead. Deactivating ends the member's COMMONS sessions immediately and locks their Matrix account in MAS (no sign-in, no chat); reactivating unlocks it. Their history remains attributed to them. **Delete** (with a confirmation page) is reserved for test accounts and mistakes: it removes the member from COMMONS and permanently closes their chat account (MAS deactivates it and Synapse deletes its profile and messages; MAS does not truly delete accounts, and the username can never be reused). This only applies to members for whom COMMONS has no records (e.g., no invites created, no roles assigned); all others will be deactivated instead. COMMONS always keeps at least one active person who may manage members: the last one cannot lose that right or be deactivated, so give it to someone else first. The same actions can be taken from the command line (a member is identified by username or Matrix ID); `deactivate` and `reactivate` commands print the `mas-cli` command that locks or unlocks the chat account:

```bash
docker compose exec app python -m app.base.cli grant-role nora admin

docker compose exec app python -m app.base.cli revoke-role nora board

docker compose exec app python -m app.base.cli deactivate nora

docker compose exec app python -m app.base.cli reactivate nora

docker compose exec app python -m app.base.cli list-members
```

The COMMONS database has its own role and does not access Matrix databases. The app applies committed Alembic migrations before serving requests. Migration `0001` creates the PostgreSQL 17 core schema (identity, configuration, decision log). Migration `0002` adds invites, resource categories, and the ledger. Migration `0018` brings the Base's tables to the data model: `user`, `role`, `role_permission`, `user_role`, `community`, `property` and `space`.

Passwords: Members can change their passwords in their account settings at `auth.<domain>`. There is no email system, so there is no option to "forgot password." An admin can reset a password using `docker compose exec mas mas-cli manage set-password --config /run/secrets/mas_config <username>` (the command will ask for the password).

Invites, role changes, and deactivations are recorded in the signed decision log, from both the admin page and via `python -m app.base.cli` (reactivation is not yet logged). The COMMONS database has its own role and no access to Matrix databases. Each model change is shipped as a new Alembic migration.

Tests run against a temporary PostgreSQL container: `make test` starts it (`make test-db`, port 127.0.0.1:55432) and runs pytest. The tests of the Base and of each feature are in `tests/<part>/`; the ones about COMMONS as a whole are in `tests/`. `make test-resources-only` runs the Base's and Resources' tests with every other feature switched off. Every test runs at the same fixed moment (`TEST_NOW` in `tests/conftest.py`, a Wednesday in June 2026), with the test database's clock shifted to match, so no result depends on the day or hour the suite runs.

## Community settings and resources

`community.yaml` outlines the community: its name, the resources it tracks, the things members can rent (spaces, vehicles, tools), roles, voting rules, badges, and a brief **guide** (house rules, chores, waste disposal, how to get there). The chat assistant looks things up in it with its `community_guide` tool, so members can ask questions like "where does the cardboard go?" or "when is dinner?" Keep it under 8,000 characters. A box created before the guide was available reads that section from the file on its next start, just once. If you need to change the guide later (there isn't an admin page for it yet), edit `community.yaml` and run `docker compose exec app python -m app.base.cli set-guide`. Both the old and new text will go into the decision log. Badge rules work the same way: edit the `badges:` section and run `docker compose exec app python -m app.base.cli set-badges`. Rules missing from the file will be archived, while badges members have already earned will remain theirs. Badges only account for participation (logged entries, consecutive days, rentals that took place) and not how much anyone uses them. Each member can see their badges in **My contributions** (`/me`, which includes a download of all their own data) or by asking the bot "my badges". Run `make init` to copy it from `community.yaml.example`, and please review it before the first start. Compose mounts it as read-only into the app.

**It is read once.** On the first start, the app checks the file and copies it into the database (`config_kv` remembers this). If there is a problem with the file, the app will stop and display a message indicating the issue, for example, `resource_categories[1] (firewood).kind: must be stock or flow`. After that, the database becomes the authoritative source, and the file won’t be read again. Editing the file will not change anything. To date, the community's name and time zone, the role names, resources, things to rent, and rental settings have been copied over. Voting and badges will follow with their features. A box created before rentals existed will read the file one more time, but only for the rental sections. Files written before rentals had their name, with `bookable:`, `bookings:`, `open_booking_hours` and `bookings_honoured`, are still read the same way. There is one exception: voting rules saved before vote types were established, or those missing because the box was created before the voting rules were copied, will be replaced once at startup by the `voting:` section in the file (marked as `config.changed`).

**Resources** (water, firewood, etc.) are managed by admins under **Community settings → Resources** (`/admin/resources`). This allows them to add, edit, archive, restore, reorder, and delete resources. Each resource has a name, a fixed ID (`slug`, used in chat and the history, which can't be changed), a unit, a type (`stock`: a level that is monitored and replenished; `flow`: only records use and refill events), an optional "warn below" level, an optional capacity, a forecast horizon, and chat words (aliases like "wood" for firewood). Each word (ID, name, chat word) can only represent one resource. A resource that has a history cannot be deleted, only archived, to keep its history accessible; archived resources will no longer appear in chat or on the board. The board (`/`) displays the active resources along with their levels.

**Usage history** (admins only): **History** is available next to each resource, including archived ones (`/admin/resources/<id>/history`). It shows a period (default is the last 90 days, but can be up to 366 days): the level at the end of each day (or daily use for `flow` resources; weekly for periods over 92 days) presented as a chart, along with the start and end levels, total amounts used and added, and each entry detailing what it counts for today, the level after it, and any corrections noted below. The numbers come from the same calculations used for the level displayed in chat. **Download CSV** provides the same rows (`entry_id, occurred_at, logged_at, type, amount, unit, counted_amount, status, corrects_id, level_after, member, channel, note`, with times in the community's time zone). This file includes member names, so it should only be shared with admins.

**The ledger** (`app/resources/ledger.py`) is the sole code path that writes resource data. Chat, the web board, and later sensors all utilize it, as do members who log entries. An entry consists of a `reading` (the current level), a `use`, an `add` (refill), or a `correction`. Amounts can be at most twice the capacity (or 1,000,000 if there is none), for up to 30 days in the past and never in the future; a `flow` resource doesn’t require readings. Deactivated members and archived resources will not be accepted. The level is not stored; instead, it is calculated as the latest reading plus the adds minus the uses that follow. Until a resource gets its first reading, the level is counted from zero (adds minus uses); the board and the bot will indicate "counted from 0" and suggest logging a reading. The author can edit an entry for 15 minutes; thereafter, either the author or an admin can make a correction, which will replace the counted amount while keeping the original visible. An undo action creates a `void` correction: the entry stays in history but no longer counts (subsequent corrections with a value will restore it). `ledger.fix_entry` determines whether an edit or correction is made, ensuring consistency between chat and the web. Nothing is ever deleted, and a PostgreSQL trigger prevents deletions and late edits from outside the app. After each committed write, the ledger publishes an event (`app/base/events.py`) for the community room and alerts.

**Rentals** (`app/rentals/rentals.py`) are the use of a space, vehicle or tool for a time. The web calendar and renting from chat rely on them. A member can rent a thing now or for a future date. Every rental ends at its end time, whatever the thing: after that it is in no list of what is out, the calendar shows it only on its own days, and nobody has to tell COMMONS that the thing is back. A rental without an end lasts 2 hours from its start (`open_rental_hours`, a community setting), and COMMONS says the end at once ("Rented for you: Van, until 16:00. Tell me if you need it longer."). A rental may include a note (e.g., "cutting firewood"). For vehicle rentals, members can specify their destination, allowing others to request an errand or join. If two members try to rent the same thing simultaneously, the database will prevent overlaps. Members can change, extend (when the time is available), give back early or cancel their own rentals until they end; giving back early frees the thing at once, and `returned_at` records when. Admins can change or cancel anyone's rentals, which is logged, and the member gets a private message saying who did it, what the rental was before and, for a cancel, the reason (`app/rentals/admin_messages.py`). Once a rental has ended, it can't be extended; the member rents again. COMMONS can say who had a thing last (on the calendar when one thing is shown, and in chat), so members know whom to ask when it is not where it belongs. Rentals are never deleted (a trigger prevents this), and every rental and change gets a line in the COMMONS room. **The end message** (`app/rentals/end_messages.py`): when a rental of a vehicle or tool ends at its end time, the member gets one private message in their chat with the bot, which COMMONS writes in its own words ("Hi Ana, your van rental has ended. Thanks!"). It is a notification like the vote messages (see "Messages from COMMONS"), waits for the end of the quiet hours, and is not sent when the member gave the thing back early or cancelled. COMMONS doesn't notice whether a thing was really brought back; that was accepted.

**Calendar** (`/calendar`, every member): This view offers a month and week overview of all rentals, of who stays on the property each day, and of events with how many people are coming, filterable by type (vehicles, tools, stays, events) or by items, in the community's time zone. Other features add their days through their `calendar` part; today those are Bookings and Events. "Out right now" displays who has what, and until when. Members can rent on the web using the same rules and restrictions as in chat (e.g., "Saw is rented by Ana then (Tue 8 Dec 2026, 14:00–16:00)"). They can change, give back early, or cancel their own rentals on the rental's page; admins can change or cancel anyone's rentals (this action is logged). Every rental is visible to all members.

**Phone calendar** (`/calendar/phone`): Each member can create one secret link (`/calendar/ics/<token>.ics`) to subscribe to in their phone's calendar. This link shows their own rentals, and their own stays as all-day entries from the day of arriving to the day of leaving. It also shows the events they are invited to (`app/events/dates.py`), with their own answer in the title ("Yes: Film night", or "Coming? Film night" while they haven't answered) and a link to the event's page to change it; events they said no to are left out. A changed event changes there the next time the phone asks, and a cancelled one disappears. The link will only appear once; only the SHA-256 is stored, it never shows in the access log, and it stops working if the member cancels it, creates a new one, or is deactivated. This link is only functional in areas where COMMONS is available (LAN or VPN), which means Google Calendar's "subscribe by URL" does not work with it, but iPhone, Mac, and Android devices using ICSx⁵ can retrieve it from the device.

**Things to rent** are managed by admins under **Community settings → Things to rent** (`/admin/rentable`; old links to `/admin/bookable` and `/calendar/bookings/…` lead to the new pages). This includes a form with a name, a type (vehicle or tool), the location, and a description. Spaces are not rented: an event will reserve them. The spaces that were rented once are archived things that keep their rentals. The ID is generated from the name and never changes; active names must be unique (regardless of case), allowing chat to identify a thing without confusion. A thing with rentals cannot be deleted, only archived; archived things cannot be rented.

**Places to sleep** are managed by admins under **Community settings → Places to sleep** (`/admin/places`, for those who may change the settings). A space (a room, a meadow, a field) has a name, a description and how many camping spots and parking spots it has: a tent takes one or more camping spots, a van one parking spot. An admin adds the beds in a space, each with a name and how many people it sleeps, and the community's own tents, with how many they sleep and how many camping spots they take. Names are unique where people choose between them: spaces, the beds of one space, the community's tents. Beds and tents can be archived and restored, and deleted while nobody has booked them; spaces are archived, never deleted. Archiving a place that bookings still use lists those bookings first. Members add their own tents and vans while booking, and they are kept for next time.

**Bookings** are someone's time on the property: from the first night to the day of leaving, with a place for each of its people (a bed, one of the community's tents or the member's own tent on a space with camping spots, or the member's van on a space with a parking spot). People must fit in the bed, tent or van, and tents and vans in the spots a space has left on every night; a bed, a tent and a van hold one booking per night, and a member has one booking at a time. A booking is a request until the board or an admin confirms it; a request holds its places, and declining (with a reason) or cancelling frees them. A stay booked or changed by someone who may confirm (their own, or for another member) counts at once. Changing the days, a place or adding people makes a confirmed booking a request again, unless someone who may confirm changes it; fewer people or leaving earlier does not. The board can book for another member. How many people sleep on the property each night is counted from confirmed bookings, with the real days once someone has arrived or left, and never stored. Under **Places to sleep → Bookings** an admin sets whether bookings need a confirmation (on by default; without, a booking counts at once) and how many days after the day of leaving its names are kept (365 by default). After that, who stayed, notes, reasons and who decided are removed; the days, the people and the places stay, for the forecast. Bookings are not written to the decision record, which can never be changed. Who may book, confirm and book for others are rights of the roles (`book`: everyone; `confirm_bookings` and `book_for_others`: board and admin).

**Booking on the web** (`/bookings`, **Stays** in the menu, `app/bookings/booking_page.py`): a member gives the day they arrive, the day they leave and how many they are, and sees only the places free on every night (`app/bookings/finding.py`): a bed they all fit in, or several beds of one room when no single bed is big enough, one of the community's tents, or their own tent or van on each space with spots left. If nothing is free, the page says the nearest days, as many nights long, when something is. A member adds their own tent or van there once and it is kept for next time. They can leave a note for the board, and offer to share their place: others then see it, with the room left, when they look for a place, and a link to ask them in chat. Before sending, the page says who confirms. **Your stays** lists each booking with its state (waiting for confirmation, confirmed, declined with the reason, cancelled), and a member changes or cancels their own there. Changing shows the booking's own place as free.

**Arriving and leaving** (`app/bookings/arrivals.py`): members don't announce themselves; COMMONS asks. In the evening of the day a confirmed stay begins (from `asks_at` in the bookings settings, 19:00 by default) the member is asked in their private chat whether they have arrived, unless they already said so, and in the evening of the day it ends whether they have left. Quiet hours apply, and a question still due from the day before is asked too. They answer in their own words and the chat's `arrived` and `left_the_property` write the day down (`bookings.arrive`, `bookings.leave`); **Stays** on the web has one button for each. Coming later and leaving earlier change the people per night; arriving earlier or staying longer is a change of the stay, and a stay is at least one night. Without an answer the planned days count.

**Booking messages** (`app/bookings/messages.py`, `app/bookings/reminders.py`): COMMONS tells people what concerns them in their private chat, written by its agent from the facts of the moment. A new request, or a change that makes a stay a request again, goes to everyone who may confirm, with the note; if nobody has answered after `reminds_board_after_days` (2 by default), they hear of it once more. A member changing a confirmed stay, or cancelling one, tells the board too. When the board changes or cancels a member's stay, the member hears who did it and what it was before. A stay the board books for a member tells that member who booked it, the days and where they sleep. Confirming or declining tells the member, with the reason, and the others told of the request hear who answered, so nobody answers twice. `tells_before_arrival_days` (2 by default) before a confirmed stay begins, the member hears where they sleep, with the checklist for arriving; the day before they leave, the checklist for leaving. Once a week, on `weekly_post_on` (Monday by default, none to switch it off), the COMMONS room hears who is on the property in the next 7 days, with only what every member may see. Each message is queued once, quiet hours apply, and one that is no longer news when it goes out (a request already answered, a stay cancelled) is dropped. What the board or a member did themselves isn't sent to them.

**Checklists for arriving and leaving** (`app/bookings/checklists.py`): what someone should do when they arrive and before they leave, in the community's own words. An admin writes the points under **Checklists** in the settings (`/admin/checklists`), in their order. A point is for everyone, or only for who slept in or on a space ("the school"), in a kind of place (a bed, one of our tents, their own tent or van), or only for the last person who leaves. When nobody else is booked for the night after a stay, people can still be there without a booking, so before calling someone the last, the leaving list asks whether anyone else is still on the property: in chat COMMONS asks and `who_stays` writes the answer down, on **Stays** there are two buttons. The points for the last person are theirs once they say nobody is, and the answer can be changed. A member gets only the points that apply to them: **Stays** shows the list for arriving until they said they are here, and the list for leaving once the stay has begun, each point with a button to tick it off. In chat, `checklist` gives either list for their stay, numbered, and `tick_off` ticks points off or undoes it. What a member ticked belongs to their stay, only they see it and only they can tick, and it is in their data export. Every change to the points is signed into the decision record.

**Planning** (`/planning`, `app/bookings/plan_page.py`, linked from **Stays** for the board and admins, with how many requests wait): open requests come first, each with Confirm and Decline; declining needs a reason, which the member reads under Your stays. Below, a week of nights (`app/bookings/planning.py`): how many people sleep there each night, confirmed and still asking, then one row for each bed and each of the community's tents, grouped by space, and for each space with camping or parking spots how many are used, followed by the tents and vans members bring there. A request is shown dashed. On a phone the page shows one night at a time, with arrows to the night before and after. A booking opens on its own page, where the board can move it to another place free for the same days; it stays confirmed or a request as it was, and the member gets a private message, written by COMMONS, with where they slept before and where now (`booking.moved`). Moving a stay that has already begun isn't possible yet. The board also books a stay for a member there: the same booking page, for that member.

**Who is here, and who is coming** (`app/bookings/presence.py`): the calendar, the board, the phone link and the chat all read who stays on which days from one place, which decides what each person sees. Every member sees who is there on which days and how many people; only the member themselves, the board and admins see requests that are not confirmed yet, and where someone sleeps and their note. Others see a place, with the note, only when the member offers to share it. A stay counts from the day of arriving to the day of leaving, both included. The board (`/`) shows who is here today and who arrives in the next two weeks; the calendar has one line a day ("4 people here +2 asking") and lists the names in the week view. In chat, `who_is_here` gives today and the next two weeks, or the days asked for; in a shared room it gets only what every member may see, whoever asks.

**Booking in chat** (`app/bookings/chat.py`): the assistant gets `who_is_here`, `my_stays`, `free_places`, `book_stay`, `change_stay`, `cancel_stay`, `arrived`, `left_the_property`, `checklist` and `tick_off`; in their own chat, whoever may confirm also gets `requests_waiting`, `confirm_request` and `decline_request` (with the reason the member reads), which take a request by its number. The model gives the days as YYYY-MM-DD and the place as one name from a list the tool carries: "Any bed in Guest room", each bed, each of our tents on each meadow, and "Your own tent on Meadow" or "Your own van on Meadow" (`place_names`). The list goes to the model server with the tool, which lets the model write nothing else, and LangChain checks every call against it; a call that still doesn't fit is answered with what was wrong, and the model can try again. Code then books through the same rules as the web, and "Any bed" takes a free one. Days already over are read as next year's, since a stay can't be in the past, and every answer says the full date and the number of nights. A place that isn't named or isn't free books nothing: the answer says what is free, or the nearest free days. Their own tent or van with none of theirs known yet adds one, sleeping that many, named "My tent". Renting a vehicle stays the `rent` tool: "I'm coming with my van" is a stay in the member's own van, "book the van" rents the community's.

**Every settings change is logged.** Adding, editing, archiving, restoring, or deleting a resource, a thing to rent, a space, a bed or one of the community's tents creates a signed `config.changed` entry in the same transaction, listing the admin as the actor along with the old and new values (key, e.g., `rentable.saw`; entries signed before rentals had their name say `bookable.saw` and are shown the same way). Saving a form with no changes logs nothing; the order of resources is not recorded.

On the board, each resource card displays the level, a bar if the capacity is known, "OK" or "Running low", the last recorded level, and who logged it. There is also a **Log** button that opens the form (current level / used / added, amount, time, and an optional note). The time section is pre-filled with the current date and time in the community’s time zone; if left unchanged, the entry will record the moment it is saved, meaning that leaving the page open for hours won't backdate it. Saving will show a dismissible snackbar at the bottom for eight seconds; hovering, keyboard focus, or a hidden tab will pause it. Refreshing or navigating back does not repeat the confirmation. If JavaScript is not enabled, the confirmation will remain viewable inline. Validation errors will appear below the affected field, which will be highlighted and linked to its message for screen readers, while general errors will appear otherwise. Rejected submissions keep the form open and preserve the entered values. Below the cards: the recent entries, corrections included.

The web pages use one stylesheet with design tokens (`app/base/static/app.css`, served by the app itself) and one small first-party script (`app/base/static/app.js`, which closes the account menu on a click outside it and adds a Copy button next to one-time links; everything works without it), and work on phones: settings tables turn into one card per row, and the calendar's month view becomes a list of the days with rentals. The fonts (Public Sans for text, Newsreader for the wordmark and titles) are vendored under `app/base/static/vendor/fonts` with their OFL licences and checksums; nothing is loaded from elsewhere. The footer links to the source code, as the AGPL asks.

## Tasks

A **task** (`app/tasks/`) is one piece of work one person does, such as collecting firewood: a title, a short description, a due date and a rough size (under an hour, half a day, a day or more), all but the title optional. It may belong to a resource, follow from a vote or come from a forecast shortage. Whether it is open, assigned, done or cancelled follows from its columns; a task is cancelled, never deleted. The rules are in `app/tasks/tasks.py`, with the same checks for every page and the chat that build on them:

| | Any member | Board and admin |
|---|---|---|
| Create a task | yes | yes |
| Take an open task | yes | yes |
| Give it to someone else | no | yes |
| Hand back a task they have | yes | yes |
| Mark it done | their own | any |
| Change or cancel it | if they created it and nobody else has it | any |

These are rights of the roles (`create_tasks`, `take_tasks`: members, board and admins; `assign_tasks`, `manage_tasks`: board and admins), so an admin can change them. Whoever marked a task done can undo that on the same day. A task that belongs to a resource can bring something to it: marking it done logs the amount brought as an added entry, by whoever marks it done, through Resources' `refills` part (`app/resources/refills.py`), and the task keeps that entry (`task.entry_id`) and shows it. Without an amount, what that person added to the resource earlier the same day and no other task has is linked instead, so nothing is logged twice; 0 says it brought nothing. The task stays done if its entry is undone later, and keeps it if it is reopened. A task can follow from a vote that ended with a winning answer (`task.proposal_id`, through Voting's `votes` part, `app/voting/followups.py`), never from one without a decision, and one vote can lead to several; COMMONS never creates one by itself. With Voting switched off, no task follows from a vote and none shows one. Of two people taking the same task at the same moment, one gets it and the other is told who has it. Creating, changing, assigning, handing back, finishing, reopening and cancelling a task each publish an event once committed. The tasks a member created, has or finished are in their data export.

**Tasks on the web** (`/tasks`, **Tasks** in the menu, `app/tasks/task_page.py`): the member's own tasks first, then the others that aren't done, with who has them, then those done in the last two weeks with who did them. Each line shows the title, who has it, the due day, the resource and the size; an overdue task is marked. "I'll do it" and "Done" are one tap from the list; for a task that can bring something, "Done" has a field for the amount, empty if it brought nothing. **New task** needs only the title; the description, due day, size and resource are optional, and the board and admins also choose who does it. A task's own page changes, hands back, cancels or reopens it, as far as the member may. The board (`/`) shows how many tasks are open and the next one that is due. The page of a vote that ended with a winning answer lists the tasks that follow from it and offers **Add a task** to whoever may create tasks (Tasks' `vote_sections` part); the task's page links back to the vote. The resources come from Resources (its `resource_names` part), so tasks work with Resources switched off. Every action is a form that posts and redirects, so the pages work without JavaScript.

**Tasks in the chat** (`app/tasks/chat.py`): in their private chat with COMMONS, a member can do what the Tasks page does. When a message names a task, the assistant sees that task and who has it; `tasks_to_do` lists the member's own tasks and the open ones nobody has yet, the five due first of each. It can take a task, finish or hand back one's own, move a due date (only whoever created the task, or the board), create one, and, for the board, assign one, always as the member, through the same functions and rights checks as the web. Taking, finishing and moving happen at once; finishing a task that can bring something needs the amount (0 for nothing) unless the member logged it earlier that day, so COMMONS asks first. When a member logs a refill in chat, COMMONS sees their own open tasks for that resource and can ask whether that finished one; creating and assigning tell others, so COMMONS first says what it understood and does it only after the member's yes in a later message. A task created in chat can follow from an ended vote, and COMMONS says which vote a task follows from. When a vote ends with a winning answer, the proposer's message about the result also asks whether something needs doing now, so they can answer with a task; the proposer gets that message even without a ballot. When more than one task could be meant, nothing happens and COMMONS asks which. `look_up` also knows who does a task, in any chat.

**Task messages** (`app/tasks/messages.py`), through Notifications, so quiet hours and each member's choices apply:

| When | Who is told |
|---|---|
| A task is given to someone | that person, with who gave it |
| A task is created and nobody has it | the COMMONS room, once, as a message that notifies |
| The day before it is due | the person who has it |
| The day after it was due | the person who has it |
| A day later | whoever gave it to them, or else created it |
| It is handed back | whoever gave it to them, or else created it |
| It is done | the same and the person who has it, and a quiet line in the COMMONS room |
| It is changed | the person who has it |
| It is cancelled | the person who has it, and whoever created it |
| It is taken from someone, or given to someone else | the person who had it |
| "Done" is undone | the person who has it |

Everyone a change affects hears of it, but nobody of what they did themselves, and after these reminders COMMONS says nothing more. A reminder is checked again when it goes out: a task finished, cancelled, handed on or moved in the meantime sends none, and a moved task is reminded for its new date. The person answers in the same chat: "done" finishes it, "I can't" hands it back. Whoever has a task can't move its due date; if they need longer, they hand it back or ask whoever created it.

## Events

An **event** (`app/events/`) is a meeting or a gathering: a title, a start, an end, a place, a host and an agenda. The place is one of the community's spaces, the link to a call, or both. Only the title, the start and the place are needed; an event can last several days, and one without an end counts until its day is over. The rules are in `app/events/events.py`, with the same checks for every page:

| | Any member | The host | Board and admin |
|---|---|---|---|
| Create an event | yes | | yes |
| Answer yes, maybe or no | if invited | yes | if invited |
| Change or cancel it | no | yes | any |

These are rights of the roles (`create_events`, `answer_events`: members, board and admins; `manage_events`: board and admins), so an admin can change them. All members are invited unless the host narrows it to a role, to some people, or both; everyone still sees the event. Whoever has answered stays invited.

Each member has one current answer (`event_answer`), which they can change until the event starts. With a yes they can bring guests from outside, as a number, unless the event is without guests. The host starts with a yes. An event can have a number of places, which counts the host and all guests: a yes that would go over it is refused, and there is no waiting list. The event's row is locked while someone answers, so of two people answering at the same moment only one gets the last place. Changing an event keeps the answers. An event is cancelled with a reason, never deleted. Creating, changing, cancelling and answering each publish an event on the bus once committed. The events a member hosts, was invited to by name or answered are in their data export.

**The space is reserved with the event.** An event in one of the community's spaces takes it from its start to its end (`event.space_until`). Without an end it is taken for 2 hours (`open_event_hours`, a setting), and COMMONS says until when. A second event in the space at the same time is refused before anything is saved, in chat as on the web, with the name of the event that is there, its host and its time. Moving the event moves the reservation, and cancelling it frees the space. The database refuses overlaps too (`ex_event_space_overlap`). A call needs no space.

**Events on the web** (`/events`, **Events** in the menu, `app/events/event_page.py`): what is coming first, then what is over. Each line shows the time, the place, the host, how many people come and the member's own answer, with **Yes**, **Maybe** and **No** one tap away; that tap keeps the number of guests given before. **New event** asks for the title, start and place; who is invited, guests and places are behind **More**. The page of one event shows the agenda and who answered what, takes the number of guests, and lets the host, the board and admins change or cancel it. The board (`/`) shows the next event with the member's answer. Every action is a form that posts and redirects, so the pages work without JavaScript.

**Events in chat** (`app/events/chat.py`), in the private chat with COMMONS and in a room: "what's on this week?", "who is coming on Friday?", "count me in", "yes, with two friends", "film night on Friday at 20:00 in the theatre", "is the theatre free on Friday?". An answer is taken at once and can be changed. Creating an event takes two messages, because everyone invited is told: COMMONS says what it understood and creates it after the member's yes. A yes to an invitation never creates an older draft. Day, time, space, the link to a call, the number of places and who is invited can be said in chat; changing and cancelling are on the web. Code finds the date from the day the member named, and refuses a date that is on another day of the week than the one they wrote.

**The invitation:** everyone invited gets one in their private chat, except the host, and answers it in words or by tapping ✅, 🤔 or ❌ under it (`app/notifications/taps.py`, the same way as an open vote). Reactions aren't encrypted, but who comes is no secret. An event for all members is also posted once in the COMMONS room; one for a role or some people is not. A post still waiting for the end of the quiet hours follows changes, and goes if the event is cancelled.

**Event messages** (`app/events/messages.py`), through Notifications, so quiet hours and each member's choices apply:

| When | Who is told |
|---|---|
| It is created, or someone is invited later | everyone invited, once, unless they have answered; the COMMONS room, if it is for all members |
| Two days before the start, once | everyone invited who hasn't answered, unless they were invited or told of a change less than a day ago, or it is full |
| Three hours before the start | everyone who said yes or maybe |
| Someone's yes or maybe turns into a no in the last day | the host |
| The time or the place changed | everyone who answered or has their invitation, with the old and the new |
| Something else changed | the host, if someone else changed it |
| It is cancelled | the host, and everyone who said yes or maybe or has their invitation and hasn't answered, with the reason |

Nobody is told of what they did themselves. A background check (`app/events/reminders.py`) queues the reminders, each once, so a restart sends nothing twice; an event that moves is reminded of again before its new start. If the quiet hours would hold the reminder back until the start, as for a breakfast at 08:00, it goes out the evening before. Whoever answers after the moment of the reminder doesn't get one. How early both go out is a setting (`asks_again_days` and `reminds_before_hours` under the configuration key `events`, in `app/events/settings.py`).

## Forecasts

`app/forecast/forecast.py` forecasts each active resource with a small classical model in numpy, no language model: exponential smoothing with a damped trend (Gardner and McKenzie; Holt's linear method when the damping is off, simple exponential smoothing for short series). It was among the most accurate methods in the M3 forecasting competition and runs in milliseconds. What it forecasts is daily use, not the level: use is a logged `use`, or the drop between a reading and the level before it, spread over the days in between (a reading above the previous level is an unlogged refill, not negative use). The series is the full days between the first and the latest log; with fewer than 4 it refuses and says why. The smoothing parameters come from a small grid search on one-step-ahead errors. For a `stock` resource with a warning level, the level is projected forward from the latest log, and the forecast gives the day it likely drops below that level with an 80 % range; `flow` resources get expected use per day. Every run is stored in `forecast_run` with its data basis (days, entries, period), parameters and result. It also keeps the weather and the number of people as known then: SMHI's forecast for each whole day (lowest, highest and mean temperature, rain, wind, cloud cover) and how many people the bookings have per night, from last night to the end of the forecast; only the number, never who. The model doesn't use these yet. They can't be collected later, so old runs must not be cleaned up. `past_days` in `app/forecast/conditions.py` gives them back per day; other code doesn't read them from the runs. Weather is SMHI's forecast for that day, usually from the day before, not a measurement. The app reruns a forecast when new logs arrive (checked every 15 minutes, `COMMONS_FORECAST_CHECK_SECONDS`) and at least daily. A new likely shortage goes to the COMMONS room once, as an alert, and again only after the forecast cleared or the date moved more than 2 days earlier. Members see the forecast when they ask the bot about levels.

## Votes

Any member proposes a vote under **Votes** (`/proposals`); every member votes in the browser with one tap. There is no discussion in COMMONS; on an open vote, other members get a link that opens a private chat with the proposer in their own Matrix app (a `matrix:` link, nothing is stored here). A proposal is a vote type, a question (max 140 characters), an optional short "why", Yes / No plus up to `voting.extra_options` alternatives, and for types that ask for one (spending) an amount or "amount unknown". The type (`voting.types` in the configuration: spending 1 day, rules & thresholds 3 days, use of space / events 2 days, all drafts for the board to confirm) sets when voting closes: at 23:59 community time on the day that full period ends, so a 1-day vote opened Monday at 10:00 closes Tuesday at 23:59 (always at least the full period). Once published nothing can change; the board or an admin can only cancel it, with a reason.

A proposer can tick **Propose anonymously**: their name then isn't shown on the vote, in chat or in the decision log, and there is no message link. The database still records who proposed it, so someone with direct database access can find out. Each member has one current vote, for an option or **Abstain**, and can change it until the vote closes; the old vote is kept, marked as replaced. **Ballots are secret**: pages show anonymous counts (for event votes only after the close) and turnout, and each member sees only their own choice, not even the board or the admins see more. Times are shown in the community's timezone (Europe/Stockholm). The Board tab shows the open vote that closes first.

The rules are copied from `voting` when the vote opens, so later changes don't affect a running vote. A vote closes when its window ends (the app checks every minute, so within a minute of 23:59) or as soon as every active member has voted or abstained. It **passes** when one option has more than the vote's passing share of the votes cast: `threshold_pct` (50 %) unless the proposer set a higher one when opening it (e.g. 66.67 for two thirds; never below 50 %, which the database also refuses), shown on every vote card; abstentions don't count as cast, and there is no quorum unless `quorum_pct` is set. Otherwise (a tie, no majority, nobody voted) it is **rejected** and can be proposed again right away. Past votes can be filtered by type and result, and link to their decision-log entries.

Opening, every vote and change, closing (with the counts) and cancelling are written to the signed decision log in the same transaction as the change itself. The `/log` page lists only votes opening, closing with their outcome, and being cancelled; it verifies the whole chain, including the entries it doesn't list.

**Checking the log.** Verifying the chain (on every load of `/log`, with its **Verify chain** button, `GET /api/log/verify`, and `python -m app.base.cli verify-log`) checks the hashes, links and signatures and also recounts every closed vote from the log alone (`app/base/chain_verify.py`): votes only between opening and close or cancellation, a first `vote.cast` and later `vote.changed` per member, a turnout that matches the members who voted, counts that add up, the rules it opened with, and an outcome that `tally` gives from the logged counts. Ballots are secret, so the replay can't tell whether a vote was moved from one option to another without changing the outcome; the page says so. Any member can download the whole log (`GET /api/log/export`, JSON Lines) and the public keys (`GET /api/log/keys`) and check them on their own computer with the same code, which needs only Python and `cryptography`: `python3 scripts/verify_log.py commons-decision-log.jsonl --pubkeys commons-log-keys.json [--anchor seq:hash ...]` (or `make verify-log LOG=… KEYS=…`). It exits 0 when the log verifies, 1 when it doesn't, 2 when the files can't be read. Tests: `tests/base/test_verify_log.py`.

**Checkpoints in the community room** (`app/base/anchors.py`). After every closed vote, and once a day when the quiet hours end (`rentals.quiet_hours_end`, 08:00 by default), COMMONS posts the log's latest entry number and fingerprint in the community room as `Decision log checkpoint 412:ab34…`, the form `verify_log.py --anchor` takes. Members' phones then hold copies the box can't take back: a cut or rewritten log, even one re-signed with the box's own key, fails against them. Each post is a signed `log.anchored` entry written in the same transaction as the room line; with no community room set nothing is posted. `python -m app.base.cli anchor-log` posts one by hand (e.g. at a release). Once a day a `ledger.digest` entry also seals the previous day's ledger entries (count, first and last id, SHA-256 of their canonical JSON; days without entries too, missed days caught up), so the ledger is tamper-evident as well. `/log` shows the last checkpoint and puts it into the verify command. Tests: `tests/base/test_anchors.py`. Vote entries say who voted, never what they chose. The pages call `app/voting/governance.py`, the same code the Matrix bot will use; PostgreSQL itself refuses a second current vote, a rewritten or deleted vote, an option from another proposal, and changes to a proposal's question, amount or rules. Tests: `tests/voting/test_governance.py`, `tests/voting/test_governance_schema.py`, `tests/voting/test_proposals_web.py`.

**Welcome.** When someone becomes a member (the first admin with `make bootstrap-admin`, an admin adding them, or their first sign-in), the bot opens an encrypted private chat with them and sends a welcome: what they can do there and how votes reach them. It waits up to 3 days for them to accept the invite, because an encrypted message can only be read by those already in the room. If a COMMONS room is set, the bot invites them to it at the same time. The welcome is a notification like the vote messages (kind `welcome`, once per member), so a bot restart loses none.

**Votes in the COMMONS room and taps.** When a vote opens, the bot posts it in the COMMONS room with an `@room` mention: the question, the options, the closing time and a pointer to the private chat. It has no emojis to tap, because the room never takes ballots: reactions there are public. It notifies everyone only if the bot may use `@room` there (power level 50). The result, or the reason for a cancellation, follows as a reply to that post. Each member also gets the vote, and the reminders, in their private chat with the bot, with the option emojis already added. Tapping one is their ballot, sent to `POST /internal/votes` and cast with the same `governance.cast_vote` as the web (channel `matrix`); a reply to that message is read by the assistant together with the message, and it votes with its `vote` tool. Another tap or reply changes the vote until it closes. Ballots and their confirmations are kept out of the chat history given to the local model. Removing a tap keeps the vote, and the bot says how to change it. Taps from non-members, deactivated members, after the close or too many per minute (`COMMONS_TAP_RATE_PER_MINUTE`, default 20) are refused politely. The app keeps which Matrix message shows which vote on its notification (`chat_message_id`), so a tap only counts on the vote message sent to that member. The COMMONS room is never treated as a private chat, even if only one member and the bot are in it: no vote messages go there, and taps, replies and typed votes from it are not ballots.

**Votes in Matrix.** In a direct chat with `@commons`, members ask about votes and vote in their own words; the assistant's `vote` tool records the ballot with the same `governance.cast_vote` as the web (channel `matrix`), and voting again changes it. **Starting a vote** ("let's vote on whether we should buy another theatre") takes two steps, because everyone is told at once (`app/voting/chat_proposal.py`, `app/base/drafts.py`). With `draft_vote` the model fills in the question, the options (Yes / No if none), the vote type, and the reason and amount if the member gave them; code writes them down as the member's draft and the model shows it. `open_vote` opens it through the same `governance.open_proposal` as the website, but only a draft from an earlier message: however the model reads a message, a vote never reaches everyone before the member has seen it. If COMMONS has written to the member about something else since the draft, a yes that neither names the draft nor replies to its message opens nothing yet: COMMONS asks which one is meant. The same goes for a task waiting for a yes. A passing share other than the default is set on the website. Board members and admins can cancel a vote with its number and a reason (`cancel_vote`), with the same `governance.cancel_proposal` permission check and decision-log entry as on the web. The decision log keeps the reason exactly as written. In group rooms votes can be listed, but there is no `vote` tool, because the message would reveal the choice; ballots are kept out of the chat the model reads later. The bot also messages each member directly: when a vote opens (everyone, including the proposer), on the closing day at `voting.reminder_times` (default 09:00 and 18:00 Swedish time, only members who haven't voted, and never outside `voting.reminder_window`, default 08:00 to 22:00) and when it closes or is cancelled (with the signed result). COMMONS writes each message itself, for that member, from the vote's facts (question, reason, options, closing time, the signed result), like any message it sends (see "Messages from COMMONS"). Each message to a member can be answered by tapping 1️⃣, 2️⃣ … on it. A member who has no direct chat with the bot gets an encrypted invite and receives messages once they accept it. Each member's message is a notification, written in the same transaction as the change, so a bot restart loses none; the bot checks for new ones every 15 seconds through the internal API. A reminder is not sent to someone who has voted since it was queued.

## Chat assistant with the local model

Members chat with `@commons:<domain>` in Element, in their own words; there are no commands to learn. The bot (`bot/`) only relays messages to the COMMONS app (`POST /internal/assistant`). The app (`app/base/assistant.py`) hands each message to SmolLM3-3B in llama.cpp as an agent: a LangChain agent loop (`create_agent`, on LangGraph) in which the model decides itself whether to look something up, calls tools, reads what they return, takes further steps and then writes the reply. Its last message is the reply. It takes at most 6 steps per message.

The model gets a short general instruction (`ASSISTANT_SYSTEM_PROMPT` in `app/i18n/en.py`), and with the chat the time and whether others can read the room. The instruction is the same for every message: it comes before the tool list, so llama-server keeps the tool list cached instead of reading it again, which would take about half a minute on a CPU. Everything else it finds out through its tools. Each tool has a name, a description and typed arguments; the features add their own (`chat.py` in each feature, see `app/base/chat_parts.py`):

| Tools | What they do |
| --- | --- |
| `look_up` | What COMMONS knows about a name: a resource, a thing to rent, a vote |
| `community_guide` | The community's guide, or the part about a topic |
| `my_profile`, `change_my_name` | The member's name, roles, contributions and badges; their own name |
| `weather` | The forecast, when weather is set up |
| `resource_levels`, `recent_entries`, `log_entry`, `correct_entry` | Levels and entries; write down, correct or undo an entry |
| `things_to_rent`, `my_rentals`, `rent`, `change_rental`, `end_rental` | Rentals of spaces, vehicles and tools |
| `votes`, `vote`, `draft_vote`, `open_vote`, `cancel_vote` | Open votes; vote, draft a vote and open it after the member's yes, cancel one (board and admins) |

Every tool acts as the member who is writing, through the same service functions and permission checks as the web (`channel=matrix`); no tool takes another member as an argument. A tool is only offered when it can be used: the ledger's when there are resources, `draft_vote` and `open_vote` to members who may propose, `cancel_vote` to the board and admins, `vote` only in a direct chat, and nothing of a feature that is switched off. What a tool returns is written by code from the database: levels, entry numbers, who has what, when a thing is free next. When something is unclear or not possible, the tool says so and the model asks the member. A ballot's confirmation is the reply as code writes it.

The descriptions name what this community has: its resources with their units, its things to rent and its vote types. SmolLM3 often writes a tool call as plain JSON instead of marking it with its `<tool_call>` token; that is read as the call it is (`app/base/written_calls.py`), for the tools it was offered.

To teach COMMONS something new, add a tool, or make a tool's name, description or answer clearer. There are no instructions for particular situations.

**The chat** (`app/base/chat_memory.py`). COMMONS keeps each chat as the model saw it, in LangChain's own message format, in the `chat_message` table: the member's messages, the replies, and the tool calls in between with what the tools answered. The next message reads the chat so far as the model's own earlier turns, so it sees what it did and how ("Booked: #4" came from `book_stay`), and "I need it until 18:00" right after renting the saw means the saw. A member's private chat is one chat, whichever room it is in; a shared room is one. What COMMONS sends by itself (a reminder, a vote, a question about arriving) is the next turn of the same chat, so an answer to it continues it. LangChain trims what the model reads to the latest messages, starting at a person's message. In a shared room the message also says who writes, and what others said in the room since COMMONS last answered there, as the bot read it from Matrix. Chats are kept for `kept_days` of the `chat` setting (30 by default); a member's chat is in their data export and goes when they are deleted. A turn in which a member votes is never kept: how a member voted stays out. When the model server is down, the assistant says so.

**Measuring it.** `tests/conversations.yaml` holds whole chats, private ones and ones in a shared room, and what a thoughtful person would do. Each is played from its first message through the app (`tests/played_chat.py`): members write as the bot passes it on, time passes and the app's own checks send what is due, and COMMONS says everything itself. `pytest -m llm -s tests/test_conversations.py` runs them against the real model, prints the chat and each tool call, and checks what changed in the database. Every normal test run plays the beginnings without the model, so a chat that waits for a message COMMONS no longer sends fails. What the model must never be able to do, whatever it calls, is tested without it in every run (`tests/test_red_team.py`).

What it can do so far:

- **Resources:** write down what was used, added or measured ("we used 2 m³ of firewood", "water tank reading 800 l", "we burned 1,5 m³ wood yesterday at 21:00"); the resource is found by its name or chat words and the unit is checked. The level of a resource with the age of the last reading, who logged it, a warning below the threshold and the forecast, or all resources in one short line each; the last entries of a resource with their numbers (`#12`), corrections and notes. Undo or correct an entry: without a number the member's own newest entry from the last 24 hours; inside 15 minutes the author's entry is edited, later (or when an admin fixes someone else's entry by number) a correction is added and the original stays. Whoever logged an entry hears in their private chat when an admin corrects or undoes it (`app/resources/entry_messages.py`).
- **Rentals:** see what can be rented, who has it and who had it last; rent now or later, with a note and, for a vehicle, where to (without an end it lasts the community's rental length, 2 hours by default, and the reply says until when); keep it longer; end it (bring it back, or cancel a rental that hasn't started). The model gives times as `YYYY-MM-DD HH:MM` in the community's time zone. On a conflict nothing is rented, and the tool says who has the thing and when it is free next for as long.
- **Votes:** list the open votes (in a direct chat with the member's own choice), vote, start a vote with its question, options, type, reason and amount, and for the board and admins cancel a vote with a reason.
- **The member:** name, account, roles, contributions and badges; change their own name, in COMMONS and in the chat.
- **The guide and the weather** at the Outpost, from SMHI open data, fetched every 30 minutes through the egress proxy; only the coordinates leave the box (see `docs/SECURITY.md`).
- **Anything else** is a conversation.

### Messages from COMMONS

Everything COMMONS says by itself, in the COMMONS room or in a member's private chat with the bot, is one row in the `notification` table (`app/notifications/outbox.py`): who gets it (a member, or nobody for the room), what kind it is, what it is about, and any fact that can't be read back later, such as the amount before an edit. It is written in the same transaction as the change it is about, so it exists exactly when the change does and a bot restart loses none.

- **Whoever it affects hears of it.** When someone changes, cancels, reassigns or corrects something that is another member's (their stay, rental, task or entry), that member gets a private message saying who did it and what it was before. Nobody gets a message about what they did themselves.
- **Quiet hours:** nothing goes out between 22:00 and 08:00 by default (the Rentals setting `quiet_hours_start` / `quiet_hours_end`), alerts included; a message written at night goes out when they end.
- **Choices:** a member can switch a kind of message off (`notification_preference`); without a choice it is on. There is no page for it yet.
- **COMMONS writes them.** The row holds only what happened, as facts written by code from the database (a vote's question and options, the end of a rental, a resource level). When it is time to send, the same assistant that answers members writes the message in its own words, as the next turn of the chat (the member's private chat, or the COMMONS room), as it would a reply. For this it may only look things up (`look_up`, `community_guide`, `weather`), never act. The text is stored with the row before it is sent, so a resend says the same thing. While the model is down, nothing is sent; the message waits.
- Private messages get their facts when they go out, so a vote invitation for a vote that has ended, or a message to someone who has left, is not sent. Room facts are taken at the change and say what was true then.

### The COMMONS room

One shared Matrix room where everyone sees what happens, without being pinged for it:

- Every ledger write (log, edit, correction, undo) becomes one line for the room, in the same transaction as the change (`app/notifications/feed.py`). Code takes the facts from the database; COMMONS writes the post.
- The bot follows `GET /internal/events`, a Server-Sent Events stream with the service token (blocked by Caddy like all of `/internal`). It reconnects with `Last-Event-ID` and the app replays what it missed, so a bot restart loses nothing; its position is kept in the bot's volume. The bot never reads the database.
- Updates are posted as **notices** (`m.notice`), which Matrix' default push rules don't notify for: members see an unread count, not a ping. Lines within 20 seconds go into one message; a fix to an entry the bot posted in the last 15 minutes **edits that message** instead of posting again; later fixes get their own line. After a long outage, replayed lines older than a day are skipped.
- **Low-level alerts:** when a write takes a resource below its `shortage_threshold`, the room gets one normal message (so members are notified), written by COMMONS from the level and the threshold. No more alerts until the level is back at or above the threshold, which gets a quiet line; the next drop alerts again. Edits, corrections and undos count like any write. The alert state is the newest `ledger.level_low` / `ledger.level_ok` line of that resource, so it survives restarts.
- The **room topic** shows the current levels ("COMMONS levels: Water 1,850 l · Firewood 1 m³ (from 0) (low)"). The bot needs moderator rights in the room for that and says so once if it doesn't have them.

Setting it up: create a room, invite `@commons:<domain>`, give it moderator rights (Room settings → Roles & Permissions), and as an admin write **"COMMONS, use this room for updates"** in it. Only admins can choose the room; the choice is stored in `config_kv` and signed into the decision log as `config.changed`. Tests: `tests/notifications/test_feed.py`, `tests/notifications/test_outbox.py`, `tests/test_bot_feed.py`.

On 4 cores of a current laptop CPU a message takes about 4 seconds, and a message with a look-up and an action about 10; only the first message after a restart reads the tool list in full, which takes about half a minute. The model uses about 2.4 GB of RAM. llama-server reads SmolLM3's chat template from `deploy/llm/smollm3.jinja`, which passes tools and tool calls the way the model was trained on them. Tests: `tests/base/test_assistant.py`, `tests/resources/test_ledger_tools.py`, `tests/rentals/test_rental_tools.py`, `tests/voting/test_vote_tools.py`, `tests/test_red_team.py`, `tests/test_bot.py`; the live model with `pytest -m llm` (set `COMMONS_TEST_LLM_URL` and `COMMONS_TEST_LLM_KEY`).

## Documentation

- Security controls and threat model: [docs/SECURITY.md](docs/SECURITY.md)
- Backups and restore: [docs/BACKUP.md](docs/BACKUP.md)
- Data model diagram: [`docs/data-model.drawio`](docs/data-model.drawio)
- Network overview: [docs/network-diagram.md](docs/network-diagram.md)
- Trusting the internal certificate on a phone: [docs/phone-certificate-setup.md](docs/phone-certificate-setup.md)

## License

Copyright (C) 2026 The Outpost Network and COMMONS contributors.

COMMONS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text.

SPDX-License-Identifier: `AGPL-3.0-or-later`
