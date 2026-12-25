// All Hebrew wording that depends on data.

export const LEVELS = { light: "זורם", moderate: "עמוס", heavy: "פקוק" };
export const ALERT_TITLES = { possible_incident: "חשד לתאונה", long_wait: "המתנה ארוכה" };
export const SIGNAL_MODES = {
  adaptive: "זמן לפי העומס",
  fixed: "זמנים קבועים",
  emergency: "עדיפות לרכב חירום",
  green_wave: "גל ירוק",
};
export const SIDES = { north: "צפון", east: "מזרח", south: "דרום", west: "מערב" };
const TURNS = { left: "שמאלה", straight_or_right: "ישר או ימינה" };

export function laneName({ direction, turn }) {
  return `${TURNS[turn]} מ${SIDES[direction]}`;
}

// Movements that share a green light, such as "left from the north and the south".
export function roadName(movements) {
  const turns = new Set(movements.map(({ turn }) => turn));
  if (turns.size !== 1) return movements.map(laneName).join(", ");
  const sides = movements.map(({ direction }) => `מ${SIDES[direction]}`);
  return `${TURNS[movements[0].turn]} ${sides.join(" ו")}`;
}

export function vehicles(count) {
  return count === 1 ? "רכב אחד ממתין" : `${count} רכבים ממתינים`;
}

export function duration(seconds) {
  const whole = Math.max(0, Math.round(seconds));
  if (whole < 60) return `${whole} שניות`;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")} דקות`;
}

export function alertExplanation(kind, seconds) {
  return kind === "possible_incident"
    ? `אף רכב לא יצא כבר ${duration(seconds)}.`
    : `רכבים יוצאים לאט, והפקק נמשך ${duration(seconds)}.`;
}

export function approachingText(platoons) {
  if (platoons.length === 0) return "";
  const [next] = [...platoons].sort((a, b) => a.seconds_until_first - b.seconds_until_first);
  const count = next.vehicles === 1 ? "רכב אחד" : `${next.vehicles} רכבים`;
  const isAlone = next.vehicles === 1;
  const time = duration(next.seconds_until_first);
  let arrival = isAlone ? `מגיע בעוד ${time}` : `הראשון בעוד ${time}`;
  if (next.seconds_until_first < 1) arrival = isAlone ? "מגיע עכשיו" : "מגיעים עכשיו";
  return `בדרך מ${next.from_name}: ${count}, ${arrival}.`;
}

export function queueChangeResult(asked, changed) {
  if (changed === 0) return asked > 0 ? "הנתיב מלא." : "אין רכבים בנתיב.";
  const count = Math.abs(changed);
  const cars = count === 1 ? "רכב אחד" : `${count} רכבים`;
  const verb = changed > 0 ? "הוספת" : "הורדת";
  return changed === asked ? `${verb} ${cars}.` : `${verb} ${cars}, והנתיב מלא.`;
}

export const PARTS = {
  connector: "מחבר הנתונים",
  ingest: "קליטת האירועים",
  controller: "בקר הרמזורים",
};
