from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def v2_next_week_carryover_score(
    player_games_next_wk: int,
    weekday_idx: int,
    adjusted_ev: float,
    off_night_bonus: float = 0.0,
) -> float:
    """Scores Sunday/late-week carryover equity for next week's schedule density."""
    weight = 1.0 if int(weekday_idx) == 6 else (0.45 if int(weekday_idx) >= 5 else 0.15)
    return round(weight * (max(0, int(player_games_next_wk)) * max(0.0, float(adjusted_ev)) + float(off_night_bonus)), 3)


def v2_goalie_and_block_adjust(
    base_delta_win_pct: float,
    base_win_pct: float,
    add_is_goalie: bool,
    opp_needs_pos: Optional[Iterable[str]] = None,
    add_pos: str = "",
) -> Dict[str, float]:
    """Adjusts move equity for goalie variance (protecting vs chasing) and opponent blocking."""
    adj = float(base_delta_win_pct)
    goalie_pen = 0.0
    block_bonus = 0.0

    if add_is_goalie:
        if float(base_win_pct) >= 75.0:
            goalie_pen = -1.25
        elif float(base_win_pct) <= 35.0:
            goalie_pen = 0.65

    opp_set = {str(p).strip().upper() for p in (opp_needs_pos or []) if str(p).strip()}
    if add_pos and str(add_pos).strip().upper() in opp_set:
        block_bonus = 0.45

    return {
        "adjusted_delta_win_pct": round(adj + goalie_pen + block_bonus, 3),
        "goalie_variance_adj": goalie_pen,
        "opponent_block_adj": block_bonus,
    }


def v2_rank_ir_activation_moves(
    candidates: List[Dict[str, Any]],
    open_active_slots: int,
) -> List[Dict[str, Any]]:
    """Ranks IR/DTD activations and multi-drop candidates by net EV per freed roster spot."""
    slots = max(0, int(open_active_slots))
    scored = []
    for item in candidates:
        net_ev = float(item.get("net_ev_delta", 0.0) or 0.0)
        starts_gain = float(item.get("starts_delta", 0.0) or 0.0)
        drops_needed = max(1, int(item.get("drops_needed", 1) or 1))
        slot_fit = 1.15 if slots >= drops_needed else 0.85
        priority = (net_ev + 2.4 * starts_gain) * slot_fit / drops_needed
        scored.append({**item, "activation_priority": round(priority, 3)})
    return sorted(scored, key=lambda x: x["activation_priority"], reverse=True)


def v2_join_matchup_outcomes(
    matchup_id: str,
    won_matchup: bool,
    my_final_score: float,
    opp_final_score: float,
    audit_path: Optional[Path] = None,
) -> int:
    """Appends realized weekly matchup outcomes to v2_verdict_audit.jsonl for calibration."""
    path = audit_path or (Path(__file__).resolve().parent / "v2_verdict_audit.jsonl")
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    out_lines: List[str] = []
    updated = 0
    stamp = datetime.now(timezone.utc).isoformat()
    for line in lines:
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("outcome_matchup_id") != matchup_id:
            rec["outcome_matchup_id"] = matchup_id
            rec["outcome_won"] = bool(won_matchup)
            rec["outcome_my_score"] = float(my_final_score)
            rec["outcome_opp_score"] = float(opp_final_score)
            rec["outcome_logged_utc"] = stamp
            updated += 1
        out_lines.append(json.dumps(rec, default=str))
    path.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")
    return updated
