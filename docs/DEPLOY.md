# Deploy RepoRank

The repository ships a `Dockerfile` and a `render.yaml`. The live instance runs on
Render:

- Service: https://reporank-i2pb.onrender.com
- Health: https://reporank-i2pb.onrender.com/v1/health
- MCP: https://reporank-i2pb.onrender.com/mcp

The same image works on Railway or Fly.

## 1. Build and check locally

```bash
docker build -t reporank:local .
docker run --rm -p 8000:8000 --env-file .env reporank:local
curl http://127.0.0.1:8000/v1/health
```

`--env-file .env` is optional. If used, `.env` must stay gitignored.

The container runs as the non-root `appuser`, and `CMD` honors `${PORT:-8000}`, so
Render's injected port and a local `docker run` both work. `render.yaml` sets no
command override; Render uses the image `CMD`.

## 2. Create or update the Render service

1. Push the repository to GitHub.
2. Render: **New > Web Service > Build from a Git repository**.
3. Runtime: **Docker**. Render detects the `Dockerfile`.
4. Health check path: `/v1/health`.
5. Instance: one process. Rate limits and the response cache are in-process, so
   multiple instances do not share them.

`GITHUB_TOKEN` and `REPORANK_API_KEY` are marked `sync: false` in `render.yaml`.
Render prompts for them once and keeps them out of Git. A `render.yaml` change is
applied by re-syncing the Blueprint from the Render dashboard.

Railway: **New Project > Deploy from repo**; it detects the `Dockerfile` and
listens on `PORT`/8000. Fly: `fly launch` and use the same variables.

## 3. Environment variables

| Variable | Required | What it does |
|---|---|---|
| `GITHUB_TOKEN` | Recommended | Server-side GitHub token. Raises the API limit from 60 to 5,000 requests/hour. Never returned to a caller. Public repositories only. |
| `REPORANK_API_KEY` | Optional | Enables static bearer auth on `/v1/*` and `/mcp`. Leave unset for a public demo. |
| `TRUST_PROXY` | `1` on Render | Trust the first `X-Forwarded-For` value so rate limits see the real client IP. Only set this behind a proxy that overwrites the header. |
| `MCP_ALLOWED_HOSTS` | Leave unset | Setting it enables MCP DNS-rebinding protection and requires the public hostname in the list. Unset is correct for a single Render hostname. |
| `MAX_REPOS` | Optional | Repositories fetched per profile (default `14`). |
| `MAX_ANALYZE` | Optional | Repositories analysed per profile (default `30`). |
| `RATE_LIMIT_PER_MIN` | Optional | Requests per client per minute (default `8`). |
| `RATE_LIMIT_PER_DAY` | Optional | Requests per client per day (default `200`). |
| `MAX_JD_CHARS` | Optional | JD length cap (default `20,000`). |
| `ALLOWED_ORIGINS` | Optional | CSV of extra CORS origins for the UI. |
| `CACHE_TTL_SECONDS` | Optional | Response-cache TTL (default `900`). |

`GITHUB_TOKEN` and `REPORANK_API_KEY` are server-side only. Do not put either in
the UI, a query string, a committed file, or a client-side MCP config. The token
is public-read only: it raises the rate limit and never unlocks private code.

## 4. Access model

**Public demo (current):** leave `REPORANK_API_KEY` unset and set a server-side
`GITHUB_TOKEN`. Anyone can call the service; the token and its quota stay on the
server. RepoRank is a backend tool, not a candidate connector: there is no OAuth
and no account access, only public repository reads.

**Keyed deploy:** set `REPORANK_API_KEY` to a long random value. REST callers send
`Authorization: Bearer <key>` or `X-API-Key: <key>`. MCP clients must support
custom headers; there is no OAuth flow. Rotate by changing the value and
restarting.

Health checks and discovery files (`/v1/health`, `/llms.txt`, the server card,
`/openapi.json`) stay public in both modes so the platform check and monitoring
keep working.

## 5. Monitoring

Point an uptime monitor (the live instance uses UptimeRobot) at:

```
https://reporank-i2pb.onrender.com/v1/health
```

Expect HTTP 200 and JSON containing `"status": "ok"`. On a free Render tier the
first request after idle cold-starts in 30-60 seconds; configure the monitor with
a 60-second interval and a timeout longer than a cold start so a normal wake-up
is not reported as downtime.

`GITHUB_TOKEN` presence is reported as a boolean (`github_token: true`); the
token itself is never exposed.

## 6. Post-deploy checks

```bash
curl https://reporank-i2pb.onrender.com/v1/health
python scripts/smoke.py --base-url https://reporank-i2pb.onrender.com --github octocat
```

The smoke script checks the three primary tools over REST and re-verifies a
returned span against the canonical README. Then connect an MCP client to
`https://reporank-i2pb.onrender.com/mcp` and call `get_repo_readme` with
`{"github":"octocat","repo":"Spoon-Knife"}`; the result must contain at least a
`readme_path` and `untrusted_text: true`.

## 7. Operational limits

- Rate limits and the response cache are **in memory and per instance**. A
  restart clears them; two instances do not share buckets. Use one instance, or
  put a real gateway in front for higher volume.
- The unauthenticated GitHub budget is 60 requests/hour shared by the egress IP.
  A server-side `GITHUB_TOKEN` is the fix; very large profiles can still exceed
  `MAX_ANALYZE`.
- Logs contain request paths, status codes and timing, never resume, claim or JD
  text.
- Free-tier hosts sleep after idle. Callers should expect a cold start and retry
  once with a 90-second timeout.
