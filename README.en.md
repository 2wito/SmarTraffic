# Smart Traffic

[עברית](README.md)

Scores the congestion of signalised junctions from 1 to 10 using sensor events, and
adapts the traffic lights to it without starving the quiet roads.

![The dashboard with an accident and an emergency vehicle](docs/dashboard.png)

- **See** every junction from above: waiting vehicles, lights, scores and alerts.
- **Control** the lights by demand, with a green wave between the junctions and
  priority for emergency vehicles.
- **Detect** a road on which nobody moves, which may be an accident.
- **Survive** broken sensors, late events, a changed computer clock and restarts.

There are no real sensors behind it. A simulator produces the events and reacts to
the lights, so the effect of every change can be measured.

## Results

The same traffic under four kinds of lights, in 5 simulated hours each:

| Lights | Average wait | Longest wait | Vehicles without room |
|---|---|---|---|
| Fixed, equal greens | 64.7 s | 218 s | 361 |
| Fixed, well planned | 33.2 s | 193 s | 40 |
| Smart | 25.2 s | 164 s | 16 |
| **Smart with green wave** | **24.8 s** | 179 s | 18 |

The fair comparison is with the planned lights: **25% less waiting**. They are the best
of twelve plans that were tried on this traffic. On the main road, the green wave cuts
the share of vehicles that must stop from 72% to 38%.

These numbers describe the simulator. In the field, the US Federal Highway
Administration reports [more than 10% shorter travel times on
average](https://www.fhwa.dot.gov/everydaycounts/technology/adsc), and more where the old
timing was poor. With
5% of the sensor events lost (`compare --missed-events 5`), the average wait is 25.7 s,
with about one false alert per junction in three hours.

### On a real junction

With the arrivals recorded at a junction in Zurich (61,683 detections on 43 weekdays), the
average wait is 20.0 s with the lights that really worked there, 17.6 s with a good fixed
plan and 16.9 s with ours: 16% and 4% less. The arrivals are real; how the vehicles leave
is simulated. See `docs/ARCHITECTURE.md`.

## Setup (Windows, Python 3.12 or later)

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

The commands call the environment's Python directly, so there is no need to
activate it or to change the PowerShell execution policy.

## Docker, PostgreSQL and a queue

`docker compose up --build` starts the city as separate services, with the dashboard at
<http://localhost:8000>. `docker compose down --volumes` deletes everything.

## Dashboard

```powershell
.venv\Scripts\python -m smart_traffic serve --accident --emergency
```

Open <http://127.0.0.1:8000>. With the default speed of 10, the accident alert
appears after 40 to 50 seconds. Ctrl+C stops the server.

While it runs you can switch the smart lights and the green wave, set the speed from 1
to 10 times real time, and add or remove waiting vehicles. The large clock shows the
real time in UTC, and the small one the simulated time.

| Option | Meaning | Default |
|---|---|---|
| `--speed` | 1 is real time, up to 10 | 10 |
| `--port` | Port on this computer | 8000 |
| `--seed`, `--accident`, `--emergency`, `--fixed-lights`, `--no-green-wave` | As in the simulation below | 1, off |

Only this computer can connect, because there is no login. Every run starts a new
city, and its data is deleted when the server stops.

| Address | Returns |
|---|---|
| `GET /api/status` | Junctions, scores, lights, alerts and settings |
| `PATCH /api/settings` | Changes `speed`, `smart_lights` or `green_wave` |
| `POST /api/junctions/{id}/movements/{id}/queue` | Adds or removes vehicles: `{"change": 5}` |
| `GET /api/health` | 200 while measurements continue, 503 after a failure |

## Simulation in the terminal

```powershell
.venv\Scripts\python -m smart_traffic simulate --accident
```

This runs 20 simulated minutes in about 20 seconds: three junctions, a rush hour
with its peak in the middle, and a road that is blocked from minute 3 to minute 12.

| Option | Meaning | Default |
|---|---|---|
| `--minutes` | Simulated minutes, 1 to 1440 | 20 |
| `--speed` | How many times faster than real time | 60 |
| `--seed` | The same number gives the same vehicles | 1 |
| `--accident` | Block the road from the east in `park` | Off |
| `--emergency` | An emergency vehicle in `station` every 5 minutes | Off |
| `--missed-events` | Percentage of events that the sensors miss | 0 |
| `--fixed-lights` | Ignore the traffic, for comparison | Off |
| `--no-green-wave` | Every junction decides alone | Off |
| `--database` | Keep the data in a new file | Temporary |

`python -m smart_traffic check-clock` compares the computer with internet time.

## Comparison

```powershell
.venv\Scripts\python -m smart_traffic compare
```

Takes about a minute. `--minutes` (60) and `--runs` (5) set the size, and `--seed`,
`--accident` and `--emergency` work as above.

## Checks

The browser tests use an installed Chrome or Edge, and are skipped without one.

```powershell
.venv\Scripts\python -m pytest --cov
.venv\Scripts\python -m mypy
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
```

## Learn more

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the layers, the formulas, the
control and its safety rules, and the known limits.
