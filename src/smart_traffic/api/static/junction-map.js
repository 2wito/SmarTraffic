// A junction seen from above. The queues grow outwards from the stop lines.

import { SIDES, laneName, vehicles } from "./words.js";

const SVG = "http://www.w3.org/2000/svg";
const SIZE = 300;
const CENTRE = SIZE / 2;
const HALF_ROAD = 40;
const LANE = HALF_ROAD / 2;
const STOP = CENTRE - HALF_ROAD;
const LANE_LENGTH = STOP - 6;
const MOST_DRAWN_CARS = 40;

// Every arm is drawn as the northern one and then rotated into place.
const ROTATION = { north: 0, east: 90, south: 180, west: 270 };
// Traffic keeps right, so from the north it uses the western half of the road.
const LANE_LEFT_EDGE = { straight_or_right: CENTRE - HALF_ROAD, left: CENTRE - LANE };
const SIDE_LABELS = {
  north: [CENTRE + HALF_ROAD + 6, 14, "start"],
  south: [CENTRE - HALF_ROAD - 6, SIZE - 6, "end"],
  east: [SIZE - 2, CENTRE + HALF_ROAD + 16, "end"],
  west: [2, CENTRE - HALF_ROAD - 8, "start"],
};

function draw(name, attributes, parent) {
  const element = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  parent?.append(element);
  return element;
}

function drawRoads(svg) {
  const start = CENTRE - HALF_ROAD;
  const width = HALF_ROAD * 2;
  draw("rect", { class: "asphalt", x: start, y: 0, width, height: SIZE }, svg);
  draw("rect", { class: "asphalt", x: 0, y: start, width: SIZE, height: width }, svg);
  for (const [direction, angle] of Object.entries(ROTATION)) {
    const arm = draw("g", { transform: `rotate(${angle} ${CENTRE} ${CENTRE})` }, svg);
    const [straight, left] = [CENTRE - HALF_ROAD, CENTRE - LANE];
    draw("path", { class: "marking centre", d: `M${CENTRE} 0V${STOP}` }, arm);
    draw("path", { class: "marking divider", d: `M${left} 0V${STOP}` }, arm);
    const x = straight + LANE / 2;
    draw("path", { class: "marking arrow", d: `M${x} ${STOP + 5}v11m-3 -3l3 3l3 -3` }, arm);
    const turn = `M${left + 7} ${STOP + 5}v7h8m-3 -3l3 3l-3 3`;
    draw("path", { class: "marking arrow", d: turn }, arm);
    const [labelX, labelY, anchor] = SIDE_LABELS[direction];
    const label = draw("text", { class: "side", x: labelX, y: labelY }, svg);
    // The page runs right to left, which would swap start and end.
    label.setAttribute("direction", "ltr");
    label.setAttribute("text-anchor", anchor);
    label.textContent = SIDES[direction];
  }
}

function drawLane(movement, light, isBlocked, parent, onLaneClick) {
  const lane = draw(
    "g", { transform: `rotate(${ROTATION[movement.direction]} ${CENTRE} ${CENTRE})` }, parent,
  );
  lane.addEventListener("click", () => onLaneClick(movement.id));
  draw("title", {}, lane).textContent =
    `${laneName(movement)}: ${vehicles(movement.queue_length)}`;
  const x = LANE_LEFT_EDGE[movement.turn];
  // A lane too long to show single cars is shown by how full it is.
  const slots = Math.min(movement.queue_capacity, MOST_DRAWN_CARS);
  const filled = Math.min(
    Math.ceil((movement.queue_length / movement.queue_capacity) * slots), slots,
  );
  const slot = LANE_LENGTH / slots;
  // Covers the whole lane, so that the tooltip also works when it is empty.
  draw("rect", { x, y: 0, width: LANE, height: STOP, fill: "transparent" }, lane);
  for (let index = 0; index < filled; index += 1) {
    draw("rect", {
      class: `car ${movement.score.level}`,
      x: x + 4,
      y: STOP - 4 - (index + 1) * slot,
      width: LANE - 8,
      height: slot * 0.75,
      rx: 1,
    }, lane);
  }
  const line = `M${x + 1} ${STOP}h${LANE - 2}`;
  draw("path", { class: `marking lamp ${light}`, d: line }, lane);
  if (isBlocked) {
    draw("rect", { class: "blocked", x, y: 2, width: LANE, height: STOP - 2 }, lane);
  }
}

export function createMap({ onLaneClick }) {
  const element = draw("svg", { viewBox: `0 0 ${SIZE} ${SIZE}`, role: "img" });
  drawRoads(element);
  const queues = draw("g", {}, element);
  return {
    element,
    update({ movements, signal, blocked, name }) {
      const total = movements.reduce((sum, { queue_length: length }) => sum + length, 0);
      element.setAttribute("aria-label", `${name}, ${vehicles(total)}. הפירוט בטבלה.`);
      queues.replaceChildren();
      for (const movement of movements) {
        const light = signal?.movements.includes(movement.id) ? signal.light : "red";
        drawLane(movement, light, blocked.has(movement.id), queues, onLaneClick);
      }
    },
  };
}
