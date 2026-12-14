import json
import math
import requests
import pandas as pd

POS_MAP = {1: "C", 2: "LW", 3: "RW", 4: "D", 5: "G"}
SLOT_NAMES = {0: "C", 1: "LW", 2: "RW", 3: "F", 4: "D", 5: "G", 6: "UTIL", 7: "BE", 8: "IR"}


def _slot_group(pos_id: int) -> str:
    if pos_id in (1, 2, 3):
        return "F"
    if pos_id == 4:
        return "D"
    if pos_id == 5:
        return "G"
    return "F"


def fetch_draft_state(cfg: dict, override_league_id: str | None = None, override_year: int | None = None) -> dict:
    year = int(override_year or cfg["year"])
    league_id = str(override_league_id or cfg["league_id"]).strip()
    url = (
        f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{year}"
        f"/segments/0/leagues/{league_id}?view=mDraftDetail&view=mSettings&view=mTeam&view=kona_player_info"
    )
    headers = {
        "X-Fantasy-Filter": json.dumps(
            {"players": {"limit": 750, "sortPercOwned": {"sortAsc": False, "sortPriority": 1}}}
        )
    }
    cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
    resp = requests.get(url, cookies=cookies, headers=headers, timeout=18)
    resp.raise_for_status()
    data = resp.json()

    dd = data.get("draftDetail", {}) or {}
    picks = sorted(dd.get("picks", []) or [], key=lambda x: int(x.get("overallPickNumber", 0)))
    teams = {int(t["id"]): t.get("name", f"Team {t['id']}") for t in (data.get("teams", []) or []) if "id" in t}
    roster_settings = (
        data.get("settings", {}).get("rosterSettings", {}).get("lineupSlotCounts", {}) or {}
    )
    stat_weights = {
        int(k): float(v)
        for k, v in (data.get("settings", {}).get("scoringSettings", {}).get("scoringItems", {}) or {}).items()
    } if isinstance(data.get("settings", {}).get("scoringSettings", {}).get("scoringItems"), dict) else {}

    if not stat_weights:
        for item in (data.get("settings", {}).get("scoringSettings", {}).get("scoringItems", []) or []):
            if "statId" in item and "points" in item:
                stat_weights[int(item["statId"])] = float(item["points"])

    pool_rows = []
    for entry in (data.get("players", []) or []):
        p = entry.get("player", {}) or {}
        pid = int(p.get("id", -1))
        if pid < 0:
            continue
        pos_id = int(p.get("defaultPositionId", 1))
        grp = _slot_group(pos_id)
        own = p.get("ownership", {}) or {}
        adp = float(own.get("averageDraftPosition") or 999.0)
        pct_owned = float(own.get("percentOwned") or 0.0)
        inj = str(p.get("injuryStatus") or "ACTIVE").upper()

        proj_pts = 0.0
        actual_pts = 0.0
        for st in (p.get("stats", []) or []):
            sid = int(st.get("seasonId", 0))
            src = int(st.get("statSourceId", -1))
            split = int(st.get("statSplitTypeId", -1))
            applied = float(st.get("appliedTotal") or 0.0)
            if sid == year and split == 0 and src == 1:
                proj_pts = applied
            elif sid == year and split == 0 and src == 0:
                actual_pts = applied

        base_pts = proj_pts if proj_pts > 0 else actual_pts
        pool_rows.append(
            {
                "playerId": pid,
                "Player": p.get("fullName", f"Player {pid}"),
                "Pos": POS_MAP.get(pos_id, "F"),
                "Grp": grp,
                "ProTeamId": int(p.get("proTeamId", 0)),
                "Status": inj,
                "ADP": round(adp, 1) if adp < 900 else 999.0,
                "Owned%": round(pct_owned, 1),
                "Proj_FPTS": round(proj_pts, 1),
                "Actual_FPTS": round(actual_pts, 1),
                "Model_FPTS": round(base_pts, 1),
            }
        )

    pool_df = pd.DataFrame(pool_rows).drop_duplicates(subset=["playerId"])
    return {
        "drafted": bool(dd.get("drafted", False)),
        "inProgress": bool(dd.get("inProgress", False)),
        "picks": picks,
        "teams": teams,
        "num_teams": max(len(teams), 12),
        "roster_settings": roster_settings,
        "pool_df": pool_df,
    }


def compute_snake_gap(current_overall: int, num_teams: int, my_slot: int) -> tuple[int, int]:
    """Return (next_my_overall_pick, picks_until_next_turn) for standard snake draft."""
    if current_overall <= 0:
        return my_slot, my_slot - 1
    cur_round = ((current_overall - 1) // num_teams) + 1
    for r in range(cur_round, cur_round + 4):
        pick_in_r = my_slot if (r % 2 == 1) else (num_teams - my_slot + 1)
        ov = (r - 1) * num_teams + pick_in_r
        if ov > current_overall:
            return ov, ov - current_overall - 1
    return current_overall + num_teams, num_teams - 1


def evaluate_draft_board(
    state: dict,
    my_team_id: int,
    cutoff_pick: int | None = None,
    goalie_cap: int = 4,
    f_slots: int = 9,
    d_slots: int = 4,
    util_slots: int = 1,
    g_slots: int = 2,
) -> dict:
    pool_df = state["pool_df"].copy()
    picks = state["picks"]
    num_teams = state["num_teams"]

    if cutoff_pick is not None:
        active_picks = [p for p in picks if int(p.get("overallPickNumber", 0)) <= cutoff_pick]
    else:
        active_picks = list(picks)

    drafted_ids = {int(p["playerId"]) for p in active_picks if "playerId" in p}
    my_ids = [int(p["playerId"]) for p in active_picks if int(p.get("teamId", -1)) == int(my_team_id)]

    # Infer my draft slot from Round 1 if available
    my_slot = 1
    for p in picks:
        if int(p.get("roundId", 0)) == 1 and int(p.get("teamId", -1)) == int(my_team_id):
            my_slot = int(p.get("roundPickNumber", 1))
            break

    next_overall = len(active_picks) + 1
    next_my_pick, picks_between = compute_snake_gap(next_overall, num_teams, my_slot)

    my_roster = pool_df[pool_df["playerId"].isin(my_ids)].copy()
    avail = pool_df[~pool_df["playerId"].isin(drafted_ids)].copy()

    if avail.empty:
        return {"recommendations": pd.DataFrame(), "my_roster": my_roster, "alerts": [], "next_overall": next_overall}

    # Replacement baseline = ~starter pool size across league (num_teams * starter slots)
    rep_f = avail[avail["Grp"] == "F"]["Model_FPTS"].nlargest(max(12, num_teams * 3)).min()
    rep_d = avail[avail["Grp"] == "D"]["Model_FPTS"].nlargest(max(8, num_teams * 2)).min()
    rep_g = avail[avail["Grp"] == "G"]["Model_FPTS"].nlargest(max(6, num_teams)).min()
    rep_map = {"F": float(rep_f or 0), "D": float(rep_d or 0), "G": float(rep_g or 0)}

    # Current roster counts
    cnt_f = int((my_roster["Grp"] == "F").sum())
    cnt_d = int((my_roster["Grp"] == "D").sum())
    cnt_g = int((my_roster["Grp"] == "G").sum())

    # Positional run detection over last 10 picks
    recent_ids = [int(p["playerId"]) for p in active_picks[-10:] if "playerId" in p]
    recent_df = pool_df[pool_df["playerId"].isin(recent_ids)]
    recent_g = int((recent_df["Grp"] == "G").sum())
    recent_d = int((recent_df["Grp"] == "D").sum())

    alerts = []
    if recent_g >= 3:
        alerts.append(f"Goalie Run Detected: {recent_g} goalies taken in last {len(recent_df)} picks.")
    if recent_d >= 4:
        alerts.append(f"Defense Run Detected: {recent_d} defensemen taken in last {len(recent_df)} picks.")

    # Tier drop-off per group (Best available vs 4th best available)
    cliff_map = {}
    for g in ("F", "D", "G"):
        top_g = avail[avail["Grp"] == g]["Model_FPTS"].nlargest(4).tolist()
        cliff_map[g] = round(top_g[0] - top_g[-1], 1) if len(top_g) >= 2 else 0.0

    # Score every undrafted player by Marginal Lineup VORP + Scarcity + Schedule Fit
    scores = []
    survival_labels = []
    reasons = []

    for _, row in avail.iterrows():
        grp = row["Grp"]
        pts = float(row["Model_FPTS"])
        adp = float(row["ADP"])
        raw_vorp = pts - rep_map[grp]

        # Lineup bottleneck multiplier (penalizes bench overflow once active slots fill)
        if grp == "G":
            if cnt_g >= goalie_cap:
                slot_mult = 0.05
                why = "Goalie cap reached"
            elif cnt_g < g_slots:
                slot_mult = 1.18
                why = f"Fills starting G ({cnt_g}/{g_slots})"
            elif cnt_g == g_slots:
                slot_mult = 0.92
                why = "Strong G3 tandem depth"
            else:
                slot_mult = 0.55
                why = "G4 bench spot"
        elif grp == "D":
            if cnt_d < d_slots:
                slot_mult = 1.15
                why = f"Fills starting D ({cnt_d}/{d_slots})"
            elif cnt_d == d_slots:
                slot_mult = 0.88
                why = "D5 off-night/injury flex"
            else:
                slot_mult = 0.58
                why = "Extra bench D"
        else:
            active_f_cap = f_slots + util_slots
            if cnt_f < f_slots:
                slot_mult = 1.10
                why = f"Fills starting F ({cnt_f}/{f_slots})"
            elif cnt_f < active_f_cap:
                slot_mult = 1.00
                why = "Fills UTIL slot"
            elif cnt_f <= active_f_cap + 2:
                slot_mult = 0.78
                why = "Off-night F rotation"
            else:
                slot_mult = 0.52
                why = "Crowded F bench bottleneck"

        # Tier cliff & run bonus
        scale_div = 1.65 if grp == "G" else 1.0; cliff_bonus = min((cliff_map[grp] / scale_div) * 0.14, 12.0)
        run_bonus = 8.0 if (grp == "G" and recent_g >= 3 and cnt_g < g_slots) else 0.0
        if grp == "D" and recent_d >= 4 and cnt_d < d_slots:
            run_bonus = 7.0

        # Injury risk discount
        inj_mult = 0.82 if row["Status"] not in ("ACTIVE", "NONE", "") else 1.0

        adj_vorp = (raw_vorp / (1.65 if grp == "G" else 1.0)) * slot_mult; draft_ev = round((adj_vorp + cliff_bonus + run_bonus) * inj_mult, 1)

        # Snake wheel survival estimate
        if adp >= 900:
            surv = "Late / Sleeper"
        elif adp <= next_overall + (picks_between * 0.65):
            surv = "Won't Survive Wheel"
        elif adp <= next_my_pick:
            surv = "50/50 at Wheel"
        else:
            surv = "Likely Survives"

        if cliff_bonus >= 10.0 and "cap" not in why.lower():
            why = f"{why} + Tier Cliff (-{cliff_map[grp]} pts)"

        scores.append(draft_ev)
        survival_labels.append(surv)
        reasons.append(why)

    avail["Draft_EV"] = scores
    avail["Wheel_Odds"] = survival_labels
    avail["WarRoom_Note"] = reasons

    recs = avail.sort_values(by=["Draft_EV", "Model_FPTS"], ascending=[False, False]).reset_index(drop=True)
    return {
        "recommendations": recs,
        "my_roster": my_roster,
        "alerts": alerts,
        "next_overall": next_overall,
        "next_my_pick": next_my_pick,
        "picks_between": picks_between,
        "counts": {"F": cnt_f, "D": cnt_d, "G": cnt_g},
    }

def render_draft_war_room(cfg: dict) -> None:
    import streamlit as st

    st.subheader("Draft War Room (Live & Replay)")
    col_a, col_b, col_c = st.columns([2, 2, 1])
    with col_a:
        mode = st.selectbox("Draft Source Mode", ["League Draft (Completed / Live)", "Custom Mock / League ID"], index=0)
    with col_b:
        override_id = st.text_input("ESPN League / Mock ID (optional)", value="") if mode == "Custom Mock / League ID" else ""
    with col_c:
        auto_refresh = st.checkbox("Auto-Poll (10s)", value=False)

    try:
        state = fetch_draft_state(cfg, override_league_id=override_id.strip() or None)
    except Exception as exc:
        st.error(f"Could not load draft state: {exc}")
        return

    picks = state.get("picks", [])
    total_picks = len(picks)
    cutoff = None
    if total_picks > 0 and not state.get("inProgress", False):
        cutoff = st.slider(
            "Replay Pick Cutoff (0 = Pre-Draft, Full = Completed Draft)",
            min_value=0,
            max_value=total_picks,
            value=min(35, total_picks),
            step=1,
        )

    res = evaluate_draft_board(state, my_team_id=int(cfg["team_id"]), cutoff_pick=cutoff)
    recs = res.get("recommendations", pd.DataFrame())

    for alert in res.get("alerts", []):
        st.warning(alert)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Next Overall Pick", res.get("next_overall", 1))
    m2.metric("Next My Snake Pick", res.get("next_my_pick", 1))
    m3.metric("Picks Until My Turn", res.get("picks_between", 0))
    cnts = res.get("counts", {"F": 0, "D": 0, "G": 0})
    m4.metric("My Drafted (F / D / G)", f"{cnts['F']} / {cnts['D']} / {cnts['G']}")

    if recs.empty:
        st.info("No undrafted players available at this draft point.")
        return

    st.markdown("### Top 5 Recommended Picks Right Now")
    top5 = recs.head(5)[["Player", "Pos", "ADP", "Model_FPTS", "Draft_EV", "Wheel_Odds", "WarRoom_Note"]]
    st.dataframe(top5, width="stretch", hide_index=True)

    pos_filter = st.multiselect("Filter Position", ["C", "LW", "RW", "D", "G"], default=[])
    view_df = recs if not pos_filter else recs[recs["Pos"].isin(pos_filter)]
    st.markdown("### Full Undrafted Board")
    st.dataframe(
        view_df[["Player", "Pos", "Status", "ADP", "Owned%", "Model_FPTS", "Draft_EV", "Wheel_Odds", "WarRoom_Note"]].head(50),
        width="stretch",
        hide_index=True,
    )

    if auto_refresh and state.get("inProgress", False):
        import time
        time.sleep(10)
        st.rerun()