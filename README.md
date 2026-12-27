# Routecast — Weather-Aware Truck Routing

**Live App URL** — [INSERT LIVE URL]

**Loom Walkthrough URL** — [INSERT LOOM URL]

Routecast compares up to three driving routes using the weather expected when the truck reaches each checkpoint. Dispatchers can change the load, inspect the deciding risk factor and replay 48 hours of corridor weather.

## Review in one minute

1. Leave **Denver, CO → Omaha, NE** and **25 mi** selected. Choose **Simulated Storm (Demo)** and click **Analyze routes**.
2. Compare **30,000**, **32,000** and **42,000 lb**. Watch the recommendation and risk-mile bars update without a new request.
3. Click a checkpoint for its local and UTC ETA, forecast and escalation reason. Play the heatmap, then switch to **Live Weather** for current forecasts.

## Architecture

```text
React + TypeScript + MapLibre GL JS
  |
  +-- GET  /api/geocode/ --------> Django DRF --> Photon
  |                                               +-- Nominatim (optional)
  +-- POST /api/routes/analyze/ -> Django DRF
                                    |
                                    v
                             Mapbox / OSRM
                                    |
                             Distance + ETA sampler
                                    |
                             Open-Meteo batched client
                             or simulated storm
                                    |
                             Python risk engine
                                    |
                             Ranked routes + 48 frames
```

[Backend services](backend/routing/services/) own provider calls, sampling and scoring. The [TypeScript risk engine](frontend/src/utils/risk.ts) reuses the returned weather for instant load changes.

## Risk & recommendation rules

Routes use Mapbox when a token is available and fall back to OSRM. Routecast tries shifted waypoints and rejects U-turns and retraced loops. A second pass allows up to 85% shared geometry when alternatives diverge by at least 15 miles. If only one or two routes qualify, the sidebar explains the limit. Disconnected endpoints return HTTP 422.

Checkpoints use 10, 25 or 50 mile spacing plus the destination. ETAs use step timing when available and proportional travel time otherwise. The nearest forecast hour supplies wind, liquid rain (`rain + showers`) and snowfall. Units are normalized before scoring.

| Level | Wind (mph) | Liquid rain (in/hr) | Snow (in/hr) |
|---|---:|---:|---:|
| 0 Low | < 25 | < 0.10 | < 0.5 |
| 1 Moderate | 25 to < 35 | 0.10 to 0.25 | 0.5 to 1 |
| 2 High | 35 to < 45 | > 0.25 to 0.50 | > 1 to 2 |
| 3 Severe | 45 to < 55 | > 0.50 to 1 | > 2 to 3 |
| 4 No Travel | ≥ 55 | > 1 | > 3 |

Values stay continuous. Unmarked endpoints are inclusive. Apply one wind escalation before taking the highest of the three hazard levels.

- **Over 30,000 lb** and 45 to < 55 mph becomes No Travel.
- **Over 40,000 lb** and 35 to < 45 mph becomes Severe.

Rank ascending by **No Travel miles**, Severe miles, High miles, distance-weighted average risk rounded to four decimals, then duration. Fewer No Travel miles always wins, even against a faster route with fewer Severe miles. If every route has No Travel mileage, the app still ranks them and displays **Do not travel**.

## Heatmap performance

Up to 80 grid points cover the shared route corridor. In live mode, Open-Meteo returns hourly series for up to 50 locations per call, so the grid needs only **1–2 batches** on a cold cache. Checkpoint forecasts are batched separately.

The response includes parallel arrays for offsets +0h through +47h. Scrubbing updates the existing GeoJSON source with `setData()` and makes **zero forecast requests**. MapLibre renders GPU heatmap layers beneath the routes and checkpoint circles. Separate tiers keep overlapping cells from exaggerating risk.

## Run locally

Use Python 3.12 and Node.js 22.18+ with npm. Open two terminals at the repository root. The setup commands below assume a fresh clone. Keep any existing local environment files.

### Backend · PowerShell

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt ruff==0.17.8
Copy-Item .env.example .env
python manage.py migrate
python manage.py runserver
```

### Backend · Bash

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt ruff==0.17.8
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

### Frontend · PowerShell or Bash

```sh
cd frontend
npm ci
npm run dev
```

Open [localhost:5173](http://localhost:5173). The client defaults to [localhost:8000](http://localhost:8000/api/health/). No API key is required.

### Verification

From `backend/` with the virtual environment active, run the test suite and checks.

```sh
python manage.py check
pytest -v
ruff check config routing manage.py
```

From `frontend/` run the production checks.

```sh
npm run lint
npx tsc --noEmit
npm run build
```

## Deploy

### Railway · backend

Set the service root to `/backend`. Use the [Procfile](backend/Procfile) for startup and `python manage.py collectstatic --noinput` as the build command. Generate a public domain and set the health check to `/api/health/`. Set the following service variables, replacing both example domains.

| Variable | Value |
|---|---|
| `DEBUG` | `False` |
| `DJANGO_SECRET_KEY` | A unique, persistent secret stored only in Railway. `SECRET_KEY` is also accepted. |
| `ALLOWED_HOSTS` | `your-api.up.railway.app,healthcheck.railway.app` |
| `CORS_ALLOWED_ORIGINS` | `https://your-app.vercel.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://your-app.vercel.app` |
| `MAPBOX_ACCESS_TOKEN` | Optional server-side token |
| `NOMINATIM_SEARCH_URL` | Optional search endpoint that permits autocomplete |

Use comma-separated hostnames without schemes for hosts and full origins without trailing slashes for CORS and CSRF. Generate the secret locally with `python -c "import secrets; print(secrets.token_urlsafe(64))"`. Production trusts the HTTPS header from the reverse proxy.

### Vercel · frontend

Set the project root to `frontend`, select Vite, build with `npm run build` and publish `dist`. Set `VITE_API_BASE_URL` to `https://your-api.up.railway.app` without an `/api` suffix. Redeploy after changing this build-time value. Add the final Vercel origin to both Railway origin lists.

Verify the public health endpoint returns `{"status":"ok"}`, then run a live analysis from the deployed frontend.

## Scope & tradeoffs

- **16-hour scope.** Per-worker Django `LocMemCache` and a prefetched grid keep operations simple. Workers can repeat provider calls. The grid trades spatial detail for fast playback without a dedicated tile server.
- **Forecast limits.** Times beyond the seven-day window use the closest available hour and show a notice. Simulated Storm uses real route geometry and synthetic weather so reviewers can exercise both load boundaries on any day.
- **Routing limits.** The providers use driving profiles. Dispatchers still need to check truck-specific clearances, road restrictions and official closures.
