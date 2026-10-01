# Deploying Tankerline

**Not deployed yet.** Everything here is prepared and verified as far as it can be without
an account; the remaining step needs credentials this machine does not have.

The service is designed to be deployed **public and read-only**: no token, with the rate
limit and request budget carrying the security posture. Every route is a pure computation
over synthetic data that reaches nothing — no ordering integration, no notification, no
persistence, no approval endpoint — so the exposure is CPU, and CPU is what the budgets
bound. See the README's *Before this is exposed* for the ceilings and what happens when one
is hit.

## Pick one

| | Idle cost | Cold start | Notes |
|---|---|---|---|
| **Fly.io** | **~$0** with `auto_stop_machines` | a few seconds | `fly.toml` is in the repo. Scale-to-zero is configured. |
| **Google Cloud Run** | **~$0** (free tier covers a demo) | a few seconds | No config file needed; deploys from the Dockerfile. |
| **Render** | **$0** free plan, **$7/mo** starter | ~30 s on free | `render.yaml` is in the repo. Free plan sleeps after ~15 min idle. |
| AWS Lightsail | $10/mo (micro) | none, always on | Works but costs money while nobody is looking at it. |
| AWS App Runner | — | — | **Not available**: this account returns `SubscriptionRequiredException`. |

Fly or Cloud Run are the right answers for a portfolio demo: a page nobody is visiting
should not cost anything.

## Commands

### Fly.io

```bash
fly auth login
fly launch --no-deploy --copy-config --name tankerline
fly deploy
fly open
```

### Google Cloud Run

```bash
gcloud auth login
gcloud run deploy tankerline \
  --source . \
  --region us-west1 \
  --allow-unauthenticated \
  --memory 1Gi \
  --min-instances 0
```

`--allow-unauthenticated` is the deliberate posture, not an oversight: it is what makes the
page work for a visitor. The application's own limits still apply underneath.

### Render

Dashboard → **New** → **Blueprint** → point it at this repository. `render.yaml` does the
rest.

## Memory

**Ask for 1 GB.** ortools, numpy and pandas together do not fit comfortably in 512 MB, and
the failure mode is an OOM kill in the middle of a solve rather than a clean error. Both
`fly.toml` and the Cloud Run command above already request it.

## Making it private again

Nothing needs changing in the code:

```bash
fly secrets set TANKERLINE_REQUIRE_AUTH=1 TANKERLINE_API_TOKEN="$(openssl rand -hex 32)"
```

Every `/api` route except `/api/health` then requires `Authorization: Bearer <token>`,
compared in constant time. **The page stops working at that point** — it calls the API from
the visitor's browser and has no way to hold a credential. That is the whole reason the
public posture exists.

Setting `TANKERLINE_REQUIRE_AUTH` **without** a token makes the service refuse to start,
rather than falling back to public. A service that believes itself closed while being open
is worse than either honest state.

## When the SOP corpus is absent

The public source PDFs are fetched by `scripts/fetch_sources.py` and are **not** in the
repository. The image builds with `FETCH_SOP=false` by default, so **a deployed container
normally has no corpus**, and that is fine:

- the service starts normally — the retriever is built lazily and its absence degrades one
  endpoint rather than preventing startup;
- `/api/sop/search` answers **503** with the command that fixes it;
- the page catches that specific failure and renders it as a *missing input*, not an error:
  the SOP panel says citation lookup is unavailable and that planning, supervision rules,
  deviations, held aircraft and provenance are unaffected, because those read the ruleset
  and the parameters rather than the PDFs;
- every other panel keeps working.

To ship with the corpus, build with `--build-arg FETCH_SOP=true`. It adds roughly eight
seconds to startup while the index is built, paid during the lifespan hook rather than by
whoever loads the page first.

## Before the URL is shared anywhere

```bash
python scripts/scan_secrets.py
```

Last run: **0 findings in the working tree, 0 across 515 blobs** — every blob in the object
database, not only those reachable from `HEAD`. Exit 0.

That is a floor, not a guarantee: it proves no credential-shaped string matches the
patterns, not that no secret exists in a form they do not match.

## What this repository does not do

It does not deploy itself from CI. There is no deploy workflow and no cloud credential in
any GitHub secret, deliberately: a repository that can deploy itself is a repository whose
compromise reaches production.
