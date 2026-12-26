import { getStatus } from "./api.js";
import { showTimes } from "./clock.js";
import { createMap } from "./junction-map.js";
import { createQueueEditor } from "./queue-editor.js";
import { listenToSettings, showSettings } from "./settings.js";
import {
  ALERT_TITLES, LEVELS, PARTS, SIGNAL_MODES, alertExplanation, approachingText, duration, laneName,
  roadName, vehicles,
} from "./words.js";

const POLL_MS = 500;
const STALE_AFTER_MS = 30000;
const ZURICH = "zurich";

const page = {
  connection: document.querySelector("#connection"),
  alerts: document.querySelector("#alerts"),
  junctions: document.querySelector("#junctions"),
  mainRoad: document.querySelector("#main-road"),
  zurich: document.querySelector("#zurich-view"),
  zurichLive: document.querySelector("#zurich-live"),
  zurichMissing: document.querySelector("#zurich-missing"),
  views: document.querySelectorAll(".views a"),
  template: document.querySelector("#junction-template"),
};
const cards = new Map();
const alertItems = new Map();
let lastMeasurement = { key: null, seenAt: performance.now() };

function createCard(id) {
  const root = page.template.content.firstElementChild.cloneNode(true);
  root.dataset.junction = id;
  const editor = createQueueEditor(root.querySelector(".queue-editor"), id);
  const map = createMap({ onLaneClick: (movementId) => editor.select(movementId) });
  root.querySelector(".map").append(map.element);
  (id === ZURICH ? page.zurichLive : page.junctions).append(root);
  const card = { root, map, editor };
  cards.set(id, card);
  return card;
}

function showJunction(junction) {
  const { root, map, editor } = cards.get(junction.id) ?? createCard(junction.id);
  const { congestion } = junction;
  const movements = congestion?.movements ?? [];
  const score = root.querySelector(".score");
  root.querySelector(".sign").textContent = junction.name;
  score.className = `score ${congestion?.score.level ?? ""}`;
  score.querySelector("strong").textContent = congestion?.score.value.toFixed(1) ?? "";
  score.querySelector("span").textContent = LEVELS[congestion?.score.level] ?? "ממתין למדידה";
  const signal = root.querySelector(".signal");
  signal.className = `signal ${junction.signal?.mode ?? ""}`;
  signal.textContent = signalText(junction);
  root.querySelector(".approaching").textContent = approachingText(junction.approaching);
  root.querySelector(".priority").textContent = priorityText(congestion);
  root.querySelector(".queue-editor").hidden = !congestion;
  root.querySelector("tbody").replaceChildren(...movements.map(laneRow));

  const blocked = junction.alerts
    .filter((alert) => alert.kind === "possible_incident")
    .map((alert) => alert.movement_id);
  map.update({
    movements,
    signal: junction.signal,
    blocked: new Set(blocked),
    name: junction.name,
  });
  editor.update(junction.name, movements);
}

function signalText({ signal, congestion }) {
  if (!signal || !congestion) return "";
  if (signal.light !== "green") return `מתחלף. ${SIGNAL_MODES[signal.mode]}.`;
  const going = congestion.movements.filter(({ id }) => signal.movements.includes(id));
  return `ירוק: ${roadName(going)}, עוד ${duration(signal.seconds_left)}. `
    + `${SIGNAL_MODES[signal.mode]}.`;
}

function priorityText(congestion) {
  if (!congestion) return "";
  const first = congestion.movements.find(({ id }) => id === congestion.first_priority);
  if (!first) return "אין רכבים שממתינים.";
  return `העמוס ביותר: ${laneName(first)}. ${vehicles(first.queue_length)}, `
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

function partsProblem(status) {
  if (status.stopped_parts.length === 0) return staleProblem(status);
  const names = status.stopped_parts.map((part) => PARTS[part]).join(", ");
  return `לא פועל כרגע: ${names}. הנתונים למטה אינם עדכניים.`;
}

function staleProblem(status) {
  const key = status.junctions.map(({ congestion }) => congestion?.measured_at).join();
  if (key !== lastMeasurement.key) lastMeasurement = { key, seenAt: performance.now() };
  const isStale = performance.now() - lastMeasurement.seenAt > STALE_AFTER_MS;
  return isStale ? "המדידות נעצרו. הנתונים למטה אינם עדכניים. הפעל מחדש את המערכת." : "";
}

function reportNoConnection(error) {
  console.error(error);
  showConnection("אין קשר עם המערכת. הנתונים למטה אינם עדכניים. בדוק שהיא עדיין פועלת.");
}

async function refresh() {
  try {
    const status = await getStatus();
    showTimes(status);
    showSettings(status.settings);
    page.zurichMissing.hidden = status.junctions.some(({ id }) => id === ZURICH);
    status.junctions.forEach(showJunction);
    showAlerts(status);
    showConnection(partsProblem(status));
  } catch (error) {
    reportNoConnection(error);
  }
  setTimeout(refresh, POLL_MS);
}

// The address holds the view, so a link or the back button leads to the right one.
function showView() {
  const isZurich = location.hash === `#${ZURICH}`;
  page.zurich.hidden = !isZurich;
  page.junctions.hidden = isZurich;
  page.mainRoad.hidden = isZurich;
  for (const link of page.views) {
    if ((link.hash === `#${ZURICH}`) === isZurich) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
}

addEventListener("hashchange", showView);
showView();
listenToSettings(reportNoConnection);
refresh();
