// The real time in UTC. It ticks between the answers of the server.

const date = document.querySelector("#clock-date");
const time = document.querySelector("#clock-time");
const whole = document.querySelector("#clock");
const simulated = document.querySelector("#simulated-clock");

const TICK_MS = 200;
let serverAhead = null;

const inUtc = (options) => new Intl.DateTimeFormat("he-IL", { timeZone: "UTC", ...options });
const formatDate = inUtc({ day: "2-digit", month: "2-digit", year: "numeric" });
const formatTime = inUtc({
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function tick() {
  if (serverAhead === null) return;
  // Uses the server's time and a counter, so the clock of this computer does not matter.
  const now = new Date(performance.now() + serverAhead);
  date.textContent = formatDate.format(now);
  time.textContent = formatTime.format(now);
  whole.dateTime = now.toISOString();
}

export function showTimes(status) {
  serverAhead = Date.parse(status.real_now) - performance.now();
  const now = new Date(status.now);
  simulated.textContent =
    `שעון הסימולציה: ${formatDate.format(now)} ${formatTime.format(now)} UTC`;
}

setInterval(tick, TICK_MS);
