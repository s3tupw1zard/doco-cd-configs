# Docker volume backup, restore and migration

Host-level scripts that archive every Compose volume of the doco-cd stacks,
restore them with owners, permissions, ACLs and xattrs intact, and migrate them
to another server.

**Nothing here has been run against a live Docker daemon.** The scripts were
exercised offline against a Docker CLI stub with real `tar`, ACLs and xattrs;
see [Verification status](#verification-status). Treat the first real run as a
drill on a canary volume.

## Why not a backup container

- doco-cd has no shell by design and only runs Compose lifecycle hooks, so it
  cannot drive `tar` itself.
- A permanently running privileged container that mounts every volume and the
  Docker socket is a larger attack surface than a script an operator starts by
  hand.
- `docker compose down -v` deletes the volumes. Never use it to migrate.
  ([README](../README.md))

The scripts therefore run on the host as root, start a pinned, network-less
helper container per volume (`debian:12-slim`, GNU tar, `find`, `gzip`), and
stop again when done.

## Volume inventory

Named volumes are `<compose project>_<volume key>`; the project name comes from
the `name:` field of the deploy descriptor (`.doco-cd.main-devnode.yaml`).

| Volume | Project | Container path | Content |
|---|---|---|---|
| `litellm_postgres` | litellm | `/var/lib/postgresql/data` | LiteLLM database: virtual keys, spend logs |
| `litellm_pgvector` | litellm | `/var/lib/postgresql/data` | LiteLLM PGVector store |
| `litellm_lens_clickhouse` | litellm | `/var/lib/clickhouse` | LiteLLM Lens traces |
| `librechat_rag-db` | librechat | `/var/lib/postgresql/data` | LibreChat RAG database |
| `librechat_mongodb` | librechat | `/data/db` | LibreChat main database |
| `librechat_meilisearch` | librechat | `/meili_data` | LibreChat search index |
| `librechat_images` | librechat | `/app/client/public/images` | Generated and uploaded images |
| `librechat_uploads` | librechat | `/app/uploads` | User uploads |
| `librechat_logs` | librechat | `/app/api/logs` | Application logs |
| `librechat_skills` | librechat | `/app/skill` | Skills |
| `librechat_data` | librechat | `/app/data` | Application data |
| `searxng_cache` | searxng | `/var/cache/searxng` | Cache, rebuildable |
| `searxng_valkey` | searxng | `/data` | Valkey persistence |
| `doco-cd-main-devnode_data` | doco-cd-main-devnode | `/data` | Controller state, repo clones, locks |
| `doco-cd-updater-devnode_updater-data` | doco-cd-updater-devnode | `/data` | Updater state |

Traefik has no named volume (only a read-only `docker.sock` bind). Crawl4AI has
no volume (tmpfs only). Application configuration binds are read-only files
tracked in git and are not part of a volume backup.

Discovery is recursive: `docker volume ls --filter label=com.docker.compose.project`
plus the volume mounts of every Compose container. Stacks added later are
included without changing the scripts.

**Controller volumes are excluded by default.** The doco-cd volumes contain
deployment state, cloned repositories, locks and the self-update handover
journal. Restoring them on another host can replay a handover or leave stale
locks. Use `--include-controller` only for a same-host recovery where that state
is wanted.

## Stopping order

doco-cd restarts containers that it considers drifted. A manual `docker stop` of
a service with `restart: unless-stopped` shows up as a replicas mismatch, so the
next poll (every 300 s) redeploys and starts it again. The updater reconciles
the main controller project, and the main controller reconciles the updater, so
both must be stopped, in this order:

1. `doco-cd-updater` (otherwise it restarts the main controller)
2. `doco-cd` (otherwise it restarts the application stacks)
3. all containers of the selected projects, then anything else mounting a
   selected volume

Restart happens in reverse order (applications, main controller, updater) and
only for containers that were running before. Starting the updater last avoids
it observing a half-started main controller. On a new host, doco-cd polls
immediately on startup, so it must not run during a restore.

## Bundle layout

```
volume-backup-<host>-<UTC>/
  manifest.json          # schema, host, docker version, per-volume record
  manifest.tsv           # same data, one line per volume
  SHA256SUMS             # archives, manifests, README, restore script, library
  README.txt             # exact restore command and ordering reminder
  volumes/<volume>.tar.gz
  volume-restore.sh      # self-contained restore for the target host
  lib/volume-backup-common.sh
```

Each manifest record holds the actual volume name, project, Compose volume key,
driver, mountpoint, mounting containers, archive name, SHA-256, uncompressed
size estimate, entry count, and a **tree hash**: SHA-256 over
`find . -printf '%P\t%y\t%U\t%G\t%m\t%Ts\t%n\n' | sort`, i.e. relative path,
type, numeric UID/GID, mode, integer mtime and link count. Restore recomputes
it and fails on any difference.

The manifest omits file sizes because directory `st_size` depends on the
filesystem, and it omits ACLs and xattrs from the hash; `tar` still preserves
them.

Timestamps are whole seconds. Sub-second mtimes are not compared, which keeps
the hash stable across filesystems.

## Usage

All scripts are dry runs by default and print exactly what they would do.

### Backup

```bash
sudo scripts/volume-backup.sh                       # plan only
sudo scripts/volume-backup.sh --yes                 # archive
sudo scripts/volume-backup.sh --yes --out /mnt/backup
sudo scripts/volume-backup.sh --yes --encrypt age1...   # age-encrypted bundle
```

Options: `--only-project P` / `--exclude-project P` (repeatable),
`--include-controller`, `--bundle-path-file FILE` (for scripting). The bundle is
created with mode 0700 because the volumes contain credentials (database users,
LibreChat encrypted values, API keys in spend logs). Store and transfer it
accordingly.

A lock in `/run/lock` prevents two runs at once. An `EXIT` trap restarts every
container the run stopped, including on failure.

### Restore

```bash
sudo scripts/volume-restore.sh /path/to/volume-backup-<host>-<UTC>            # verify only
sudo scripts/volume-restore.sh /path/to/bundle --yes \
  --confirm volume-backup-<host>-<UTC>
sudo scripts/volume-restore.sh /path/to/bundle.tar.gz.age --age-identity key.txt \
  --yes --wipe --confirm volume-backup-<host>-<UTC>
```

Restore refuses to run while any Compose container is up, requires `--confirm`
with the bundle id, and requires `--wipe` before replacing non-empty volumes.
Volume contents are deleted, not merged, so no stale data survives. Missing
volumes are created with the `com.docker.compose.project` and
`com.docker.compose.volume` labels so Compose adopts them instead of warning.

Restore never starts workloads. It prints the controller bootstrap command:

```bash
docker compose --project-name doco-cd-main-devnode --env-file /etc/doco-cd/bootstrap.env -f apps/doco-cd/compose.main-devnode.yaml up -d
```

Pass `--start-doco-cd` to run it from the repository root after a successful
restore. Starting doco-cd afterwards is deliberate: its first poll deploys all
stacks onto the restored data, so no database ever initialises on an empty
volume.

### Migration

```bash
sudo scripts/volume-migrate.sh --target root@new-host
sudo scripts/volume-migrate.sh --target root@new-host --remote-dir /srv/backups
sudo scripts/volume-migrate.sh --target root@new-host --encrypt age1...
```

The script backs up locally, copies the bundle with `rsync`, verifies
`SHA256SUMS` on the target, and runs the bundled restore there under `sudo`.
Encrypted bundles are copied as-is together with the restore script and the
target needs the age identity. doco-cd is not started; the script prints the
bootstrap command for the target.

Requirements on the target: Docker, the same Compose project names, the same
images (or compatible database versions), GNU tar, and a filesystem that
supports ACLs and xattrs.

## Permissions and owners

`tar` runs in the helper container as root:

- `--numeric-owner` and `--same-owner`: UIDs/GIDs are restored as numbers, not
  mapped to names. This is what keeps `postgres` (70 in Alpine, 999 in Debian),
  `mongodb` (999) and `clickhouse` (101) working.
- `--same-permissions`, `--acls`, `--xattrs --xattrs-include='*'`,
  `--selinux`: modes, POSIX ACLs, extended attributes and SELinux contexts.
- `-C /source .` archives the volume root entry too, so root ownership and mode
  survive.

Caveats:

- **Rootless Docker or userns-remap** shifts numeric IDs. Check
  `docker info --format '{{json .SecurityOptions}}'`; with either enabled the
  archive must be created and restored by the same remapped root, or IDs will
  be wrong.
- The destination filesystem must support ACLs and xattrs; a plain ext4 mount
  without `acl`/`user_xattr` silently drops them (the tree hash does not cover
  them, so check `getfacl`/`getfattr` after a drill).
- SELinux contexts only matter on SELinux hosts. `--selinux` on a non-SELinux
  host is harmless.
- Cross-host image changes (e.g. postgres Alpine to Debian) change the expected
  numeric UID. Restore is for the same images; major version upgrades need a
  logical dump instead. See the database policy in the README and the
  Meilisearch incident in [BACKLOG.md](../BACKLOG.md).

## Safety summary

| Gate | Backup | Restore |
|---|---|---|
| Dry run default | yes | yes |
| Explicit confirmation | `--yes` | `--yes` **and** `--confirm <bundle id>` |
| Refuses if a Compose container runs | - | yes |
| Refuses non-empty target | - | without `--wipe` |
| Checksum gate | writes `SHA256SUMS` | verifies before writing |
| Starts workloads | restarts what it stopped | never, unless `--start-doco-cd` |
| Concurrency | `flock` | - |

There is no timer or systemd unit. Backups are manual by design.

## Verification status

Exercised offline in a persistent work area (not committed) with a Docker CLI
stub, real `tar`, real ACLs/xattrs and fixture volumes:

- backup dry run writes nothing; `--include-controller` selects the controller
  volume; a real backup archives two volumes, writes manifest, TSV and
  checksums, excludes controllers, restarts every stopped container and leaves
  the source unchanged;
- restore dry run, wrong `--confirm` refused, fresh-host restore creates
  labelled volumes, tree hashes match, and ACL, xattr, directory mode, symlink
  and hardlink all survive; non-empty volumes are refused without `--wipe` and
  untouched when refused; `--wipe` removes stale files; restore is refused while
  a Compose container runs.

Not proven yet:

- No run against a real Docker daemon; helper image contents and real volume
  mount semantics are assumed.
- `--same-owner` across **different** numeric UIDs needs real root; the offline
  fixtures were owned by the test user, so numeric remapping was not exercised.
- The age encryption path was not run (`age` not installed in the test
  environment).
- `volume-migrate.sh` SSH/rsync transport was not run (no target host).
- doco-cd's restart-on-drift behaviour is derived from the 0.139.0 source and
  docs, not observed live.

First real use should be a drill: create a canary volume with a known
uid/gid/mode/ACL/xattr, back it up, restore it, and compare. Only then rely on
the tool for LiteLLM and LibreChat data.
