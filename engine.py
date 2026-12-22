import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
import streamlit as st
from espn_api.hockey import League

TEAM_MAP = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA", "ARI": "UTA"}

def norm_team(t):
    _s_raw = str(t or "").upper().strip()
    if _s_raw.startswith("MONT") or _s_raw in ("MON", "MTL", "MONTR", "MONTE"):
        return "MTL"
    if not t:
        return ""
    s = str(t).strip().upper().replace("?", "E").replace(".", "")
    full_map = {
        "ANAHEIM DUCKS": "ANA", "ANA": "ANA",
        "ARIZONA COYOTES": "UTA", "UTAH HOCKEY CLUB": "UTA", "UTAH MAMMOTH": "UTA", "UTAH": "UTA", "UTA": "UTA", "ARI": "UTA",
        "BOSTON BRUINS": "BOS", "BOS": "BOS",
        "BUFFALO SABRES": "BUF", "BUF": "BUF",
        "CALGARY FLAMES": "CGY", "CGY": "CGY",
        "CAROLINA HURRICANES": "CAR", "CAR": "CAR",
        "CHICAGO BLACKHAWKS": "CHI", "CHI": "CHI",
        "COLORADO AVALANCHE": "COL", "COL": "COL",
        "COLUMBUS BLUE JACKETS": "CBJ", "CBJ": "CBJ",
        "DALLAS STARS": "DAL", "DAL": "DAL",
        "DETROIT RED WINGS": "DET", "DET": "DET",
        "EDMONTON OILERS": "EDM", "EDM": "EDM",
        "FLORIDA PANTHERS": "FLA", "FLA": "FLA",
        "LOS ANGELES KINGS": "LAK", "LA KINGS": "LAK", "LAK": "LAK", "LA": "LAK",
        "MINNESOTA WILD": "MIN", "MIN": "MIN",
        "MONTREAL CANADIENS": "MTL", "MTL": "MTL",
        "NASHVILLE PREDATORS": "NSH", "NSH": "NSH",
        "NEW JERSEY DEVILS": "NJD", "NJD": "NJD", "NJ": "NJD",
        "NEW YORK ISLANDERS": "NYI", "NYI": "NYI",
        "NEW YORK RANGERS": "NYR", "NYR": "NYR",
        "OTTAWA SENATORS": "OTT", "OTT": "OTT",
        "PHILADELPHIA FLYERS": "PHI", "PHI": "PHI",
        "PITTSBURGH PENGUINS": "PIT", "PIT": "PIT",
        "SAN JOSE SHARKS": "SJS", "SJS": "SJS", "SJ": "SJS",
        "SEATTLE KRAKEN": "SEA", "SEA": "SEA",
        "ST LOUIS BLUES": "STL", "STL": "STL",
        "TAMPA BAY LIGHTNING": "TBL", "TBL": "TBL", "TB": "TBL",
        "TORONTO MAPLE LEAFS": "TOR", "TOR": "TOR",
        "VANCOUVER CANUCKS": "VAN", "VAN": "VAN",
        "VEGAS GOLDEN KNIGHTS": "VGK", "VGK": "VGK",
        "WASHINGTON CAPITALS": "WSH", "WSH": "WSH",
        "WINNIPEG JETS": "WPG", "WPG": "WPG",
    }
    return full_map.get(s, s)

def pos_group(pos_str):
    s = str(pos_str or "").upper()
    if "G" in [x.strip() for x in s.replace("/", ",").split(",")]:
        return "G"
    if "D" in [x.strip() for x in s.replace("/", ",").split(",")]:
        return "D"
    return "F"


@st.cache_data(ttl=21600)
def fetch_nhl_intelligence_maps():
    """Fetches 2026-27 NHL team defensive multipliers and skater PP1 / TOI deployment."""
    opp_mult_map = {}
    skater_deploy_map = {}
    try:
        t_url = "https://api.nhle.com/stats/rest/en/team/summary?cayenneExp=seasonId=20262027%20and%20gameTypeId=2"
        t_data = requests.get(t_url, timeout=4).json().get("data", [])
        if t_data:
            avg_ga = sum(float(x.get("goalsAgainstPerGame", 3.0) or 3.0) for x in t_data) / len(t_data)
            avg_sa = sum(float(x.get("shotsAgainstPerGame", 29.5) or 29.5) for x in t_data) / len(t_data)
            for row in t_data:
                abbr = norm_team(row.get("teamTriCode", ""))
                ga = float(row.get("goalsAgainstPerGame", avg_ga) or avg_ga)
                sa = float(row.get("shotsAgainstPerGame", avg_sa) or avg_sa)
                raw_mult = 0.65 * (ga / max(avg_ga, 0.1)) + 0.35 * (sa / max(avg_sa, 0.1))
                opp_mult_map[abbr] = round(max(0.88, min(1.12, raw_mult)), 3)
    except Exception:
        pass

    try:
        s_url = "https://api.nhle.com/stats/rest/en/skater/timeonice?limit=-1&cayenneExp=seasonId=20262027%20and%20gameTypeId=2"
        s_data = requests.get(s_url, timeout=4).json().get("data", [])
        for row in s_data:
            nm = row.get("skaterFullName", "")
            key = "".join(c for c in nm.lower() if c.isalnum())
            toi_sec = float(row.get("timeOnIcePerGame", 0) or 0)
            pp_sec = float(row.get("ppTimeOnIcePerGame", 0) or 0)
            is_pp1 = pp_sec >= 165.0
            is_top_line = toi_sec >= 1170.0
            boost = 1.06 if is_pp1 else (1.03 if is_top_line else 1.0)
            tag = "?? PP1" if is_pp1 else ("? TOP-LINE" if is_top_line else "")
            if key:
                skater_deploy_map[key] = {
                    "toi_min": round(toi_sec / 60.0, 1),
                    "pp_min": round(pp_sec / 60.0, 1),
                    "is_pp1": is_pp1,
                    "is_top_line": is_top_line,
                    "boost": boost,
                    "tag": tag,
                }
    except Exception:
        pass
    return opp_mult_map, skater_deploy_map



@st.cache_data(ttl=900)
def fetch_starting_goalies_map():
    """Pulls Confirmed/Expected starters from Daily Faceoff & RotoWire plus start % from Edgehalla."""
    g_map = {}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    today_str = datetime.now().strftime("%Y-%m-%d")

    import unicodedata as _ud
    def _norm_k(name):
        s = _ud.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii")
        return "".join(c for c in s.lower() if c.isalnum())

    def _set_status(name, status, prob, source):
        k = _norm_k(name)
        if not k:
            return
        rank = {"Confirmed": 3, "Expected": 2, "Projected": 1}.get(status, 0)
        cur = g_map.get(k, {"status": "", "prob": 0.0, "source": "", "rank": 0})
        if rank > cur["rank"] or (rank == cur["rank"] and prob > cur["prob"]):
            g_map[k] = {"status": status, "prob": round(float(prob), 2), "source": source, "rank": rank}

    _bad_tokens = {
        "mlb", "nba", "nfl", "wnba", "soccer", "premier", "champions", "league", "leagues",
        "rankings", "scoreboard", "starting", "injury", "team", "latest", "lastest", "news",
        "fantasy", "hockey", "lineups", "goalies", "daily", "faceoff", "rotowire", "espn",
        "stats", "schedule", "odds", "picks", "dfs", "betting", "projections", "depth", "chart"
    }
    def _is_valid_player_name(nm):
        parts = [p.strip(".,'") for p in str(nm).split() if p.strip(".,'")]
        if len(parts) < 2 or len(parts) > 3:
            return False
        if any(p.lower() in _bad_tokens for p in parts):
            return False
        return all(len(p) >= 2 and p[0].isupper() for p in parts)

    # Source 1: Daily Faceoff (Beat-writer Confirmed / Expected / Unconfirmed)
    try:
        r = requests.get(f"https://www.dailyfaceoff.com/starting-goalies/{today_str}", headers=headers, timeout=5)
        if r.status_code != 200:
            r = requests.get("https://www.dailyfaceoff.com/starting-goalies", headers=headers, timeout=5)
        if r.status_code == 200:
            import json as _json
            _nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.DOTALL)
            if _nd:
                def _walk_dfo(obj):
                    if isinstance(obj, dict):
                        nm = obj.get("playerName") or obj.get("name") or obj.get("goalieName")
                        st_v = obj.get("newsStrengthName") or obj.get("status") or obj.get("confirmationStatus")
                        if isinstance(nm, str) and isinstance(st_v, str) and _is_valid_player_name(nm):
                            sl = st_v.lower()
                            if "confirm" in sl:
                                _set_status(nm, "Confirmed", 1.0, "DFO")
                            elif "expect" in sl or "likely" in sl:
                                _set_status(nm, "Expected", 0.85, "DFO")
                            elif "unconfirm" in sl or "project" in sl:
                                _set_status(nm, "Projected", 0.70, "DFO")
                        for v in obj.values():
                            _walk_dfo(v)
                    elif isinstance(obj, list):
                        for it in obj:
                            _walk_dfo(it)
                _walk_dfo(_json.loads(_nd.group(1)))
            # Parse DFO headshot alt="<Goalie Name>" + nearest status badge within card
            for m in re.finditer(r'alt="([^"]+)"[^>]*src="https://api\.dailyfaceoff\.com/uploads/player/headshot/', r.text):
                nm = m.group(1).strip()
                if not _is_valid_player_name(nm):
                    continue
                tail = re.sub(r"<[^>]+>", " ", r.text[m.end():m.end()+1800])
                st_m = re.search(r"\b(Confirmed|Expected|Likely|Unconfirmed|Projected)\b", tail)
                st_raw = st_m.group(1) if st_m else "Unconfirmed"
                if st_raw == "Confirmed":
                    _set_status(nm, "Confirmed", 1.0, "DFO")
                elif st_raw in ("Expected", "Likely"):
                    _set_status(nm, "Expected", 0.85, "DFO")
                else:
                    _set_status(nm, "Projected", 0.70, "DFO")
    except Exception:
        pass

    # Source 2: RotoWire (Confirmed / Expected)
    try:
        r2 = requests.get("https://www.rotowire.com/hockey/starting-goalies.php", headers=headers, timeout=5)
        if r2.status_code == 200:
            clean_rw = re.sub(r"<[^>]+>", " ", r2.text)
            pat2 = re.compile(r"([A-Z?-?][a-zA-Z?-?'\-\.]+\s+[A-Z?-?][a-zA-Z?-?'\-\.]+).{0,140}?(Confirmed|Expected)")
            for m in pat2.finditer(clean_rw):
                nm = m.group(1)
                if not _is_valid_player_name(nm):
                    continue
                st_clean = m.group(2)
                prob = 1.0 if st_clean == "Confirmed" else 0.85
                _set_status(nm, st_clean, prob, "RotoWire")
    except Exception:
        pass

    # Source 3: Edgehalla Start Probability Model (exact % when unconfirmed)
    try:
        r3 = requests.get(f"https://www.edgehalla.com/nhl/starting-goalies/{today_str}", headers=headers, timeout=4)
        if r3.status_code == 200:
            pat3 = re.compile(r"([A-Z][a-zA-Z'\-\.]+ [A-Z][a-zA-Z'\-\.]+)\s{1,40}(Confirmed|Expected|Projected)\s{1,40}(\d{1,3})%", re.DOTALL)
            for m in pat3.finditer(re.sub(r"<[^>]+>", " ", r3.text)):
                st_raw = m.group(2)
                pct = min(100, max(0, int(m.group(3)))) / 100.0
                if st_raw == "Confirmed":
                    pct = 1.0
                _set_status(m.group(1), st_raw, pct, "Edgehalla")
    except Exception:
        pass

    return g_map

def get_nhl_schedule_matrix():
    tz_et = ZoneInfo("America/New_York")
    now_et = datetime.now(tz_et)
    today = now_et.date()
    weekday = today.weekday()
    monday_this_week = today - timedelta(days=weekday)
    sunday_this_week = monday_this_week + timedelta(days=6)
    monday_next_week = monday_this_week + timedelta(days=7)
    sunday_next_week = monday_next_week + timedelta(days=6)

    games_by_date = {}
    todays_team_locks = {}
    today_str = today.strftime("%Y-%m-%d")

    for chunk_start in [monday_this_week, monday_next_week]:
        url = f"https://api-web.nhle.com/v1/schedule/{chunk_start.strftime('%Y-%m-%d')}"
        resp = requests.get(url, timeout=4).json()
        for day in resp.get("gameWeek", []):
            d_str = day["date"]
            if d_str not in games_by_date:
                teams = set()
                for g in day.get("games", []):
                    away_tm = norm_team(g["awayTeam"]["abbrev"])
                    home_tm = norm_team(g["homeTeam"]["abbrev"])
                    teams.add(away_tm)
                    teams.add(home_tm)
                    if d_str == today_str:
                        raw_utc = g.get("startTimeUTC")
                        state = str(g.get("gameState", "")).upper()
                        if raw_utc:
                            dt_et = datetime.fromisoformat(raw_utc.replace("Z", "+00:00")).astimezone(tz_et)
                            locked = (now_et >= dt_et) or (state in ["LIVE", "CRIT", "FINAL", "OFF"])
                            t_str = dt_et.strftime("%I:%M %p EST").lstrip("0")
                        else:
                            locked = state in ["LIVE", "CRIT", "FINAL", "OFF"]
                            t_str = "TBD"
                        todays_team_locks[away_tm] = {"locked": locked, "time_str": t_str}
                        todays_team_locks[home_tm] = {"locked": locked, "time_str": t_str}
                cnt = len(day.get("games", []))
                opp_by_team = {}
                for g in day.get("games", []):
                    a_tm = norm_team(g["awayTeam"]["abbrev"])
                    h_tm = norm_team(g["homeTeam"]["abbrev"])
                    opp_by_team[a_tm] = h_tm
                    opp_by_team[h_tm] = a_tm
                games_by_date[d_str] = {"count": cnt, "teams": teams, "opps": opp_by_team, "is_off_night": (0 < cnt <= 6)}

    # Backfill any earlier days in monday_this_week..today via /v1/score/{d_str} so active_days_this_week is always exact (e.g., 6 on Thanksgiving week)
    for i in range(7):
        d_obj = monday_this_week + timedelta(days=i)
        d_str = d_obj.strftime("%Y-%m-%d")
        if d_str not in games_by_date:
            try:
                sc = requests.get(f"https://api-web.nhle.com/v1/score/{d_str}", timeout=4).json()
                g_list = sc.get("games", [])
                teams = set()
                for g in g_list:
                    teams.add(norm_team(g.get("awayTeam", {}).get("abbrev", "")))
                    teams.add(norm_team(g.get("homeTeam", {}).get("abbrev", "")))
                cnt = len(g_list)
                games_by_date[d_str] = {"count": cnt, "teams": teams, "is_off_night": (0 < cnt <= 6)}
            except Exception:
                games_by_date[d_str] = {"count": 0, "teams": set(), "is_off_night": False}

    rem_dates_this_wk = [
        (today + timedelta(days=i)).strftime("%Y-%m-%d")
        for i in range((sunday_this_week - today).days + 1)
    ]
    dates_next_wk = [
        (monday_next_week + timedelta(days=i)).strftime("%Y-%m-%d")
        for i in range(7)
    ]
    active_days_this_week = sum(
        1 for i in range(7)
        if games_by_date.get((monday_this_week + timedelta(days=i)).strftime("%Y-%m-%d"), {}).get("count", 0) > 0
    )
    if active_days_this_week <= 1:
        active_days_this_week = max(1, sum(
            1 for d in rem_dates_this_wk
            if games_by_date.get(d, {}).get("count", 0) > 0
        ))


    locked_times = [v["time_str"] for v in todays_team_locks.values() if v.get("time_str") and v.get("time_str") != "TBD"]
    puck_drop_str = sorted(locked_times)[0] if locked_times else "7:00 PM EST"
    todays_roster_locked = any(v.get("locked", False) for v in todays_team_locks.values())

    wk_days = [
        (monday_this_week + timedelta(days=i)).strftime("%Y-%m-%d")
        for i in range(7)
    ]
    counted_days = sum(1 for d in wk_days if games_by_date.get(d, {}).get("count", 0) > 0)
    active_days_this_week = counted_days if counted_days >= 5 else len(rem_dates_this_wk) if len(rem_dates_this_wk) >= 5 else 7

    return (
        games_by_date, active_days_this_week, todays_roster_locked, puck_drop_str,
        todays_team_locks, rem_dates_this_wk, dates_next_wk, today_str, weekday
    )

@st.cache_data(ttl=600)
def fetch_espn_league_meta(cfg, active_days_this_week):
    url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}"
    cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
    resp = requests.get(url, params={"view": ["mTeam", "mSettings"]}, cookies=cookies, timeout=4).json()

    used_adds = 0
    for tm in resp.get("teams", []):
        if tm.get("id") == cfg["team_id"]:
            used_adds = int(tm.get("transactionCounter", {}).get("matchupAcquisitionTotal", 0) or 0)
            break

    # If ESPN reset matchupAcquisitionTotal to 0 at Sunday's first puck drop, count actual adds made Mon..Sun of the current matchup week
    if used_adds == 0:
        try:
            tz_et = ZoneInfo("America/New_York")
            now_et = datetime.now(tz_et)
            mon_dt = (now_et - timedelta(days=now_et.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            mon_ms = int(mon_dt.timestamp() * 1000)
            lg = League(league_id=cfg["league_id"], year=cfg["year"], espn_s2=cfg["espn_s2"], swid=cfg["swid"])
            cnt = 0
            for act in lg.recent_activity(size=75):
                if getattr(act, "date", 0) >= mon_ms:
                    for action in getattr(act, "actions", []):
                        tm_obj, act_type = action[0], str(action[1]).upper()
                        if getattr(tm_obj, "team_id", None) == cfg["team_id"] and "ADDED" in act_type:
                            cnt += 1
            if cnt > 0:
                used_adds = cnt
        except Exception:
            pass

    acq_limit = resp.get("settings", {}).get("acquisitionSettings", {}).get("matchupAcquisitionLimit", 0)
    # Count actual active NHL game days in the current Mon-Sun matchup week (excludes 0-game holiday break days)
    _active_nhl_days = active_days_this_week
    try:
        import datetime as _dt, requests as _req
        _today_d = _dt.date.today()
        _mon_d = _today_d - _dt.timedelta(days=_today_d.weekday())
        _sun_d = _mon_d + _dt.timedelta(days=6)
        _sched_r = _req.get(f"https://api-web.nhle.com/v1/schedule/{_mon_d.isoformat()}", timeout=6)
        if _sched_r.ok:
            _days_with_games = {
                d["date"] for d in _sched_r.json().get("gameWeek", [])
                if _mon_d.isoformat() <= d.get("date", "") <= _sun_d.isoformat() and d.get("numberOfGames", 0) > 0
            }
            if _days_with_games:
                _active_nhl_days = len(_days_with_games)
    except Exception:
        pass
    weekly_cap = (_active_nhl_days if int(acq_limit or 0) <= 1 else min(int(acq_limit), _active_nhl_days))
    max_adds = max(used_adds, weekly_cap)

    slot_map = {0: "C", 1: "LW", 2: "RW", 3: "F", 4: "D", 5: "G", 6: "Util", 7: "Bench", 8: "IR"}
    raw_counts = resp.get("settings", {}).get("rosterSettings", {}).get("lineupSlotCounts", {})
    slot_caps = {"C": 0, "LW": 0, "RW": 0, "F": 0, "D": 0, "Util": 0, "G": 0, "Bench": 4, "IR": 2}
    for k, v in raw_counts.items():
        name = slot_map.get(int(k))
        if name:
            slot_caps[name] = int(v)
    return used_adds, max_adds, slot_caps

@st.cache_data(ttl=300)
def fetch_raw_player_fpts_map(cfg):
    url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}"
    cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
    fpts_map = {}

    def _ingest_player_obj(p_obj):
        pid = p_obj.get("id")
        if not pid or pid in fpts_map:
            return
        season_tot, season_avg, gp = 0.0, 0.0, 0
        for st_item in p_obj.get("stats", []):
            if st_item.get("statSourceId") == 0 and st_item.get("statSplitTypeId") == 0 and st_item.get("seasonId") in (None, cfg["year"], int(cfg["year"]), str(cfg["year"])):
                season_tot = float(st_item.get("appliedTotal") or 0.0)
                season_avg = float(st_item.get("appliedAverage") or 0.0)
                raw_stats = st_item.get("stats", {})
                gp = int(raw_stats.get("30", 0) or 0)
                if gp == 0 and season_avg > 0 and season_tot != 0:
                    gp = int(round(season_tot / season_avg))
                break
        if gp == 0 and season_tot == 0.0:
            season_avg = 0.0
        elif season_avg == 0.0 and gp > 0:
            season_avg = season_tot / float(gp)
        blended = season_avg * (gp / (gp + 3.0)) if gp > 0 else 0.0
        fpts_map[pid] = {
            "season_tot": round(season_tot, 2),
            "season_avg": round(season_avg, 2),
            "blended_avg": round(blended, 2),
            "gp": gp
        }

    r_ros = requests.get(url, params={"view": "mRoster"}, cookies=cookies, timeout=4).json()
    for tm in r_ros.get("teams", []):
        for entry in tm.get("roster", {}).get("entries", []):
            _ingest_player_obj(entry.get("playerPoolEntry", {}).get("player", {}))

    headers = {"x-fantasy-filter": '{"players":{"limit":650,"sortPercOwned":{"sortPriority":1,"sortAsc":false}}}'}
    r_fa = requests.get(url, params={"view": "kona_player_info"}, cookies=cookies, headers=headers, timeout=4).json()
    for p_entry in r_fa.get("players", []):
        _ingest_player_obj(p_entry.get("player", {}))
    return fpts_map

@st.cache_data(ttl=300)
def fetch_espn_data(cfg):
    league = League(league_id=cfg["league_id"], year=cfg["year"], espn_s2=cfg["espn_s2"], swid=cfg["swid"])
    my_team = next((t for t in league.teams if t.team_id == cfg["team_id"]), None)
    return league, my_team, league.free_agents(size=250)

def get_matchup_strategy_mode(proj_margin, weekday_idx, todays_roster_locked, adds_left: int = 7):
    if weekday_idx == 6 and todays_roster_locked:
        return "WEEK-AHEAD QUEUE (NEW BUDGET ACTIVE)", 0.0, 1.0, "NEXT_WEEK", "Last week's adds expired at first puck drop (no rollover). Evaluating Next Week's schedule using next week's fresh add budget."
    if weekday_idx == 6 and not todays_roster_locked and proj_margin >= 75.0:
        return "SUNDAY PRE-LOAD (CLINCHED)", 0.15, 0.85, "NEXT_WEEK", "Matchup virtually locked (+75 proj). Burn leftover current-week adds on Next Week streamers before first puck drop."

    clinch_bar = 85.0 if weekday_idx <= 2 else (65.0 if weekday_idx <= 4 else 75.0)
    if proj_margin >= clinch_bar:
        return "CLINCHED / NEXT-WEEK PRELOAD", 0.15, 0.85, "NEXT_WEEK", f"Commanding projected lead (+{int(clinch_bar)}+ cushion). Shifting 85% weight to Next Week's schedule."
    if proj_margin >= 25.0:
        _days_rem = max(1, 7 - weekday_idx)
        _adds_per_day = adds_left / _days_rem
        if adds_left >= 2 and (_adds_per_day >= 1.75 or (weekday_idx >= 5 and adds_left >= _days_rem + 2)):
            return "COMFORTABLE / SURPLUS PRELOAD", 0.25, 0.75, "NEXT_WEEK", f"Solid lead (+{proj_margin:.1f}) with {adds_left} adds left over {_days_rem}d ({_adds_per_day:.1f}/d). Deploying surplus bullets (25% This Wk / 75% Next Wk) while keeping emergency reserve."
        return "COMFORTABLE / BALANCED", 0.45, 0.55, "BALANCED", "Solid lead, but keeping weekend variance protection balancing This Week (45%) & Next Week (55%)."
    if proj_margin >= -25.0:
        return "DOGFIGHT / CLOSE MATCHUP", 0.75, 0.25, "THIS_WEEK", "Tight matchup (+/- 25 pts). Prioritizing This Week's remaining games & goalie starts (75/25)."
    if weekday_idx >= 5 and proj_margin < -55.0:
        return "PIVOT TO NEXT WEEK", 0.20, 0.80, "NEXT_WEEK", "Steep weekend deficit. Conserve adds or pivot early to Next Week's off-nights."
    return "COMEBACK / MAX VOLUME", 0.85, 0.15, "THIS_WEEK", "Trailing  maximize remaining games played this week (85/15) to close the gap."

def compute_daily_open_slots(roster_players, games_by_date, target_dates, slot_caps):
    open_by_date = {}
    for d_str in target_dates:
        playing_teams = games_by_date.get(d_str, {}).get("teams", set())
        playing = [
            p for p in roster_players
            if getattr(p, "lineupSlot", "FA") != "IR"
            and getattr(p, "injuryStatus", "ACTIVE") not in ["OUT", "IR", "SUSP"]
            and norm_team({"MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL"}.get(str(getattr(p, "proTeam", "") or "").upper().strip(), getattr(p, "proTeam", ""))) in playing_teams
        ]
        f_cnt = sum(1 for p in playing if pos_group(getattr(p, "position", "")) == "F")
        d_cnt = sum(1 for p in playing if pos_group(getattr(p, "position", "")) == "D")
        g_cnt = sum(1 for p in playing if pos_group(getattr(p, "position", "")) == "G")

        f_cap = slot_caps["C"] + slot_caps["LW"] + slot_caps["RW"] + slot_caps["F"]
        d_cap = slot_caps["D"]
        u_cap = slot_caps["Util"]
        g_cap = slot_caps["G"]

        f_overflow = max(0, f_cnt - f_cap)
        d_overflow = max(0, d_cnt - d_cap)
        util_used = min(u_cap, f_overflow + d_overflow)
        util_free = (u_cap - util_used) > 0

        open_by_date[d_str] = {
            "F": (f_cnt < f_cap) or util_free,
            "D": (d_cnt < d_cap) or util_free,
            "G": g_cnt < g_cap,
            "Util": util_free,
        }
    return open_by_date

def simulate_roster_points(player_records, games_by_date, target_dates, future_dates, slot_caps, w_this, w_next, use_off_night_bonus=True):
    total_ev, pts_this, pts_next, starts_this, starts_next = 0.0, 0.0, 0.0, 0, 0
    for d_str in target_dates:
        info = games_by_date.get(d_str)
        if not info or not info["teams"]:
            continue
        playing = [p for p in player_records if p["NHL"] in info["teams"]]
        if not playing:
            continue
        is_next = d_str in future_dates
        mult = (1.35 if is_next else 1.25) if (use_off_night_bonus and info["is_off_night"]) else 1.0

        f_list = sorted([p["Blended_FPTS"] for p in playing if p["Grp"] == "F"], reverse=True)
        d_list = sorted([p["Blended_FPTS"] for p in playing if p["Grp"] == "D"], reverse=True)
        g_playing = sorted([p for p in playing if p["Grp"] == "G"], key=lambda x: float(x.get("Blended_FPTS", 0.0) or 0.0), reverse=True)
        f_cap = slot_caps["C"] + slot_caps["LW"] + slot_caps["RW"] + slot_caps["F"]
        d_cap = slot_caps["D"]
        u_cap = slot_caps["Util"]
        g_cap = slot_caps["G"]

        used_f, used_d = f_list[:f_cap], d_list[:d_cap]
        overflow = sorted(f_list[f_cap:] + d_list[d_cap:], reverse=True)[:u_cap]
        g_exp_pts, g_exp_starts = _expected_goalie_night(g_playing, g_cap)
        day_pts = (sum(used_f) + sum(used_d) + sum(overflow)) * mult + (g_exp_pts * mult)
        day_starts = len(used_f) + len(used_d) + len(overflow) + g_exp_starts

        if is_next:
            pts_next += day_pts
            starts_next += day_starts
            total_ev += day_pts * w_next
        else:
            pts_this += day_pts
            starts_this += day_starts
            total_ev += day_pts * w_this

    return round(total_ev, 2), round(pts_this, 2), round(pts_next, 2), starts_this, starts_next
def _expected_goalie_night(g_players, g_cap):
    if not g_players or g_cap <= 0:
        return 0.0, 0.0
    gs = g_players[:4]
    n = len(gs)
    probs, vals, teams = [], [], []
    for p in gs:
        raw_prob = p.get("Start_Prob", p.get("start_prob", p.get("Start_Share", p.get("start_share", None))))
        if raw_prob is None:
            st_flag = str(p.get("Goalie_State", p.get("g_state", ""))).upper()
            raw_prob = 0.85 if st_flag in ("S", "P") else 0.45
        try:
            pr = float(raw_prob)
        except Exception:
            pr = 0.45
        if pr > 1.0:
            pr = pr / 100.0
        probs.append(max(0.0, min(1.0, pr)))
        vals.append(float(p.get("Blended_FPTS", 0.0) or 0.0))
        teams.append(str(p.get("NHL", "") or "").strip().upper())

    exp_pts = 0.0
    exp_starts = 0.0
    for mask in range(1 << n):
        state_prob = 1.0
        active_indices = []
        seen_teams = set()
        valid = True
        for i in range(n):
            if (mask >> i) & 1:
                tm = teams[i]
                if tm and tm in seen_teams:
                    valid = False
                    break
                if tm:
                    seen_teams.add(tm)
                state_prob *= probs[i]
                active_indices.append(i)
            else:
                state_prob *= (1.0 - probs[i])
        if not valid or state_prob <= 0.0:
            continue
        chosen_vals = sorted((vals[i] for i in active_indices), reverse=True)[:g_cap]
        exp_pts += state_prob * sum(chosen_vals)
        exp_starts += state_prob * len(chosen_vals)
    return exp_pts, exp_starts

def load_config():
    import os, json
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return dict(st.secrets)

