# Agent Instructions — rns-apps

Shared memory for any AI assistant working on rns-apps. Sister project of
[bpq-apps](https://github.com/bradbrownjr/bpq-apps): the same apps, served as
NomadNet pages over Reticulum instead of a BPQ terminal session.

---

## Always / Never Memory Protocol

- If the user says **"always"**, **"never"**, **"remember"**, or **"don't"**,
  add it here as a permanent rule.
- Remove or update rules that turn out to be wrong.

---

## How pages run (read this first)

NomadNet runs an **executable** file in `pages/` once per request and serves
its stdout as micron. This is request/response, not a terminal session:

- **No stdin, no `input()`.** Every interactive loop in a bpq-apps app becomes
  a page plus links/forms that call the page again with variables.
- **Environment is only `PATH`** plus `remote_identity` (if the visitor
  identified), `link_id`, `field_<name>` (submitted fields) and `var_<name>`
  (link variables). No `HOME`, no custom env. Paths are resolved from the
  script's own location (`lib/rnsapps.py` handles this).
- **stderr is discarded.** Always go through `ra.run(render)`, which logs
  exceptions to `/data/apps/errors.log` and shows a short error page.
- New page files are found on the next rescan (`PAGE_REFRESH_INTERVAL`,
  5 min). Edits to existing pages are live on the next request.
- MeshChat and NomadNet both pass `field_*` and `var_*`; test with both
  clients when changing forms.

## Architecture

```
apps.json           Menu registry (categories -> name/description/page; page null = "soon")
lib/rnsapps.py      Shared helpers: request vars, identity, micron, cache, locking, run()
pages/*.mu          Executable Python pages (index.mu = home menu)
tools/              rns_fetch.py (fetch pages over Reticulum), node_info.py (node address), lxmf_sender.py (delivers submitted forms over LXMF; started by the entrypoint), gateway_stats.py (STATS numbers, run by lxmf_sender.py; never save raw gateway status, it holds client IPs)
data/               Static assets shipped with the code: forms/*.frm, question_pools/, regions.json (runtime data is /data/apps, not here)
feeds.json          RSS/Atom feeds for NEWS
docker/             Dockerfile, entrypoint.py (writes configs), Unraid template
.github/workflows/  docker.yml publishes ghcr.io/bradbrownjr/rns-apps (amd64+arm64) on docker/ changes
deploy.sh           tar-over-ssh sync to the Docker host (--build: local test image only)
/data (container)   nomadnet/, reticulum/, apps/ (config.json, users.json, wall.json, cache/)
```

Identity replaces the BPQ callsign: `remote_identity` is the key,
`users.json` maps it to a self-reported profile (register page): `handle`
(required, public) plus optional `name`, `callsign`, `location` (sysop-visible
only). Most visitors are not hams, so never require a callsign to use an app;
use `ra.callsign_for(ident)` and ask for one when an app needs it.
Sysops are identity hashes listed in `/data/apps/config.json`.
One person may use several devices (several identities): Register links a
device to an account with a three-word code, stored in `devices.json`.
`ra.identity()` already returns the account, so pages never handle aliases;
use `ra.device_identity()` only when the physical device matters.

---

## Sysop and identity security

- A sysop is an identity hash in `config.json` `"sysops"`. RNS verifies the
  identity by signature when a client identifies, and pages only see it as the
  `remote_identity` environment variable; client-sent values arrive as
  `var_*`/`field_*` and can never set it. So a sysop can't be impersonated by
  choosing a handle or crafting a link.
- **NEVER** decide authority from a handle. Use `ra.is_sysop(ident)`.
- Show `ra.sysop_badge(ident)` (derived from identity) next to names.
- Reserve a sysop's handle with `config.json` `"sysop_handles": {"<id>": "Name"}`.
- Destructive links ask for confirmation (`ok=1`).
- **ALWAYS** put `**ra.token_vars(action, target)` on every link or submit that
  changes something, and check `ra.token_ok(action, target)` before acting.
  Without it a page on another node can link to the action and run it as the
  visitor.
- Keep the sysop's private identity file safe; whoever holds it is the sysop.

## ALWAYS / NEVER Rules

- **ALWAYS** commit and push completed work to GitHub, without asking. Stage
  only files belonging to the task; preserve unrelated working-tree changes.
  Check commits for private details first: the repo is public.
- **ALWAYS** record files copied from bpq-apps (or another sibling repo) in
  `PROVENANCE.md` in the same change. When fixing a bug in a copied or
  ported file, check the bpq-apps counterpart and send the same fix there
  as a pull request (bpq-apps nodes self-update from `main`, so never push
  to its `main` directly). bpq-apps must stay Python 3.5 compatible and
  7-bit ASCII.

### Output
- **ALWAYS** escape untrusted text with `ra.esc()` (backtick and backslash are
  micron control characters). Wrap fetched preformatted text in `ra.literal()`.
  `ra.esc()` output is also safe at the start of a line (`#`, `-`, `<`, `>`).
- **ALWAYS** build forms with `ra.input_field`, `ra.submit` and `ra.field`. They
  prefix field names, because MeshChat drops fields called `name`, `title`,
  `location` and others.
- **NEVER** pass `ra.esc()` output to `ra.link`, `ra.submit` or
  `ra.input_field`. Link labels and field values can't be escaped in micron:
  `ra.link` swaps brackets and backticks for lookalikes, `ra.input_field` shows `>` as `›`
  (`ra.field` turns it back), and link variable values are percent-encoded
  (`ra.var` decodes them). Hand-built links use `ra.link_label()`.
- **ALWAYS** start pages with `#!c=0` (done by `ra.run`) so clients don't cache
  dynamic output.
- **ALWAYS** keep pages small; Reticulum also runs over LoRa and packet. No
  images, no giant tables, paginate long lists.
- **NEVER** rely on newer micron features (tables, collapsible sections,
  partials) without checking MeshChat renders them.
- **ALWAYS** end pages with `ra.nav()` so there's a way back to the menu.

### Code
- **ALWAYS** stdlib only in `pages/` and `lib/` (the image ships nomadnet/rns,
  but pages must not need them).
- **ALWAYS** fetch through `ra.cached()` with a TTL and offline fallback;
  network timeouts must never break a page.
- **ALWAYS** use `ra.locked(name)` around read-modify-write of data files.
- **ALWAYS** require `ra.identity()` for anything that writes data, and
  rate-limit per identity.
- **ALWAYS** keep `VERSION` and the docstring `Version:` in sync per file.
- Inside a container, `/proc/uptime` is the host's uptime. Use PID 1's start
  time for node uptime (see `about.mu`).
- **NEVER** center (`` `c ``) a literal block or ASCII art: clients center every line on its own and shear the art. Left-align and indent it by hand. `` `= `` is micron's `<pre>`.
- **NEVER** commit real IPs, hostnames, identity hashes or `config.json`;
  use placeholders (see `config.example.json`).
- **NEVER** put `--` inside an XML comment in `docker/unraid-template.xml` (e.g. a
  `--build` flag). It makes the XML invalid, and Unraid then silently skips the
  template: `rebuild_container` does nothing and the UI's Edit page breaks.
- Pin package versions in `docker/Dockerfile` and check them on OSV.dev
  before bumping.

## Release checklist

1. `python3 -m py_compile pages/*.mu lib/*.py` (deploy.sh does this too)
2. Run changed pages locally:
   `env -i PATH="$PATH" RNS_APPS_DATA=/tmp/rnsdata remote_identity=<hex> var_x=y pages/<page>.mu`
3. Bump the page's `VERSION`, update `CHANGELOG.md`
4. Commit, push, `RNS_APPS_HOST=root@<host> ./deploy.sh`
5. Verify over Reticulum: `docker exec rns-apps python3 /opt/rns-apps/tools/rns_fetch.py --rnsconfig /data/reticulum <node hash> /page/<page>.mu`
6. Changes under `docker/` publish a new image via Actions; then pull and recreate the container

## Terminal client testing on the Debian dev LXC

NomadNet is installed with pipx (`~/.local/bin/nomadnet`). A separate,
non-sysop test identity and Reticulum connection live in
`~/.config/rns-apps-test/{nomadnetwork,reticulum}`. These are local runtime
files: do not commit their contents or copy the identity. The test profile
does not automatically announce at startup or sync LXMF. It connects to the
existing MaineLAN backbone and identifies to the saved gateway on connection;
do not change the user's default client profile.

The dedicated `rns-apps-test` tmux server can keep the client running between
tests. Start it if it is not already running:

```bash
tmux -L rns-apps-test new-session -d -s nomadnet -x 120 -y 40 \
  'nomadnet --textui --config "$HOME/.config/rns-apps-test/nomadnetwork" --rnsconfig "$HOME/.config/rns-apps-test/reticulum"'
tmux -L rns-apps-test capture-pane -p -t nomadnet
```

When running inside Herdr, `herdr --skill` gives the current pane-control
instructions. Create a sibling pane without taking focus, attach it using
`tmux -L rns-apps-test attach-session -t nomadnet`, and use Herdr pane
`send-keys`, `send-text`, and `read` to drive it. Use the pane ID returned by
Herdr; do not assume a fixed ID. A narrow split can make NomadNet's two-column
interface difficult to read. For a 120-column test screen, run
`tmux -L rns-apps-test set-window-option -t nomadnet window-size manual`
and `tmux -L rns-apps-test resize-window -t nomadnet -x 120 -y 40`, then
inspect the full screen with `capture-pane`. To leave the client running,
detach with tmux's `Ctrl+B`, `D` before closing a pane you created.

In a fresh client, select **Network** (Tab, Right, Enter from Conversations),
Tab into the browser, then Ctrl+U to enter `<node-hash>:/page/index.mu`.
Obtain the current node hash locally with the existing node-info workflow;
do not commit it. For another page, Ctrl+U, Ctrl+A, Ctrl+K, enter the new URL,
and press Enter. Inspect the rendered page and exercise its links and forms;
the About page shows whether the gateway sees the test identity. Other nodes
may still see this client as a guest. Use a non-sysop test identity and avoid creating live posts or other
persistent data unless the task calls for it. The terminal client verifies
NomadNet rendering; it does not replace MeshChat testing or the Reticulum
fetch in the release checklist.
