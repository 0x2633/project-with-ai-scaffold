# Module: cloud-firebase

**Problem:** one command aimed at the wrong Google Cloud project changes production.
**Turn on when** an agent can run `firebase`, `gcloud`, or `gsutil` here.
**Turn off when** the agent's credentials cannot reach production at all, which is the stronger protection.

Set both in `project.toml` under `[guard]`:

- `prod_identifiers`: production project IDs and buckets. Only read commands may name them.
- `dev_identifier_regex`: what a development target looks like. A command that writes must name one, for example `firebase deploy --project acme-dev`.

While they are empty, every writing command is blocked. The guard catches mistakes; it does not replace access control.
