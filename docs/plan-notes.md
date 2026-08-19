# Notes for future plans

## From nas-testing-checkpoints phase 5 (checkpoint transport to/from the NAS)

- **Any new script that runs `docker`/`docker compose` on the NAS over ssh needs `sudo -n`
  against an absolute docker path**, not just `nas-deploy.ps1`. DSM's `/var/run/docker.sock`
  is root-only and a non-login ssh shell has no Container Manager bin dir on PATH -- both
  constraints apply to every remote docker call, established by `nas-update.sh` and
  `nas-deploy.ps1` and re-confirmed here for `nas-checkpoint.ps1`. A plan that specifies a
  bare `docker compose ...` for a new NAS script is under-specified; add `-DockerBin`/
  `-NoSudo` params mirroring `nas-deploy.ps1`'s `EVERTOLD_NAS_DOCKER`/`EVERTOLD_NAS_SUDO`.
- **justfile variadic recipes must forward extra args via `"$@"`, never `{{args}}`.** A
  pinned test (`test_checkpoint_cli.py::test_justfile_variadic_recipes_preserve_argument_
  quoting`) enforces this: `{{args}}` splices unquoted, so a flag value with spaces (e.g.
  `--note "two words"`) gets re-split by the shell. If the target script needs a named flag
  (not a bare positional) for the recipe's first parameter, place that flag immediately
  before `"$@"` (e.g. `-Name "$@"`) rather than trying to `shift`/slice positional args in
  POSIX `sh` -- the flag binds to the first forwarded token and the rest parses normally.
- **The repo-root `.env` is not a safe source for a local/dev-box path override.** It's the
  same file `sync-env-to-nas.ps1` ships to the NAS, so `EVERTOLD_DATA_DIR` there defaults to
  the *container's* mount path (`/data`). Any script that parses that file for a local
  override needs to discard a POSIX-absolute value rather than resolving it into a literal
  `/data/...` Windows path (see `Get-LocalDataOverride` in `scripts/nas-checkpoint.ps1`).
