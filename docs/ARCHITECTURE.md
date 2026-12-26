# Architecture

## Overview

```mermaid
flowchart LR
    simulator[Simulated sensors] -->|events| ingestion
    ingestion --> db[(SQLite / PostgreSQL)]
    db --> analysis
    analysis -->|scores, alerts| db
    db --> control
    db --> forecast[Arrival forecast]
    forecast --> control
    control -->|green periods| db
    control -->|lights| simulator
    db --> dashboard[API and dashboard]
```

Ingestion, analysis and control share nothing but the database. Today they run in one
process; each can become a separate one without changing its code.

## Layers

| Package | Responsibility | May import |
|---|---|---|
| `domain` | Entities and rules | Standard library only |
| `application` | Use cases and ports | `domain` |
| `infrastructure` | SQLite, PostgreSQL, clock, internet time | `application`, `domain` |
| `api` | HTTP API and dashboard | `application`, `domain`, FastAPI |
| `simulator` | Simulated sensors | `application`, `domain` |

The modules beside the packages put the parts together:

- `bootstrap.py` builds the services on top of a database.
- `city.py` adds the simulated city, `live.py` keeps it running for the dashboard and
  accepts changes from it, and `comparison.py` measures the kinds of lights.
- `__main__.py` is the command line.

`tests/architecture` enforces the rules, except for `infrastructure`.

## Rules the domain guarantees

- A left turn is a movement of its own, with its own sensors, queue, score and
  green light. Right turns share the lanes going straight.
- Every movement is served by at least one phase.
- No phase gives green to crossing roads, or to a left turn together with oncoming
  traffic going straight. Opposite left turns may share a green.
- The cycle always has room for the minimum green of every phase.
- A signal plan keeps the green limits of its junction and never exceeds the cycle.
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
- **Proof on green:** when a green light has let vehicles through and then nobody leaves
  for 6 seconds, the lane must be empty. Up to 3 vehicles still counted, or 20% of those
  that passed, are dropped as missed departures. If more are left, a road that has just
  been blocked is more likely, and they are kept.
- A vehicle that waited over an hour is assumed to have left undetected.
- After a restart, two hours of events are read back. A queue that never emptied
  during that time may be underestimated.

Each judgement is made for a fixed moment and remembered, so the result does not depend
on when the analysis happens to run.

Pedestrian and emergency events do not affect the score. The signal control uses
them.

## Signal control

`SignalControlService.tick` runs every second and plans one cycle at a time:

1. Phases in which nobody waits are skipped.
2. Every other phase gets the minimum green.
3. The rest of the cycle is shared by load, up to the time the vehicles can use.
   Unused time makes the cycle shorter.

| Situation | What happens |
|---|---|
| A quiet road beside a busy one | Green within two cycles, at most |
| A road without detected vehicles | Still green about every 3 to 5 minutes, in case its sensor is broken |
| Suspected accident | Only the minimum green, because nobody can use more |
| Emergency vehicle | Goes next, after minimum green, yellow and all-red |
| Repeated emergency reports | One priority per phase and cycle, so nobody is starved |
| Pedestrian request | The phase is not skipped |
| No event for 5 minutes, or no measurement for 30 seconds | Fixed times |

`JunctionSignal` is the only way to change a light. It refuses to start a green
before yellow and all-red are over, whatever the control asks for.

The control reads and writes only through the database, so it can run as a separate
process with `bootstrap.build_control`.

## Green wave

`RoadLink` describes a road from one junction to the next, with its usual travel time.
`ArrivalForecast` turns every departure at one end into an expected arrival at the
other. The control uses these platoons in three ways:

| Use | Rule |
|---|---|
| Not skipping | A phase that a platoon approaches is part of the plan, even if nobody waits yet |
| Order | A phase moves forward to meet a platoon of three or more, or lets another one go first while the platoon is still far |
| Extension | A green about to end stays until the platoon has passed, with gaps of up to 5 seconds |

An extension only uses time that is left in the cycle and never exceeds the maximum
green. The limit of two cycles for everybody therefore still holds. Every phase of a
cycle is served whatever its order.

There is no central coordinator. Each junction reacts to what its neighbours have
already released, so the wave survives when one of them fails.

## Changes from the dashboard

`LiveCity` runs the simulation in one thread. Requests change the settings or the queues
under a lock that the simulation holds for a single simulated second. A new speed starts
from the current moment, so the simulated time never jumps. New settings apply from the
next cycle of the lights. The sensors report added and removed vehicles like any other.

The API has no login. It listens only on this computer, accepts only its local names as
host, and has no permission for other web sites, so a page elsewhere cannot use it.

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

## Separate services

`serve` runs everything in one process. In `compose.yaml` the same code runs as four
services, which share only PostgreSQL and a queue that speaks the protocol of Amazon SQS.

```mermaid
flowchart LR
    connector -->|events| queue[(SQS FIFO)] --> ingest --> db[(PostgreSQL)]
    db <--> controller
    db <--> dashboard
    db <-->|lights, requests| connector
```

- **Order.** Every junction is a message group, so its events stay in order.
- **No lost events.** The connector keeps events until the queue accepts them. The ingest
  confirms a message only after the event was stored. A repeated delivery is recognised by
  the event id. Outages of up to 15 minutes of city time lose nothing.
- **Nonsense** goes to a queue of rejected messages at once and holds up nobody.
- **One controller, one connector.** The active one holds an advisory lock on the
  connection that it also uses for writing. If it crashes, the server releases the lock,
  and a waiting copy takes over.
- **City time** is stored in the `city` table as an anchor and a speed. It never runs more
  than 3 seconds ahead of the connector, so without a connector the city stands still.
- **Alerts** pause while events are known to be missing. The ingest reports until when it
  has stored them. Without this, every queue looks stuck during an outage.
- **Signs of life.** Every service writes one to the database, which the dashboard shows,
  and one to a file, which tells the container runtime whether the process is stuck.
- Traffic older than 24 hours is deleted.

If the simulated connector crashes, the vehicles that were between two junctions disappear,
and the queues are filled again from the last measurement.

## Kubernetes

`deploy/kubernetes/base` holds the four services, and an overlay adds what they need: `local`
brings a database and a queue of its own, and the one for AWS uses RDS and SQS.

- An init container runs `prepare` before every service. The first one creates the city and
  the others find it ready, so no order of starting is needed.
- Two controllers run and one decides, by the lock described above. Two ingests share the
  queue. The connector is alone: without it the city stands still.
- The liveness checks ask only whether a process is stuck. A database that is down is no
  reason to restart the services, which wait for it by themselves.
- Containers run without root, with a read-only file system and without a token for the
  cluster. The namespace refuses others.
- The dashboard has no login, so nothing outside of the cluster can reach it.

`check.sh` deletes every part in turn. CI runs it on a new cluster.

## AWS

`deploy/aws` is Terraform, and `city.py` runs it, uploads the image and writes the overlay
`deploy/kubernetes/aws`, which git ignores because it holds a password.

| Part | Choice | Why |
|---|---|---|
| Cluster | EKS, one `m7i-flex.large` | The AWS Free plan accepts this type |
| Database | RDS for PostgreSQL, `db.t4g.micro` | Private: only the cluster reaches it |
| Queue | SQS FIFO | Nothing to run, and messages survive |
| Recording | S3 | Too large for the image, and not in git |
| Network | No NAT gateway | It would cost more than the database |
| Dashboard | No public address | It has no login yet |

- **No stored keys.** Every service has a role of its own through EKS Pod Identity. The
  controller, for example, cannot touch the queue.
- **The control plane** answers only the address of the computer that ran `up`.
- **Everything can be deleted.** Kubernetes creates nothing in AWS by itself, so `down`
  leaves nothing behind that Terraform does not know.
- **The state** is a local file with the database password. That suits one person. A team
  would keep it encrypted in S3.
- `terraform test` checks these rules on a plan with an imitation of AWS.

One server in one zone is a single point of failure. That is a choice for a demonstration:
`node_count = 2` and `multi_az` would remove it, for more money.

## Recorded traffic

`recording/` replays the data set of a junction in Zurich
(https://doi.org/10.3929/ethz-b-000556642). What the data showed, beyond its article:

- The lights also have the value 8. It means flashing yellow, from 1 to 5 o'clock at night
  and for half an hour on one afternoon. Counted as red, it makes the real lights look bad.
- The detector on the southern road sees almost only trams, so that road is left out, like
  the western one, which has no detector.
- "East to north" is a right turn. One detector for it and for straight on is no problem.

The comparison gives all lights the same vehicles, a cycle of 48 seconds and 27 seconds lost
between greens, as recorded. The average wait is the time spent in queues divided by the
number of vehicles, and only undisturbed time counts. The city repeats the
whole weeks of the recording at the same weekday and time, so a restart needs no memory.

## Database

The repositories in `infrastructure/sql/` are written once, in SQL that SQLite and
PostgreSQL both understand. Only the connection and the schema differ, in
`infrastructure/sqlite/` and `infrastructure/postgres/`. The same tests run on both.

- SQLite is the default. It needs no server and suits simulations and development.
- PostgreSQL is shared by the separate services.

A schema change is appended to `MIGRATIONS` in both `schema.py` files. Event times are
stored as whole microseconds since 1970 in UTC.

To run the tests on PostgreSQL too, set `SMART_TRAFFIC_TEST_DATABASE_URL`. Every test
uses a schema of its own. Without the variable, these tests are skipped.

| Table | Content |
|---|---|
| `junctions`, `movements`, `phases`, `phase_movements` | Configuration |
| `sensor_events` | Every accepted event; the source of truth |
| `congestion_snapshots`, `movement_snapshots` | Every analysis |
| `alerts` | Active and closed alerts |
| `city`, `queue_changes`, `heartbeats` | What the services share (PostgreSQL only) |
| `road_links` | Roads between the junctions, with travel time and share of vehicles |
| `green_periods` | Every green light with its reason; the last one is the current state |

## Decisions

| Decision | Reason |
|---|---|
| One process with clear borders, not microservices | Three junctions do not justify the cost, and the borders allow a later split |
| Plan a whole cycle, instead of always serving the longest queue | A guaranteed minimum in every cycle makes starvation impossible by design |
| Phases keep their order, except for a platoon | Ordering them by load did not reduce the wait, and a steady order is predictable for drivers |
| Compare with well-planned fixed lights too | Equal greens are easy to beat, and would make the result look better than it is |
| A left turn is a movement of its own | It needs its own green light, so its queue must be known separately |
| Safety in `JunctionSignal`, apart from the control | A mistake in the algorithm cannot turn into a dangerous light |
| Queues are derived from events, not stored | Late events correct the past, and there is no second truth to keep in step |

## Known limits

- The green wave looks only one junction back, and the travel time is fixed.
- A single missed departure on a quiet road looks like a stuck vehicle until the next one
  passes. This causes most of the remaining false alerts: about 0.1 per junction and hour
  when 2% of the events are lost.
- The junctions are defined in `simulator/scenario.py`. There is no screen or file to
  configure them.
- Pedestrian requests are supported but not simulated. The minimum green of 10 seconds
  may be too short to cross a real road.
- An emergency vehicle is a sensor event. The simulator does not follow the vehicle.
- Events and snapshots are never deleted, so a database that runs for months grows.
- The API has no login and therefore listens only on the local computer.
- Yellow, all-red and minimum times are examples. A real junction needs values from a
  traffic engineer, certified hardware and a conflict monitor.
