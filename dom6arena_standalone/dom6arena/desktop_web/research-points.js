"use strict";

// Consecutive nine-level schedules in the Windows 6.40 data table. The user
// selects the schedule for this comparison. No simulated levels enter here.
const ResearchPoints = (() => {
  const prices = [20, 25, 50, 100, 200, 400, 700, 1300, 2400, 4400, 8100, 14900, 14900];

  function school(profile, key, difficulty) {
    const level = profile?.levels?.[key], points = profile?.points?.[key];
    if (!Number.isInteger(difficulty) || difficulty < 0 || difficulty > 4 ||
        !Number.isInteger(level) || level < 0 || level >= 9 ||
        !Number.isInteger(points) || points < 0 || points >= prices[difficulty + level]) return null;
    let spent = points;
    for (let i = 0; i < level; i++) spent += prices[difficulty + i];
    return {spent, remaining: prices[difficulty + level] - points};
  }

  // A gap in one school's evidence invalidates that school's estimate and
  // the seven-school total, even if the other schools have valid readings.
  function snapshot(profiles, keys, difficulty) {
    return Object.fromEntries(keys.map(key => {
      const values = profiles.map(profile => school(profile, key, difficulty)?.spent);
      const confirmed = values.every(value => value === values[0]) ? values[0] : null;
      return [key, confirmed ?? null];
    }));
  }

  function change(earlier, later, turns) {
    const gains = {};
    let total = 0;
    for (const [key, after] of Object.entries(later)) {
      const before = earlier?.[key];
      if (turns > 0 && before != null && after != null && after >= before) {
        gains[key] = after - before;
        if (total !== null) total += gains[key];
      } else total = null;
    }
    return {gains, total, average: total === null ? null : total / turns};
  }

  return {school, snapshot, change};
})();

if (typeof module !== "undefined") module.exports = ResearchPoints;
