# Smart Traffic

Scores the congestion of signalised junctions from 1 to 10 using sensor events,
and adapts the green time of each movement without starving the quiet ones.

**Status:** stage 5 of 7. A dashboard shows simulated junctions, their scores and
alerts live. The lights still use fixed times.

## Setup (Windows, Python 3.12 or later)

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

The commands call the environment's Python directly, so there is no need to
activate it or to change the PowerShell execution policy.

## Dashboard

```powershell
.venv\Scripts\python -m smart_traffic serve --accident
```

Open <http://127.0.0.1:8000>. With the default speed of 10, the accident alert
appears after about 40 seconds. Ctrl+C stops the server.

| Option | Meaning | Default |
|---|---|---|
| `--speed` | 1 is real time, up to 100 | 10 |
| `--port` | Port on this computer | 8000 |
| `--seed`, `--accident` | As in the simulation below | 1, off |

Only this computer can connect, because there is no login. Every run starts a new
city, and its data is deleted when the server stops.

| Address | Returns |
|---|---|
| `/api/status` | Junctions, scores, queues and active alerts |
| `/api/health` | 200 while measurements continue, 503 after a failure |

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
| `--database` | Keep the data in a new file | Temporary |

`python -m smart_traffic check-clock` compares the computer with internet time.

## Checks

```powershell
.venv\Scripts\python -m pytest --cov
.venv\Scripts\python -m mypy
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
```

## Layers

| Package | Responsibility | May import |
|---|---|---|
| `domain` | Entities and rules | Standard library only |
| `application` | Use cases and ports | `domain` |
| `infrastructure` | SQLite, clock, settings | `application`, `domain` |
| `api` | HTTP API and dashboard | `application`, `domain`, FastAPI |
| `simulator` | Simulated sensors | `application`, `domain` |

`bootstrap.py` connects the layers, `live.py` runs the city in the background and
`__main__.py` is the command line.
`tests/architecture` enforces the rules, except for `infrastructure`.

## Rules the domain guarantees

- A left turn is a movement of its own, with its own sensors, queue, score and
  green light. Right turns share the lanes going straight.
- Every movement is served by at least one phase.
- No phase gives green to crossing roads, or to a left turn together with oncoming
  traffic going straight. Opposite left turns may share a green.
- The cycle always has room for the minimum green of every phase.
- A signal plan always keeps the limits of its junction and fills the cycle exactly.
- Yellow lasts at least 3 seconds and all-red at least 1 second. These are
  defaults for a simulation, not a traffic-engineering standard.
- Sensor times must carry a time zone and are stored in UTC.

## Sensor events

`IngestionService.ingest` returns what happened to each event:

| Result | Meaning | Stored |
|---|---|---|
| `accepted` | New event from a known sensor | Yes |
| `duplicate` | Same junction and event id as before; the first version wins | No |
| `unknown_junction`, `unknown_movement` | The sensor is not configured | No |
| `from_the_future` | More than 2 seconds ahead of the system clock | No |
| `too_late` | More than 60 seconds old | No |

The time limits are defaults of `IngestionPolicy`.

## Congestion score

`AnalysisService` measures every movement and combines three ratios, each capped
at 1:

| Ratio | Weight | Calculation |
|---|---|---|
| Queue | 50% | Waiting vehicles / queue capacity |
| Wait | 30% | Longest wait / 120 seconds |
| Flow | 20% | Arrivals per minute over 2 minutes / highest expected rate |

`load = 0.5 * queue + 0.3 * wait + 0.2 * flow` and `score = 1 + 9 * load`.
The load of the junction is 70% of its busiest movement plus 30% of the average.
The weights are starting points in `CongestionModel`, not calibrated values.

The queue is derived from arrivals and departures, so missed detections matter:

- A departure from an empty queue is ignored.
- A vehicle that waited over an hour is assumed to have left undetected.
- A missed departure on a busy movement keeps the queue one vehicle too long.
- After a restart, two hours of events are read back. A queue that never emptied
  during that time may be underestimated.

Pedestrian and emergency events are stored but do not affect the score. They will
be handled by the signal control.

## Alerts

Every analysis also looks for waits that a red light cannot explain. The limit is
5 minutes or two full signal cycles, whichever is longer.

| Alert | Raised when | Closed when |
|---|---|---|
| `possible_incident` | Vehicles wait and none has left for the whole limit | A vehicle leaves |
| `long_wait` | Vehicles leave, but the first one has waited beyond the limit | The wait drops below 80% of the limit |

A possible incident can be an accident, a stuck vehicle or a broken sensor; the
sensor events cannot tell them apart. A movement has at most one active alert, and
closed alerts are kept as history.

## Time

`ReliableClock` reads the computer's clock once, on start, and then advances with a
hardware counter that nobody can set. Changing the clock, the time zone or summer
time while the system runs has no effect.

`NtpTimeSource` corrects a wrong start and slow drift. It asks three independent
servers and accepts the time only if a majority agree within half a second. Without
internet the clock continues on its own, starting from the computer's clock.

Durations of the signals are exact and may have a fraction of a second.

## Invalid input

Entities check the type and range of every value when they are created, so an
impossible value raises `InvalidValueError` instead of spreading. This includes
negative, non-finite and unrealistically large numbers, a fraction of a vehicle,
times without a zone, and text that is empty, too long or contains control characters.

## Database

Schema changes are appended to `MIGRATIONS` in `infrastructure/sqlite/schema.py`,
and the version is kept in SQLite's `user_version`. Event times are stored as
whole microseconds since 1970 in UTC.
