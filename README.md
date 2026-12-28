# Routecast

Standard maps often pick the fastest route. For a heavy truck, that route can put the driver in high winds or heavy snow at the wrong time.
Routecast estimates when the truck will reach each checkpoint, looks up the forecast for that hour, and ranks up to three routes by weather risk.

[Live app](https://routecast-truck-routing.vercel.app) · [Walkthrough video](https://youtu.be/YXD965o_Bm0) · [Repo](https://github.com/Faizan712-lab/routecast-truck-routing)

## Try it

1. Leave Denver to Omaha selected and choose **Simulated Storm (Demo)**.
2. Click **Analyze routes**. Switch the load from 30,000 to 32,000 to 42,000 lb and watch the ranking change.
3. Select a checkpoint to see its ETA, forecast, and the reason for its risk level.

The demo uses real roads and simulated weather. It still needs a connection to a routing provider.
For **Live Weather**, Routecast uses OSRM by default and gets hourly forecasts from Open-Meteo.
Choose 10, 25, or 50 miles between checkpoints. Smaller intervals give more detail and require more forecast locations.

The heatmap shows the whole corridor at one hour, while the ranking uses each checkpoint's ETA.
The browser gets all 48 frames with the analysis, so playing or scrubbing the timeline makes no extra API calls.

On desktop and wider tablets, the route cards sit beside the map. Phones and narrow foldable screens use a bottom sheet.
It collapses after analysis. Tap the trip title to reopen the cards or edit the trip.

## How it works

The React and TypeScript frontend runs on Vercel. MapLibre GL JS draws the routes, checkpoints, and heatmap.
The Django REST Framework API runs on Railway. `POST /api/routes/analyze/` goes through [analysis.py](backend/routing/services/analysis.py).

The main steps live in [backend/routing/services/](backend/routing/services/).

| File | Responsibility |
| --- | --- |
| `directions.py` | Requests driving routes, filters retraced detours, and checks that alternatives are distinct. |
| `sampler.py` | Places checkpoints and estimates arrival times from driving steps, falling back to distance when step timing is missing. |
| `weather.py` | Batches forecast requests, adds rain and showers, converts units, and picks the nearest forecast hour. |
| `risk_engine.py` | Scores wind, rain, and snow, then totals the miles in each risk level and ranks the routes. |

The checkpoint score is the highest of the three hazards. Two load thresholds affect wind risk.

- Above 30,000 lb, wind risk reaches No Travel at 45 mph instead of 55 mph.
- Above 40,000 lb, wind risk reaches Severe at 35 mph instead of 45 mph.

The route with fewer No Travel miles wins. Ties go to fewer Severe miles, fewer High miles, lower distance-weighted average risk, then shorter drive time.
If every route has No Travel miles, the app still shows the ranking and warns against travel.

Changing the load reruns the scoring in [risk.ts](frontend/src/utils/risk.ts) using the weather already in the browser.
That keeps the controls quick, but changes to the scoring rules need to stay in sync across Python and TypeScript.

## Routing limits

A city search can return a point on the wrong side of a one-way junction. In Mumbai, OSRM can start a route with a U-turn.
`directions.py` tries nearby roads with at most four route retries, a six-second timeout per operation, and a shared 15-second retry budget.
If no clean route survives, it can keep a short reversal confined to an endpoint. Disconnected trips such as New York to Delhi fail fast with HTTP 422.

The app uses general driving directions. It doesn't check truck clearances, weight limits, or road closures.

## Run locally

Use Python 3.12 and Node.js 22.x (22.13 or newer) with npm.
Open two terminals at the repository root. The commands assume a fresh clone. Keep any existing `.env` files.

### Terminal 1 — Django

On Windows, use PowerShell with Python 3.12 on your PATH.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

On macOS or Linux, use Bash.

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
cp .env.example .env
```

Then run these commands in the same terminal.

```sh
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

[Check the API](http://localhost:8000/api/health/). It should return `{"status":"ok"}`.

### Terminal 2 — Vite

```sh
cd frontend
npm ci
npm run dev
```

Open [localhost:5173](http://localhost:5173). No API key is required for the default setup.

### Configuration

- [backend/.env.example](backend/.env.example) sets `DEBUG=True` for local use. With debug off, set `DJANGO_SECRET_KEY` or `SECRET_KEY`.
- Set `MAPBOX_ACCESS_TOKEN` only if you want to try Mapbox first. Place search uses Photon, with `NOMINATIM_SEARCH_URL` as an optional fallback.
- The frontend defaults to `http://localhost:8000`. To change it, set `VITE_API_BASE_URL` in `frontend/.env` to the API origin without `/api`.
- If Vite runs on a different port, update `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` in `backend/.env` to match.

## Checks

Stop the servers with Ctrl+C and reuse the same terminals. The last local run passed all 138 pytest tests.

From `backend/` with the virtual environment active, run

```sh
python manage.py check
python -m pytest -v
```

From `frontend/`, run

```sh
npm run lint
npm run build
```

The build runs the TypeScript compiler before Vite bundles the app.
