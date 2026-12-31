from __future__ import annotations

from typing import Dict, Iterable, List, Tuple
import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment


def _normalize_positions(pos_val: object, grp_val: object = "") -> set[str]:
    raw = str(pos_val or "").upper().replace("/", ",").replace("|", ",")
    tokens = {t.strip() for t in raw.split(",") if t.strip()}
    grp = str(grp_val or "").upper().strip()

    expanded: set[str] = set()
    if grp in {"G", "GOALIE"} or "G" in tokens or "GOALIE" in tokens:
        expanded.add("G")
        return expanded

    for tok in tokens:
        if tok in {"C", "CENTER"}:
            expanded.add("C")
        elif tok in {"LW", "L", "W", "WING"}:
            expanded.add("LW")
        elif tok in {"RW", "R"}:
            expanded.add("RW")
        elif tok in {"F", "FWD", "FORWARD"}:
            expanded.update({"C", "LW", "RW"})
        elif tok in {"D", "DEF", "DEFENSE"}:
            expanded.add("D")
    return expanded


def _expand_slots(slot_caps: Dict[str, int]) -> List[Tuple[str, set[str]]]:
    """Expand slot counts into individual assignable active slots."""
    slots: List[Tuple[str, set[str]]] = []
    for raw_slot, count in slot_caps.items():
        slot_name = str(raw_slot).strip()
        n = int(count or 0)
        if n <= 0 or slot_name in {"Bench", "BN", "IR", "IR+", "7", "8"}:
            continue
        upper = slot_name.upper()
        if upper in {"C", "LW", "RW", "D", "G"}:
            allowed = {upper}
        elif upper in {"F", "FWD"}:
            allowed = {"C", "LW", "RW"}
        elif upper in {"UTIL", "U", "FLEX"}:
            allowed = {"C", "LW", "RW", "D"}
        elif upper in {"SKATER", "P"}:
            allowed = {"C", "LW", "RW", "D"}
        else:
            continue

        for i in range(n):
            slots.append((f"{slot_name}_{i}", allowed))
    return slots


def solve_daily_lineup_exact(
    day_df: pd.DataFrame,
    slot_caps: Dict[str, int],
    score_col: str = "Day_EV",
    locked_col: str = "IndivLocked",
    slot_col: str = "Slot",
    ir_col: str = "Slot",
) -> Tuple[Dict[int, str], List[int], float]:
    """
    Exact bipartite lineup solver for a single slate day.

    Returns:
        assigned_slots: {df_index: slot_label} for players placed in active slots
        benched_indices: list of df_index values left on Bench (or IR)
        total_score: sum of score_col for assigned active players
    """
    slots = _expand_slots(slot_caps)
    if day_df.empty or not slots:
        return {}, list(day_df.index), 0.0

    eligible_mask = day_df[ir_col].astype(str).str.upper() != "IR"
    elig_df = day_df[eligible_mask].copy()
    ir_indices = list(day_df[~eligible_mask].index)

    if elig_df.empty:
        return {}, ir_indices, 0.0

    player_indices = list(elig_df.index)
    n_players = len(player_indices)
    n_slots = len(slots)

    locked_assignments: Dict[int, int] = {}
    used_slots: set[int] = set()
    if locked_col in elig_df.columns and slot_col in elig_df.columns:
        for p_pos, idx in enumerate(player_indices):
            row = elig_df.loc[idx]
            is_locked = bool(row.get(locked_col, False))
            cur_slot = str(row.get(slot_col, "")).strip()
            if is_locked and cur_slot not in {"", "Bench", "BN", "IR", "IR+"}:
                for s_pos, (s_label, s_allowed) in enumerate(slots):
                    if s_pos in used_slots:
                        continue
                    prefix = s_label.rsplit("_", 1)[0].upper()
                    if prefix == cur_slot.upper() or cur_slot.upper() in s_allowed:
                        locked_assignments[p_pos] = s_pos
                        used_slots.add(s_pos)
                        break

    NEG_INF = -1e9
    score_matrix = np.full((n_players, n_slots), NEG_INF, dtype=float)

    for p_pos, idx in enumerate(player_indices):
        row = elig_df.loc[idx]
        p_ev = float(row.get(score_col, 0.0) or 0.0)
        p_pos_set = _normalize_positions(row.get("Pos", ""), row.get("Grp", ""))

        for s_pos, (s_label, s_allowed) in enumerate(slots):
            if p_pos in locked_assignments:
                score_matrix[p_pos, s_pos] = 0.0 if locked_assignments[p_pos] == s_pos else NEG_INF
            elif s_pos in used_slots:
                score_matrix[p_pos, s_pos] = NEG_INF
            elif p_pos_set & s_allowed:
                prefix = s_label.rsplit("_", 1)[0].upper()
                util_penalty = 1e-4 if prefix in {"UTIL", "U", "FLEX", "F", "FWD"} else 0.0
                score_matrix[p_pos, s_pos] = p_ev - util_penalty

    row_ind, col_ind = linear_sum_assignment(score_matrix, maximize=True)

    assigned_slots: Dict[int, str] = {}
    assigned_p_positions: set[int] = set()
    total_score = 0.0

    for r, c in zip(row_ind, col_ind):
        if score_matrix[r, c] <= NEG_INF / 2:
            continue
        idx = player_indices[r]
        assigned_slots[idx] = slots[c][0].rsplit("_", 1)[0]
        assigned_p_positions.add(r)
        total_score += float(elig_df.loc[idx].get(score_col, 0.0) or 0.0)

    benched_indices = [
        player_indices[r] for r in range(n_players) if r not in assigned_p_positions
    ] + ir_indices

    return assigned_slots, benched_indices, round(total_score, 2)


def audit_schedule_exact(
    roster_df: pd.DataFrame,
    games_by_date: Dict[str, dict],
    dates: Iterable[str],
    slot_caps: Dict[str, int],
    today_str: str = "",
    base_score_col: str = "WarRoom_Score",
) -> Dict[int, int]:
    """
    Count how many playing-day starts each roster row loses to benching
    across `dates` using exact daily bipartite assignment.
    """
    benched_counts = {idx: 0 for idx in roster_df.index}
    for d_str in dates:
        playing_teams = set(games_by_date.get(d_str, {}).get("teams", set()))
        if not playing_teams:
            continue

        day_rows = roster_df[
            (roster_df["Slot"] != "IR")
            & (roster_df.get("Est_Days_Out", 0) <= 7)
            & (roster_df["NHL"].isin(playing_teams))
        ].copy()
        if day_rows.empty:
            continue

        if d_str != today_str and "IndivLocked" in day_rows.columns:
            day_rows["IndivLocked"] = False

        gp_hint = day_rows.get("Starts_NextWk", pd.Series(1, index=day_rows.index)).clip(lower=1)
        day_rows["Day_EV"] = pd.to_numeric(day_rows[base_score_col], errors="coerce").fillna(0.0) / gp_hint

        assigned, benched, _ = solve_daily_lineup_exact(day_rows, slot_caps, score_col="Day_EV")
        for idx in benched:
            if idx in benched_counts:
                benched_counts[idx] += 1
        _ = assigned
    return benched_counts


def simulate_matchup_win_prob(
    my_live_score: float,
    opp_live_score: float,
    my_rem_ev: float,
    opp_rem_ev: float,
    my_rem_starts: float = 57.0,
    opp_rem_starts: float = 58.0,
    skater_std_per_start: float = 2.6,
    goalie_std_per_start: float = 5.5,
    my_goalie_share: float = 0.14,
    opp_goalie_share: float = 0.14,
    n_sims: int = 10000,
    seed: int = 42,
) -> Dict[str, float]:
    """
    Vectorized Monte Carlo matchup simulator.
    Models remaining variance across skater and goalie starts to estimate
    win probability instead of relying on point estimates alone.
    """
    rng = np.random.default_rng(seed)

    def _total_std(rem_starts: float, g_share: float) -> float:
        s_starts = max(0.0, rem_starts * (1.0 - g_share))
        g_starts = max(0.0, rem_starts * g_share)
        variance = (s_starts * (skater_std_per_start ** 2)) + (g_starts * (goalie_std_per_start ** 2))
        return float(np.sqrt(max(1.0, variance)))

    my_std = _total_std(my_rem_starts, my_goalie_share)
    opp_std = _total_std(opp_rem_starts, opp_goalie_share)

    my_totals = my_live_score + rng.normal(loc=my_rem_ev, scale=my_std, size=n_sims)
    opp_totals = opp_live_score + rng.normal(loc=opp_rem_ev, scale=opp_std, size=n_sims)
    margins = my_totals - opp_totals

    return {
        "win_prob": round(float(np.mean(margins > 0.0)), 4),
        "win_prob_pct": round(max(0.1, min(99.9, float(np.mean(margins > 0.0) * 100.0))), 1),
        "proj_margin": round(float(np.mean(margins)), 1),
        "p10_margin": round(float(np.percentile(margins, 10)), 1),
        "p90_margin": round(float(np.percentile(margins, 90)), 1),
        "my_std": round(my_std, 1),
        "opp_std": round(opp_std, 1),
    }


def evaluate_move_win_prob_delta(
    base_kwargs: Dict[str, float],
    my_ev_delta: float,
    my_starts_delta: float = 0.0,
) -> Dict[str, float]:
    """Compare baseline win probability against a hypothetical roster move."""
    base = simulate_matchup_win_prob(**base_kwargs)
    sim_kwargs = dict(base_kwargs)
    sim_kwargs["my_rem_ev"] = float(sim_kwargs.get("my_rem_ev", 0.0)) + my_ev_delta
    sim_kwargs["my_rem_starts"] = float(sim_kwargs.get("my_rem_starts", 0.0)) + my_starts_delta
    after = simulate_matchup_win_prob(**sim_kwargs)

    return {
        "base_win_pct": base["win_prob_pct"],
        "after_win_pct": after["win_prob_pct"],
        "delta_win_pct": round(after["win_prob_pct"] - base["win_prob_pct"], 2),
        "delta_margin": round(after["proj_margin"] - base["proj_margin"], 1),
    }


def empirical_bayes_rate(
    player_rate: float,
    games_played: float,
    prior_rate: float,
    prior_weight: float = 10.0,
) -> float:
    """
    Shrink small-sample FPTS/G toward a positional prior.
    Uses larger prior_weight (e.g., 12-15) for goalies than skaters (8-10).
    """
    gp = max(0.0, float(games_played or 0.0))
    k = max(0.1, float(prior_weight))
    return float((gp * float(player_rate or 0.0) + k * float(prior_rate or 0.0)) / (gp + k))


def project_player_adjusted_ev(
    season_fpts_pg: float,
    games_played: float,
    l15_fpts_pg: float | None = None,
    l7_fpts_pg: float | None = None,
    pos_group: str = "F",
    prior_rate: float | None = None,
    opp_def_mult: float = 1.0,
    is_b2b: bool = False,
    home_ice: bool = False,
    clamp_low: float = 0.80,
    clamp_high: float = 1.25,
) -> Dict[str, float]:
    """
    Compute Empirical Bayes, phase-weighted, and matchup-adjusted EV per start.
    - opp_def_mult: >1.0 for weaker defenses (e.g. 1.08), <1.0 for elite defenses (e.g. 0.93).
    - is_b2b: applies fatigue discount (larger for goalies than skaters).
    """
    grp = str(pos_group or "F").upper().strip()
    is_goalie = grp in {"G", "GOALIE"}

    default_prior = 6.5 if is_goalie else (2.8 if grp == "D" else 3.2)
    prior_w = 14.0 if is_goalie else 9.0
    mu_season = empirical_bayes_rate(
        player_rate=season_fpts_pg,
        games_played=games_played,
        prior_rate=default_prior if prior_rate is None else prior_rate,
        prior_weight=prior_w,
    )

    # Blend season + recent form (if available), then clamp against noise spikes
    l15_val = mu_season if l15_fpts_pg is None else float(l15_fpts_pg)
    l7_val = l15_val if l7_fpts_pg is None else float(l7_fpts_pg)
    blended = (0.50 * mu_season) + (0.30 * l15_val) + (0.20 * l7_val)

    lo = mu_season * clamp_low
    hi = mu_season * clamp_high
    clamped = float(np.clip(blended, lo, hi))

    # Matchup / fatigue / venue multipliers
    b2b_mult = (0.90 if is_goalie else 0.96) if is_b2b else 1.0
    home_mult = 1.02 if home_ice else 1.0
    opp_mult = float(np.clip(opp_def_mult, 0.85, 1.18))

    adjusted = clamped * opp_mult * b2b_mult * home_mult
    return {
        "mu_season": round(mu_season, 3),
        "blended": round(blended, 3),
        "clamped": round(clamped, 3),
        "adjusted_ev": round(float(adjusted), 3),
        "total_mult": round(float(opp_mult * b2b_mult * home_mult), 3),
    }


def dynamic_add_cost_and_verdict(
    base_win_pct: float,
    after_win_pct: float,
    adds_remaining: int,
    reserved_adds: int = 2,
    days_left_in_matchup: int = 5,
    weeks_to_playoffs: int = 10,
    is_dead_weight_drop: bool = False,
    hours_left_in_week: float | None = None,
    carryover_ev: float = 0.0,
) -> Dict[str, object]:
    """
    Price an add dynamically in Win% units using Monte Carlo win probability,
    remaining add scarcity, and playoff horizon value.
    """
    delta_win = round(float(after_win_pct) - float(base_win_pct), 2)
    usable_adds = max(0, int(adds_remaining) - int(reserved_adds))

    # Continuous Option-Value Hurdle (day-agnostic, backward-compatible)
    # 1. Base leverage hurdle: smoothly scales with how close/decided the matchup is
    bw = max(0.0, min(100.0, float(base_win_pct)))
    if bw >= 80.0:
        # Above 80% win prob, marginal same-week win% shrinks; raise same-week churn gate smoothly
        hurdle = 1.25 + ((bw - 80.0) / 20.0) * 2.25
    elif bw <= 40.0:
        # Trailing/desperate: lower hurdle smoothly toward 0.50%
        hurdle = max(0.50, 1.25 - ((40.0 - bw) / 40.0) * 0.75)
    else:
        hurdle = 1.25

    # 2. Scarcity / liquidity adjustment (marginal cost of burning the next add)
    if usable_adds <= 0:
        hurdle += 3.00
    elif adds_remaining <= 2:
        hurdle += 1.25
    elif usable_adds >= 4:
        hurdle -= 0.45

    # 3. Playoff / urgency / surplus-add adjustments (preserve existing flags)
    if weeks_to_playoffs <= 3:
        hurdle -= 0.50
    try:
        if "is_must_win" in locals() and is_must_win:
            hurdle -= 0.75
    except Exception:
        pass

    # 4. Continuous time-decay factor (theta) if hours_left_in_week is supplied
    _hrs_left = locals().get("hours_left_in_week", None)
    if _hrs_left is not None:
        try:
            _frac_left = max(0.0, min(1.0, float(_hrs_left) / 168.0))
            # As unused adds approach expiry, option value of waiting decays smoothly
            hurdle *= (0.30 + 0.70 * _frac_left)
        except Exception:
            pass

    hurdle = round(max(0.25, hurdle), 2)
    _c_ev = float(carryover_ev or 0.0)
    _frac_left = 0.5 if hours_left_in_week is None else max(0.0, min(1.0, float(hours_left_in_week) / 168.0))
    _ev_hurdle = 3.0 + (1.5 if usable_adds <= 1 else 0.0) + (1.5 * _frac_left)
    _clinched_carryover = bool(
        (float(base_win_pct) >= 96.0)
        and (usable_adds > 0)
        and (_c_ev >= _ev_hurdle)
    )
    approved = bool(((delta_win >= hurdle) or _clinched_carryover) and (adds_remaining > 0))

    if adds_remaining <= 0:
        reason = "NO_ADDS_LEFT"
    elif usable_adds <= 0 and delta_win < hurdle:
        reason = "RESERVED_BUFFER_PROTECTED"
    elif _clinched_carryover and delta_win < hurdle:
        reason = "CLINCHED_CARRYOVER_EDGE"
    elif approved:
        reason = "POSITIVE_WIN_PROB_EDGE"
    else:
        reason = "BELOW_DYNAMIC_HURDLE"

    return {
        "approved": approved,
        "verdict": "EXECUTE_ADD" if approved else "HOLD",
        "reason": reason,
        "delta_win_pct": delta_win,
        "required_hurdle_pct": hurdle,
        "usable_adds": usable_adds,
    }


def build_engine_v2_shadow_summary(
    my_live_score: float,
    opp_live_score: float,
    my_proj_final: float,
    opp_proj_final: float,
    my_rem_starts: float,
    opp_rem_starts: float,
    adds_remaining: int,
    reserved_adds: int = 2,
    days_left_in_matchup: int = 5,
    weeks_to_playoffs: int = 10,
    hours_left_in_week: float | None = None,
) -> Dict[str, object]:
    """Read-only telemetry card comparing point projections vs. Monte Carlo win odds."""
    my_rem_ev = max(0.0, float(my_proj_final) - float(my_live_score))
    opp_rem_ev = max(0.0, float(opp_proj_final) - float(opp_live_score))

    sim = simulate_matchup_win_prob(
        my_live_score=float(my_live_score),
        opp_live_score=float(opp_live_score),
        my_rem_ev=my_rem_ev,
        opp_rem_ev=opp_rem_ev,
        my_rem_starts=float(my_rem_starts),
        opp_rem_starts=float(opp_rem_starts),
    )
    verdict = dynamic_add_cost_and_verdict(
        base_win_pct=sim["win_prob_pct"],
        after_win_pct=sim["win_prob_pct"],
        adds_remaining=adds_remaining,
        reserved_adds=reserved_adds,
        days_left_in_matchup=days_left_in_matchup,
        weeks_to_playoffs=weeks_to_playoffs,
        hours_left_in_week=hours_left_in_week,
    )
    return {
        "win_prob_pct": sim["win_prob_pct"],
        "proj_margin": sim["proj_margin"],
        "p10_p90": f"{sim['p10_margin']} to {sim['p90_margin']}",
        "dynamic_hurdle_pct": verdict["required_hurdle_pct"],
        "usable_adds": verdict["usable_adds"],
    }
