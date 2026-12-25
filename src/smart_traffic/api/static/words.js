// All Hebrew wording that depends on data.

export const LEVELS = { light: "זורם", moderate: "עמוס", heavy: "פקוק" };
export const ALERT_TITLES = { possible_incident: "חשד לתאונה", long_wait: "המתנה ארוכה" };
export const SIDES = { north: "צפון", east: "מזרח", south: "דרום", west: "מערב" };
const TURNS = { left: "שמאלה", straight_or_right: "ישר או ימינה" };

export function laneName({ direction, turn }) {
  return `${TURNS[turn]} מ${SIDES[direction]}`;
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
