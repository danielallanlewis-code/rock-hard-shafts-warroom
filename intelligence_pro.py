import io
import json
import urllib.request
from datetime import datetime, timedelta
import pandas as pd

try:
    import streamlit as st
    _cache = st.cache_data(ttl=3600, show_spinner=False)
except Exception:
    def _cache(fn):
        return fn


def _norm_name(name: str) -> str:
    return "".join(c for c in str(name or "").lower() if c.isalnum())


def _season_start_year() -> int:
    now = datetime.now()
    return now.year if now.month >= 9 else now.year - 1


@_cache
def fetch_moneypuck_skater_metrics() -> dict:
    """Returns {norm_name: {'ixg60': float, 'icf60': float, 'luck': float, 'pp_share': float, 'mult': float, 'tag': str}}."""
    yr = _season_start_year()
    url = f"https://moneypuck.com/moneypuck/playerData/seasonSummary/{yr}/regular/skaters.csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        df = pd.read_csv(io.StringIO(raw))
        if df.empty or "name" not in df.columns or "situation" not in df.columns:
            return {}

        df = df.copy()
        df["pkey"] = df["name"].apply(_norm_name)

        # 5v5 shot quality & regression
        s5 = df[df["situation"] == "5on5"].copy()
        # PP deployment (5on4)
        pp = df[df["situation"] == "5on4"].copy()
        pp_toi_by_team = {}
        if not pp.empty and "team" in pp.columns and "icetime" in pp.columns:
            team_max_pp = pp.groupby("team")["icetime"].max().to_dict()
            for _, r in pp.iterrows():
                tm = str(r.get("team", ""))
                tmax = float(team_max_pp.get(tm, 0) or 0)
                if tmax > 0:
                    pp_toi_by_team[r["pkey"]] = float(r.get("icetime", 0) or 0) / tmax

        out = {}
        for _, r in s5.iterrows():
            pk = r["pkey"]
            toi_sec = float(r.get("icetime", 0) or 0)
            if toi_sec < 3600:  # require at least 60 mins of 5v5 TOI
                continue
            toi_60 = toi_sec / 3600.0
            ixg = float(r.get("I_F_xGoals", 0) or 0)
            goals = float(r.get("I_F_goals", 0) or 0)
            icf = float(r.get("I_F_shotAttempts", 0) or 0)

            ixg60 = ixg / toi_60
            icf60 = icf / toi_60
            luck_diff = ixg - goals  # positive = due for positive goal regression
            pp_share = pp_toi_by_team.get(pk, 0.0)

            mult = 1.0
            tags = []

            if ixg60 >= 0.95 or icf60 >= 16.5:
                mult += 0.04
            elif ixg60 <= 0.40 and icf60 <= 8.5:
                mult -= 0.04

            if luck_diff >= 2.5:
                mult += 0.04
                tags.append(f"+{luck_diff:.1f} xG")
            elif luck_diff <= -3.5:
                mult -= 0.03
                tags.append("HotSH")

            if pp_share >= 0.62:
                mult += 0.06
                tags.append("PP1")
            elif pp_share >= 0.35:
                mult += 0.02
                tags.append("PP2")

            mult = round(max(0.92, min(1.12, mult)), 3)
            out[pk] = {
                "ixg60": round(ixg60, 2),
                "icf60": round(icf60, 1),
                "luck": round(luck_diff, 1),
                "pp_share": round(pp_share, 2),
                "mult": mult,
                "tag": "/".join(tags) if tags else "-",
            }
        return out
    except Exception:
        return {}


@_cache
def fetch_goalie_matchup_adjustments(today_str: str) -> dict:
    """Returns {'team_mult': {NHL_TEAM: float}, 'b2b_teams': set, 'opp_map': {NHL_TEAM: OPP_TEAM}}."""
    yr = _season_start_year()
    team_xgf60 = {}
    try:
        t_url = f"https://moneypuck.com/moneypuck/playerData/seasonSummary/{yr}/regular/teams.csv"
        req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        tdf = pd.read_csv(io.StringIO(raw))
        if not tdf.empty and "situation" in tdf.columns and "team" in tdf.columns:
            t5 = tdf[tdf["situation"] == "5on5"]
            for _, r in t5.iterrows():
                toi_60 = float(r.get("icetime", 0) or 0) / 3600.0
                if toi_60 > 0:
                    team_xgf60[str(r["team"]).upper().strip()] = float(r.get("xGoalsFor", 0) or 0) / toi_60
    except Exception:
        pass

    lg_avg_xgf60 = (sum(team_xgf60.values()) / len(team_xgf60)) if team_xgf60 else 2.55

    # Check yesterday & today NHL schedule for B2B and opponent mapping
    b2b_teams = set()
    opp_map = {}
    try:
        dt = datetime.strptime(today_str, "%Y-%m-%d")
        yest_str = (dt - timedelta(days=1)).strftime("%Y-%m-%d")
        for d_str, is_yest in [(yest_str, True), (today_str, False)]:
            s_url = f"https://api-web.nhle.com/v1/schedule/{d_str}"
            req = urllib.request.Request(s_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            day_blocks = data.get("gameWeek", [])
            if not day_blocks and isinstance(data.get("games"), list):
                day_blocks = [{"date": d_str, "games": data["games"]}]
            for day in day_blocks:
                if day.get("date") and day.get("date") != d_str:
                    continue
                for g in day.get("games", []):
                    away = str(g.get("awayTeam", {}).get("abbrev", "")).upper()
                    home = str(g.get("homeTeam", {}).get("abbrev", "")).upper()
                    if is_yest:
                        if away:
                            b2b_teams.add(away)
                        if home:
                            b2b_teams.add(home)
                    else:
                        if away and home:
                            opp_map[away] = home
                            opp_map[home] = away
    except Exception:
        pass

    team_mult = {}
    for tm, opp in opp_map.items():
        m = 1.0
        opp_off = team_xgf60.get(opp, lg_avg_xgf60)
        if lg_avg_xgf60 > 0:
            # Weaker opponent offense boosts goalie EV; elite opponent offense trims it
            off_delta = (lg_avg_xgf60 - opp_off) / lg_avg_xgf60
            m += max(-0.08, min(0.08, off_delta * 0.45))
        if tm in b2b_teams:
            m -= 0.08  # Goalie team on 2nd night of B2B
        if opp in b2b_teams:
            m += 0.06  # Opponent tired on 2nd night of B2B
        team_mult[tm] = round(max(0.85, min(1.15, m)), 3)

    return {"team_mult": team_mult, "b2b_teams": b2b_teams, "opp_map": opp_map}


def build_ir_and_injury_advisories(roster_df: pd.DataFrame, ir_cap: int = 1) -> list:
    """Returns actionable banner strings for Active-in-IR illegal rosters and IR-blocked Out players."""
    alerts = []
    if roster_df is None or roster_df.empty:
        return alerts

    in_ir = roster_df[roster_df["Slot"] == "IR"]
    # 1. Active/healthy player stuck in IR slot (blocks ESPN transactions)
    healthy_in_ir = in_ir[~in_ir["Status"].isin(["IR", "O", "OUT", "LTIR", "SUSP"])]
    if not healthy_in_ir.empty:
        drop_cands = roster_df[(~roster_df["Slot"].isin(["IR"])) & (~roster_df["Core_Hold"])].sort_values(
            by=["WarRoom_Score", "Form_FPTS"], ascending=[True, True]
        )
        drop_hint = (
            f"Drop **{drop_cands.iloc[0]['Player']}** ({drop_cands.iloc[0]['WarRoom_Score']} EV)"
            if not drop_cands.empty
            else "Drop lowest bench player"
        )
        names = ", ".join(healthy_in_ir["Player"].tolist())
        alerts.append(
            f"?? **ILLEGAL IR ROSTER:** **{names}** is no longer IR-eligible (ACTIVE/DTD) in your IR slot (ESPN locks adds/swaps until resolved). Action: {drop_hint} and activate **{names}**."
        )

    # 2. Active roster players newly tagged O/OUT while IR slot is already full
    out_active = roster_df[(roster_df["Slot"] != "IR") & (roster_df["Status"].isin(["O", "OUT"]))]
    if not out_active.empty and len(in_ir) >= ir_cap:
        ir_names = ", ".join(in_ir["Player"].tolist())
        out_desc = ", ".join(
            f"**{r['Player']}** ({r.get('News_Timeline', 'OUT')})" for _, r in out_active.iterrows()
        )
        alerts.append(
            f"?? **IR-Blocked Out Alert:** {out_desc} ruled OUT while **{ir_names}** occupies your IR slot ({len(in_ir)}/{ir_cap}). Hold short-term (<5d) absences if matchup lead is safe; stream only if timeline extends."
        )
    return alerts
