import {
  ALERT_TITLES, LEVELS, alertExplanation, duration, laneName, vehicles,
} from "./words.js";
import { createMap } from "./junction-map.js";

const POLL_MS = 1000;
const REQUEST_TIMEOUT_MS = 5000;
const STALE_AFTER_MS = 30000;

const page = {
  clock: document.querySelector("#clock"),
  speed: document.querySelector("#speed"),
  connection: document.querySelector("#connection"),
  alerts: document.querySelector("#alerts"),
  junctions: document.querySelector("#junctions"),
  template: document.querySelector("#junction-template"),
};
const cards = new Map();
const alertItems = new Map();
let lastMeasurement = { key: null, seenAt: performance.now() };

function createCard(id) {
  const root = page.template.content.firstElementChild.cloneNode(true);
  const map = createMap();
  root.querySelector(".map").append(map.element);
  page.junctions.append(root);
  const card = { root, map };
  cards.set(id, card);
  return card;
}

function showJunction(junction) {
  const { root, map } = cards.get(junction.id) ?? createCard(junction.id);
  const { congestion } = junction;
  const score = root.querySelector(".score");
  root.querySelector(".sign").textContent = junction.name;
  score.className = `score ${congestion?.score.level ?? ""}`;
  score.querySelector("strong").textContent = congestion?.score.value.toFixed(1) ?? "";
  score.querySelector("span").textContent = LEVELS[congestion?.score.level] ?? "ממתין למדידה";
  root.querySelector(".priority").textContent = priorityText(congestion);
  root.querySelector("tbody").replaceChildren(...(congestion?.movements ?? []).map(laneRow));

  const blocked = junction.alerts
    .filter((alert) => alert.kind === "possible_incident")
    .map((alert) => alert.movement_id);
  map.update(congestion?.movements ?? [], new Set(blocked), junction.name);
}

function priorityText(congestion) {
  if (!congestion) return "";
  const first = congestion.movements.find(({ id }) => id === congestion.first_priority);
  if (!first) return "אין רכבים שממתינים.";
  return `ראשון בתור לאור ירוק: ${laneName(first)}. ${vehicles(first.queue_length)}, `
    + `המתנה עד ${duration(first.longest_wait_seconds)}.`;
}

function laneRow(movement) {
  const row = document.createElement("tr");
  const name = document.createElement("th");
  name.scope = "row";
  name.textContent = laneName(movement);
  row.append(name);
  const cells = [
    `${movement.score.value.toFixed(1)} ${LEVELS[movement.score.level]}`,
    `${movement.queue_length}/${movement.queue_capacity}`,
    duration(movement.longest_wait_seconds),
    movement.flow_per_minute.toFixed(1),
  ];
  for (const text of cells) row.insertCell().textContent = text;
  return row;
}

function showAlerts(status) {
  const active = new Set();
  for (const junction of status.junctions) {
    for (const alert of junction.alerts) {
      const key = [junction.id, alert.movement_id, alert.kind, alert.started_at].join("|");
      active.add(key);
      const item = alertItems.get(key) ?? createAlert(key, alert);
      const seconds = (Date.parse(status.now) - Date.parse(alert.started_at)) / 1000;
      item.querySelector("strong").textContent = ALERT_TITLES[alert.kind];
      item.querySelector(".place").textContent = `${junction.name}, ${laneName(alert)}.`;
      item.querySelector(".since").textContent = alertExplanation(alert.kind, seconds);
    }
  }
  for (const [key, item] of alertItems) {
    if (!active.has(key)) {
      item.remove();
      alertItems.delete(key);
    }
  }
  document.title = active.size ? `(${active.size}) התראות, מצב הצמתים` : "מצב הצמתים";
}

function createAlert(key, alert) {
  const item = document.createElement("li");
  item.className = `alert ${alert.kind}`;
  const since = document.createElement("span");
  since.className = "since";
  // The time changes every second and must not be read aloud every time.
  since.setAttribute("aria-live", "off");
  const place = document.createElement("span");
  place.className = "place";
  item.append(document.createElement("strong"), place, since);
  page.alerts.append(item);
  alertItems.set(key, item);
  return item;
}

function showConnection(problem) {
  page.connection.hidden = !problem;
  if (page.connection.textContent !== problem) page.connection.textContent = problem;
}

function staleProblem(status) {
  const key = status.junctions.map(({ congestion }) => congestion?.measured_at).join();
  if (key !== lastMeasurement.key) lastMeasurement = { key, seenAt: performance.now() };
  const isStale = performance.now() - lastMeasurement.seenAt > STALE_AFTER_MS;
  return isStale ? "המדידות נעצרו. הנתונים למטה אינם עדכניים. הפעל מחדש את המערכת." : "";
}

async function refresh() {
  try {
    const response = await fetch("api/status", { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    page.clock.textContent = new Date(status.now).toLocaleTimeString("he-IL");
    page.clock.dateTime = status.now;
    page.speed.textContent = status.speed === 1
      ? "סימולציה בזמן אמת" : `סימולציה, פי ${status.speed} מזמן אמת`;
    status.junctions.forEach(showJunction);
    showAlerts(status);
    showConnection(staleProblem(status));
  } catch (error) {
    console.error(error);
    showConnection("אין קשר עם המערכת. הנתונים למטה אינם עדכניים. בדוק שהיא עדיין פועלת.");
  }
  setTimeout(refresh, POLL_MS);
}

refresh();
