# rns-apps

A BBS-style [NomadNet](https://github.com/markqvist/NomadNet) page node for
[Reticulum](https://reticulum.network): amateur radio and emergency
communications apps, browsable from MeshChat, NomadNet, or any Reticulum page
browser.

Sister project of [bpq-apps](https://github.com/bradbrownjr/bpq-apps), which
serves the same apps to packet radio users over a BPQ node. rns-apps ports them
to NomadNet's page model, using the visitor's Reticulum identity in place of a
login.

## Visit MaineLAN Gateway

MaineLAN Gateway runs rns-apps for the Reticulum community. Here is its home
page in NomadNet:

![MaineLAN Gateway home page, with a Maine logo and the first menu sections](docs/mainelan-gateway.png)

Reticulum page address:

```text
5e2d91eae6e8a721f7f4bed26846aa50:/page/index.mu
```

## Apps

| App | Page | Description |
|-----|------|-------------|
| Menu | `index.mu` | Categorized app menu, the node's home page |
| Register | `register.mu` | Pick a handle; optional name, callsign, location |
| MSG | `msg.mu` | Message boards: threads, replies, reply-with-quote, unread markers; sysop lock/pin/move/delete |
| MAIL | `mail.mu` | Private mail by handle: threaded, quoting, block list, optional LXMF notice |
| FILES | `files.mu` | Downloads in categories and sub-categories; uploads by LXMF with sysop approval |
| SEARCH | `search.mu` | Search board threads, posts and files |
| Sysop | `sysop.mu` | Boards, file areas, node categories, pending uploads, users, mutes (sysop identities only) |
| WALL | `wall.mu` | Community one-liners: post, read, delete your own |
| HAMQSL | `hamqsl.mu` | Solar data and HF/VHF band conditions (hamqsl.com) |
| SPACE | `space.mu` | NOAA SWPC space weather reports |
| WX-ME | `wx-me.mu` | NWS Maine/New Hampshire text products |
| QRZ | `qrz.mu` | Callsign lookup: QRZ.com XML API (`qrz_user`/`qrz_password`), else HamDB (US FCC data) |
| DICT | `dict.mu` | Dictionary (dict.org: WordNet, GCIDE, ...) |
| WX | `wx.mu` | NWS weather for any US place: conditions, forecast, alerts, AFD, HWO |
| REPEATER | `repeater.mu` | RepeaterBook search by state or near a ZIP/grid/callsign (needs `repeaterbook_token`) |
| CALENDAR | `calendar.mu` | Club events from a public iCal feed (`ical_url`) |
| NEWS | `news.mu` | RSS/Atom headlines from `feeds.json`, summaries, readable full articles |
| WIKI | `wiki.mu` | Wikipedia and sister projects: search, read, random |
| ANTENNA | `antenna.mu` | Antenna calculators, US band plan, formulas, shared antenna database |
| HAMTEST | `hamtest.mu` | Practice license exams (Technician, General, Extra) with the NCVEC question pools |
| PREDICT | `predict.mu` | HF band and hour estimates between any two places, from live solar data |
| GOPHER | `gopher.mu` | Gopher browser: menus, text files, search, bookmarks (public hosts only) |
| FORMS | `forms.mu` | ICS-213, radiogram, net check-in, SKYWARN strips and more, filled one field per page; saved on the node and delivered over LXMF |
| NODES | `nodes.mu` | Shared directory of NomadNet nodes and pages: up to three categories each (sysops manage the list), stars, edit, last heard, sysop-confirmed visits, add from recently heard announces |
| WWW | `www.mu` | Text web browser: URLs or search words, followable links, public hosts only |
| About | `about.mu` | Node info |
| STATS | `stats.mu` | Gateway interfaces, neighbors, announces received (see [Gateway stats](#gateway-stats)) |

In **NODES**, “Last heard” is the most recent announce from the node. “Last reached” is a sysop’s report for that specific page. After a successful visit, return to the listing’s **info** page and choose **Confirm my visit**. The directory keeps just the latest confirmation time, accepts one per page per day, and never polls destinations or logs visitors’ clicks. “No report” says nothing about availability.

Every bpq-apps menu app is ported except AI and BATTLESHIP. Two need node configuration in `config.json`: `repeaterbook_token` (REPEATER) and `forms_deliver_to` (FORMS LXMF delivery). `node_categories` in `config.json` only seeds the NODES category list the first time the database is created or upgraded; after that, sysops manage categories on the Sysop page.

**Offline-first:** every app that pulls from the internet caches what it gets
and serves the cached copy, clearly marked, when the source is unreachable.

## Identity

Reticulum has no logins. When a visitor chooses to **identify** to the node,
pages receive their public identity hash. rns-apps uses that to:

- let them register a handle once, with optional name, callsign and location
  (self-reported, not verified; only the handle is public),
- attribute wall posts and allow deleting their own,
- recognize sysops (identity hashes listed in `config.json`).

Anonymous visitors can read everything; writing needs identification.

## BBS features

- **Handles and sysops.** A visitor registers a handle; boards, mail and uploads
  need one, reading and downloading don't. Sysops are identity hashes listed in
  `config.json` `"sysops"` and are never decided by handle (see AGENTS.md).
- **Boards and mail** live in SQLite (`/data/apps/bbs.db`). Composing is a draft
  built one paragraph at a time, because micron text boxes are single-line.
- **Files**: put files in `/data/files/incoming` and import them on the sysop
  page, or let users upload. Downloads are served by NomadNet itself
  (`/file/a<area>/<name>`), so they work in NomadNet, MeshChat and Sideband.
- **Uploads**: a registered user taps "Message me to start an upload" on the
  Files page; the node sends them an LXMF message and they reply with the file
  attached. Files are limited to 2 MB (`upload_max_bytes`), 10 MB per user per day
  and 50 waiting; executables and archives are scanned with ClamAV (`clamd_host`,
  `clamd_port`, `clamd_scan` = executables | all | off). A sysop approves each
  file into an area and the uploader gets a notice.
- **Backups**: `tools/backup.py` runs daily from the LXMF daemon and writes
  `/data/backups/bbs-*.tar.gz` (a consistent `bbs.db` snapshot, profiles, config,
  secrets and files; newest 7 kept, `backup_keep`/`backup_dir`). Copy that
  directory off the machine for protection against disk loss.

## Running it

rns-apps runs as a Docker container that connects to an existing Reticulum
node (for example a transport node with a `BackboneInterface` or
`TCPServerInterface`) over TCP.

The image is published to GHCR for amd64 and arm64 (Raspberry Pi):
`ghcr.io/bradbrownjr/rns-apps:latest`. It only contains NomadNet, RNS and the
entrypoint; the pages are bind-mounted, so you can edit them without a new image.

```bash
# Sync the app code to the Docker host
RNS_APPS_HOST=root@your-unraid ./deploy.sh

# Run it (or use docker/unraid-template.xml on Unraid)
docker run -d --name rns-apps --restart unless-stopped \
  -v /mnt/user/appdata/rns-apps/app:/opt/rns-apps:ro \
  -v /mnt/user/appdata/rns-apps/data:/data \
  -e NODE_NAME="Your Callsign BBS" \
  -e GATEWAY_HOST=your-reticulum-node -e GATEWAY_PORT=4242 \
  ghcr.io/bradbrownjr/rns-apps:latest
```

Then copy `config.example.json` to `data/apps/config.json`, and set the node
name and your identity hash as sysop. In MeshChat, your identity hash is shown
on the identity/settings page. The node's address, the hash you share with
others, comes from:

```bash
docker exec rns-apps python3 /opt/rns-apps/tools/node_info.py
```

Updating pages is just `./deploy.sh`. Code is bind-mounted read-only, so
changes are live on the next request.

| Variable | Default | Purpose |
|----------|---------|---------|
| `NODE_NAME` | `rns-apps` | Name in the node's announces |
| `GATEWAY_HOST` | (required on first run) | Reticulum node to connect through |
| `GATEWAY_PORT` | `4242` | Its TCP/Backbone port |
| `ANNOUNCE_INTERVAL` | `360` | Minutes between announces |
| `PAGE_REFRESH_INTERVAL` | `5` | Minutes between rescans for new page files |

### Gateway stats

STATS always shows announces received and nodes heard. To add the gateway's
interfaces and neighbors, let this node read the gateway's status:

1. Print the identity to allow:
   `docker exec rns-apps python3 /opt/rns-apps/tools/gateway_stats.py --identity`
2. In the gateway's Reticulum config, under `[reticulum]`, add these lines and
   restart it:
   ```
   enable_remote_management = Yes
   remote_management_allowed = <hash from step 1>
   ```
3. Put the gateway's transport instance hash (last lines of `rnstatus` on the
   gateway) in `config.json` as `gateway_transport_id`.

The allowed identity can read interface status and the path table. It cannot
change anything. Client addresses are dropped before the stats are saved. The
key is `/data/gateway-stats/identity`, outside the nightly backup.

## Writing a page

Pages are executable Python files in `pages/` that print
[micron](https://github.com/markqvist/NomadNet). Use the helpers in
`lib/rnsapps.py`:

```python
import rnsapps as ra

def render():
    name = ra.display_name(ra.identity())
    return "\n".join([ra.heading("Hello"), "Hi {}!".format(ra.esc(name)), ra.nav()])

if __name__ == "__main__":
    ra.run(render)
```

Test locally the way NomadNet runs it, with only `PATH` and request variables:

```bash
env -i PATH="$PATH" RNS_APPS_DATA=/tmp/rnsdata remote_identity=<32 hex> var_p=2 pages/wall.mu
```

Or fetch it over Reticulum from inside the container, exactly as a visitor would:

```bash
docker exec rns-apps python3 /opt/rns-apps/tools/rns_fetch.py \
  --rnsconfig /data/reticulum <node hash> /page/index.mu "/page/space.mu?var_r=wwv"
```

See [AGENTS.md](AGENTS.md) for the full conventions.

## License

CC0 1.0 Universal, same as bpq-apps.
