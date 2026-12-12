# Deploy RepoRank

The container is built and run **locally** in this repo (`Dockerfile`, non-root
`appuser`, health check on `/v1/health`). The steps below are the Render path; the
same Docker image works on Railway or Fly. Cloud deployment itself needs your
account, so treat these as the exact steps to run, not a claim that a live instance
already exists.

## 1. Build and check the image locally

```bash
docker build -t reporank:local .
docker run --rm -p 8000:8000 --env-file .env reporank:local
curl http://127.0.0.1:8000/v1/health
```

`--env-file .env` is optional. If you use it, `.env` must stay gitignored.

## 2. Create the Render service

1. Push the repo to GitHub (private or public; nothing is pushed by this project).
2. Render: **New > Web Service > Build from a Git repository**.
3. Runtime: **Docker**. Render auto-detects the `Dockerfile`.
4. Health check path: `/v1/health`.
5. Instance: the free/Starter tier is enough for a demo. One process is the
   supported shape because rate limits and the response cache are in-process.

The `Dockerfile` starts uvicorn on `${PORT:-8000}`, so Render's injected `PORT`
(default `10000`) is honored while a local `docker run` still defaults to `8000`.
There is no `dockerCommand` override in `render.yaml`; Render uses the image
`CMD` directly. The secrets (`GITHUB_TOKEN`, `REPORANK_API_KEY`) are
`sync: false`, so Render prompts for them and never stores them in Git.

Railway: **New Project > Deploy from repo**; it also detects the `Dockerfile` and
listens on `PORT`/8000. Fly: `fly launch` and use the same env vars.

## 3. Environment variables

| Variable | Required | What it does |
|---|---|---|
| `GITHUB_TOKEN` | Recommended | Server-side token for the GitHub API. Raises the limit from 60 to 5,000 requests/hour. Never returned to a caller. Public repos only. |
| `REPORANK_API_KEY` | Optional | Enables static bearer auth on `/v1/*` and `/mcp`. Leave unset for a public demo. |
| `TRUST_PROXY` | **`1` on Render** | Trust the first `X-Forwarded-For` value so rate limits see the real client IP. Only set this behind a proxy that overwrites the header. |
| `MCP_ALLOWED_HOSTS` | Leave unset | Setting it turns on MCP DNS-rebinding protection and requires the public hostname in the list. Unset is correct for a single Render hostname. |
| `MAX_REPOS` | Optional | Repos fetched per profile (default `14`). |
| `MAX_ANALYZE` | Optional | Repos analysed per profile (default `30`). |
| `RATE_LIMIT_PER_MIN` | Optional | Requests per client per minute (default `8`). |
| `RATE_LIMIT_PER_DAY` | Optional | Requests per client per day (default `200`). |
| `MAX_JD_CHARS` | Optional | JD length cap (default `20,000`). |
| `ALLOWED_ORIGINS` | Optional | CSV of extra CORS origins for the UI. |
| `CACHE_TTL_SECONDS` | Optional | Response-cache TTL (default `900`). |

`GITHUB_TOKEN` and `REPORANK_API_KEY` are server-side only. Do not put either in the
UI, a query string, a committed file, or a client-side MCP config.

## 4. Pick one access model

**Public demo (recommended for a take-home):** leave `REPORANK_API_KEY` unset, set a
server-side `GITHUB_TOKEN`, and tighten `RATE_LIMIT_PER_MIN=4`,
`RATE_LIMIT_PER_DAY=100`. Anyone can call it; the token stays on the server.

**Keyed deploy:** set `REPORANK_API_KEY` to a long random value. REST callers send
`Authorization: Bearer <key>` or `X-API-Key: <key>`. MCP clients must support custom
headers. A client that only implements OAuth cannot use a keyed `/mcp`; there is no
OAuth flow (see [`LIMITS.md`](LIMITS.md)).

Rotate the key by changing the env var and restarting; there is no user database.

## 5. Post-deploy checks

Run these against the public hostname:

```bash
curl https://<host>/v1/health
python scripts/smoke.py --base-url https://<host> --github octocat
python demo/assistant_sim.py --github karpathy --repo nanochat
```

Then connect an MCP client to `https://<host>/mcp` (Streamable HTTP) and call
`get_project_evidence` with `{"github":"octocat","repo":"Spoon-Knife","query":"forking"}`.
The result must contain at least one chunk and `untrusted_text: true`.

## 6. Operational limits

- Rate limits and the response cache are **in memory and per instance**. A restart
  clears them; two instances do not share buckets. Use one instance, or put a real
  gateway in front for anything beyond a demo.
- The unauthenticated GitHub budget is 60 requests/hour and is shared by everyone
  using that egress IP. A server-side `GITHUB_TOKEN` is the fix; large profiles can
  still exceed `MAX_ANALYZE`.
- Logs contain request paths, status codes and timing, never resume, claim or JD text.
- `GET /v1/health` and the discovery files stay public even when auth is enabled, so
  the platform health check and server card keep working.
