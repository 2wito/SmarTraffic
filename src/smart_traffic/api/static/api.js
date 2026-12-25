// The only place that talks to the server.

const TIMEOUT_MS = 5000;

async function request(path, options = {}) {
  const response = await fetch(path, { signal: AbortSignal.timeout(TIMEOUT_MS), ...options });
  if (!response.ok) throw new Error(`HTTP ${response.status} from ${path}`);
  return response.json();
}

function send(method, path, body) {
  return request(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const getStatus = () => request("api/status");

export const changeSettings = (change) => send("PATCH", "api/settings", change);

export function changeQueue(junctionId, movementId, change) {
  const [junction, movement] = [junctionId, movementId].map(encodeURIComponent);
  return send("POST", `api/junctions/${junction}/movements/${movement}/queue`, { change });
}
