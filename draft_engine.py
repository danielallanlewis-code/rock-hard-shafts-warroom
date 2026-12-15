import json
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


def _fetch_pro_offnights(year: int) -> tuple[dict[int, str], dict[int, set[int]], dict[int, int]]:
    url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{year}?view=proTeamSchedules_wl"
    resp = requests.get(url, timeout=12)
    resp.raise_for_status()
    pro_teams = resp.json().get("settings", {}).get("proTeams", []) or []

    team_abbrev: dict[int, str] = {}
    team_periods: dict[int, set[int]] = {}
    period_game_counts: dict[int, int] = {}

    for pt in pro_teams:
        tid = int(pt.get("id", 0))
        if tid <= 0:
            continue
        team_abbrev[tid] = str(pt.get("abbrev", f"T{tid}")).upper()
        periods: set[int] = set()
        by_period = pt.get("proGamesByScoringPeriod", {}) or {}
        for sp_str, games in by_period.items():
            if games:
                sp = int(sp_str)
                periods.add(sp)
                period_game_counts[sp] = period_game_counts.get(sp, 0) + len(games)
        team_periods[tid] = periods

    off_night_periods = {sp for sp, cnt in period_game_counts.items() if cnt <= 14}
    off_night_counts = {
        tid: len(periods & off_night_periods) for tid, periods in team_periods.items()
    }
    return team_abbrev, team_periods, off_night_counts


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

    try:
        team_abbrev, team_periods, off_night_counts = _fetch_pro_offnights(year)
    except Exception:
        team_abbrev, team_periods, off_night_counts = {}, {}, {}

    dd = data.get("draftDetail", {}) or {}
    picks = sorted(dd.get("picks", []) or [], key=lambda x: int(x.get("overallPickNumber", 0)))
    teams = {int(t["id"]): t.get("name", f"Team {t['id']}") for t in (data.get("teams", []) or []) if "id" in t}
    roster_settings = (
        data.get("settings", {}).get("rosterSettings", {}).get("lineupSlotCounts", {}) or {}
    )

    pool_rows = []
    for entry in (data.get("players", []) or []):
        p = entry.get("player", {}) or {}
        pid = int(p.get("id", -1))
        if pid < 0:
            continue
        pos_id = int(p.get("defaultPositionId", 1))
        grp = _slot_group(pos_id)
        pro_tid = int(p.get("proTeamId", 0))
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
                "NHL": team_abbrev.get(pro_tid, "-"),
                "Pos": POS_MAP.get(pos_id, "F"),
                "Grp": grp,
                "ProTeamId": pro_tid,
                "OffNights": int(off_night_counts.get(pro_tid, 0)),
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
        "team_periods": team_periods,
        "pool_df": pool_df,
    }


def compute_snake_gap(current_overall: int, num_teams: int, my_slot: int) -> tuple[int, int]:
    if current_overall <= 0:
        return my_slot, my_slot - 1
    cur_round = ((current_overall - 1) // num_teams) + 1
    for r in range(cur_round, cur_round + 4):
        pick_in_r = my_slot if (r % 2 == 1) else (num_teams - my_slot + 1)
        ov = (r - 1) * num_teams + pick_in_r
        if ov > current_overall:
            return ov, ov - current_overall - 1
    return current_overall + num_teams, num_teams - 1


def _simulate_startable_gain(
    cand_row: pd.Series,
    my_roster: pd.DataFrame,
    team_periods: dict[int, set[int]],
    f_slots: int = 9,
    d_slots: int = 4,
    util_slots: int = 1,
    g_slots: int = 2,
) -> tuple[float, float]:
    grp = str(cand_row["Grp"])
    pts = float(cand_row["Model_FPTS"])
    pro_tid = int(cand_row["ProTeamId"])
    cand_periods = team_periods.get(pro_tid, set())
    total_games = max(len(cand_periods), 82)
    ppg = pts / total_games

    if not cand_periods:
        return round(pts * 0.85, 1), 85.0

    cap = (f_slots + util_slots) if grp == "F" else (d_slots if grp == "D" else g_slots)
    same_grp = my_roster[my_roster["Grp"] == grp]

    day_teammate_ppgs: dict[int, list[float]] = {}
    for _, tr in same_grp.iterrows():
        t_tid = int(tr["ProTeamId"])
        t_per = team_periods.get(t_tid, set())
        t_ppg = float(tr["Model_FPTS"]) / max(len(t_per), 82)
        for sp in t_per:
            day_teammate_ppgs.setdefault(sp, []).append(t_ppg)

    marginal_pts = 0.0
    startable_games = 0
    for sp in cand_periods:
        existing = sorted(day_teammate_ppgs.get(sp, []), reverse=True)
        if len(existing) < cap:
            marginal_pts += ppg
            startable_games += 1
        else:
            lowest_starter = existing[cap - 1]
            if ppg > lowest_starter:
                marginal_pts += (ppg - lowest_starter)
                startable_games += 1

    fit_pct = round((startable_games / len(cand_periods)) * 100.0, 0)
    return round(marginal_pts, 1), fit_pct


def evaluate_draft_board(
    state: dict,
    my_team_id: int,
    cutoff_pick: int | None = None,
    override_slot: int | None = None,
    extra_drafted_ids: set[int] | None = None,
    extra_my_ids: list[int] | None = None,
    goalie_cap: int = 4,
    f_slots: int = 9,
    d_slots: int = 4,
    util_slots: int = 1,
    g_slots: int = 2,
) -> dict:
    pool_df = state["pool_df"].copy()
    picks = state["picks"]
    num_teams = state["num_teams"]
    team_periods = state.get("team_periods", {}) or {}

    if cutoff_pick is not None:
        active_picks = [p for p in picks if int(p.get("overallPickNumber", 0)) <= cutoff_pick]
    else:
        active_picks = list(picks)

    drafted_ids = {int(p["playerId"]) for p in active_picks if "playerId" in p}
    if extra_drafted_ids:
        drafted_ids |= set(extra_drafted_ids)

    if override_slot:
        my_pick_objs = []
        for pk in active_picks:
            ov = int(pk.get("overallPickNumber", 0))
            if ov <= 0:
                continue
            r = ((ov - 1) // num_teams) + 1
            expected_in_r = int(override_slot) if (r % 2 == 1) else (num_teams - int(override_slot) + 1)
            if ov == (r - 1) * num_teams + expected_in_r:
                my_pick_objs.append(pk)
    else:
        my_pick_objs = [p for p in active_picks if int(p.get("teamId", -1)) == int(my_team_id)]
    my_ids = [int(p["playerId"]) for p in my_pick_objs if "playerId" in p]
    if extra_my_ids:
        my_ids.extend(extra_my_ids)
    pick_round_map = {int(p["playerId"]): int(p.get("roundId", 0)) for p in my_pick_objs if "playerId" in p}

    my_slot = int(override_slot) if override_slot else 1
    if not override_slot:
        for p in picks:
            if int(p.get("roundId", 0)) == 1 and int(p.get("teamId", -1)) == int(my_team_id):
                my_slot = int(p.get("roundPickNumber", 1))
                break

    next_overall = len(drafted_ids) + 1
    cur_round = ((next_overall - 1) // num_teams) + 1
    next_my_pick, picks_between = compute_snake_gap(next_overall, num_teams, my_slot)

    my_roster = pool_df[pool_df["playerId"].isin(my_ids)].copy()
    if not my_roster.empty:
        my_roster["Draft_Rd"] = my_roster["playerId"].map(pick_round_map).fillna(cur_round).astype(int)
        my_roster = my_roster.sort_values(by=["Draft_Rd", "Model_FPTS"], ascending=[True, False]).reset_index(drop=True)

    avail = pool_df[~pool_df["playerId"].isin(drafted_ids)].copy()
    if avail.empty:
        return {"recommendations": pd.DataFrame(), "my_roster": my_roster, "alerts": [], "next_overall": next_overall, "cur_round": cur_round}

    rep_f = avail[avail["Grp"] == "F"]["Model_FPTS"].nlargest(max(12, num_teams * 3)).min()
    rep_d = avail[avail["Grp"] == "D"]["Model_FPTS"].nlargest(max(8, num_teams * 2)).min()
    rep_g = avail[avail["Grp"] == "G"]["Model_FPTS"].nlargest(max(6, num_teams)).min()
    rep_map = {"F": float(rep_f or 0), "D": float(rep_d or 0), "G": float(rep_g or 0)}

    cnt_f = int((my_roster["Grp"] == "F").sum())
    cnt_d = int((my_roster["Grp"] == "D").sum())
    cnt_g = int((my_roster["Grp"] == "G").sum())

    recent_ids = [int(p["playerId"]) for p in active_picks[-10:] if "playerId" in p]
    recent_df = pool_df[pool_df["playerId"].isin(recent_ids)]
    recent_g = int((recent_df["Grp"] == "G").sum())
    recent_d = int((recent_df["Grp"] == "D").sum())

    alerts = []
    if recent_g >= 3:
        alerts.append(f"Goalie Run Detected: {recent_g} goalies taken in last {len(recent_df)} picks.")
    if recent_d >= 4:
        alerts.append(f"Defense Run Detected: {recent_d} defensemen taken in last {len(recent_df)} picks.")

    cliff_map = {}
    for g in ("F", "D", "G"):
        top_g = avail[avail["Grp"] == g]["Model_FPTS"].nlargest(4).tolist()
        cliff_map[g] = round(top_g[0] - top_g[-1], 1) if len(top_g) >= 2 else 0.0

    cand_pool = avail.head(180).copy()
    startable_adds = []
    fit_pcts = []
    surv_probs = []
    surv_labels = []

    for _, row in cand_pool.iterrows():
        m_pts, f_pct = _simulate_startable_gain(row, my_roster, team_periods, f_slots, d_slots, util_slots, g_slots)
        startable_adds.append(m_pts)
        fit_pcts.append(f_pct)

        adp = float(row["ADP"])
        if adp >= 900:
            p_surv = 0.90
            s_lbl = "Late / Sleeper"
        elif adp <= next_overall + (picks_between * 0.45):
            p_surv = 0.12
            s_lbl = "Won't Survive Wheel"
        elif adp <= next_overall + (picks_between * 0.85):
            p_surv = 0.35
            s_lbl = "Unlikely to Survive"
        elif adp <= next_my_pick + 2:
            p_surv = 0.55
            s_lbl = "50/50 at Wheel"
        else:
            p_surv = 0.85
            s_lbl = "Likely Survives"
        surv_probs.append(p_surv)
        surv_labels.append(s_lbl)

    cand_pool["Startable_Add"] = startable_adds
    cand_pool["Slot_Fit%"] = fit_pcts
    cand_pool["Surv_Prob"] = surv_probs
    cand_pool["Wheel_Odds"] = surv_labels

    fallback_ev: dict[str, float] = {}
    for g in ("F", "D", "G"):
        scale_div = 1.65 if g == "G" else 1.0
        g_df = cand_pool[cand_pool["Grp"] == g]
        likely_there = g_df[g_df["Surv_Prob"] >= 0.55]
        if not likely_there.empty:
            fallback_ev[g] = float(likely_there["Startable_Add"].max()) / scale_div
        elif not g_df.empty:
            fallback_ev[g] = float(g_df["Startable_Add"].quantile(0.5)) / scale_div
        else:
            fallback_ev[g] = rep_map[g] / scale_div

    scores = []
    reasons = []
    regret_gaps = []

    for _, row in cand_pool.iterrows():
        grp = row["Grp"]
        pts = float(row["Model_FPTS"])
        s_add = float(row["Startable_Add"])
        p_surv = float(row["Surv_Prob"])
        off_nights = int(row["OffNights"])
        raw_vorp = pts - rep_map[grp]
        scale_div = 1.65 if grp == "G" else 1.0

        blended_base = ((0.65 * s_add) + (0.35 * max(raw_vorp, 0.0))) / scale_div

        if grp == "G":
            if cnt_g >= goalie_cap:
                slot_mult = 0.02
                why = "Goalie cap (4/4) reached"
            elif cnt_g < g_slots:
                slot_mult = 1.15
                why = f"Locks starting G ({cnt_g + 1}/{g_slots})"
            elif cnt_g == g_slots and cur_round >= 8:
                slot_mult = 0.90
                why = "High-upside G3 tandem"
            elif cnt_g == g_slots:
                slot_mult = 0.62
                why = "Wait on G3 (fill skaters first)"
            else:
                slot_mult = 0.45
                why = "G4 depth slot"
        elif grp == "D":
            if cnt_d < d_slots:
                slot_mult = 1.14
                why = f"Locks starting D ({cnt_d + 1}/{d_slots})"
            elif cnt_d == d_slots:
                slot_mult = 0.85
                why = "D5 off-night flex"
            else:
                slot_mult = 0.52
                why = "Bench D depth"
        else:
            active_f_cap = f_slots + util_slots
            if cnt_f < f_slots:
                slot_mult = 1.10
                why = f"Locks starting F ({cnt_f + 1}/{f_slots})"
            elif cnt_f < active_f_cap:
                slot_mult = 1.00
                why = "Fills UTIL starter slot"
            elif cnt_f <= active_f_cap + 2:
                slot_mult = 0.78
                why = "High-fit off-night F4/F5"
            else:
                slot_mult = 0.50
                why = "Bench F overflow"

        now_val = blended_base * slot_mult
        wheel_loss = max(0.0, now_val - fallback_ev.get(grp, 0.0)) * (1.0 - p_surv)
        regret_gaps.append(round(wheel_loss, 1))

        cliff_bonus = min((cliff_map[grp] / scale_div) * 0.12, 10.0)
        run_bonus = 7.5 if (grp == "G" and recent_g >= 3 and cnt_g < g_slots) else 0.0
        if grp == "D" and recent_d >= 4 and cnt_d < d_slots:
            run_bonus = 6.5

        offnight_bonus = max(0.0, (off_nights - 26) * 0.40)
        inj_mult = 0.80 if row["Status"] not in ("ACTIVE", "NONE", "") else 1.0

        conviction = round((now_val + (wheel_loss * 0.65) + cliff_bonus + run_bonus + offnight_bonus) * inj_mult, 1)

        if wheel_loss >= 14.0 and "cap" not in why.lower():
            why = f"{why} | -{round(wheel_loss, 0):.0f}pt Wheel Drop"
        elif off_nights >= 34 and "cap" not in why.lower():
            why = f"{why} | {off_nights} Off-Nights"

        scores.append(conviction)
        reasons.append(why)

    cand_pool["Wheel_Loss"] = regret_gaps
    cand_pool["Draft_EV"] = scores
    cand_pool["WarRoom_Note"] = reasons

    recs = cand_pool.sort_values(by=["Draft_EV", "Startable_Add"], ascending=[False, False]).reset_index(drop=True)
    return {
        "recommendations": recs,
        "my_roster": my_roster,
        "alerts": alerts,
        "next_overall": next_overall,
        "cur_round": cur_round,
        "next_my_pick": next_my_pick,
        "picks_between": picks_between,
        "my_slot": my_slot,
        "counts": {"F": cnt_f, "D": cnt_d, "G": cnt_g},
    }


def get_total_draft_rounds(state: dict) -> int:
    num_teams = max(int(state.get("num_teams", 12)), 1)
    picks = state.get("picks", []) or []
    if picks:
        max_rd = max(int(pk.get("roundId", 0)) for pk in picks)
        if max_rd > 0:
            return max_rd
        if len(picks) >= num_teams:
            return len(picks) // num_teams
    rs = state.get("roster_settings", {}) or {}
    # Sum all active + bench slots (exclude IR slot id 8)
    total_slots = sum(int(v) for k, v in rs.items() if str(k) != "8" and int(v) > 0)
    return total_slots if total_slots > 0 else 26


def simulate_full_draft_from_here(
    state: dict,
    my_team_id: int,
    cutoff_pick: int,
    rounds: int | None = None,
    override_slot: int | None = None,
) -> pd.DataFrame:
    if rounds is None:
        rounds = get_total_draft_rounds(state)
    num_teams = state["num_teams"]
    picks = state["picks"]

    my_slot = int(override_slot) if override_slot else 1
    if not override_slot:
        for pk in picks:
            if int(pk.get("roundId", 0)) == 1 and int(pk.get("teamId", -1)) == int(my_team_id):
                my_slot = int(pk.get("roundPickNumber", 1))
                break

    active_picks = [pk for pk in picks if int(pk.get("overallPickNumber", 0)) <= cutoff_pick]
    my_real_ids = [
        int(pk["playerId"])
        for pk in active_picks
        if int(pk.get("teamId", -1)) == int(my_team_id) and "playerId" in pk
    ]
    round_lookup = {
        int(pk["playerId"]): int(pk.get("roundId", 1))
        for pk in active_picks
        if int(pk.get("teamId", -1)) == int(my_team_id) and "playerId" in pk
    }

    extra_drafted: set[int] = set()
    extra_mine: list[int] = []
    max_overall = (rounds + 2) * num_teams

    for ov in range(len(active_picks) + 1, max_overall + 1):
        if len(my_real_ids) + len(extra_mine) >= rounds:
            break
        r = ((ov - 1) // num_teams) + 1
        pick_in_r = my_slot if (r % 2 == 1) else (num_teams - my_slot + 1)
        is_mine = (ov == (r - 1) * num_teams + pick_in_r)

        if is_mine:
            step_res = evaluate_draft_board(
                state,
                my_team_id=my_team_id,
                cutoff_pick=cutoff_pick,
                extra_drafted_ids=extra_drafted,
                extra_my_ids=extra_mine,
            )
            recs = step_res.get("recommendations", pd.DataFrame())
            if not recs.empty:
                chosen_id = int(recs.iloc[0]["playerId"])
                extra_drafted.add(chosen_id)
                extra_mine.append(chosen_id)
                round_lookup[chosen_id] = min(r, rounds)
        else:
            already = {int(pk["playerId"]) for pk in active_picks if "playerId" in pk} | extra_drafted
            opp_pool = state["pool_df"][~state["pool_df"]["playerId"].isin(already)].sort_values(
                by=["ADP", "Model_FPTS"], ascending=[True, False]
            )
            if not opp_pool.empty:
                extra_drafted.add(int(opp_pool.iloc[0]["playerId"]))

    all_my_ids = my_real_ids + extra_mine
    sim_df = state["pool_df"][state["pool_df"]["playerId"].isin(all_my_ids)].copy()
    if sim_df.empty:
        return sim_df
    sim_df["Draft_Rd"] = sim_df["playerId"].map(round_lookup).fillna(1).astype(int)
    return sim_df.sort_values(by=["Draft_Rd", "Model_FPTS"], ascending=[True, False]).reset_index(drop=True)


def render_draft_war_room(cfg: dict) -> None:
    import streamlit as st

    st.subheader("Draft War Room (Single-Pick Concierge & Simulator)")
    col_a, col_b, col_s, col_c = st.columns([2, 2, 1, 1])
    with col_a:
        mode = st.selectbox("Draft Source Mode", ["Interactive CPU / Manual Draft", "League Draft (Completed / Live)", "Custom Mock / League ID"], index=0)
    with col_b:
        override_id = st.text_input("ESPN League / Mock ID (optional)", value="") if mode == "Custom Mock / League ID" else ""
    with col_s:
        slot_choice = st.selectbox("Draft Slot", ["Auto"] + [str(i) for i in range(1, 13)], index=0)
    with col_c:
        auto_refresh = st.checkbox("Auto-Poll (10s)", value=False)
        if st.button("Refresh Now"):
            st.cache_data.clear()
            st.rerun()

    if "wr_cpu_drafted" not in st.session_state:
        st.session_state["wr_cpu_drafted"] = []
    if "wr_cpu_mine" not in st.session_state:
        st.session_state["wr_cpu_mine"] = []
    if "wr_cpu_log" not in st.session_state:
        st.session_state["wr_cpu_log"] = []
    if "wr_cpu_rd_map" not in st.session_state:
        st.session_state["wr_cpu_rd_map"] = {}

    def _advance_cpu_until_my_turn(pool_df: pd.DataFrame, my_slot_num: int, n_teams: int = 12, tot_rounds: int = 26):
        drafted = list(st.session_state["wr_cpu_drafted"])
        log = list(st.session_state["wr_cpu_log"])
        max_picks = n_teams * tot_rounds
        while len(drafted) < max_picks:
            ov = len(drafted) + 1
            r = ((ov - 1) // n_teams) + 1
            pick_in_r = my_slot_num if (r % 2 == 1) else (n_teams - my_slot_num + 1)
            if ov == (r - 1) * n_teams + pick_in_r:
                break
            avail = pool_df[~pool_df["playerId"].isin(drafted)].sort_values(
                by=["ADP", "Model_FPTS"], ascending=[True, False]
            )
            if avail.empty:
                break
            top_k = avail.head(min(3, len(avail)))
            weights = [0.65, 0.25, 0.10][:len(top_k)]
            chosen = top_k.sample(n=1, weights=weights).iloc[0]
            pid = int(chosen["playerId"])
            drafted.append(pid)
            log.append(f"Rd {r} (#{ov}) CPU: {chosen['Player']} ({chosen['Pos']} - {chosen['NHL']})")
        st.session_state["wr_cpu_drafted"] = drafted
        st.session_state["wr_cpu_log"] = log

    try:
        state = fetch_draft_state(cfg, override_league_id=override_id.strip() or None)
    except Exception as exc:
        st.error(f"Could not load draft state: {exc}")
        return


    if mode == "Interactive CPU / Manual Draft":
        active_slot = 7 if slot_choice == "Auto" else int(slot_choice)
        tot_rds_cpu = get_total_draft_rounds(state)
        b1, b2, b3 = st.columns([1.4, 1.4, 2.2])
        with b1:
            if st.button("Start / Reset CPU Draft", type="primary"):
                st.session_state["wr_cpu_drafted"] = []
                st.session_state["wr_cpu_mine"] = []
                st.session_state["wr_cpu_log"] = []
                _advance_cpu_until_my_turn(state["pool_df"], active_slot, state["num_teams"], tot_rds_cpu)
                st.rerun()
        with b2:
            if st.button("Advance CPU to My Turn"):
                _advance_cpu_until_my_turn(state["pool_df"], active_slot, state["num_teams"], tot_rds_cpu)
                st.rerun()
        with b3:
            st.caption(f"Playing Seat #{active_slot} in a {state['num_teams']}-Team, {tot_rds_cpu}-Round Snake Draft vs. 11 CPU Bots")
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

    if mode == "Interactive CPU / Manual Draft":

        _active_slot = 7 if slot_choice == "Auto" else int(slot_choice)

        res = evaluate_draft_board(

            state,

            my_team_id=int(cfg["team_id"]),

            cutoff_pick=0,

            override_slot=_active_slot,

            extra_drafted_ids=set(st.session_state["wr_cpu_drafted"]),

            extra_my_ids=list(st.session_state["wr_cpu_mine"]),

        )

    else:

        

            res = evaluate_draft_board(state, my_team_id=int(cfg["team_id"]), cutoff_pick=cutoff, override_slot=(None if slot_choice == "Auto" else int(slot_choice)))
    recs = res.get("recommendations", pd.DataFrame())
    my_roster = res.get("my_roster", pd.DataFrame())

    for alert in res.get("alerts", []):
        st.warning(alert)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Round / Overall Pick", f"Rd {res.get('cur_round', 1)} (#{res.get('next_overall', 1)})")
    m2.metric("Next My Snake Pick", f"#{res.get('next_my_pick', 1)}")
    m3.metric("Picks Until My Turn", res.get("picks_between", 0))
    cnts = res.get("counts", {"F": 0, "D": 0, "G": 0})
    m4.metric("My Drafted (F / D / G)", f"{cnts['F']} / {cnts['D']} / {cnts['G']}")

    if not recs.empty:
        top1 = recs.iloc[0]
        backup = recs.iloc[1] if len(recs) > 1 else None
        st.success(
            f"**WAR ROOM #1 PICK CALL (Rd {res.get('cur_round', 1)}, Pick #{res.get('next_overall', 1)}): "
            f"{top1['Player']} ({top1['Pos']} - {top1['NHL']})**  \n"
            f"• **Why:** {top1['WarRoom_Note']} | Adds **+{top1['Startable_Add']} startable FPTS** ({int(top1['Slot_Fit%'])}% slot fit, {int(top1['OffNights'])} off-nights)  \n"
            f"• **Wheel Risk:** {top1['Wheel_Odds']} (ADP {top1['ADP']} vs. next turn #{res.get('next_my_pick', 1)})"
            + (f"  \n• **Backup Pivot (if sniped):** {backup['Player']} ({backup['Pos']} - {backup['NHL']}, Draft EV {backup['Draft_EV']})" if backup is not None else "")
        )

        st.markdown("### Top 5 Candidates Breakdown")
        top5 = recs.head(5)[["Player", "NHL", "Pos", "ADP", "OffNights", "Slot_Fit%", "Startable_Add", "Wheel_Loss", "Draft_EV", "Wheel_Odds", "WarRoom_Note"]]
        st.dataframe(top5, width="stretch", hide_index=True)

    c_sim1, c_sim2 = st.columns([1, 3])
    with c_sim1:
        tot_rds = get_total_draft_rounds(state)
        run_sim = st.button(f"Simulate Full {tot_rds}-Rd War Room Draft")
    if run_sim:
        with st.spinner("Simulating remaining rounds using War Room #1 picks vs. ADP room..."):
            sim_roster = simulate_full_draft_from_here(state, my_team_id=int(cfg["team_id"]), cutoff_pick=int(cutoff or 0), rounds=tot_rds, override_slot=(None if slot_choice == "Auto" else int(slot_choice)))
        if not sim_roster.empty:
            tot_proj = round(float(sim_roster["Model_FPTS"].sum()), 1)
            f_c = int((sim_roster["Grp"] == "F").sum())
            d_c = int((sim_roster["Grp"] == "D").sum())
            g_c = int((sim_roster["Grp"] == "G").sum())
            st.info(f"**Simulated {tot_rds}-Round War Room Roster ({len(sim_roster)} Players):** {tot_proj} Total Model FPTS | Build: {f_c} F / {d_c} D / {g_c} G")
            st.dataframe(
                sim_roster[["Draft_Rd", "Player", "NHL", "Pos", "ADP", "OffNights", "Model_FPTS"]],
                width="stretch",
                hide_index=True,
            )

    with st.expander(f"My Drafted Roster Preview ({len(my_roster)} Players)", expanded=True):
        if my_roster.empty:
            st.caption("No picks drafted yet at this point in the draft.")
        else:
            st.dataframe(
                my_roster[["Draft_Rd", "Player", "NHL", "Pos", "OffNights", "Model_FPTS"]],
                width="stretch",
                hide_index=True,
            )

    if not recs.empty:
        pos_filter = st.multiselect("Filter Position", ["C", "LW", "RW", "D", "G"], default=[])
        view_df = recs if not pos_filter else recs[recs["Pos"].isin(pos_filter)]
        st.markdown("### Full Undrafted Board")
        st.dataframe(
            view_df[["Player", "NHL", "Pos", "Status", "ADP", "OffNights", "Slot_Fit%", "Startable_Add", "Draft_EV", "Wheel_Odds", "WarRoom_Note"]].head(50),
            width="stretch",
            hide_index=True,
        )

    if mode == "Interactive CPU / Manual Draft":
        recs_now = res.get("recommendations", pd.DataFrame())
        active_slot = 7 if slot_choice == "Auto" else int(slot_choice)
        tot_rds_cpu = get_total_draft_rounds(state)
        max_cpu_picks = state["num_teams"] * tot_rds_cpu
        draft_done = len(st.session_state["wr_cpu_drafted"]) >= max_cpu_picks
        if draft_done:
            st.success(f"Draft Complete! All {tot_rds_cpu} rounds ({max_cpu_picks} total picks, {len(st.session_state['wr_cpu_mine'])} on your roster) have been completed. Click 'Start / Reset CPU Draft' above to run another mock.")
        avail_now = state["pool_df"][~state["pool_df"]["playerId"].isin(st.session_state["wr_cpu_drafted"])].sort_values(
            by=["ADP", "Model_FPTS"], ascending=[True, False]
        )
        p_col1, p_col2, p_col3 = st.columns([2, 1.5, 1.5])
        with p_col1:
            choices_map = {
                f"{r['Player']} ({r['Pos']} - {r['NHL']} | ADP {r['ADP']:.1f} | {r['Model_FPTS']:.1f} FPTS)": int(r["playerId"])
                for _, r in avail_now.head(150).iterrows()
            }
            if not recs_now.empty:
                top_id = int(recs_now.iloc[0]["playerId"])
                default_idx = next((i for i, pid in enumerate(choices_map.values()) if pid == top_id), 0)
            else:
                default_idx = 0
            picked_label = st.selectbox("Select Available Player", list(choices_map.keys()), index=default_idx, disabled=draft_done) if choices_map else None
        with p_col2:
            st.write("")
            if st.button("Draft for My Team", type="primary", disabled=draft_done) and picked_label:
                chosen_pid = choices_map[picked_label]
                ov_now = len(st.session_state["wr_cpu_drafted"]) + 1
                rd_now = ((ov_now - 1) // state["num_teams"]) + 1
                st.session_state["wr_cpu_drafted"].append(chosen_pid)
                st.session_state["wr_cpu_mine"].append(chosen_pid)
                st.session_state["wr_cpu_rd_map"][int(chosen_pid)] = rd_now
                st.session_state["wr_cpu_log"].append(f"Rd {rd_now} (#{ov_now}) YOU: {picked_label.split(' |')[0]}")
                _advance_cpu_until_my_turn(state["pool_df"], active_slot, state["num_teams"], tot_rds_cpu)
                st.rerun()
        with p_col3:
            st.write("")
            if st.button("Mark Taken by Opponent", disabled=draft_done) and picked_label:
                chosen_pid = choices_map[picked_label]
                ov_now = len(st.session_state["wr_cpu_drafted"]) + 1
                rd_now = ((ov_now - 1) // state["num_teams"]) + 1
                st.session_state["wr_cpu_drafted"].append(chosen_pid)
                st.session_state["wr_cpu_log"].append(f"Rd {rd_now} (#{ov_now}) OPP: {picked_label.split(' |')[0]}")
                st.rerun()
        if st.session_state["wr_cpu_log"]:
            with st.expander(f"Recent Draft Pick Ticker ({len(st.session_state['wr_cpu_log'])} Picks Made)", expanded=False):
                for entry in reversed(st.session_state["wr_cpu_log"][-15:]):
                    st.text(entry)

    if auto_refresh and state.get("inProgress", False):
        import time
        time.sleep(10)
        st.rerun()
