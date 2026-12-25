// The switches and the speed. The server decides; the controls follow it.

import { changeSettings } from "./api.js";

const smartLights = document.querySelector("#smart-lights");
const greenWave = document.querySelector("#green-wave");
const speed = document.querySelector("#speed");
const speedValue = document.querySelector("#speed-value");

// While a person drags or a change is on its way, an older status must not undo it.
let isDragging = false;
let changesOnTheWay = 0;

function describeSpeed(value) {
  return value === 1 ? "זמן אמת" : `פי ${value}`;
}

export function showSettings(settings) {
  if (isDragging || changesOnTheWay > 0) return;
  smartLights.checked = settings.smart_lights;
  greenWave.checked = settings.green_wave && settings.smart_lights;
  // Fixed lights cannot react to approaching vehicles.
  greenWave.disabled = !settings.smart_lights;
  speed.value = settings.speed;
  speedValue.textContent = describeSpeed(settings.speed);
}

export function listenToSettings(onError) {
  async function apply(change) {
    changesOnTheWay += 1;
    let settings = null;
    try {
      settings = await changeSettings(change);
    } catch (error) {
      onError(error);
    } finally {
      changesOnTheWay -= 1;
    }
    if (settings) showSettings(settings);
  }

  smartLights.addEventListener("change", () => apply({ smart_lights: smartLights.checked }));
  greenWave.addEventListener("change", () => apply({ green_wave: greenWave.checked }));
  speed.addEventListener("input", () => {
    isDragging = true;
    speedValue.textContent = describeSpeed(speed.valueAsNumber);
  });
  speed.addEventListener("change", () => {
    isDragging = false;
    apply({ speed: speed.valueAsNumber });
  });
}
