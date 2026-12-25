// Adds and removes waiting vehicles, for tests and demonstrations.

import { changeQueue } from "./api.js";
import { laneName, queueChangeResult } from "./words.js";

export function createQueueEditor(element, junctionId) {
  const lanes = element.querySelector("select");
  const result = element.querySelector(".queue-result");

  element.addEventListener("click", async ({ target }) => {
    const button = target.closest("button");
    if (!button) return;
    const change = Number(button.dataset.change);
    try {
      const { changed } = await changeQueue(junctionId, lanes.value, change);
      result.textContent = queueChangeResult(change, changed);
    } catch (error) {
      console.error(error);
      result.textContent = "השינוי לא בוצע. בדוק שהמערכת פועלת ונסה שוב.";
    }
  });

  return {
    update(name, movements) {
      element.setAttribute("aria-label", `שינוי התורים ב${name}`);
      // Rebuilding the list would close it while a person chooses.
      if (lanes.options.length === movements.length) return;
      lanes.replaceChildren(...movements.map((lane) => new Option(laneName(lane), lane.id)));
    },
    select(movementId) {
      lanes.value = movementId;
      result.textContent = "";
    },
  };
}
