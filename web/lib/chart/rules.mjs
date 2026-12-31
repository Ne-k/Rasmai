// Pure game-screen rules (no DOM): note speeds, note motion (NoteBase / HoldNote / TouchNoteB / SlideRoot), judge-label choice
// (JudgeGrade.Initialize) and the play result.
import { T, J, convertJudge, BOX } from './engine/timing.mjs';
import { clearRank, achieveInt, RANK_NAMES } from './engine/score.mjs';

// ---- option tables (C#/DB/Option*IDEnum.cs) ----
export const NOTE_SPEED = [...Array.from({ length: 37 }, (_, i) => 200 + 25 * i), 5000];                 // OptionNotespeedID values
export const TOUCH_SPEED = [175, 183, 200, 212, 225, 237, 250, 262, 275, 283, 300, 312, 325, 337, 350, 375, 400, 425, 450, 475, 500,
  525, 550, 575, 600, 625, 650, 675, 700, 725, 750, 775, 800, 825, 850, 875, 900, 5000];                  // OptionTouchspeedID values
export const SIZE = [0.7, 1, 1.3];                                                                        // OptionNotesize / OptionSlidesize
export const RANK_THRESHOLDS = [500000, 600000, 700000, 750000, 800000, 900000, 940000, 970000, 980000, 990000, 995000, 1000000, 1005000];

// ---- note motion, ms on the note clock ----
export const START_POS = 120, END_POS = 480;                               // NoteLauncher NoteStart / NoteEnd
export const TOUCH_RADIUS = { A: 400, B: 220, C: 0, D: 410, E: 310 };      // Touch*_Launcher NoteStart y
export const defaultMsec = (speed) => (1000 / (speed / 60)) * 4;           // GameManager.GetNoteSpeedForBeat * 4
const bugAdjust = (speed) => { const s = speed / 150; return (s - 1) * (-0.5 / s) * 1.6 * 1000 / 60; };   // NoteBase.GetMaiBugAdjustMSec

// NoteBase.GetNoteYPosition + NoteCheck scale + NoteGuide scale/alpha.  null before the note exists.
export function tapMotion(t, now, speed) {
  const D = defaultMsec(speed), bug = bugAdjust(speed), start = t - 2 * D - bug;
  if (now < start) return null;
  const sc = now >= start + D ? 1 : Math.max(0, 1 - (start + D - now) / D);
  if (now <= start + D) return { y: START_POS, scale: sc, guide: 0.25, guideA: (now - start) / D, moving: false };
  const p = 1 - (t - now) / D, k = -(1 / 120) * (speed / 150 - 1);
  return { y: START_POS + (END_POS - START_POS) * p + (END_POS - START_POS) * k, scale: sc, guide: 0.25 + 0.75 * p + 0.75 * k, guideA: 1, moving: true };
}

// HoldNote.Execute: head y, body length (along the lane, inward from the head), scale
export function holdMotion(t, tail, now, speed) {
  const m = tapMotion(t, now, speed);
  if (!m) return null;
  const D = defaultMsec(speed), bug = bugAdjust(speed);
  const y = Math.min(m.y, END_POS);
  let len = 0;
  if (m.moving) {
    const t2 = tail - bug;
    if (t2 - D <= now) {
      if (tail > now) len = y - START_POS - (END_POS - START_POS) * (1 - (Math.max(t2, now) - now) / D);
    } else len = y - START_POS;
  }
  return { y, len: Math.max(0, len), scale: m.scale, guide: Math.min(1, m.guide), guideA: m.guideA, tailOn: m.moving && tail - bug - D <= now };
}

// TouchNoteB.GetNoteYPosition: plates fade in for DT/4, then close in on the point with the game's quartic
export function touchMotion(t, now, touchSpeed) {
  const D = defaultMsec(touchSpeed), disp = D * 0.25, start = t - (D + disp);
  if (now <= start) return null;
  if (now <= start + disp) return { plateA: Math.min(1, (now - start) / disp), close: 0, just: false };
  let f = (now - (start + disp)) / D;
  f = 3.5 * f ** 4 - 3.75 * f ** 3 + 1.45 * f ** 2 - 0.05 * f + 0.0005;
  return { plateA: 1, close: Math.min(1, f), just: now >= t };
}

// SlideRoot.UpdateAlpha (arrows) and MoveStarLane (star alpha/scale) before launch
export function slideArrowAlpha(t, now, speed, slideSpeed = 10) {
  const D = defaultMsec(speed), from = t - 2 * D + ((2 * D) / 21) * slideSpeed;
  if (now + 50 >= t) return 1;                                     // IsNoteCheckTimeStartIgnoreJudgeWait (JudgeAdjustMs)
  if (now < from) return 0;
  return t - from < 200 ? 0.5 * (1 - (t - now) / Math.max(1e-6, now - from)) : Math.min(0.5, 0.5 * ((now - from) / 200));
}
export function slideStar(t, launch, now, size = 1) {
  if (now <= t) return { a: 0, scale: 0.75 * size };
  if (now <= launch) { const p = (now - t) / Math.max(1e-6, launch - t); return { a: p, scale: (0.5 + p) * size }; }
  return { a: 1, scale: 1.5 * size };
}

// ---- JudgeGrade.Initialize / InitializeBreak: which labels to show for a judgement ----
// dispJudge = OptionDispjudgeID index (0 Type1A .. 14 Type4E).  -> {main, fastLate, add} sprite names (UI_GAM_<name>) or null = hidden
export function judgeLabels(timing, dispJudge, judgeType, isBreak = false) {
  if (timing === T.TooFast || timing === T.TooLate) return { main: 'Miss' };
  const box = convertJudge(timing), brkType = judgeType === J.Break;
  const FL = timing < T.Critical ? 'Fast' : 'Late';
  const d = dispJudge;
  const inA = d === 0 || d === 5, inB = [1, 4, 6, 9, 11].includes(d), inC = [2, 7, 12].includes(d), inD = [3, 8, 10, 13].includes(d);
  if (box === BOX.Good || box === BOX.Great) {
    const w = box === BOX.Good ? 'Good' : 'Great';
    if (inA) return { main: w };
    if (inB) return { main: w, fastLate: FL };
    if (inC) return { main: FL + w };
    if (inD) return { main: FL };
    return brkType ? { main: FL } : null;                          // 4E
  }
  if (box === BOX.Perfect) {
    if ([0, 1, 2, 5, 6, 7].includes(d)) return { main: 'Perfect' };
    if (d === 4 || d === 9) return brkType ? { main: 'Perfect', fastLate: FL } : { main: 'Perfect' };
    if (d === 11) return { main: 'Perfect', fastLate: FL };
    if (d === 12) return { main: FL + 'Perfect' };
    if (d === 13) return { main: FL };
    if (d === 10 || d === 14) return brkType ? { main: FL } : null;
    return null;                                                   // 1D, 2D
  }
  // Critical
  if ([0, 1, 2, 4].includes(d)) return { main: 'Perfect', add: isBreak ? 'Perfect_Break' : undefined };
  if ([5, 6, 7, 9, 11, 12].includes(d)) return { main: 'Critical', add: isBreak ? 'Critical_Break' : undefined };
  return null;
}

// JudgeGrade@Action.anim (0.25 s): scale 1.3 -> 1 in 5 frames, alpha held then out over the last 5 frames; Add flickers every 2 frames
export function judgeAnim(sec) {
  if (sec < 0 || sec >= 0.25) return null;
  const scale = sec < 0.08333 ? 1.3 - 0.3 * (sec / 0.08333) : 1;
  const alpha = sec < 0.16667 ? 1 : Math.max(0, 1 - (sec - 0.16667) / 0.08333);
  return { scale, alpha, add: Math.floor(sec / 0.033333) % 2 === 1 };
}
// SlideJudge@Action.anim (0.333 s): alpha 0 -> 1 in 5 frames, holds, out in the last 5
export function slideJudgeAnim(sec) {
  if (sec < 0 || sec >= 0.33333) return null;
  return { alpha: sec < 0.08333 ? sec / 0.08333 : sec < 0.25 ? 1 : 1 - (sec - 0.25) / 0.08333, add: Math.floor(sec / 0.033333) % 2 === 1 };
}

// GameUpperGaugeCtrl.ExecuteAchivement / GameAchiveNum: "%3d.dddd%" from the integer achievement (x10000)
export function achieveText(pct) {
  const a = achieveInt(pct), s = String(a).padStart(7, '0');
  return `${String(Math.floor(a / 10000)).padStart(3, ' ')}.${s.slice(3, 7)}%`;
}
export const rankOf = (pct) => clearRank(pct, RANK_THRESHOLDS);

// the play result Game hands to Result (app.data.credit.last)
export function playResult(score, { song, slot, title, level, autoplay = false, skipped = false }) {
  const ach = score.achievement, rank = rankOf(ach);
  return {
    song, slot, title, level, autoplay, skipped,
    achievement: ach, rank: RANK_NAMES[rank], rankId: rank,
    dx: score.dxScore, dxMax: score.dxMax, comboType: score.comboType, maxCombo: score.maxCombo, theoryCombo: score.kinds.length,
    counts: { ...score.counts }, fast: score.fast, late: score.late,
    byKind: score.byKind.map((r) => r.slice()),
  };
}
