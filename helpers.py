

def _v2_hours_left_in_week() -> float:
    from datetime import datetime, timedelta
    now = datetime.now()
    # Sunday 23:59:59 end of scoring week (Monday=0 .. Sunday=6)
    days_until_sunday = (6 - now.weekday()) % 7
    week_end = (now + timedelta(days=days_until_sunday)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )
    rem_hours = (week_end - now).total_seconds() / 3600.0
    return round(max(0.0, min(168.0, rem_hours)), 2)

def _v2_canonical_usable_adds(adds_left, eff_res, fallback_usable=None):
    try:
        rem = max(0, int(adds_left))
    except Exception:
        rem = 0
    try:
        res = max(0, int(eff_res))
    except Exception:
        res = 0
    computed = max(0, rem - res)
    if fallback_usable is None:
        return computed
    try:
        fb = max(0, int(fallback_usable))
    except Exception:
        return computed
    return min(rem, computed) if rem > 0 else 0

import re
import json
from datetime import datetime, timedelta
import requests
import streamlit as st
from engine import norm_team, pos_group

_LIVE_GOALIE_EV = {}

try:
    import intelligence_pro as _ip
except Exception:
    _ip = None

def norm_inj(raw_status, slot="FA"):
    s = str(raw_status or "").upper().strip()
    if s in ["DAY_TO_DAY", "DTD"]:
        return "DTD"
    if s in ["INJURY_RESERVE", "IR", "LTIR"]:
        return "IR"
    if s in ["OUT", "O"]:
        return "OUT"
    if s in ["SUSPENSION", "SUSP"]:
        return "SUSP"
    if slot == "IR" and s in ["", "ACTIVE", "NONE"]:
        return "IR"
    return "ACTIVE"

@st.cache_data(ttl=1800)
def fetch_nhl_team_gp_map():
    gp_map, recent_gp_map = {}, {}
    try:
        resp = requests.get("https://api-web.nhle.com/v1/standings/now", timeout=8).json()
        for row in resp.get("standings", []):
            abbrev = norm_team(row.get("teamAbbrev", {}).get("default", ""))
            gp = int(row.get("gamesPlayed", 0) or 0)
            if abbrev and gp > 0:
                gp_map[abbrev] = gp
    except Exception:
        pass
    today = datetime.now().date()
    for d_off in range(1, 16):
        d_str = (today - timedelta(days=d_off)).strftime("%Y-%m-%d")
        try:
            sched = requests.get(f"https://api-web.nhle.com/v1/schedule/{d_str}", timeout=5).json()
            for day in sched.get("gameWeek", []):
                if day.get("date") != d_str:
                    continue
                for g in day.get("games", []):
                    for side in ["homeTeam", "awayTeam"]:
                        tm = norm_team(g.get(side, {}).get("abbrev", ""))
                        if tm:
                            recent_gp_map[tm] = recent_gp_map.get(tm, 0) + 1
        except Exception:
            continue
    return {"season": gp_map, "recent_15": recent_gp_map}

@st.cache_data(ttl=60)
def fetch_live_nhl_clock_fractions(today_str):
    frac_map = {}
    try:
        resp = requests.get(f"https://api-web.nhle.com/v1/score/{today_str}", timeout=6).json()
        for g in resp.get("games", []):
            state = str(g.get("gameState", "")).upper()
            if state in ["FINAL", "OFF"]:
                rem_frac = 0.0
            elif state in ["LIVE", "CRIT"]:
                per = int(g.get("periodDescriptor", {}).get("number") or g.get("period") or 1)
                clk = g.get("clock") or {}
                sec_rem = clk.get("secondsRemaining")
                if sec_rem is None:
                    tr = str(clk.get("timeRemaining") or "20:00")
                    parts = tr.split(":")
                    sec_rem = (int(parts[0]) * 60 + int(parts[1])) if len(parts) == 2 and parts[0].isdigit() else 600
                sec_rem = max(0, min(1200, int(sec_rem)))
                if per >= 4:
                    rem_frac = 0.02
                else:
                    total_rem_sec = max(0, (3 - per) * 1200 + sec_rem)
                    rem_frac = round(max(0.02, min(1.0, total_rem_sec / 3600.0)), 3)
            else:
                rem_frac = 1.0
            for side in ["homeTeam", "awayTeam"]:
                tm = norm_team(g.get(side, {}).get("abbrev", ""))
                if tm:
                    frac_map[tm] = rem_frac
    except Exception:
        pass
    return frac_map

@st.cache_data(ttl=300)
def fetch_wide_free_agents(_league):
    seen = {}
    for kwargs in [{"size": 60, "position": "C"}, {"size": 60, "position": "LW"}, {"size": 60, "position": "RW"}, {"size": 100, "position": "D"}, {"size": 60, "position": "G"}]:
        try:
            for p in _league.free_agents(**kwargs):
                pid = getattr(p, "playerId", None)
                if pid and pid not in seen:
                    seen[pid] = p
        except Exception:
            continue
    return list(seen.values())

def _parse_espn_return_date(raw_val):
    if not raw_val:
        return None
    try:
        if isinstance(raw_val, (int, float)):
            ts = float(raw_val)
            if ts > 1e11:
                ts /= 1000.0
            if ts > 1e8:
                return datetime.fromtimestamp(ts).date()
        elif isinstance(raw_val, list) and len(raw_val) >= 3:
            return datetime(int(raw_val[0]), int(raw_val[1]), int(raw_val[2])).date()
        elif isinstance(raw_val, str):
            s = raw_val.strip()
            if s.isdigit():
                ts = float(s)
                if ts > 1e11:
                    ts /= 1000.0
                return datetime.fromtimestamp(ts).date()
            m_iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
            if m_iso:
                return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
            m_us = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
            if m_us:
                return datetime(int(m_us.group(3)), int(m_us.group(1)), int(m_us.group(2))).date()
    except Exception:
        pass
    return None

def _find_return_date_deep(obj, depth=0):
    if depth > 5 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if "return" in kl and v:
                dt = _parse_espn_return_date(v)
                if dt is not None:
                    return dt
        for v in obj.values():
            dt = _find_return_date_deep(v, depth + 1)
            if dt is not None:
                return dt
    elif isinstance(obj, list):
        for item in obj[:10]:
            dt = _find_return_date_deep(item, depth + 1)
            if dt is not None:
                return dt
    return None

def _fetch_athlete_web_return_date(pid):
    try:
        r = requests.get(f"https://site.web.api.espn.com/apis/common/v3/sports/hockey/nhl/athletes/{pid}", timeout=5).json()
        dt = _find_return_date_deep(r)
        if dt is not None:
            return dt
        m_txt = re.search(r"EST\.?\s*RETURN[:\s]+(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})", json.dumps(r), re.I)
        if m_txt:
            return _parse_espn_return_date(m_txt.group(1))
    except Exception:
        pass
    return None

def _parse_news_blurb(text, default_inj):
    low = (text or "").lower()
    goalie_state = None
    if any(k in low for k in ["confirmed starter", "starting in net", "start in goal", "first off the ice", "will start"]):
        goalie_state = "S"
    elif any(k in low for k in ["probable starter", "expected to start", "likely starter"]):
        goalie_state = "P"
    elif any(k in low for k in ["backing up", "backup", "will not start", "scratched"]):
        goalie_state = "BACKUP"

    if any(k in low for k in ["activated off ir", "activated from ir", "cleared to play", "will play", "in the lineup", "returning to the lineup"]):
        return 0, "🟢 CLEARED / PLAYING", goalie_state
    if any(k in low for k in ["game-time decision", "gtd", "probable", "morning skate", "day-to-day"]):
        return 1, "🟡 DTD / GTD (~1-2d)", goalie_state
    m_wk = re.search(r"(\d+)\s*(?:-|to)?\s*(\d+)?\s*weeks?", low)
    if m_wk:
        wks = int(m_wk.group(1))
        return wks * 7, f"🔴 OUT ~{wks}w ({wks*7}d)", goalie_state
    m_mo = re.search(r"(\d+)\s*months?", low)
    if m_mo:
        mos = int(m_mo.group(1))
        return mos * 30, f"🔴 LTIR ~{mos}mo", goalie_state
    if any(k in low for k in ["month-to-month", "indefinitely", "surgery", "ltir", "long-term"]):
        return 35, "🔴 LTIR / MONTH+ (35d+)", goalie_state
    if "week-to-week" in low:
        return 21, "🟠 WEEK-TO-WEEK (~21d)", goalie_state
    if any(k in low for k in ["ruled out", "will not play", "miss tonight", "miss the next"]):
        return 4, "🟠 OUT (~4d)", goalie_state

    fallback = {"ACTIVE": (0, "-"), "DTD": (2, "🟡 DTD (~2d)"), "OUT": (7, "🟠 OUT (~7d)"), "IR": (21, "🔴 IR (~21d)"), "SUSP": (10, "⛔ SUSP")}.get(default_inj, (0, "-"))
    return fallback[0], fallback[1], goalie_state

@st.cache_data(ttl=180)
def fetch_live_and_form_stats(cfg):
    url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}"
    cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
    live_map = {}

    for view_name in ["mRoster", "mBoxscore"]:
        resp = requests.get(url, params={"view": view_name}, cookies=cookies, timeout=12).json()
        current_sp = resp.get("scoringPeriodId")
        entries = []
        if view_name == "mRoster":
            for tm in resp.get("teams", []):
                entries.extend(tm.get("roster", {}).get("entries", []))
        else:
            for m in resp.get("schedule", []):
                for side in ["home", "away"]:
                    entries.extend(m.get(side, {}).get("rosterForCurrentScoringPeriod", {}).get("entries", []))

        for entry in entries:
            p_obj = entry.get("playerPoolEntry", {}).get("player", {}) or entry.get("player", {})
            pid = p_obj.get("id")
            if not pid:
                continue
            prev = live_map.get(pid, {"live_today": 0.0, "avg_15": 0.0, "avg_7": 0.0, "gp_15": 0, "gp_7": 0, "goalie_start": None})
            live_today, avg_15, avg_7, gp_15, gp_7, g_start = prev["live_today"], prev["avg_15"], prev["avg_7"], prev["gp_15"], prev["gp_7"], prev["goalie_start"]

            for _, st_val in (p_obj.get("starterStatusByProGame") or {}).items():
                sv = str(st_val).upper()
                if sv in ["CONFIRMED", "STARTING", "S"]:
                    g_start = "S"
                elif sv in ["PROBABLE", "P"] and g_start != "S":
                    g_start = "P"
                elif sv in ["NOT_STARTING", "BACKUP", "BENCH"] and g_start not in ["S", "P"]:
                    g_start = "BACKUP"

            for st_item in p_obj.get("stats", []):
                if st_item.get("statSourceId") != 0:
                    continue
                split = st_item.get("statSplitTypeId")
                sp_id = st_item.get("scoringPeriodId")
                tot = float(st_item.get("appliedTotal") or 0.0)
                avg = float(st_item.get("appliedAverage") or 0.0)
                raw_gp = int(round(tot / avg)) if (avg > 0 and tot != 0) else int(st_item.get("stats", {}).get("30", 0) or 0)
                if split == 2 and avg > 0:
                    avg_15, gp_15 = avg, max(gp_15, raw_gp)
                elif split == 1 and avg > 0:
                    avg_7, gp_7 = avg, max(gp_7, raw_gp)
                elif view_name == "mBoxscore" and current_sp is not None and sp_id == current_sp:
                    live_today = tot
            live_map[pid] = {"live_today": round(live_today, 2), "avg_15": avg_15, "avg_7": avg_7, "gp_15": gp_15, "gp_7": gp_7, "goalie_start": g_start}
    return live_map

@st.cache_data(ttl=900)
def fetch_targeted_player_news(cfg, target_tuples):
    url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}"
    cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
    ids = [t[0] for t in target_tuples if t[0]]
    news_map = {}
    today_dt = datetime.now().date()
    if ids:
        headers = {"x-fantasy-filter": json.dumps({"players": {"filterIds": {"value": ids}}})}
        for view_name in ["players_wl", "kona_player_info"]:
            try:
                resp = requests.get(url, params={"view": view_name}, cookies=cookies, headers=headers, timeout=5).json()
                for p_entry in resp.get("players", []):
                    p_obj = p_entry.get("player", {}) or p_entry
                    pid = p_obj.get("id") or p_entry.get("id")
                    if not pid:
                        continue
                    inj = norm_inj(p_obj.get("injuryStatus", "ACTIVE"))
                    blurbs = p_obj.get("news", {}).get("feed", []) if isinstance(p_obj.get("news"), dict) else []
                    top = blurbs[0] if blurbs else {}
                    text = f"{top.get('headline', '')} {top.get('story', '') or top.get('description', '')}"
                    prev = news_map.get(pid)
                    est_days, badge, g_state = _parse_news_blurb(text, inj)
                    if prev and str(prev.get("badge", "")).startswith(("📅", "🟢")):
                        est_days, badge = prev["est_days"], prev["badge"]

                    ret_dt = _find_return_date_deep(p_entry)
                    if inj != "ACTIVE" and ret_dt is not None:
                        diff_days = max(0, (ret_dt - today_dt).days)
                        est_days = diff_days
                        ret_lbl = ret_dt.strftime("%m/%d")
                        badge = f"📅 RET {ret_lbl} ({diff_days}d)" if diff_days > 0 else f"🟢 RET {ret_lbl} (Today)"

                    _spg = p_obj.get("starterStatusByProGame") or {}
                    _latest_sv = ""
                    if isinstance(_spg, dict) and _spg:
                        try:
                            _latest_gid = max(_spg.keys(), key=lambda x: int(x))
                            _latest_sv = str(_spg[_latest_gid]).upper()
                        except Exception:
                            _latest_sv = str(list(_spg.values())[-1]).upper()
                    if _latest_sv in ["CONFIRMED", "STARTING", "S"]:
                        g_state = "S"
                    elif _latest_sv in ["PROBABLE", "P"]:
                        g_state = "P"
                    news_map[pid] = {"est_days": est_days, "badge": badge, "goalie_state": g_state}
            except Exception:
                continue

    for pid, _, inj in target_tuples:
        cur = news_map.get(pid)
        if inj != "ACTIVE" and (not cur or not str(cur.get("badge", "")).startswith(("📅", "🟢"))):
            web_dt = _fetch_athlete_web_return_date(pid)
            if web_dt is not None:
                diff_days = max(0, (web_dt - today_dt).days)
                ret_lbl = web_dt.strftime("%m/%d")
                b_str = f"📅 RET {ret_lbl} ({diff_days}d)" if diff_days > 0 else f"🟢 RET {ret_lbl} (Today)"
                news_map[pid] = {"est_days": diff_days, "badge": b_str, "goalie_state": cur.get("goalie_state") if cur else None}
                continue
        if pid not in news_map:
            est_days, badge, g_state = _parse_news_blurb("", inj)
            news_map[pid] = {"est_days": est_days, "badge": badge, "goalie_state": g_state}
    return news_map


@st.cache_data(ttl=180)
def _fetch_live_goalie_starters():
    import re, json, requests
    team_map = {}   # NHL_TM -> {"starter": norm_name, "status": str, "prob": float, "source": str}
    player_map = {} # norm_name -> {"status": str, "prob": float, "source": str}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    def _norm(n):
        return "".join(c for c in str(n or "") if c.isalnum()).lower()

    def _walk_dfo(obj):
        if isinstance(obj, dict):
            for side in ("home", "away"):
                tm = str(
                    obj.get(f"{side}TeamAbbreviation")
                    or obj.get(f"{side}TeamAbbr")
                    or (obj.get(side, {}) if isinstance(obj.get(side), dict) else {}).get("abbreviation")
                    or ""
                ).upper().strip()
                g_obj = obj.get(f"{side}Goalie") if isinstance(obj.get(f"{side}Goalie"), dict) else {}
                g_name = (
                    obj.get(f"{side}GoalieName")
                    or g_obj.get("name")
                    or g_obj.get("fullName")
                    or (obj.get(side, {}).get("goalie", {}) if isinstance(obj.get(side), dict) else {}).get("name")
                    or ""
                )
                st_raw = str(
                    obj.get(f"{side}GoalieStatus")
                    or obj.get(f"{side}Status")
                    or g_obj.get("status")
                    or g_obj.get("newsStatus")
                    or ""
                ).lower()
                if g_name:
                    pk = _norm(g_name)
                    if "confirm" in st_raw:
                        info = {"status": "Confirmed", "prob": 1.0, "source": "DFO"}
                    elif "likely" in st_raw or "expected" in st_raw or "probable" in st_raw:
                        info = {"status": "Likely", "prob": 0.90, "source": "DFO"}
                    else:
                        info = {"status": "Unconfirmed", "prob": 0.65, "source": "DFO"}
                    if info["prob"] >= player_map.get(pk, {}).get("prob", 0):
                        player_map[pk] = info
                    if tm and info["prob"] >= 0.90 and info["prob"] >= team_map.get(tm, {}).get("prob", 0):
                        team_map[tm] = {"starter": pk, **info}
            for v in obj.values():
                _walk_dfo(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk_dfo(item)

    # Source A: Daily Faceoff (__NEXT_DATA__ recursive walk)
    try:
        r = requests.get("https://www.dailyfaceoff.com/starting-goalies/", headers=headers, timeout=8)
        if r.status_code == 200:
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
            if m:
                _walk_dfo(json.loads(m.group(1)))
    except Exception:
        pass

    # Source B: RotoWire Starting Goalies (?view=teams) - clean team-by-team table
    try:
        r2 = requests.get("https://www.rotowire.com/hockey/starting-goalies.php?view=teams", headers=headers, timeout=8)
        if r2.status_code == 200:
            # Match each team block and its first (today's) goalie card
            for tm_m in re.finditer(r'data-team="([A-Z]{2,3})"[^>]*>(.*?)(?=data-team="[A-Z]{2,3}"|</main>)', r2.text, re.S):
                tm = tm_m.group(1).upper()
                chunk = tm_m.group(2)[:2500]
                gm = re.search(r'<a[^>]+href="/hockey/player/[^"]+"[^>]*>([^<]+)</a>', chunk)
                if gm:
                    pk = _norm(gm.group(1))
                    if re.search(r'Confirmed', chunk, re.I):
                        info = {"status": "Confirmed", "prob": 1.0, "source": "RotoWire"}
                    elif re.search(r'(Likely|Expected)', chunk, re.I):
                        info = {"status": "Likely", "prob": 0.90, "source": "RotoWire"}
                    else:
                        info = {"status": "Unconfirmed", "prob": 0.65, "source": "RotoWire"}
                    if info["prob"] >= player_map.get(pk, {}).get("prob", 0):
                        player_map[pk] = info
                    if info["prob"] >= 0.90 and info["prob"] >= team_map.get(tm, {}).get("prob", 0):
                        team_map[tm] = {"starter": pk, **info}
    except Exception:
        pass

    return {"players": player_map, "teams": team_map}


@st.cache_data(ttl=180)
def _get_today_espn_goalie_states(year, league_id, team_id, espn_s2, swid):
    import requests as _req
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    states = {}
    today_gids = set()
    try:
        est_today = (_dt.now(_tz.utc) - _td(hours=5)).strftime("%Y-%m-%d")
        s_url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{year}?view=proTeamSchedules_wl"
        s_resp = _req.get(s_url, timeout=8)
        if s_resp.status_code == 200:
            for pt in (s_resp.json().get("settings", {}).get("proTeams", []) or []):
                for gms in (pt.get("proGamesByScoringPeriod", {}) or {}).values():
                    for g in (gms or []):
                        g_ms = g.get("date")
                        if g_ms:
                            g_dt = (_dt.fromtimestamp(g_ms / 1000.0, tz=_tz.utc) - _td(hours=5)).strftime("%Y-%m-%d")
                            if g_dt == est_today and g.get("id"):
                                today_gids.add(str(g["id"]))

        r_url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{year}/segments/0/leagues/{league_id}?view=mRoster&view=kona_player_info"
        r_resp = _req.get(r_url, cookies={"espn_s2": espn_s2, "SWID": swid}, timeout=8)
        if r_resp.status_code == 200:
            for tm_obj in r_resp.json().get("teams", []):
                if int(tm_obj.get("id", -1)) == int(team_id):
                    for ent in (tm_obj.get("roster", {}).get("entries", []) or []):
                        p_obj = ent.get("playerPoolEntry", {}).get("player", {})
                        pid = int(p_obj.get("id", 0))
                        pnm = "".join(c for c in str(p_obj.get("fullName", "")).lower() if c.isalnum())
                        spg = p_obj.get("starterStatusByProGame") or {}
                        if isinstance(spg, dict) and today_gids:
                            matched_sv = ""
                            for tgid in today_gids:
                                if tgid in spg:
                                    matched_sv = str(spg[tgid]).upper()
                                    break
                            if matched_sv in ("CONFIRMED", "STARTING", "S"):
                                st_code = "S"
                            elif matched_sv in ("EXPECTED", "PROBABLE", "P"):
                                st_code = "P"
                            else:
                                st_code = "OUT"
                            if pid:
                                states[pid] = st_code
                            if pnm:
                                states[pnm] = st_code
    except Exception:
        pass
    return states

def _goalie_share(gp, nhl_tm, team_gp_map, gp_15=0, gp_7=0):
    s_map = team_gp_map.get("season", {}) if isinstance(team_gp_map, dict) and "season" in team_gp_map else (team_gp_map or {})
    r_map = team_gp_map.get("recent_15", {}) if isinstance(team_gp_map, dict) else {}
    team_gp = s_map.get(nhl_tm, 0)
    team_r15 = r_map.get(nhl_tm, 0)
    season_share = max(0.10, min(0.85, gp / float(team_gp))) if team_gp > 0 else 0.45
    if team_r15 >= 6:
        recent_share = max(0.08, min(0.90, gp_15 / float(team_r15)))
        blended = (0.50 * recent_share) + (0.50 * season_share)
    else:
        blended = season_share
    return round(max(0.10, min(0.88, blended)), 2)

def _calc_goalie_effective_starts(startable_dates, nhl_tm, games_by_date, g_share, today_str, g_state, indiv_locked_today):
    if not startable_dates:
        return 0.0, 0.0
    date_set = set(startable_dates)
    eff_starts, off_bonus_starts = 0.0, 0.0
    for d_str in sorted(startable_dates):
        d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
        prev_str = (d_obj - timedelta(days=1)).strftime("%Y-%m-%d")
        played_yesterday = nhl_tm in games_by_date.get(prev_str, {}).get("teams", set())
        is_b2b_second = (prev_str in date_set) or played_yesterday

        if d_str == today_str and not indiv_locked_today:
            if g_state == "S":
                prob = 1.0
            elif g_state == "P":
                prob = 0.85
            elif g_state == "BACKUP":
                prob = 0.0
            elif is_b2b_second:
                prob = max(0.05, round(1.0 - g_share, 2)) if g_share >= 0.50 else min(0.75, round(max(g_share, 0.68), 2))
            else:
                prob = g_share
        elif is_b2b_second:
            prob = max(0.05, round(1.0 - g_share, 2)) if g_share >= 0.50 else min(0.75, round(max(g_share, 0.68), 2))
        else:
            prob = g_share

        eff_starts += prob
        if games_by_date.get(d_str, {}).get("is_off_night"):
            off_bonus_starts += prob
    return round(eff_starts, 2), round(off_bonus_starts, 2)

def simulate_live_today_remaining(roster_players, fpts_map, live_map, todays_team_locks, news_map=None, team_gp_map=None, clock_frac_map=None):
    rem_pts, rem_starts = 0.0, 0
    news_map, live_map, team_gp_map, clock_frac_map = news_map or {}, live_map or {}, team_gp_map or {}, clock_frac_map or {}
    for p in roster_players:
        slot = getattr(p, "lineupSlot", "FA")
        inj = norm_inj(getattr(p, "injuryStatus", "ACTIVE"), slot)
        pid = getattr(p, "playerId", None)
        n_info = news_map.get(pid, {})
        if slot in ["Bench", "IR"]:
            continue
        if inj in ["OUT", "IR", "SUSP"] and n_info.get("est_days", 7) > 0:
            continue
        nhl_tm = norm_team({"MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL"}.get(str(getattr(p, "proTeam", "") or "").upper().strip(), getattr(p, "proTeam", "")))
        lock_info = todays_team_locks.get(nhl_tm)
        if not lock_info:
            continue
        is_locked = bool(lock_info.get("locked", False))
        if nhl_tm in clock_frac_map:
            rem_frac = float(clock_frac_map[nhl_tm])
        else:
            rem_frac = 0.0 if is_locked else 1.0
        if rem_frac <= 0.0:
            continue

        p_st = fpts_map.get(pid, {})
        l_st = live_map.get(pid, {})
        base_avg = p_st.get("blended_avg", 0.0)
        if pos_group(getattr(p, "position", "")) == "G":
            g_state = l_st.get("goalie_start") or n_info.get("goalie_state")
            share = _goalie_share(p_st.get("gp", 0), nhl_tm, team_gp_map, l_st.get("gp_15", 0), l_st.get("gp_7", 0))
            base_avg *= (1.0 if g_state == "S" else (0.85 if g_state == "P" else (0.0 if g_state == "BACKUP" else share)))
        scaled_pts = base_avg * rem_frac
        rem_pts += scaled_pts
        if scaled_pts > 0 and not is_locked:
            rem_starts += 1
    return round(rem_pts, 2), rem_starts

def _sync_league_slot_caps(roster_players, slot_caps):
    caps = {k: int(v) for k, v in slot_caps.items()}
    live_counts = {}
    for p in roster_players:
        s = str(getattr(p, "lineupSlot", "FA") or "").strip()
        up = s.upper()
        if up in ["FORWARD", "F"]:
            live_counts["F"] = live_counts.get("F", 0) + 1
        elif up in ["CENTER", "C"]:
            live_counts["C"] = live_counts.get("C", 0) + 1
        elif up in ["LEFT WING", "LW"]:
            live_counts["LW"] = live_counts.get("LW", 0) + 1
        elif up in ["RIGHT WING", "RW"]:
            live_counts["RW"] = live_counts.get("RW", 0) + 1
        elif up in ["DEFENSE", "D"]:
            live_counts["D"] = live_counts.get("D", 0) + 1
        elif up in ["UTIL", "UTILITY"]:
            live_counts["Util"] = live_counts.get("Util", 0) + 1
        elif up in ["GOALIE", "G"]:
            live_counts["G"] = live_counts.get("G", 0) + 1
    for k, cnt in live_counts.items():
        if cnt > caps.get(k, 0):
            caps[k] = cnt
    return caps

def _extract_positions(pos_str, grp):
    tokens = [t.strip() for t in str(pos_str or "").replace("/", ",").split(",") if t.strip()]
    mapped = []
    for t in tokens:
        up = t.upper()
        if "CENTER" in up or up == "C":
            mapped.append("C")
        elif "LEFT" in up or up == "LW":
            mapped.append("LW")
        elif "RIGHT" in up or up == "RW":
            mapped.append("RW")
        elif "DEFENSE" in up or up == "D":
            mapped.append("D")
        elif "GOALIE" in up or up == "G":
            mapped.append("G")
    if grp and grp not in mapped:
        mapped.append(grp)
    return mapped

def _has_open_slot_for_player(day_open_dict, pos_str, grp):
    if not day_open_dict:
        return False
    mapped = _extract_positions(pos_str, grp)
    for m in mapped:
        if day_open_dict.get(m, False):
            return True
    if any(m in ["C", "LW", "RW"] for m in mapped) and day_open_dict.get("F", False):
        return True
    if any(m in ["C", "LW", "RW", "D"] for m in mapped) and day_open_dict.get("Util", False):
        return True
    return False
def _assign_lineup_slot(pos, grp, caps):
    p_u = str(pos or "").strip().upper()
    g_u = str(grp or "").strip().upper()
    if p_u in ("G", "GOALIE") or g_u in ("G", "GOALIE"):
        if caps.get("G", 0) > 0:
            caps["G"] -= 1
            return "G"
        return None
    pos_map = {
        "C": ["C", "F"], "CENTER": ["C", "F"],
        "LW": ["LW", "F"], "LEFT WING": ["LW", "F"], "LEFTWING": ["LW", "F"],
        "RW": ["RW", "F"], "RIGHT WING": ["RW", "F"], "RIGHTWING": ["RW", "F"],
        "F": ["F"], "FORWARD": ["F"],
        "D": ["D"], "DEFENSE": ["D"], "DEFENSEMAN": ["D"],
    }
    order = []
    for raw_tok in p_u.replace("/", ",").split(","):
        tok = raw_tok.strip()
        for slot_k in pos_map.get(tok, []):
            if slot_k in caps and slot_k not in order:
                order.append(slot_k)
    if not order and g_u in ("F", "FORWARD"):
        for slot_k in ("F", "C", "LW", "RW"):
            if slot_k in caps and slot_k not in order:
                order.append(slot_k)
    if "Util" in caps and "Util" not in order:
        order.append("Util")
    for s in order:
        if caps.get(s, 0) > 0:
            caps[s] -= 1
            return s
    return None
def _append_alert(existing_alert, new_msg):
    if not new_msg or new_msg == "-":
        return existing_alert
    if not existing_alert or existing_alert == "-":
        return new_msg
    if new_msg in existing_alert:
        return existing_alert
    return f"{existing_alert} | {new_msg}"

def audit_roster_bottlenecks_and_bench(roster_df, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this=0.15, w_next=0.85):
    roster_df = roster_df.copy()
    benched_this_map = {idx: 0 for idx in roster_df.index}
    benched_next_map = {idx: 0 for idx in roster_df.index}
    active_pool = roster_df[(roster_df["Slot"] != "IR") & (roster_df["Est_Days_Out"] <= 7)].copy()
    active_pool = active_pool.sort_values(by=["Core_Hold", "WarRoom_Score", "Form_FPTS"], ascending=[False, False, False])

    for d_str in rem_dates_this_wk:
        playing_teams = games_by_date.get(d_str, {}).get("teams", set())
        caps = {k: int(v) for k, v in slot_caps.items() if str(k) not in ["Bench", "IR", "7", "8"]}
        for idx, row in active_pool.iterrows():
            if row["NHL"] not in playing_teams:
                continue
            if d_str == today_str and row["IndivLocked"]:
                continue
            if not _assign_lineup_slot(row["Pos"], row["Grp"], caps):
                benched_this_map[idx] += 1

    for d_str in dates_next_wk:
        playing_teams = games_by_date.get(d_str, {}).get("teams", set())
        caps = {k: int(v) for k, v in slot_caps.items() if k not in ["Bench", "IR"]}
        for idx, row in active_pool.iterrows():
            if row["NHL"] not in playing_teams:
                continue
            if not _assign_lineup_slot(row["Pos"], row["Grp"], caps):
                benched_next_map[idx] += 1

    for idx, row in roster_df.iterrows():
        _is_g_row = str(row.get("Grp", "")).strip() == "G" or str(row.get("Pos", "")).strip() in ("G", "Goalie")
        _sh_raw = str(row.get("Share_Pct", "") or "").replace("%", "").strip()
        try:
            _g_share = max(0.25, min(0.95, float(_sh_raw) / 100.0)) if _sh_raw else 0.55
        except Exception:
            _g_share = 0.55
        _overflow_credit = (1.0 - _g_share) * 0.85 if _is_g_row else 0.0

        raw_this = int(row["Starts_ThisWk"])
        b_this = int(benched_this_map[idx])
        eff_this = max(0.0, raw_this - b_this + (b_this * _overflow_credit))
        actual_this = max(0, raw_this - b_this)
        roster_df.at[idx, "Starts_ThisWk"] = actual_this
        new_this_ev = round(float(row["ThisWk_EV"]) * (eff_this / float(raw_this)), 2) if (raw_this > 0 and b_this > 0) else float(row["ThisWk_EV"])

        raw_next = int(row["Starts_NextWk"])
        b_next = int(benched_next_map[idx])
        eff_next = max(0.0, raw_next - b_next + (b_next * _overflow_credit))
        actual_next = max(0, raw_next - b_next)
        roster_df.at[idx, "Starts_NextWk"] = actual_next
        new_next_ev = round(float(row["NextWk_EV"]) * (eff_next / float(raw_next)), 2) if (raw_next > 0 and b_next > 0) else float(row["NextWk_EV"])

        roster_df.at[idx, "ThisWk_EV"] = new_this_ev
        roster_df.at[idx, "NextWk_EV"] = new_next_ev
        roster_df.at[idx, "WarRoom_Score"] = round((w_this * new_this_ev) + (w_next * new_next_ev), 2)

        if b_next >= 2 and row["Slot"] != "IR":
            roster_df.at[idx, "Alert"] = _append_alert(roster_df.at[idx, "Alert"], "🚦 LOGJAMMED")
            if not row["Core_Hold"]:
                roster_df.at[idx, "Dead_Weight"] = True

    alerts = []
    healthy_today = roster_df[(roster_df["Today"] == "🏒 YES") & (roster_df["Est_Days_Out"] == 0) & (roster_df["Slot"] != "IR")]
    active_today = healthy_today[healthy_today["Slot"] != "Bench"]
    benched_unlocked = healthy_today[(healthy_today["Slot"] == "Bench") & (~healthy_today["IndivLocked"])]

    for _, b_row in benched_unlocked.iterrows():
        rem_caps = {k: int(v) for k, v in slot_caps.items() if k not in ["Bench", "IR"]}
        unplaced = 0
        for _, s_row in active_today.iterrows():
            if not _assign_lineup_slot(s_row["Pos"], s_row["Grp"], rem_caps):
                unplaced += 1
        if unplaced == 0 and _assign_lineup_slot(b_row["Pos"], b_row["Grp"], rem_caps):
            alerts.append(f"**{b_row['Player']}** ({b_row['Pos']}, {b_row['NHL']} — locks {b_row['PuckDrop']}) is on your Bench with an open active slot today!")
    return roster_df, alerts

def evaluate_players(players, games_by_date, rem_dates_this_wk, dates_next_wk, open_slots_by_date, today_str, todays_team_locks, w_this, w_next, is_roster=True, fpts_map=None, live_map=None, news_map=None, team_gp_map=None):
    rows = []
    todays_info = games_by_date.get(today_str, {})
    todays_teams = todays_info.get("teams", set())
    live_map, news_map, team_gp_map = live_map or {}, news_map or {}, team_gp_map or {}
    today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
    yesterday_str = (today_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    future_dates_this_wk = [d for d in rem_dates_this_wk if d > today_str]

    s_vals = list((team_gp_map.get("season", {}) if isinstance(team_gp_map, dict) else {}).values())
    league_avg_gp = (sum(s_vals) / float(len(s_vals))) if s_vals else 22.0
    dynamic_tot_bar = round(4.35 * league_avg_gp, 1)
    min_stud_gp = min(12, max(6, int(league_avg_gp * 0.5)))

    for p in players:
        pid = getattr(p, "playerId", None)
        p_stats = fpts_map.get(pid, {"season_tot": 0.0, "season_avg": 0.0, "blended_avg": 0.0, "gp": 0})
        l_stats = live_map.get(pid, {"live_today": 0.0, "avg_15": 0.0, "avg_7": 0.0, "gp_15": 0, "gp_7": 0, "goalie_start": None})
        avg_pts, total_pts, gp = p_stats["season_avg"], p_stats["season_tot"], p_stats["gp"]
        if avg_pts == 0.0 and total_pts == 0.0:
            st_2027 = (getattr(p, "stats", {}) or {}).get("Total 2027", {})
            raw_avg = st_2027.get("applied_avg") if isinstance(st_2027.get("applied_avg"), (int, float)) else st_2027.get("avg")
            raw_tot = st_2027.get("applied_total") if isinstance(st_2027.get("applied_total"), (int, float)) else st_2027.get("total")
            avg_pts = float(raw_avg) if isinstance(raw_avg, (int, float)) else float(getattr(p, "avg_points", 0.0) or 0.0)
            total_pts = float(raw_tot) if isinstance(raw_tot, (int, float)) else float(getattr(p, "total_points", 0.0) or 0.0)
            gp = int(round(total_pts / avg_pts)) if avg_pts > 0 else 0
            if p_stats["blended_avg"] == 0.0 and avg_pts > 0:
                p_stats = dict(p_stats, season_avg=round(avg_pts, 2), season_tot=round(total_pts, 2), blended_avg=round(avg_pts * (gp / (gp + 3.0)), 2), gp=gp)

        nhl_tm = norm_team({"MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL"}.get(str(getattr(p, "proTeam", "") or "").upper().strip(), getattr(p, "proTeam", "")))
        team_lock_info = todays_team_locks.get(nhl_tm, {})
        indiv_locked_today = bool(team_lock_info.get("locked", False))
        indiv_time_str = team_lock_info.get("time_str", "-")
        live_today = l_stats["live_today"] if (nhl_tm in todays_teams and indiv_locked_today) else 0.0

        r15 = l_stats["avg_15"] if l_stats["avg_15"] > 0 else p_stats["blended_avg"]
        r7 = l_stats["avg_7"] if l_stats["avg_7"] > 0 else r15
        raw_form = (0.45 * avg_pts) + (0.30 * r15) + (0.25 * r7) if avg_pts > 0 else p_stats["blended_avg"]
        if avg_pts > 0:
            ratio = max(0.82, min(1.22, raw_form / avg_pts))
            form_avg, form_pct = round(avg_pts * ratio, 2), round((ratio - 1.0) * 100)
        else:
            form_avg, form_pct = round(raw_form, 2), 0

        slot = getattr(p, "lineupSlot", "FA")
        inj = norm_inj(getattr(p, "injuryStatus", "ACTIVE"), slot)
        pos = getattr(p, "position", "")
        grp = pos_group(pos)

        n_info = news_map.get(pid, {})
        est_days = n_info.get("est_days", {"ACTIVE": 0, "DTD": 2, "OUT": 7, "IR": 21, "SUSP": 10}.get(inj, 0))
        timeline_badge = n_info.get("badge", {"ACTIVE": "-", "DTD": "🟡 DTD (~2d)", "OUT": "🟠 OUT (~7d)", "IR": "🔴 IR (~21d)", "SUSP": "⛔ SUSP"}.get(inj, "-"))

        return_dt = today_dt + timedelta(days=est_days)
        g_state = l_stats.get("goalie_start") or n_info.get("goalie_state")
        g_share = _goalie_share(gp, nhl_tm, team_gp_map, l_stats.get("gp_15", 0), l_stats.get("gp_7", 0)) if grp == "G" else 1.0
        share_pct = int(round(g_share * 100))

        if grp == "G":
            role_lbl = f"{share_pct}% Starter" if share_pct >= 58 else (f"{share_pct}% Tandem" if share_pct >= 35 else f"{share_pct}% Backup")
            if g_state == "S":
                timeline_badge = f"🥅 [S] ({role_lbl})"
            elif g_state == "P":
                timeline_badge = f"🟡 [P] ({role_lbl})"
            elif g_state == "BACKUP":
                timeline_badge = f"🪑 BACKUP ({role_lbl})"
            elif inj == "ACTIVE":
                timeline_badge = f"🧤 {role_lbl}"

        startable_this_dates, rem_off_nights = [], 0
        if (nhl_tm in todays_teams) and (not indiv_locked_today) and (today_dt >= return_dt):
            if todays_info.get("is_off_night"):
                rem_off_nights += 1
            if is_roster or _has_open_slot_for_player(open_slots_by_date.get(today_str, {}), pos, grp):
                startable_this_dates.append(today_str)

        for d_str in future_dates_this_wk:
            if datetime.strptime(d_str, "%Y-%m-%d").date() < return_dt:
                continue
            info = games_by_date.get(d_str, {})
            if nhl_tm in info.get("teams", set()):
                if info.get("is_off_night"):
                    rem_off_nights += 1
                if is_roster or _has_open_slot_for_player(open_slots_by_date.get(d_str, {}), pos, grp):
                    startable_this_dates.append(d_str)

        startable_next_dates, next_off_nights = [], 0
        for d_str in dates_next_wk:
            if datetime.strptime(d_str, "%Y-%m-%d").date() < return_dt:
                continue
            info = games_by_date.get(d_str, {})
            if nhl_tm in info.get("teams", set()):
                if info.get("is_off_night"):
                    next_off_nights += 1
                if is_roster or _has_open_slot_for_player(open_slots_by_date.get(d_str, {}), pos, grp):
                    startable_next_dates.append(d_str)

        startable_rem_gp = len(startable_this_dates)
        startable_next_gp = len(startable_next_dates)
        is_b2b_spot_today = (grp == "G" and share_pct < 50 and g_state != "BACKUP" and (nhl_tm in todays_teams) and not indiv_locked_today and (nhl_tm in games_by_date.get(yesterday_str, {}).get("teams", set())))
        today_start_ev = 0.0
        if (nhl_tm in todays_teams) and (today_dt >= return_dt) and not (inj in ["OUT", "IR", "SUSP"] and est_days > 0):
            if grp == "G":
                eff_1, _ = _calc_goalie_effective_starts([today_str], nhl_tm, games_by_date, g_share, today_str, g_state, indiv_locked_today)
                try:
                    _raw_nm = p_name if "p_name" in locals() else (name if "name" in locals() else (full_name if "full_name" in locals() else ""))
                    _pk_ev = "".join(c for c in str(_raw_nm).lower() if c.isalnum())
                    _live_ev_g = _fetch_live_goalie_starters()
                    _gi_ev = _live_ev_g.get("players", {}).get(_pk_ev, {})
                    _tm_ev = _live_ev_g.get("teams", {}).get(str(nhl_tm).upper(), {})
                    _espn_ev_map = _get_today_espn_goalie_states(cfg["year"], cfg["league_id"], cfg["team_id"], cfg["espn_s2"], cfg["swid"]) if "cfg" in locals() else {}
                    _est_code = _espn_ev_map.get(_pk_ev, "")
                    if _est_code == "S":
                        eff_1 = 1.0
                    elif _est_code == "P":
                        eff_1 = 0.95
                    elif _gi_ev.get("prob", 0) >= 0.90:
                        eff_1 = float(_gi_ev["prob"])
                    elif _tm_ev and _tm_ev.get("starter") != _pk_ev:
                        eff_1 = 0.0
                    elif _est_code == "OUT" and not _gi_ev:
                        eff_1 = 0.0
                except Exception:
                    pass
                today_start_ev = round(form_avg * eff_1, 2)
            else:
                today_start_ev = round(form_avg, 2)

        if grp == "G":
            eff_this, off_this = _calc_goalie_effective_starts(startable_this_dates, nhl_tm, games_by_date, g_share, today_str, g_state, indiv_locked_today)
            eff_next, off_next = _calc_goalie_effective_starts(startable_next_dates, nhl_tm, games_by_date, g_share, today_str, None, False)
            ev_this_week = round(form_avg * (eff_this + 0.25 * off_this), 2)
            ev_next_week = round(form_avg * (eff_next + 0.35 * off_next), 2)
        else:
            ev_this_week = round(form_avg * (startable_rem_gp + 0.25 * rem_off_nights), 2)
            ev_next_week = round(form_avg * (startable_next_gp + 0.35 * next_off_nights), 2)
        weighted_ev = round((w_this * ev_this_week) + (w_next * ev_next_week), 2)

        form_tag = f"🔥 +{form_pct}%" if form_pct >= 10 else (f"❄️ {form_pct}%" if form_pct <= -10 else f"➖ {form_pct:+d}%")
        low_share_goalie = (grp == "G" and share_pct < 28 and g_state not in ["S", "P"] and not is_b2b_spot_today)
        _is_long_term_out = any(k in str(locals().get("timeline_badge", "") or "").lower() for k in ("ltir", "season-ending", "season ending", "surgery"))
        _timeline_ok = (est_days <= 28) if grp == "G" else (est_days <= 14)
        _is_g = (grp == "G") or (str(pos).strip().upper() in ("G", "GOALIE"))
        _eff_share = share_pct if (0 < share_pct < 100) else (min(95, int(round((gp / max(1.0, min(84.0, (today_dt - today_dt.replace(year=2026, month=9, day=29)).days * (84.0 / 194.0)))) * 100))) if gp > 0 else 0)
        _goalie_core_ok = (not _is_g) or (gp >= 12 and _eff_share >= 55 and (avg_pts >= 9.5 or form_avg >= 10.5) and g_state not in ("B", "BACKUP", "OUT", "IR"))
        is_core_stud = (
            is_roster
            and ((total_pts >= dynamic_tot_bar and max(avg_pts, form_avg) >= 4.0) or (avg_pts >= 4.6 and gp >= min_stud_gp))
            and _timeline_ok
            and not _is_long_term_out
            and not low_share_goalie
            and _goalie_core_ok
        )
        dead_weight, snipe_worthy = False, False
        role_tier = "🔒 CORE HOLD" if is_core_stud else "🔄 STREAM / FLEX"
        alert_msg = "-"

        if is_roster and slot != "IR":
            if inj in ["OUT", "IR", "SUSP"] and est_days == 0:
                alert_msg = "🟢 CLEARED IN NEWS — ACTIVATE!"
            elif inj in ["OUT", "IR", "SUSP"] and est_days >= 14:
                dead_weight, alert_msg = True, f"🏥 STASH ON IR ({timeline_badge})"
            elif inj in ["OUT", "IR", "SUSP"]:
                dead_weight, alert_msg = True, f"🟠 SHORT-TERM OUT ({timeline_badge})"
            elif low_share_goalie:
                dead_weight, alert_msg = True, f"📉 LOW START SHARE ({share_pct}% Backup)"
            elif slot == "Bench" and (nhl_tm in todays_teams) and est_days == 0:
                alert_msg = "🔒 BENCHED" if indiv_locked_today else "⚠️ BENCHED"
            elif not is_core_stud and startable_rem_gp == 0 and startable_next_gp <= 2:
                dead_weight, alert_msg = True, "📉 LOW VOLUME STREAM SPOT"
        elif not is_roster:
            if inj in ["OUT", "IR", "DTD"] and avg_pts >= 3.6 and gp >= 6:
                snipe_worthy, role_tier, alert_msg = True, "🏥 IR STASH TARGET", f"🏥 INJURY STASH ({timeline_badge})"
            elif grp == "G" and g_state in ["S", "P"] and (nhl_tm in todays_teams) and not indiv_locked_today:
                snipe_worthy, role_tier, alert_msg = True, "🥅 SPOT START TARGET", f"🥅 CONFIRMED/PROBABLE ({timeline_badge})"
            elif is_b2b_spot_today:
                snipe_worthy, role_tier, alert_msg = True, "🥅 B2B SPOT START", f"🥅 B2B TAIL START ({timeline_badge})"
            elif startable_next_gp >= 4 and next_off_nights >= 2 and form_avg >= 3.2:
                snipe_worthy, role_tier, alert_msg = True, "🔥 SNIPE TARGET", "🔥 4+ Starts & 2+ Off-Nights Next Wk"
            elif startable_rem_gp >= 1 and startable_next_gp >= 3 and form_avg >= 3.2:
                role_tier, alert_msg = "✅ DUAL-WEEK UPGRADE", "✅ Plays This Wk + 3+ Starts Next Wk"

        rows.append({
            "Player": p.name, "NHL": nhl_tm, "Pos": pos, "Grp": grp, "Slot": slot,
            "Today": "🏒 YES" if (nhl_tm in todays_teams) else "-",
            "PuckDrop": indiv_time_str, "Live_Today": live_today, "IndivLocked": indiv_locked_today,
            "Status": inj, "Est_Days_Out": est_days, "News_Timeline": timeline_badge,
            "GP": gp, "Avg_FPTS": avg_pts, "Form_FPTS": form_avg, "Form_Pct": form_pct,
            "Form_Trend": form_tag, "Blended_FPTS": form_avg, "Total_FPTS": total_pts,
            "Share_Pct": (f"{_eff_share}%" if _is_g else "-"), "Exp_ThisWk": (round(float(startable_rem_gp) * (_eff_share / 100.0), 1) if _is_g else "-"), "Exp_NextWk": (round(float(startable_next_gp) * (_eff_share / 100.0), 1) if _is_g else "-"), "Today_Start_EV": today_start_ev, "Starts_ThisWk": int(startable_rem_gp),
            "Starts_NextWk": int(startable_next_gp), "NextWk_Off": next_off_nights,
            "ThisWk_EV": ev_this_week, "NextWk_EV": ev_next_week, "WarRoom_Score": weighted_ev,
            "Core_Hold": is_core_stud, "Dead_Weight": dead_weight, "Snipe_Worthy": snipe_worthy,
            "Role": role_tier, "Alert": alert_msg
        })
    return rows

def _seed_live_goalie_ev(df):
    if _LIVE_GOALIE_EV or df is None or df.empty or "Player" not in df.columns:
        return
    try:
        import engine as _eng_seed
        _cfg_seed = _eng_seed.load_config()
        _live_seed = _fetch_live_goalie_starters()
        _espn_seed = _get_today_espn_goalie_states(_cfg_seed["year"], _cfg_seed["league_id"], _cfg_seed["team_id"], _cfg_seed["espn_s2"], _cfg_seed["swid"])
        for _, _rs in df.iterrows():
            _g_tag = str(_rs.get("Grp", _rs.get("Pos", ""))).strip().upper()
            if _g_tag in ("G", "GOALIE"):
                _pname = str(_rs.get("Player", "")).strip()
                _pkey = "".join(c for c in _pname.lower() if c.isalnum())
                _tm = str(_rs.get("NHL", "")).upper().strip()
                _est = _espn_seed.get(_pkey, "")
                _gi = _live_seed.get("players", {}).get(_pkey, {})
                _tm_st = _live_seed.get("teams", {}).get(_tm, {})
                _base = float(_rs.get("Form_FPTS") or _rs.get("Day_EV") or 0.0)
                if _est == "S":
                    _LIVE_GOALIE_EV[_pname] = round(_base * 1.0, 2)
                elif _est == "P":
                    _LIVE_GOALIE_EV[_pname] = round(_base * 0.95, 2)
                elif _gi.get("prob", 0) >= 0.90:
                    _LIVE_GOALIE_EV[_pname] = round(_base * float(_gi["prob"]), 2)
                elif _tm_st and _tm_st.get("starter") != _pkey:
                    _LIVE_GOALIE_EV[_pname] = 0.0
                elif _est == "OUT" and not _gi:
                    _LIVE_GOALIE_EV[_pname] = 0.0
    except Exception:
        pass

def _solve_daily_lineup(roster_df, target_date_str, games_by_date, slot_caps, today_str):
    import pandas as pd
    target_dt = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
    playing_teams = games_by_date.get(target_date_str, {}).get("teams", set())
    caps = {k: int(v) for k, v in slot_caps.items() if k not in ["Bench", "IR"]}

    df = roster_df.copy()
    elig_ev = []
    for _, r in df.iterrows():
        ret_dt = today_dt + timedelta(days=int(r["Est_Days_Out"]))
        plays = (r["NHL"] in playing_teams) and (r["Slot"] != "IR") and (target_dt >= ret_dt)
        if not plays:
            elig_ev.append(0.0)
        elif target_date_str == today_str:
            elig_ev.append(float(r["Today_Start_EV"]))
        else:
            elig_ev.append(float(r["Form_FPTS"]) * (0.55 if r["Grp"] == "G" else 1.0))
    df["Day_EV"] = elig_ev
    _seed_live_goalie_ev(df)
    if target_date_str == today_str and "Player" in df.columns and _LIVE_GOALIE_EV:
        for _i_s, _r_s in df.iterrows():
            _pn_s = str(_r_s.get("Player", "")).strip()
            if _pn_s in _LIVE_GOALIE_EV:
                df.at[_i_s, "Day_EV"] = float(_LIVE_GOALIE_EV[_pn_s])
    df["Pos_Count"] = df["Pos"].apply(lambda x: len(_extract_positions(x, "")))

    locked_today = df[(df["IndivLocked"]) & (target_date_str == today_str) & (~df["Slot"].isin(["Bench", "IR"]))].copy()
    assigned = {}
    slot_map = {"Forward": "F", "Defense": "D", "Goalie": "G", "Center": "C", "Left Wing": "LW", "Right Wing": "RW", "Utility": "Util"}
    for idx, r in locked_today.iterrows():
        raw_s = str(r["Slot"])
        s = slot_map.get(raw_s, raw_s)
        if caps.get(s, 0) > 0:
            caps[s] -= 1
            assigned[idx] = s

    candidates = df[(~df.index.isin(assigned.keys())) & (df["Slot"] != "IR") & (df["Day_EV"] > 0)].copy()
    candidates = candidates.sort_values(by=["Day_EV", "Core_Hold", "Pos_Count"], ascending=[False, False, True])
    for idx, r in candidates.iterrows():
        if target_date_str == today_str and r["IndivLocked"] and r["Slot"] == "Bench":
            continue
        chosen = _assign_lineup_slot(r["Pos"], r["Grp"], caps)
        if chosen:
            assigned[idx] = chosen

    idle_active = df[(~df.index.isin(assigned.keys())) & (~df["Slot"].isin(["Bench", "IR"]))].copy()
    idle_active = idle_active.sort_values(by=["Day_EV", "Core_Hold", "Form_FPTS"], ascending=[False, False, False])
    for idx, r in idle_active.iterrows():
        chosen = _assign_lineup_slot(r["Pos"], r["Grp"], caps)
        if chosen:
            assigned[idx] = chosen

    slot_rank = {"C": 1, "LW": 2, "RW": 3, "F": 4, "D": 5, "Util": 6, "G": 7, "Bench": 8, "IR": 9}
    out_rows = []
    for idx, r in df.iterrows():
        if r["Slot"] == "IR":
            opt_slot = "IR"
        elif idx in assigned:
            opt_slot = assigned[idx]
        else:
            opt_slot = "Bench"
        cur_active = r["Slot"] not in ["Bench", "IR"]
        opt_active = opt_slot not in ["Bench", "IR"]
        if cur_active == opt_active:
            action = "✅ SET"
        elif opt_active and not cur_active:
            action = f"⬆️ START ({opt_slot})"
        else:
            action = "⬇️ BENCH"
        out_rows.append({
            "Player": r["Player"], "NHL": r["NHL"], "Pos": r["Pos"],
            "Plays": "🏒 YES" if (r["NHL"] in playing_teams) else "-",
            "PuckDrop": r["PuckDrop"] if target_date_str == today_str else "-",
            "Live_Today": round(float(r["Live_Today"]), 2) if target_date_str == today_str else 0.0,
            "News_Timeline": r["News_Timeline"], "Day_EV": round(float(r["Day_EV"]), 2),
            "ESPN_Slot": r["Slot"], "Optimal_Slot": opt_slot, "Action": action,
            "_SortRank": slot_rank.get(opt_slot, 8)
        })
    res_df = pd.DataFrame(out_rows)
    res_df = res_df.sort_values(by=["_SortRank", "Day_EV"], ascending=[True, False]).drop(columns=["_SortRank"])
    return res_df

def _render_optimal_lineup_tab(roster_df, games_by_date, slot_caps, today_str):
    today_opt = _solve_daily_lineup(roster_df, today_str, games_by_date, slot_caps, today_str)
    to_start = today_opt[today_opt["Action"].str.startswith("⬆️")]
    to_bench = today_opt[today_opt["Action"].str.startswith("⬇️")]

    if not to_start.empty:
        in_str = ", ".join([f"**{r['Player']}** (Bench ➔ {r['Optimal_Slot']}, {r['Day_EV']} EV)" for _, r in to_start.iterrows()]) or "None"
        out_str = ", ".join([f"**{r['Player']}** ({r['ESPN_Slot']} ➔ Bench, {r['Day_EV']} EV)" for _, r in to_bench.iterrows()]) or "None"
        st.warning(f"🔁 **Required Manual Swaps for Today ({today_str}):** Move IN: {in_str} | Move OUT: {out_str}")
    else:
        st.success(f"✅ **Today's Lineup Is Optimal ({today_str}):** All playing skaters and goalies are already in active slots.")

    st.subheader(f"Today's Optimal Slot-by-Slot Lineup ({today_str})")
    st.dataframe(today_opt, use_container_width=True, hide_index=True)

    tmrw_str = (datetime.strptime(today_str, "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d")
    if tmrw_str in games_by_date:
        st.subheader(f"Tomorrow's Preview Lineup ({tmrw_str})")
        tmrw_opt = _solve_daily_lineup(roster_df, tmrw_str, games_by_date, slot_caps, today_str)
        st.dataframe(tmrw_opt[["Player", "NHL", "Pos", "Plays", "News_Timeline", "Day_EV", "Optimal_Slot"]], use_container_width=True, hide_index=True)

def _render_what_if_sandbox(roster_df, actionable_fa, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next):
    import pandas as pd
    with st.expander("🧪 Multi-Move 'What-If' Add/Drop Sandbox (Simulate Swaps Before Executing in ESPN)", expanded=False):
        drop_options = roster_df[roster_df["Slot"] != "IR"]["Player"].tolist()
        add_options = actionable_fa["Player"].head(60).tolist()
        c_drop, c_add = st.columns(2)
        sim_drops = c_drop.multiselect("Simulate Dropping (From Active Roster)", options=drop_options, key="sim_drops")
        sim_adds = c_add.multiselect("Simulate Adding (From Top Free Agents)", options=add_options, key="sim_adds")

        if sim_drops or sim_adds:
            base_df = roster_df.copy()
            sim_df = base_df[~base_df["Player"].isin(sim_drops)].copy()
            if sim_adds:
                added_rows = actionable_fa[actionable_fa["Player"].isin(sim_adds)].copy()
                added_rows["Slot"] = "Bench"
                added_rows["Core_Hold"] = False
                if "Grp" in sim_df.columns and "Pos" in added_rows.columns:
                    added_rows["Grp"] = added_rows["Pos"].apply(lambda x: "G" if str(x).strip() in ("G", "Goalie") else ("D" if "D" in str(x).upper() else "F"))
                sim_df = pd.concat([sim_df, added_rows], ignore_index=True)

            base_audited, _ = audit_roster_bottlenecks_and_bench(base_df.copy(), games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
            sim_df, _ = audit_roster_bottlenecks_and_bench(sim_df, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
            base_active = base_audited[base_audited["Slot"] != "IR"]
            sim_active = sim_df[sim_df["Slot"] != "IR"]

            ev_delta = round(float(sim_active["WarRoom_Score"].sum()) - float(base_active["WarRoom_Score"].sum()), 2)
            this_delta = int(sim_active["Starts_ThisWk"].sum()) - int(base_active["Starts_ThisWk"].sum())
            next_delta = int(sim_active["Starts_NextWk"].sum()) - int(base_active["Starts_NextWk"].sum())
            off_delta = int(sim_active["NextWk_Off"].sum()) - int(base_active["NextWk_Off"].sum())

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Net WarRoom EV Gain", f"{ev_delta:+.2f} EV")
            m2.metric("This Wk Starts Delta", f"{this_delta:+d}")
            m3.metric("Next Wk Starts Delta", f"{next_delta:+d}")
            m4.metric("Next Wk Off-Nights Delta", f"{off_delta:+d}")

            if sim_adds:
                st.caption("Post-Swap Simulated Metrics for Added Players (Accounting for Your Roster's Heavy-Night Bottlenecks):")
                st.dataframe(sim_df[sim_df["Player"].isin(sim_adds)][["Player", "NHL", "Pos", "Starts_ThisWk", "Starts_NextWk", "NextWk_Off", "WarRoom_Score", "Alert"]], use_container_width=True, hide_index=True, column_config={"Intel": st.column_config.TextColumn("Intel", width="large")})


_ESPN_TEAM_FIX = {
    "MTL": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTR": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL",
    "TAMPA": "TBL", "TAM": "TBL",
    "SAN J": "SJS", "SANJO": "SJS", "SJ": "SJS",
    "NEW J": "NJD", "NEWJE": "NJD", "NJ": "NJD",
    "LOS A": "LAK", "LOSAN": "LAK", "LA": "LAK",
    "VEGAS": "VGK", "VEG": "VGK",
    "UTAH": "UTA", "WASHI": "WSH", "WAS": "WSH",
    "CALGA": "CGY", "CAL": "CGY", "COLUM": "CBJ", "CLS": "CBJ",
    "NASHV": "NSH", "NAS": "NSH", "WINNI": "WPG", "WIN": "WPG",
    "ST. L": "STL", "STLOU": "STL", "ISLAN": "NYI", "RANGE": "NYR",
}


def _norm_nhl_val(v):
    s = str(v or "").upper().strip()
    if s.startswith("MONT") or s in ("MON", "MTL", "MONTR", "MONTE"):
        return "MTL"
    return {
        "TAMPA": "TBL", "TAM": "TBL",
        "SAN J": "SJS", "SANJO": "SJS", "SJ": "SJS",
        "NEW J": "NJD", "NEWJE": "NJD", "NJ": "NJD",
        "LOS A": "LAK", "LOSAN": "LAK", "LA": "LAK",
        "VEGAS": "VGK", "VEG": "VGK",
        "UTAH": "UTA", "WASHI": "WSH", "WAS": "WSH",
    }.get(s, s)
def _safe_num(val, cast=float, default=0):
    try:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return default
        s = str(val).strip().replace("%", "")
        if s in ("", "-", "None", "nan", "NaN"):
            return default
        return cast(float(s))
    except Exception:
        return default

def _row_is_goalie(row):
    if "_is_goalie_row" in globals() and callable(globals()["_is_goalie_row"]):
        try:
            return bool(globals()["_is_goalie_row"](row))
        except Exception:
            pass
    pos = str(row.get("Pos") or row.get("Position") or row.get("Slot") or "").strip().upper()
    grp = str(row.get("Grp") or "").strip().upper()
    return pos in ("G", "GOALIE") or grp == "G"

def _classify_fa_role(row):
    if _row_is_goalie(row):
        sv = _safe_num(row.get("SV_Pct") or row.get("g_sv") or row.get("savePercentage"), float, 0.0)
        if sv > 1.5:
            sv = sv / 100.0
        gp = _safe_num(row.get("GP") or row.get("Games_Played") or row.get("g_gp"), int, 0)
        w = _safe_num(row.get("W") or row.get("g_w") or row.get("wins"), int, 0)
        l = _safe_num(row.get("L") or row.get("g_l") or row.get("losses"), int, 0)
        otl = _safe_num(row.get("OTL") or row.get("g_otl") or row.get("otLosses"), int, 0)
        dec = w + l + otl
        has_goalie_stats = (sv > 0.0) or (dec > 0)
        if has_goalie_stats:
            win_pct = w / max(1, dec)
            if gp >= 8 and ((sv >= 0.900 and win_pct >= 0.45) or sv >= 0.905):
                return "GOALIE UPGRADE"
            return "STREAM / VOLUME ONLY"
        next_starts = _safe_num(row.get("Starts_NextWk") or row.get("Exp_NextWk"), float, 0.0)
        wr_score = _safe_num(row.get("WarRoom_Score"), float, 0.0)
        if gp >= 8 and (next_starts >= 3 or wr_score >= 25.0):
            return "GOALIE UPGRADE"
        return "STREAM / VOLUME ONLY"
    return "DUAL-WEEK UPGRADE"

def _format_fa_intel(row, base_intel=""):
    base = str(base_intel or "").strip()
    if base in ("None", "nan", "NaN"):
        base = ""
    if _row_is_goalie(row):
        gp = _safe_num(row.get("GP") or row.get("Games_Played") or row.get("g_gp"), int, 0)
        w = _safe_num(row.get("W") or row.get("g_w") or row.get("wins"), int, 0)
        l = _safe_num(row.get("L") or row.get("g_l") or row.get("losses"), int, 0)
        otl = _safe_num(row.get("OTL") or row.get("g_otl") or row.get("otLosses"), int, 0)
        sv = _safe_num(row.get("SV_Pct") or row.get("g_sv") or row.get("savePercentage"), float, 0.0)
        if sv > 1.5:
            sv = sv / 100.0
        gaa = _safe_num(row.get("GAA") or row.get("g_gaa") or row.get("goalsAgainstAverage"), float, 0.0)
        dec = w + l + otl
        if dec > 0 or sv > 0.0 or gaa > 0.0:
            sv_str = f"{sv:.3f}".lstrip("0") if 0 < sv < 1 else f"{sv:.3f}"
            g_line = f"{w}-{l}-{otl} ({gp} GP) | {sv_str} SV% | {gaa:.2f} GAA"
            return f"{g_line} • {base}" if base and base != "-" else g_line
        return base if base else (f"{gp} GP" if gp > 0 else "-")
    return base if base else "-"
def render_war_room(cfg):
    import pandas as pd
    from engine import (
    fetch_nhl_intelligence_maps,
    fetch_starting_goalies_map,
        norm_team, pos_group, get_nhl_schedule_matrix,
        fetch_espn_league_meta, fetch_raw_player_fpts_map, fetch_espn_data,
        get_matchup_strategy_mode, simulate_roster_points, compute_daily_open_slots
    )

    with st.spinner("Running Live Game-Clock, Rolling 15d Goalie Share & 14-Day Simulator..."):
        games_by_date, active_days_this_week, todays_roster_locked, puck_drop_str, todays_team_locks, rem_dates_this_wk, dates_next_wk, today_str, weekday_idx = get_nhl_schedule_matrix()
        used_adds, max_adds, raw_slot_caps = fetch_espn_league_meta(cfg, active_days_this_week)
        fpts_map = fetch_raw_player_fpts_map(cfg)
        opp_mult_map, skater_deploy_map = fetch_nhl_intelligence_maps()
        goalie_start_map = fetch_starting_goalies_map()
        live_map = fetch_live_and_form_stats(cfg)
        team_gp_map = fetch_nhl_team_gp_map()
        clock_frac_map = fetch_live_nhl_clock_fractions(today_str)
        league, my_team, _ = fetch_espn_data(cfg)
        slot_caps = _sync_league_slot_caps(my_team.roster, raw_slot_caps)
        free_agents = fetch_wide_free_agents(league)

        # Fetch tomorrow's scoringPeriodId + 1 roster to detect post-lock drops before ESPN's 3 AM rollover
        _pending_dropped_names = set()
        try:
            import requests as _req_sp
            _sp_url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}"
            _sp_cookies = {"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}
            _cur_resp = _req_sp.get(_sp_url, params={"view": "mRoster"}, cookies=_sp_cookies, timeout=6).json()
            _cur_sp = _cur_resp.get("scoringPeriodId")
            if isinstance(_cur_sp, int):
                _nxt_resp = _req_sp.get(_sp_url, params={"view": "mRoster", "scoringPeriodId": _cur_sp + 1}, cookies=_sp_cookies, timeout=6).json()
                _nxt_names = set()
                for _tm in _nxt_resp.get("teams", []):
                    if _tm.get("id") == cfg["team_id"]:
                        for _e in _tm.get("roster", {}).get("entries", []):
                            _pl = _e.get("playerPoolEntry", {}).get("player", {})
                            if _pl.get("fullName"):
                                _nxt_names.add(_pl["fullName"].strip().lower())
                if _nxt_names:
                    for _p in my_team.roster:
                        if _p.name.strip().lower() not in _nxt_names:
                            _pending_dropped_names.add(_p.name)
        except Exception:
            pass

        news_targets = []
        for p in my_team.roster:
            slot = getattr(p, "lineupSlot", "FA")
            inj = norm_inj(getattr(p, "injuryStatus", "ACTIVE"), slot)
            if inj != "ACTIVE" or pos_group(getattr(p, "position", "")) == "G":
                news_targets.append((getattr(p, "playerId", None), p.name, inj))
        inj_fas = [
            p for p in free_agents
            if norm_inj(getattr(p, "injuryStatus", "ACTIVE")) in ["OUT", "IR", "DTD", "SUSP"]
        ]
        inj_fas.sort(key=lambda x: fpts_map.get(getattr(x, "playerId", None), {}).get("season_avg", 0.0), reverse=True)
        for p in inj_fas[:80]:
            news_targets.append((getattr(p, "playerId", None), p.name, norm_inj(getattr(p, "injuryStatus", "OUT"))))
        for p in [x for x in free_agents if pos_group(getattr(x, "position", "")) == "G"][:25]:
            news_targets.append((getattr(p, "playerId", None), p.name, norm_inj(getattr(p, "injuryStatus", "ACTIVE"))))
        news_map = fetch_targeted_player_news(cfg, tuple(news_targets))

    current_box = next((b for b in league.box_scores() if b.home_team.team_id == cfg["team_id"] or b.away_team.team_id == cfg["team_id"]), None)
    c1, c2, c3, c4, c5 = st.columns([1.0, 1.65, 1.05, 1.15, 1.65])
    c1.metric("Record", f"{my_team.wins}-{my_team.losses}-{my_team.ties}")

    my_score, opp_score, opp = 0.0, 0.0, None
    if current_box:
        is_home = current_box.home_team.team_id == cfg["team_id"]
        my_score = current_box.home_score if is_home else current_box.away_score
        opp = current_box.away_team if is_home else current_box.home_team
        opp_score = current_box.away_score if is_home else current_box.home_score
        c2.metric("Live Score", f"{my_score:.1f} vs {opp_score:.1f}", f"{my_score - opp_score:+.1f} vs {opp.team_name}")

    rem_adds = max(0, max_adds - used_adds)
    c3.metric("Matchup Adds", f"{used_adds} / {max_adds}", f"{rem_adds} remaining")

    all_teams = getattr(league, "teams", []) or []
    total_teams = len(all_teams) or 12
    overall_rank = getattr(my_team, "standing", "N/A")
    my_div_id = getattr(my_team, "division_id", None)
    my_div_name = str(getattr(my_team, "division_name", "") or "East").strip()
    div_peers = [t for t in all_teams if getattr(t, "division_id", None) == my_div_id]
    div_peers.sort(key=lambda t: (getattr(t, "standing", 99), -getattr(t, "points_for", 0.0)))
    div_rank = next((i + 1 for i, t in enumerate(div_peers) if t.team_id == cfg["team_id"]), None)
    div_sub = f"#{div_rank} {my_div_name} ({len(div_peers)} teams)" if div_rank else None
    c4.metric("Standing", f"#{overall_rank} / {total_teams}", div_sub)

    after_today = [d for d in rem_dates_this_wk if d != today_str]
    my_rem_today, my_starts_today = simulate_live_today_remaining(my_team.roster, fpts_map, live_map, todays_team_locks, news_map, team_gp_map, clock_frac_map)
    my_recs = [{"NHL": norm_team({"MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL"}.get(str(getattr(p, "proTeam", "") or "").upper().strip(), getattr(p, "proTeam", ""))), "Grp": pos_group(getattr(p, "position", "")), "Blended_FPTS": fpts_map.get(getattr(p, "playerId", None), {}).get("blended_avg", 0.0)} for p in my_team.roster if getattr(p, "lineupSlot", "FA") != "IR" and (norm_inj(getattr(p, "injuryStatus", "ACTIVE"), getattr(p, "lineupSlot", "FA")) not in ["OUT", "IR", "SUSP"] or news_map.get(getattr(p, "playerId", None), {}).get("est_days", 7) == 0)]
    my_fut_pts, _, _, my_fut_starts, _ = simulate_roster_points(my_recs, games_by_date, after_today, [], slot_caps, 1.0, 0.0, use_off_night_bonus=False)

    opp_rem_today, opp_starts_today, opp_fut_pts, opp_fut_starts = 0.0, 0, 0.0, 0
    if opp and hasattr(opp, "roster"):
        opp_rem_today, opp_starts_today = simulate_live_today_remaining(opp.roster, fpts_map, live_map, todays_team_locks, None, team_gp_map, clock_frac_map)
        opp_recs = [{"NHL": norm_team({"MONTE": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL", "MONTR": "MTL", "MON": "MTL", "MONTREAL": "MTL", "MONTREAL CANADIENS": "MTL"}.get(str(getattr(p, "proTeam", "") or "").upper().strip(), getattr(p, "proTeam", ""))), "Grp": pos_group(getattr(p, "position", "")), "Blended_FPTS": fpts_map.get(getattr(p, "playerId", None), {}).get("blended_avg", 0.0)} for p in opp.roster if getattr(p, "lineupSlot", "FA") != "IR" and norm_inj(getattr(p, "injuryStatus", "ACTIVE"), getattr(p, "lineupSlot", "FA")) not in ["OUT", "IR", "SUSP"]]
        opp_fut_pts, _, _, opp_fut_starts, _ = simulate_roster_points(opp_recs, games_by_date, after_today, [], slot_caps, 1.0, 0.0, use_off_night_bonus=False)

    proj_my = round(my_score + my_rem_today + my_fut_pts, 1)
    proj_opp = round(opp_score + opp_rem_today + opp_fut_pts, 1)
    proj_margin = round(proj_my - proj_opp, 1)
    c5.metric("Projected Final (Live+Form)", f"{proj_my} vs {proj_opp}", f"{proj_margin:+.1f} ({my_starts_today + my_fut_starts} vs {opp_starts_today + opp_fut_starts} rem starts)")

    mode_label, w_this, w_next, _, mode_desc = get_matchup_strategy_mode(proj_margin, weekday_idx, todays_roster_locked, adds_left=rem_adds)
    st.info(f"**Active Strategy Mode: {mode_label}** *(Weights: {int(w_this*100)}% This Wk / {int(w_next*100)}% Next Wk | Add/Drop Lock: {puck_drop_str})* — {mode_desc}")

    # --- Engine v2 Read-Only Shadow Card (Monte Carlo Win% + Dynamic Hurdle) ---
    try:
        from engine_v2 import build_engine_v2_shadow_summary
        _v2_shadow = build_engine_v2_shadow_summary(
            my_live_score=my_score,
            opp_live_score=opp_score,
            my_proj_final=proj_my,
            hours_left_in_week=_v2_hours_left_in_week(),
            opp_proj_final=proj_opp,
            my_rem_starts=(my_starts_today + my_fut_starts),
            opp_rem_starts=(opp_starts_today + opp_fut_starts),
            adds_remaining=rem_adds,
            reserved_adds=2,
            days_left_in_matchup=max(1, 7 - int(weekday_idx)),
        )
        with st.expander("🧠 Engine v2 Telemetry (Monte Carlo Win% — Live)", expanded=False):
            _sc1, _sc2, _sc3, _sc4 = st.columns(4)
            _sc1.metric("Win Prob (10k sims)", f"{_v2_shadow['win_prob_pct']}%")
            _sc2.metric("Sim Proj Margin", f"{_v2_shadow['proj_margin']:+.1f}")
            _sc3.metric("P10–P90 Range", _v2_shadow["p10_p90"])
            _v2_adds_rem = rem_adds if "rem_adds" in locals() else _v2_shadow.get("usable_adds", 0)
            _v2_eff_res = _v2_shadow.get("eff_res", 0)
            _v2_usable_disp = _v2_canonical_usable_adds(_v2_adds_rem, _v2_eff_res, _v2_shadow.get("usable_adds"))
            _sc4.metric("Baseline Add Hurdle", f"+{_v2_shadow['dynamic_hurdle_pct']}% Win%", f"{_v2_usable_disp} usable adds")
            try:
                _v2_adj_map = v2_compute_adjusted_ev_map(roster_df if "roster_df" in locals() else None, fa_df if "fa_df" in locals() else None)
                if _v2_adj_map:
                    _v2_top = sorted(_v2_adj_map.items(), key=lambda x: -x[1])[:4]
                    st.caption("Stage 1 EB/Adj EV Top: " + ", ".join(f"{n} ({v:.2f})" for n, v in _v2_top))
            except Exception:
                pass
    except Exception as _v2_exc:
        st.caption(f"Engine v2 shadow unavailable: {_v2_exc}")

    if weekday_idx == 6:
        if rem_adds > 0:
            if "WEEK-AHEAD QUEUE" not in str(locals()):
                st.info(f"⏳ **SUNDAY PRE-LOAD DEADLINE ({rem_adds} Leftover Adds Expire at {puck_drop_str}):** Burn remaining current-week adds on Monday/next-week streamers **before** Sunday's first puck drop so they don't count against next week's limit.")

    if st.button("🔄 Force Refresh Live Data"):
        st.cache_data.clear()
        st.cache_data.clear()
        st.rerun()

    open_slots = compute_daily_open_slots(my_team.roster, games_by_date, [today_str] + after_today + dates_next_wk, slot_caps)
    roster_df = pd.DataFrame(evaluate_players(my_team.roster, games_by_date, rem_dates_this_wk, dates_next_wk, open_slots, today_str, todays_team_locks, w_this, w_next, True, fpts_map, live_map, news_map, team_gp_map))
    if "NHL" in roster_df.columns: roster_df["NHL"] = roster_df["NHL"].map(_norm_nhl_val)
    _pre_audit_roster_df = roster_df.copy()
    roster_df, bench_alerts = audit_roster_bottlenecks_and_bench(roster_df, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
    fa_df = pd.DataFrame(evaluate_players(free_agents, games_by_date, rem_dates_this_wk, dates_next_wk, open_slots, today_str, todays_team_locks, w_this, w_next, False, fpts_map, live_map, news_map, team_gp_map))

    roster_goalies = roster_df[(roster_df["Grp"] == "G") & (roster_df["Slot"] != "IR")].sort_values(by="WarRoom_Score", ascending=True)
    weakest_g_score = float(roster_goalies.iloc[0]["WarRoom_Score"]) if not roster_goalies.empty else 0.0
    weakest_g_name = str(roster_goalies.iloc[0]["Player"]) if not roster_goalies.empty else "Goalie"

    eligible_fa = fa_df[((fa_df["Status"] == "ACTIVE") | ((fa_df["Status"].isin(["OUT", "IR", "DTD"])) & (fa_df["Avg_FPTS"] >= 3.6))) & (fa_df["GP"] >= 5)].copy()
    is_goalie_upgrade = (eligible_fa["Grp"] == "G") & (eligible_fa["WarRoom_Score"] > weakest_g_score)
    eligible_fa = eligible_fa[(eligible_fa["Grp"] != "G") | is_goalie_upgrade].copy()
    eligible_fa.loc[is_goalie_upgrade, "Role"] = "🥅 GOALIE UPGRADE"
    eligible_fa.loc[is_goalie_upgrade, ["Intel", "Alert", "Regressed_FPTS", "Streak_Signal"]] = eligible_fa.loc[is_goalie_upgrade].apply(lambda r: f"+{round(r['WarRoom_Score'] - weakest_g_score, 1)} EV vs {weakest_g_name}", axis=1)
    eligible_fa["Near_Return"] = (eligible_fa["Status"] != "ACTIVE") & (eligible_fa["Est_Days_Out"] <= 7)
    actionable_fa = eligible_fa.sort_values(by=["Near_Return", "WarRoom_Score"], ascending=[False, False])

    open_ir = max(0, slot_caps["IR"] - len(roster_df[roster_df["Slot"] == "IR"]))
    ir_candidates = roster_df[(roster_df["Slot"] != "IR") & (roster_df["Status"].isin(["OUT", "IR"])) & (roster_df["Est_Days_Out"] >= 7)].sort_values(by="Est_Days_Out", ascending=False)
    if open_ir > 0 and not ir_candidates.empty:
        top_ir = ir_candidates.iloc[0]
        st.warning(f"🏥 **IR Triage Recommendation ({open_ir} Open IR Slot):** Move **{top_ir['Player']}** ({top_ir['News_Timeline']}) to IR to free an active bench/roster spot.")

    drop_pool = roster_df[(roster_df["Slot"] != "IR") & (~roster_df["Core_Hold"])]
    if weekday_idx == 6 and not todays_roster_locked and proj_margin < 35.0:
        non_sunday_drops = drop_pool[(drop_pool["Today"] != "🏒 YES") | (drop_pool["Status"] != "ACTIVE")]
        if not non_sunday_drops.empty:
            drop_pool = non_sunday_drops
    drop_pool = drop_pool.copy()

    @st.cache_data(ttl=21600, show_spinner=False)
    def _fetch_club_deployment_v2(teams_tuple):
        import urllib.request, json, unicodedata
        def _norm(n):
            n = unicodedata.normalize("NFKD", str(n or "")).encode("ascii", "ignore").decode("ascii")
            return "".join(ch for ch in n.lower() if ch.isalnum())
        dep = {}
        for tm in teams_tuple:
            tm_u = str(tm or "").strip().upper()
            if not tm_u:
                continue
            try:
                url = f"https://api-web.nhle.com/v1/club-stats/{tm_u}/20262027/2"
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                for s in data.get("skaters", []):
                    fn = s.get("firstName", {}).get("default", "")
                    ln = s.get("lastName", {}).get("default", "")
                    k = _norm(f"{fn} {ln}")
                    gp = max(1, int(s.get("gamesPlayed") or 1))
                    toi_m = float(s.get("avgTimeOnIcePerGame") or 0.0) / 60.0
                    ppg = int(s.get("powerPlayGoals") or 0)
                    sog_pg = float(s.get("shots") or 0.0) / gp
                    if k:
                        dep[k] = {"toi_m": toi_m, "ppg": ppg, "sog_pg": sog_pg, "is_g": False}
                for g in data.get("goalies", []):
                    fn = g.get("firstName", {}).get("default", "")
                    ln = g.get("lastName", {}).get("default", "")
                    k = _norm(f"{fn} {ln}")
                    g_gp = int(g.get("gamesPlayed") or 0)
                    g_gs = int(g.get("gamesStarted") or 0)
                    g_w = int(g.get("wins") or 0)
                    g_l = int(g.get("losses") or 0)
                    g_otl = int(g.get("overtimeLosses") or 0)
                    g_sv = float(g.get("savePercentage") or 0.0)
                    g_gaa = float(g.get("goalsAgainstAverage") or 0.0)
                    if k:
                        dep[k] = {
                            "toi_m": 0.0,
                            "ppg": 0,
                            "sog_pg": 0.0,
                            "is_g": True,
                            "g_gp": g_gp,
                            "g_gs": g_gs,
                            "g_w": g_w,
                            "g_l": g_l,
                            "g_otl": g_otl,
                            "g_sv": g_sv,
                            "g_gaa": g_gaa,
                        }
            except Exception:
                continue
        return dep

    import unicodedata as _ud
    def _norm_p(n):
        n = _ud.normalize("NFKD", str(n or "")).encode("ascii", "ignore").decode("ascii")
        return "".join(ch for ch in n.lower() if ch.isalnum())

    _teams_tup = tuple(sorted(set(drop_pool["NHL"].dropna().astype(str).str.upper().tolist())))
    _dep_map = _fetch_club_deployment_v2(_teams_tup)

    def _deployment_bonus(row):
        k = _norm_p(row.get("Player", ""))
        info = _dep_map.get(k)
        if not info:
            return 0.0
        pos_u = str(row.get("Pos", "")).strip().upper()
        is_d = pos_u in ("D", "DEFENSE", "DEFENSEMAN")
        toi_m = float(info.get("toi_m", 0.0) or 0.0)
        ppg = int(info.get("ppg", 0) or 0)
        sog_pg = float(info.get("sog_pg", 0.0) or 0.0)
        toi_b = max(0.0, (toi_m - (19.5 if is_d else 15.5)) * (0.22 if is_d else 0.25))
        pp_b = 0.85 if ppg >= 2 else (0.45 if ppg >= 1 else 0.0)
        sog_b = 0.25 if sog_pg >= 2.2 else 0.0
        return round(toi_b + pp_b + sog_b, 3)

    drop_pool["_Deploy_Bonus"] = drop_pool.apply(_deployment_bonus, axis=1)
    drop_pool["_Drop_Order"] = (
        drop_pool["WarRoom_Score"].astype(float)
        + 0.65 * drop_pool["Avg_FPTS"].fillna(0.0).astype(float)
        + drop_pool["_Deploy_Bonus"]
    )
    drop_pool["_Is_Inj"] = drop_pool["Status"].astype(str).str.upper().isin(["OUT", "IR", "LTIR", "SUSP"])
    drop_pool = drop_pool.sort_values(by=["_Is_Inj", "_Drop_Order"], ascending=[False, True])

    if weekday_idx == 6 and not todays_roster_locked:
        min_reserve, min_gain_req = 0, 0.3
    elif weekday_idx <= 2 or (weekday_idx == 6 and todays_roster_locked):
        min_reserve, min_gain_req = 2, 2.5
    elif weekday_idx <= 4:
        min_reserve, min_gain_req = 1, (0.8 if proj_margin < 0 else 1.5)
    else:
        min_reserve = 0 if proj_margin < 35.0 else 1
        min_gain_req = 0.5

    # IR-fill (0-for-1) evaluation: surface best free-agent add when an IR slot is open
    _ir_fill_cand = None
    # Also detect empty active/bench slots created when a player is already sitting in IR
    _ir_cnt = int((roster_df["Slot"].astype(str).str.upper() == "IR").sum()) if "Slot" in roster_df.columns else 0
    _max_active_bench = int(slot_caps.get("TOTAL_ACTIVE_BENCH", 0)) if isinstance(slot_caps, dict) else 0
    _non_ir_cnt = len(roster_df) - _ir_cnt
    _empty_bench_slots = max(0, _max_active_bench - _non_ir_cnt) if _max_active_bench > 0 else _ir_cnt
    if rem_adds > 0 and (open_ir > 0 or _empty_bench_slots > 0) and not actionable_fa.empty:
        _ir_fa_pool = actionable_fa.copy()
        _ir_g_cnt = int(
            roster_df.apply(
                lambda r: any(
                    c in r and str(r[c]).strip().upper() in ("G", "GOALIE")
                    for c in ("Grp", "Pos", "Position")
                ),
                axis=1,
            ).sum()
        )
        _ir_max_g_cap = 4
        if isinstance(slot_caps, dict):
            for _k in ("MAX_G", "G_CAP", "G_MAX"):
                if slot_caps.get(_k):
                    _ir_max_g_cap = int(slot_caps[_k])
                    break
        if _ir_g_cnt >= _ir_max_g_cap:
            _ir_fa_pool = _ir_fa_pool[
                ~_ir_fa_pool.apply(
                    lambda r: any(
                        c in r and str(r[c]).strip().upper() in ("G", "GOALIE")
                        for c in ("Grp", "Pos", "Position")
                    ),
                    axis=1,
                )
            ]
        if not _ir_fa_pool.empty and "WarRoom_Score" in _ir_fa_pool.columns:
            _ir_fill_cand = _ir_fa_pool.sort_values(by="WarRoom_Score", ascending=False).iloc[0]
            st.info(
                f"🩺 **IR-Fill Opportunity ({_empty_bench_slots} Empty Bench / {open_ir} Open IR | {rem_adds} Adds Left):** "
                f"Consider 0-for-1 add **{_ir_fill_cand['Player']}** "
                f"({_ir_fill_cand.get('Pos', '')}, {_ir_fill_cand.get('NHL', '')} | "
                f"{float(_ir_fill_cand.get('WarRoom_Score', 0.0)):.2f} EV) — drops are free, so you can drop anytime when your IR player returns."
            )

    if rem_adds > 0 and not drop_pool.empty and not actionable_fa.empty:
        def _is_goalie_row(r):
            for c in ("Grp", "Pos", "Position"):
                if c in r and str(r[c]).strip().upper() in ("G", "GOALIE"):
                    return True
            return False


        def _is_valid_waiver_swap(d_row, a_row):
                    d_status = str(d_row.get("Status", "")).strip().upper()
                    d_avg = float(d_row.get("Avg_FPTS") or 0.0)
                    a_avg = float(a_row.get("Avg_FPTS") or 0.0)
                    a_form = float(a_row.get("Form_FPTS") or a_avg)
                    # Free F<->D<->UTIL flexibility: let WarRoom_Score (schedule variance, opponent matchups,
                    # hot/cold form, and daily slot capacity) drive any skater swap, while protecting healthy
                    # 3.0+ Avg_FPTS regulars from being dropped for inferior waiver production.
                    if not _is_goalie_row(d_row) and not _is_goalie_row(a_row):
                        _net_ev = float(a_row.get("WarRoom_Score") or 0.0) - float(d_row.get("WarRoom_Score") or 0.0)
                        _is_core_dep = d_avg >= 3.0 and float(d_row.get("_Deploy_Bonus") or 0.0) >= 0.75 and d_status not in ("OUT", "IR", "LTIR", "SUSP")
                        if _is_core_dep and _net_ev < 4.5:
                            return False
                        if not _is_core_dep and d_status not in ("OUT", "IR", "LTIR", "SUSP") and _net_ev < 3.5:
                            return False
                        _a_gp = int(a_row.get("GP") or a_row.get("Games_Played") or 10)
                        if _a_gp < 5 or (_a_gp < 10 and (a_form < 3.5 or a_avg < 3.0)):
                            return False
                        if _is_core_dep:
                            if a_form <= d_avg or a_avg < (d_avg - 0.35):
                                return False
                    if _is_goalie_row(a_row):
                        # Only drop a rostered goalie if they are STREAM / FLEX or injured/dead weight
                        if _is_goalie_row(d_row):
                            d_role = str(d_row.get("Role") or "").strip().upper()
                            d_dw = bool(d_row.get("Dead_Weight"))
                            if "CORE" in d_role and not d_dw and d_status not in ("OUT", "IR", "LTIR", "SUSP"):
                                return False
                        def _fnum(v, d=0.0):
                            try:
                                return float(v) if v is not None and str(v).strip() != "" else d
                            except Exception:
                                return d
                        a_gp = int(_fnum(a_row.get("GP") or a_row.get("Games_Played") or a_row.get("g_gp"), 0))
                        a_sv = _fnum(a_row.get("SV_Pct") or a_row.get("g_sv"), 0.0)
                        if a_sv > 1.5:
                            a_sv = a_sv / 100.0
                        a_w = int(_fnum(a_row.get("W") or a_row.get("g_w"), 0))
                        a_l = int(_fnum(a_row.get("L") or a_row.get("g_l"), 0))
                        a_otl = int(_fnum(a_row.get("OTL") or a_row.get("g_otl"), 0))
                        a_dec = a_w + a_l + a_otl
                        a_win_pct = a_w / max(1, a_dec)
                        d_score_cmp = _fnum(d_row.get("WarRoom_Score"), 0.0)
                        a_score_cmp = _fnum(a_row.get("WarRoom_Score"), 0.0)
                        d_form = _fnum(d_row.get("Form_FPTS") or d_row.get("Avg_FPTS"), 0.0)
                        _net_ev = a_score_cmp - d_score_cmp
                        has_g_stats = (a_sv > 0.0)
                        if has_g_stats:
                            d_sv = _fnum(d_row.get("SV_Pct") or d_row.get("g_sv"), 0.0)
                            if d_sv > 1.5:
                                d_sv = d_sv / 100.0
                            quality_ok = (
                                (a_sv >= 0.890 and a_form >= 6.5 and (d_sv <= 0.0 or a_sv >= (d_sv - 0.005)) and a_form >= (d_form - 0.5))
                                or (a_sv >= 0.900 and a_win_pct >= 0.45)
                            )
                        else:
                            quality_ok = (a_avg >= 6.5 and a_form >= 6.0) and (a_form >= (d_form - 0.5) or a_avg >= (d_avg + 0.5))
                        min_g_ev = 4.5 if (d_avg >= 7.5 and d_status not in ("OUT", "IR", "LTIR", "SUSP")) else 3.5
                        if a_gp < 8 or not quality_ok or _net_ev < min_g_ev:
                            return False
                        # 14-day playable-starts check (2 active goalie slots/night) to block heavy-slate collisions
                        try:
                            _rdf = locals().get("roster_df") if isinstance(locals().get("roster_df"), pd.DataFrame) else globals().get("roster_df")
                            if isinstance(_rdf, pd.DataFrame) and not _rdf.empty:
                                def _g_14d_starts(row):
                                    s_tw = max(0.0, _fnum(row.get("Starts_ThisWk") or row.get("Exp_ThisWk"), 0.0))
                                    s_nw = max(0.0, _fnum(row.get("Starts_NextWk") or row.get("Exp_NextWk"), 0.0))
                                    return s_tw + s_nw
                                _d_name = str(d_row.get("Player") or "").strip()
                                _active_g = [r for _, r in _rdf.iterrows() if _is_goalie_row(r) and str(r.get("Slot") or "").strip() != "IR"]
                                _base_daily = [0.0] * 14
                                _sim_daily = [0.0] * 14
                                for _gr in _active_g:
                                    _gn = str(_gr.get("Player") or "").strip()
                                    _st14 = _g_14d_starts(_gr)
                                    _rate = min(1.0, _st14 / 14.0)
                                    for _d in range(14):
                                        _base_daily[_d] += _rate
                                        if _gn != _d_name:
                                            _sim_daily[_d] += _rate
                                _a_st14 = _g_14d_starts(a_row)
                                _a_rate = min(1.0, _a_st14 / 14.0)
                                for _d in range(14):
                                    _sim_daily[_d] += _a_rate
                                _base_playable = sum(min(2.0, x) for x in _base_daily)
                                _sim_playable = sum(min(2.0, x) for x in _sim_daily)
                                if _sim_playable < (_base_playable - 0.15):
                                    return False
                        except Exception:
                            pass
                    return True

        _cur_g_cnt = sum(1 for _, r in roster_df.iterrows() if _is_goalie_row(r) and str(r.get("Slot", "")).strip() != "IR")
        _max_g_cap = int(slot_caps.get("Max_G", 4)) if isinstance(slot_caps, dict) else 4

        top_drop = None
        top_add = None
        for _, _d_cand in drop_pool.iterrows():
            _d_is_g = _is_goalie_row(_d_cand)
            _cand_pool = actionable_fa
            if _d_is_g:
                _cand_pool = _cand_pool[[_is_goalie_row(r) and _is_valid_waiver_swap(_d_cand, r) for _, r in _cand_pool.iterrows()]]
            else:
                if _cur_g_cnt >= _max_g_cap:
                    _cand_pool = _cand_pool[[not _is_goalie_row(r) for _, r in _cand_pool.iterrows()]]
                _cand_pool = _cand_pool[[_is_valid_waiver_swap(_d_cand, r) for _, r in _cand_pool.iterrows()]]
            if not _cand_pool.empty:
                top_drop = _d_cand
                top_add = _cand_pool.iloc[0]
                break

        if top_drop is None or top_add is None:
            if _ip is not None:
                try:
                    for _adv in _ip.build_ir_and_injury_advisories(roster_df, ir_cap=1):
                        st.warning(_adv)
                except Exception:
                    pass
            st.info(f"🛡️ **Roster Hold ({rem_adds} Adds Left):** No waiver free agent clears your quality & 4-goalie cap guardrails right now; conserving bullets for next-week preload rather than wasting late-week adds.")
        else:
            net_gain = round(float(top_add["WarRoom_Score"]) - float(top_drop["WarRoom_Score"]), 1)
            is_urgent = bool(top_drop["Dead_Weight"]) or (net_gain >= 6.0)
            if weekday_idx == 6 and not todays_roster_locked and rem_adds >= 2:
                pairs = []
                _sims_evaluated = 0
                _sim_g_cnt = _cur_g_cnt
                _used_fa = set()
                for i in range(min(rem_adds, len(drop_pool))):
                    d_r = drop_pool.iloc[i]
                    _d_is_g = _is_goalie_row(d_r)
                    _cand_fa = actionable_fa[~actionable_fa["Player"].isin(_used_fa)]
                    if _sim_g_cnt >= _max_g_cap and not _d_is_g:
                        _cand_fa = _cand_fa[[not _is_goalie_row(r) for _, r in _cand_fa.iterrows()]]
                    _cand_fa = _cand_fa[[_is_valid_waiver_swap(d_r, r) for _, r in _cand_fa.iterrows()]]
                    if _cand_fa.empty:
                        continue
                    a_r = _cand_fa.iloc[0]
                    _a_is_g = _is_goalie_row(a_r)
                    _base_act = roster_df[roster_df["Slot"] != "IR"]
                    _pre_base_ev = float(_base_act["WarRoom_Score"].sum())
                    _d_score = float(d_r.get("WarRoom_Score", 0.0) or 0.0)
                    _best_by_drop = {}
                    for _, a_r in _cand_fa.iterrows():
                        _sims_evaluated += 1
                        _a_is_g = _is_goalie_row(a_r)
                        _sim_df = roster_df[roster_df["Player"].astype(str) != str(d_r["Player"])].copy()
                        _add_row = pd.DataFrame([a_r.to_dict()])
                        _add_row["Slot"] = "Bench"
                        _add_row["Core_Hold"] = False
                        _sim_df = pd.concat([_sim_df, _add_row], ignore_index=True)
                        _sim_df, _ = audit_roster_bottlenecks_and_bench(_sim_df, games_by_date, rem_dates_this_wk, dates_next_w, slot_caps, today_str, w_this, w_next)
                        _pre_sim_act = _sim_df[_sim_df["Slot"] != "IR"]
                        _sim_ev = round(float(_pre_sim_act["WarRoom_Score"].sum()) - _pre_base_ev, 2)
                        _a_next = float(a_r.get("Starts_NextWk", 0) or 0)
                        _d_next = float(d_r.get("Starts_NextWk", 0) or 0)
                        _is_smart_preload = (_sim_ev > 0.0) or (_sim_ev >= -0.5 and _a_next > _d_next)
                        if _is_smart_preload and str(a_r["Player"]) not in _used_fa:
                            _cur_best = _best_by_drop.get(i)
                            if _cur_best is None or _sim_ev > _cur_best[0]:
                                _best_by_drop[i] = (_sim_ev, a_r, _a_is_g)
                    if i in _best_by_drop:
                        _sim_ev, a_r, _a_is_g = _best_by_drop[i]
                        _used_fa.add(a_r["Player"])
                        _sim_g_cnt = _sim_g_cnt - (1 if _d_is_g else 0) + (1 if _a_is_g else 0)
                        pairs.append(f"#{i+1} Drop **{d_r['Player']}** ({d_r['WarRoom_Score']} EV) -> Add **{a_r['Player']}** ({a_r['NHL']}, {a_r['WarRoom_Score']} EV, **{_sim_ev:+.2f} Sim EV**)")
                if pairs:
                    st.success(f"🚀 **Sunday Pre-Load Queue ({rem_adds} Expiring Adds Before {puck_drop_str}):** " + " | ".join(pairs))
                st.caption(f"🔍 Pool Audit: {len(actionable_fa)} actionable free agents pulled across C/LW/RW/D/G | {_sims_evaluated} full-roster bottleneck simulations evaluated.")
            elif rem_adds <= min_reserve and not is_urgent:
                st.info(f"🛡️ **Weekly Add Pacing Hold ({rem_adds}/{max_adds} Adds Kept in Reserve for Weekend Variance):** Holding remaining add(s) until Thu–Sun unless an emergency injury or `+6.0 EV` breakout emerges. *(Best monitored target: **{top_add['Player']}** at +{net_gain} EV)*")
            else:
                _base_df = _pre_audit_roster_df.copy() if '_pre_audit_roster_df' in locals() else roster_df.copy()
                _base_audited, _ = audit_roster_bottlenecks_and_bench(_base_df, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
                _base_act = _base_audited[_base_audited["Slot"] != "IR"]
                _base_ev_sum = float(_base_act["WarRoom_Score"].sum())
                _best_valid = None
                _best_fallback = None
                _best_skater_fb = None
                _best_goalie_fb = None
                _cand_pairs = []
                if _pending_dropped_names:
                    drop_pool = drop_pool[~drop_pool["Player"].isin(_pending_dropped_names)].copy()
                    st.caption(f"⏳ Post-lock pending drop detected on tomorrow's ESPN roster (excluded from recommendations): {', '.join(sorted(_pending_dropped_names))}")
                for _, _d_row in drop_pool.iterrows():
                    _d_is_g = _is_goalie_row(_d_row)
                    _d_score = float(_d_row["WarRoom_Score"])
                    _fa_sub = actionable_fa
                    if _cur_g_cnt >= _max_g_cap and not _d_is_g:
                        _fa_sub = _fa_sub[[not _is_goalie_row(r) for _, r in _fa_sub.iterrows()]]
                    _fa_sub = _fa_sub[[_is_valid_waiver_swap(_d_row, r) for _, r in _fa_sub.iterrows()]]
                    for _, _a_row in _fa_sub.iterrows():
                        _raw_g = round(float(_a_row["WarRoom_Score"]) - _d_score, 1)
                        _a_off = float(_a_row.get("NextWk_Off", 0) or 0)
                        _d_off = float(_d_row.get("NextWk_Off", 0) or 0)
                        if _raw_g >= -1.0 or _a_off > _d_off or (_d_row['Player'] == top_drop['Player'] and _a_row['Player'] == top_add['Player']):
                            _cand_pairs.append((_raw_g, _d_row, _a_row))
                _cand_pairs.sort(key=lambda x: x[0], reverse=True)
                _cand_pairs = _cand_pairs[:120]
                if len(rem_dates_this_wk) <= 2 and rem_adds > 0:
                    _add_cost = 0.0
                elif rem_adds >= 5:
                    _add_cost = 1.0
                elif rem_adds >= 3:
                    _add_cost = 2.0
                else:
                    _add_cost = 3.5
                for _raw_g, _d_row, _a_row in _cand_pairs:
                    _sim_df = _base_df[_base_df["Player"] != _d_row["Player"]].copy()
                    _add_df = pd.DataFrame([_a_row]).copy()
                    _add_df["Slot"] = "Bench"
                    _add_df["Core_Hold"] = False
                    if "Grp" in _add_df.columns and "Pos" in _add_df.columns:
                        _add_df["Grp"] = _add_df["Pos"].apply(lambda x: "G" if str(x).strip() in ("G", "Goalie") else ("D" if "D" in str(x).upper() else "F"))
                    _sim_df = pd.concat([_sim_df, _add_df], ignore_index=True)
                    _sim_df, _ = audit_roster_bottlenecks_and_bench(_sim_df, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
                    _sim_act = _sim_df[_sim_df["Slot"] != "IR"]
                    _ev_d = round(float(_sim_act["WarRoom_Score"].sum()) - _base_ev_sum, 2)
                    if _best_fallback is None or _ev_d > _best_fallback[0]:
                        _best_fallback = (_ev_d, _raw_g, _d_row, _a_row)
                    if _is_goalie_row(_a_row) or _is_goalie_row(_d_row):
                        if _best_goalie_fb is None or _ev_d > _best_goalie_fb[0]:
                            _best_goalie_fb = (_ev_d, _raw_g, _d_row, _a_row)
                    else:
                        if _best_skater_fb is None or _ev_d > _best_skater_fb[0]:
                            _best_skater_fb = (_ev_d, _raw_g, _d_row, _a_row)
                    if _ev_d > _add_cost:
                        if _best_valid is None or _ev_d > _best_valid[0]:
                            _best_valid = (_ev_d, _raw_g, _d_row, _a_row)
                if _best_valid is not None:
                    _sim_ev_delta, _best_raw, _win_drop, _win_add = _best_valid
                    drop_reason = _win_drop["Intel"] if _win_drop.get("Intel", "-") != "-" else (_win_drop["Alert"] if _win_drop.get("Alert", "-") != "-" else _win_drop["Role"])
                    _d_g_tag = ""
                    if _is_goalie_row(_win_drop) and any(k in _win_drop for k in ("g_sv", "SV_Pct", "g_w", "W")):
                        _dw = int(_win_drop.get("g_w") if _win_drop.get("g_w") is not None else (_win_drop.get("W") or 0))
                        _dl = int(_win_drop.get("g_l") if _win_drop.get("g_l") is not None else (_win_drop.get("L") or 0))
                        _do = int(_win_drop.get("g_otl") if _win_drop.get("g_otl") is not None else (_win_drop.get("OTL") or 0))
                        _dsv = float(_win_drop.get("g_sv") if _win_drop.get("g_sv") is not None else (_win_drop.get("SV_Pct") or 0.0))
                        _d_g_tag = f" | {_dw}-{_dl}-{_do}, {_dsv:.3f} SV%"
                    _a_g_tag = ""
                    if _is_goalie_row(_win_add) and any(k in _win_add for k in ("g_sv", "SV_Pct", "g_w", "W")):
                        _aw = int(_win_add.get("g_w") if _win_add.get("g_w") is not None else (_win_add.get("W") or 0))
                        _al = int(_win_add.get("g_l") if _win_add.get("g_l") is not None else (_win_add.get("L") or 0))
                        _ao = int(_win_add.get("g_otl") if _win_add.get("g_otl") is not None else (_win_add.get("OTL") or 0))
                        _asv = float(_win_add.get("g_sv") if _win_add.get("g_sv") is not None else (_win_add.get("SV_Pct") or 0.0))
                        _a_g_tag = f" | {_aw}-{_al}-{_ao}, {_asv:.3f} SV%"
                    # --- ENGINE_V2_LIVE_VERDICT (Engine v2 Controls Final Banner) ---
                    try:
                        from engine_v2 import (
                            evaluate_move_win_prob_delta,
                            dynamic_add_cost_and_verdict,
                            empirical_bayes_rate,
                            project_player_adjusted_ev,
                        )
                        _v2_base = dict(
                            my_live_score=float(my_score),
                            opp_live_score=float(opp_score),
                            my_rem_ev=max(0.0, float(proj_my) - float(my_score)),
                            opp_rem_ev=max(0.0, float(proj_opp) - float(opp_score)),
                            my_rem_starts=float(my_starts_today + my_fut_starts),
                            opp_rem_starts=float(opp_starts_today + opp_fut_starts),
                        )
                        # Stage 2: Joint bipartite starts delta (roster - drop + add)
                        _v2_starts_delta, _v2_base_lost, _v2_cand_lost = v2_evaluate_move_starts_delta(
                            roster_df=roster_df if "roster_df" in locals() else None,
                            drop_name=_win_drop.get("Player", ""),
                            add_row=_win_add,
                            games_by_date=games_by_date,
                            dates=rem_dates_this_wk if "rem_dates_this_wk" in locals() else [],
                            slot_caps=slot_caps,
                            today_str=today_str,
                        )
                        _v2_move = evaluate_move_win_prob_delta(_v2_base, my_ev_delta=float(_sim_ev_delta), my_starts_delta=float(_v2_starts_delta))
                        _v2_eff_reserve = v2_effective_reserve(_v2_move["base_win_pct"], weekday_idx, rem_adds)
                        _v2_is_dead_drop = any(k in str(drop_reason).upper() for k in ("IR", "OUT", "SUSP", "DEAD"))
                        _v2_verdict = dynamic_add_cost_and_verdict(
                            base_win_pct=_v2_move["base_win_pct"],
                            after_win_pct=_v2_move["after_win_pct"],
                            adds_remaining=int(rem_adds),
                            hours_left_in_week=_v2_hours_left_in_week(),
                            reserved_adds=int(_v2_eff_reserve),
                            days_left_in_matchup=max(1, 7 - int(weekday_idx)),
                            is_dead_weight_drop=_v2_is_dead_drop,
                            carryover_ev=float(_sim_ev_delta),
                        )
                        v2_log_verdict_audit({
                            "verdict": _v2_verdict.get("verdict"),
                            "reason": _v2_verdict.get("reason"),
                            "drop": _win_drop.get("Player"),
                            "add": _win_add.get("Player"),
                            "sim_ev_delta": float(_sim_ev_delta),
                            "starts_delta": float(_v2_starts_delta),
                            "base_win_pct": _v2_move["base_win_pct"],
                            "after_win_pct": _v2_move["after_win_pct"],
                            "hurdle_pct": _v2_verdict.get("required_hurdle_pct"),
                            "eff_reserve": int(_v2_eff_reserve),
                            "weekday_idx": int(weekday_idx),
                        })
                        if _v2_verdict.get("verdict") == "EXECUTE_ADD":
                            st.success(
                                f"⚡ **Engine v2 Approved Add/Drop ({rem_adds} Adds Left | {_v2_eff_reserve} EffRes):** "
                                f"Drop **{_win_drop['Player']}** ({drop_reason}{_d_g_tag} | {_win_drop['WarRoom_Score']} EV) → "
                                f"Add **{_win_add['Player']}** ({_win_add['Pos']}, {_win_add['NHL']}{_a_g_tag} | "
                                f"{_win_add['WarRoom_Score']} EV, **+{_sim_ev_delta:.2f} Sim EV** ({_v2_starts_delta:+.1f} ΔStarts) | "
                                f"Win%: {_v2_move['base_win_pct']}% → {_v2_move['after_win_pct']}% "
                                + (f"[CLINCHED_CARRYOVER_EDGE | **+{_sim_ev_delta:.2f} Sim EV** carryover]" if _v2_verdict.get("reason") == "CLINCHED_CARRYOVER_EDGE" else f"[**{_v2_move['delta_win_pct']:+.2f}%** vs +{_v2_verdict['required_hurdle_pct']}% hurdle]")
                            )
                        else:
                            st.info(
                                f"🧠 **Engine v2 Hold ({rem_adds} Adds Left | {_v2_eff_reserve} EffRes):** "
                                f"Suppressed **{_win_drop['Player']} → {_win_add['Player']}** (+{_sim_ev_delta:.2f} Sim EV, {_v2_starts_delta:+.1f} ΔStarts) — "
                                f"**{_v2_verdict.get('reason')}** "
                                f"(Win%: {_v2_move['base_win_pct']}% → {_v2_move['after_win_pct']}% | "
                                f"**{_v2_move['delta_win_pct']:+.2f}%** vs **+{_v2_verdict['required_hurdle_pct']}%** hurdle | "
                                f"{_v2_verdict['usable_adds']} usable adds)."
                            )
                    except Exception as _v2_exc:
                        st.success(f"⚡ **Recommended Add/Drop ({rem_adds} Adds Left | {min_reserve} Reserved):** Drop **{_win_drop['Player']}** ({drop_reason}{_d_g_tag} | {_win_drop['WarRoom_Score']} EV) → Add **{_win_add['Player']}** ({_win_add['Pos']}, {_win_add['NHL']}{_a_g_tag} | {_win_add['WarRoom_Score']} EV, **+{_sim_ev_delta:.2f} Sim EV**)")
                        st.caption(f"Engine v2 live fallback: {_v2_exc}")
                else:
                    _sim_ev_delta, _best_raw, _fb_drop, _fb_add = _best_fallback if _best_fallback is not None else (net_gain, net_gain, top_drop, top_add)
                    if _sim_ev_delta <= 0:
                        st.info(f"⏳ **Roster Hold Recommended ({rem_adds} Adds Left | {min_reserve} Reserved):** No same-position free-agent upgrade cleared quality & positive Sim EV thresholds. Closest look: **{_fb_add['Player']}** for **{_fb_drop['Player']}** (**{_sim_ev_delta:+.2f} Sim EV** | raw {_best_raw:+.1f} EV vs `+{min_gain_req}` gate).")
                        _sk_txt = f"**{_best_skater_fb[3]['Player']}** for **{_best_skater_fb[2]['Player']}** ({_best_skater_fb[0]:+.2f} Sim EV, raw {_best_skater_fb[1]:+.1f})" if _best_skater_fb else "None"
                        _go_txt = f"**{_best_goalie_fb[3]['Player']}** for **{_best_goalie_fb[2]['Player']}** ({_best_goalie_fb[0]:+.2f} Sim EV, raw {_best_goalie_fb[1]:+.1f})" if _best_goalie_fb else "None"
                        st.caption(f"🔎 Rejection Audit | Add Cost: `+{_add_cost:.1f}` EV | Skater: {_sk_txt} | Goalie: {_go_txt} | pool={len(drop_pool)}×{len(actionable_fa)}")
                        if _best_skater_fb:
                            _ev_s, _rg_s, _sd_row, _sa_row = _best_skater_fb
                            _s_sim = _base_df[_base_df["Player"] != _sd_row["Player"]].copy()
                            _sa_df = pd.DataFrame([_sa_row]).copy()
                            _sa_df["Slot"] = "Bench"
                            _sa_df["Core_Hold"] = False
                            _s_sim = pd.concat([_s_sim, _sa_df], ignore_index=True)
                            _s_sim, _ = audit_roster_bottlenecks_and_bench(_s_sim, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
                            _b_grp = _base_df[_base_df["Slot"] != "IR"].groupby("Grp")["WarRoom_Score"].sum()
                            _s_grp = _s_sim[_s_sim["Slot"] != "IR"].groupby("Grp")["WarRoom_Score"].sum()
                            _g_diff = {k: round(float(_s_grp.get(k, 0.0) - _b_grp.get(k, 0.0)), 2) for k in sorted(set(_b_grp.index) | set(_s_grp.index))}
                    else:
                        st.info(f"⏳ **Patience Recommended ({'7 Next-Wk Adds Ready' if 'WEEK-AHEAD' in str(locals()) else f'{rem_adds} Adds Left'}):** No positive-EV upgrade available; strongest look (**{_fb_add['Player']}** for **{_fb_drop['Player']}**) yields **{_sim_ev_delta:+.2f} Sim EV** (raw {_best_raw:+.1f} EV vs today's `+{min_gain_req}` EV pacing threshold). Save your bullet for a stronger schedule window.")

    # --- Goalie Starter Watch & 3-Goalie Jam Ultra-Intel Banner ---
    _pos_series = roster_df["Pos"].astype(str).str.strip() if "Pos" in roster_df.columns else roster_df.iloc[:, 0].astype(str)
    _grp_series = roster_df["Grp"].astype(str).str.strip() if "Grp" in roster_df.columns else _pos_series
    _is_g = _pos_series.isin(["G", "Goalie"]) | _grp_series.isin(["G", "Goalie"])
    _ttl = todays_team_locks if isinstance(todays_team_locks, dict) else {}
    _today_raw = roster_df["Today"] if "Today" in roster_df.columns else ""
    _plays_today = (
        (_today_raw == True)
        | _today_raw.astype(str).str.upper().str.contains("YES|TRUE|1", regex=True, na=False)
        | roster_df["NHL"].astype(str).str.strip().isin(set(_ttl.keys()))
    )
    _g_today = roster_df[_is_g & _plays_today & (roster_df["Slot"].astype(str).str.strip() != "IR")].copy()
    if not _g_today.empty:
        _g_cap = int(slot_caps.get("G", 2)) if isinstance(slot_caps, dict) else 2
        _live_g = _fetch_live_goalie_starters()
        _gsm = _live_g.get("players", {})
        _gtm = _live_g.get("teams", {})

        # Query ESPN proTeamSchedules_wl + mRoster&view=kona_player_info for TODAY'S exact proGameId starter status
        _espn_g_state = {}
        _name_to_pid = {}
        _today_gids = set()
        try:
            import requests as _req
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            _est_today = (_dt.now(_tz.utc) - _td(hours=5)).strftime("%Y-%m-%d")
            _s_url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}?view=proTeamSchedules_wl"
            _s_resp = _req.get(_s_url, timeout=8)
            if _s_resp.status_code == 200:
                for _pt in (_s_resp.json().get("settings", {}).get("proTeams", []) or []):
                    for _gms in (_pt.get("proGamesByScoringPeriod", {}) or {}).values():
                        for _g in (_gms or []):
                            _g_ms = _g.get("date")
                            if _g_ms:
                                _g_dt = (_dt.fromtimestamp(_g_ms / 1000.0, tz=_tz.utc) - _td(hours=5)).strftime("%Y-%m-%d")
                                if _g_dt == _est_today and _g.get("id"):
                                    _today_gids.add(str(_g["id"]))

            _r_url = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/{cfg['year']}/segments/0/leagues/{cfg['league_id']}?view=mRoster&view=kona_player_info"
            _r_resp = _req.get(_r_url, cookies={"espn_s2": cfg["espn_s2"], "SWID": cfg["swid"]}, timeout=8)
            if _r_resp.status_code == 200:
                for _tm_obj in _r_resp.json().get("teams", []):
                    if int(_tm_obj.get("id", -1)) == int(cfg["team_id"]):
                        for _ent in (_tm_obj.get("roster", {}).get("entries", []) or []):
                            _p_obj = _ent.get("playerPoolEntry", {}).get("player", {})
                            _pid = int(_p_obj.get("id", 0))
                            _pnm = "".join(c for c in str(_p_obj.get("fullName", "")).lower() if c.isalnum())
                            if _pnm and _pid:
                                _name_to_pid[_pnm] = _pid
                            _spg = _p_obj.get("starterStatusByProGame") or {}
                            if isinstance(_spg, dict) and _today_gids:
                                _matched_sv = ""
                                for _tgid in _today_gids:
                                    if _tgid in _spg:
                                        _matched_sv = str(_spg[_tgid]).upper()
                                        break
                                if _matched_sv in ("CONFIRMED", "STARTING", "S"):
                                    _espn_g_state[_pid] = "S"
                                elif _matched_sv in ("EXPECTED", "PROBABLE", "P"):
                                    _espn_g_state[_pid] = "P"
                                else:
                                    _espn_g_state[_pid] = "OUT"
        except Exception:
            pass

        _g_rows = []
        for _, _gr in _g_today.iterrows():
            _pk = "".join(c for c in str(_gr.get("Player", "")).lower() if c.isalnum())
            _nhl_tm = str(_gr.get("NHL", "")).strip().upper()
            _pid = int(_gr["Player_ID"]) if ("Player_ID" in _gr and _gr["Player_ID"]) else _name_to_pid.get(_pk, 0)
            _espn_st = str(_gr.get("ESPN_Starter") or _espn_g_state.get(_pid) or "").upper()
            if _espn_st == "STARTING":
                _espn_st = "S"
            elif _espn_st == "PROBABLE":
                _espn_st = "P"
            _gi = dict(_gsm.get(_pk, {}))
            _tm_starter = _gtm.get(_nhl_tm, {})

            _ext_src = str(_gi.get("source") or "").strip()
            _ext_st = str(_gi.get("status") or "").strip()
            _has_ext = bool(_ext_src and _ext_st and _ext_st.lower() not in ("unconfirmed", "none", "unknown", "-"))
            if _espn_st == "S":
                _prob = 1.0
                _src_lbl = f"ESPN + {_ext_src}" if (_has_ext and _ext_src != "ESPN") else "ESPN"
                _st_lbl = f"Confirmed (ESPN S | {_ext_src}: {_ext_st})" if _has_ext else "Confirmed (ESPN S)"
            elif _espn_st == "P":
                _prob = 0.95
                _src_lbl = f"ESPN + {_ext_src}" if (_has_ext and _ext_src != "ESPN") else "ESPN"
                _st_lbl = f"Probable (ESPN P | {_ext_src}: {_ext_st})" if _has_ext else "Probable (ESPN P)"
            elif _gi.get("prob", 0) >= 0.90:
                _st_lbl = _gi.get("status", "Likely")
                _prob = float(_gi["prob"])
                _src_lbl = _gi.get("source", "DFO/RotoWire")
            elif _tm_starter and _tm_starter.get("starter") != _pk:
                _st_lbl, _prob, _src_lbl = "Backup / Out (Tandem Confirmed)", 0.0, _tm_starter.get("source", "DFO/RotoWire")
            elif _espn_st == "OUT" and not _gi:
                _st_lbl, _prob, _src_lbl = "Backup / Not Starting (No ESPN P)", 0.0, "ESPN + DFO"
            else:
                _st_lbl = _gi.get("status") or "Unconfirmed"
                _prob = float(_gi.get("prob") if "prob" in _gi else 0.65)
                _src_lbl = _gi.get("source") or "DFO/RotoWire"
            _base_fpts = float(_gr.get("Form_FPTS") or _gr.get("Avg_FPTS") or 0.0)
            _start_ev = round(_base_fpts * _prob, 2)
            _raw_lk = _ttl.get(_nhl_tm, "TBD")
            _lock_lbl = str(_raw_lk.get("time_str", "TBD") if isinstance(_raw_lk, dict) else _raw_lk)
            _g_rows.append({
                "Player": str(_gr.get("Player", "")),
                "NHL": _nhl_tm,
                "Slot": str(_gr.get("Slot", "Bench")).strip(),
                "Lock": _lock_lbl,
                "Status": _st_lbl,
                "Prob": _prob,
                "Source": _src_lbl,
                "Start_EV": _start_ev,
            })

        _g_rows.sort(key=lambda x: (1 if x["Status"] == "Confirmed" else 0, x["Start_EV"]), reverse=True)
        _LIVE_GOALIE_EV.clear()
        for _gr in _g_rows:
            if "Player" in _gr and "Start_EV" in _gr:
                _LIVE_GOALIE_EV[str(_gr["Player"]).strip()] = float(_gr["Start_EV"])
        _top_g = _g_rows[:_g_cap]
        _bench_g = _g_rows[_g_cap:]
        _top_names = {x["Player"] for x in _top_g}
        _wrong_active = [x for x in _g_rows if x["Slot"] != "Bench" and x["Player"] not in _top_names]
        _wrong_bench = [x for x in _top_g if x["Slot"] == "Bench"]

        _nl = chr(10)
        _para = _nl + _nl
        _bullet_lines = []
        for x in _g_rows:
            _slot_tag = "BENCH" if x["Slot"] == "Bench" else "ACTIVE"
            _bullet_lines.append(
                f"* **[{_slot_tag}] {x['Player']}** ({x['NHL']} | {x['Lock']}) - {x['Status']} ({int(round(x['Prob']*100))}% via {x['Source']}) | **Start EV: {x['Start_EV']}**"
            )
        _bullets_md = _nl.join(_bullet_lines)

        if _wrong_bench and _wrong_active and any(x["Status"] in ("Confirmed", "Expected") for x in _wrong_bench):
            _in_g = _wrong_bench[0]
            _out_g = _wrong_active[0]
            st.error(
                f"🚨 **GOALIE STARTER SWAP ALERT:** **{_in_g['Player']}** ({_in_g['Status']} via {_in_g['Source']}, Start EV {_in_g['Start_EV']}) is on your Bench!"
                + _para + f"**Action:** Bench **{_out_g['Player']}** (Start EV {_out_g['Start_EV']}) -> Start **{_in_g['Player']}** before **{min(_in_g['Lock'], _out_g['Lock'])}**."
                + _para + _bullets_md
            )
        elif len(_g_rows) > _g_cap:
            _keep_str = " & ".join(f"**{x['Player']}**" for x in _top_g)
            _sit_str = ", ".join(f"**{x['Player']}**" for x in _bench_g)
            _confirmed_cnt = sum(1 for x in _g_rows if x["Status"] == "Confirmed")
            if _confirmed_cnt >= 3:
                st.warning(
                    f"🥅 **3-Goalie Jam (All 3 Confirmed | {_g_cap} G Slots):** Start {_keep_str} (highest Start EV) and keep {_sit_str} on the Bench."
                    + _para + _bullets_md
                )
            else:
                st.info(
                    f"🥅 **Goalie Starter Watch ({len(_g_rows)} Playing, {_g_cap} G Slots - Awaiting Morning Skate Confirmations)**"
                    + _para + f"**Current Play:** Keep {_keep_str} active; only swap {_sit_str} in if an active starter is ruled out."
                    + _para + _bullets_md
                )
        else:
            st.info(f"🥅 **Goalie Starter Watch**" + _para + _bullets_md)

    _check_names = (roster_df["Player"].dropna().tolist() if roster_df is not None and "Player" in roster_df.columns else []) + (actionable_fa["Player"].dropna().head(60).tolist() if "actionable_fa" in locals() and actionable_fa is not None and "Player" in actionable_fa.columns else [])


    try:
        _raw_wire_inj = wr_fetch_wire_injury_signals(_check_names)
        _wire_inj_map = _raw_wire_inj if isinstance(_raw_wire_inj, dict) else {}
    except Exception:
        _wire_inj_map = {}
    roster_df = wr_apply_wire_injury_overrides(roster_df, _wire_inj_map)
    if "actionable_fa" in locals() and actionable_fa is not None:
        actionable_fa = wr_apply_wire_injury_overrides(actionable_fa, _wire_inj_map)
    # [SCHEDULE_EFFICIENCY_HOOKED_V1]
    try:
        if 'fa_df' in locals() and fa_df is not None and not fa_df.empty:
            fa_df = _apply_schedule_efficiency(fa_df)
        if 'actionable_fa' in locals() and actionable_fa is not None and not actionable_fa.empty:
            actionable_fa = _apply_schedule_efficiency(actionable_fa)
            if 'WarRoom_Score' in actionable_fa.columns:
                actionable_fa = actionable_fa.sort_values('WarRoom_Score', ascending=False).reset_index(drop=True)
    except Exception:
        pass
        # [SCHED_EFF_UI_COL_V1]
        try:
            if 'actionable_fa' in locals() and actionable_fa is not None and 'Sched_Eff_Mult' not in actionable_fa.columns:
                actionable_fa['Sched_Eff_Mult'] = 1.0
        except Exception:
            pass
    # --- Pre-Lock Wire Injury Check (DTD (Wire) active lineup warning) ---
    if "roster_df" in locals() and roster_df is not None and not roster_df.empty and "Status" in roster_df.columns:
        _wire_active = roster_df[
            roster_df["Status"].astype(str).str.contains("(Wire)", case=False, na=False)
            & (~roster_df.get("Slot", pd.Series([""] * len(roster_df))).astype(str).str.upper().isin(["BN", "BENCH", "IR"]))
            ]
    if not _wire_active.empty:
        _w_items = [
            f"**{r.get('Player', '')}** ({r.get('NHL', '')} - {r.get('Status', 'DTD (Wire)')}: {r.get('News_Timeline', 'Wire alert')})"
            for _, r in _wire_active.iterrows()
            ]
        st.warning("⚡ **Pre-Lock Wire Injury Alert:** " + " | ".join(_w_items) + " — verify warmups/status before lineup lock.")
    col_cfg = {
        "News_Timeline": st.column_config.TextColumn("News_Timeline", width="medium"),
        "Role": st.column_config.TextColumn("Role", width="medium"),
        "Alert": st.column_config.TextColumn("Alert", width="large"),
    }
    col_cfg["Intel"] = st.column_config.TextColumn("Intel", width="small")
        # Sync Goalie Starter Watch live Start_EV directly into roster_df["Day_EV"] so Optimal Daily Lineup matches 100%
    if "_g_rows" in locals() and _g_rows and "Day_EV" in roster_df.columns:
        _ev_override = {str(_x["Player"]).strip(): float(_x["Start_EV"]) for _x in _g_rows if "Player" in _x and "Start_EV" in _x}
        for _ridx, _rrow in roster_df.iterrows():
            _rpl = str(_rrow.get("Player", "")).strip()
            if _rpl in _ev_override:
                roster_df.at[_ridx, "Day_EV"] = _ev_override[_rpl]

    if "Intel_Tag" not in roster_df.columns:
        roster_df["Intel_Tag"] = "-"
    if _ip is not None:
        try:
            _mp_live = _ip.fetch_moneypuck_skater_metrics()
            _gm_live = _ip.fetch_goalie_matchup_adjustments(today_str).get("team_mult", {})
            def _fmt_intel(r):
                if str(r.get("Grp", "")) == "G":
                    m = float(_gm_live.get(str(r.get("NHL", "")).upper().strip(), 1.0))
                    return f"M-Up x{m:.2f}" if abs(m - 1.0) >= 0.01 else "-"
                pk = "".join(c for c in str(r.get("Player", "")).lower() if c.isalnum())
                return _mp_live.get(pk, {}).get("tag", "-")
            roster_df["Intel"] = roster_df.apply(_fmt_intel, axis=1)
        except Exception:
            roster_df["Intel"] = roster_df.get("Intel_Tag", "-")
    else:
        roster_df["Intel"] = roster_df.get("Intel_Tag", "-")
    # [REGRESSION_WIRED_V1]
    def _apply_auto_regression(df):
        if df is None or df.empty:
            return df
        import pandas as pd
        df = compute_streak_regression_metrics(df)
        if "WarRoom_Score" in df.columns and "Regressed_FPTS" in df.columns:
            ws = pd.to_numeric(df["WarRoom_Score"], errors="coerce").fillna(0.0)
            reg = pd.to_numeric(df["Regressed_FPTS"], errors="coerce").fillna(0.0)
            form = pd.to_numeric(df.get("Form_FPTS", reg), errors="coerce").fillna(reg).where(lambda s: s > 0.5, 0.5)
            ratio = (reg / form).clip(0.85, 1.15)
            sig = df.get("Streak_Signal", "NEUTRAL").astype(str)
            mult = sig.map(lambda s: 1.05 if ("BUY-LOW" in s or "REBOUND" in s) else (0.94 if ("SELL-HIGH" in s or "FADE" in s or "HEATER" in s) else 1.0))
            df["WarRoom_Score"] = (ws * ratio * mult).round(2)
        return df

    try:
        if 'roster_df' in locals():
            roster_df = _apply_auto_regression(roster_df)
        if 'fa_df' in locals():
            fa_df = _apply_auto_regression(fa_df)
        if 'actionable_fa' in locals():
            actionable_fa = _apply_auto_regression(actionable_fa)
            if actionable_fa is not None and not actionable_fa.empty and "WarRoom_Score" in actionable_fa.columns:
                actionable_fa = actionable_fa.sort_values("WarRoom_Score", ascending=False).reset_index(drop=True)
    except Exception:
        pass

    t1, t2, t3, t4, t5 = st.tabs(["📋 My Roster & Timeline Audit", "🔥 Top Free Agents (Skaters + Goalie Upgrades)", "📅 Daily Slot Capacity & Off-Night Matrix", "🏒 Optimal Daily Lineup", "🎯 Draft War Room"])
    with t1:
            if "NHL" in roster_df.columns: roster_df["NHL"] = roster_df["NHL"].replace(_ESPN_TEAM_FIX)
            if {"Role", "Form_FPTS", "Avg_FPTS", "Starts_ThisWk", "Alert"}.issubset(roster_df.columns):
                def _tag_alert(r):
                    base = str(r.get("Alert") or "")
                    role = str(r.get("Role") or "")
                    avg_f = float(r.get("Avg_FPTS") or 0.0)
                    form_f = float(r.get("Form_FPTS") or 0.0)
                    st_wk = float(r.get("Starts_ThisWk") or 0.0)
                    tag = ""
                    if "STREAM" in role.upper() and avg_f > 0 and form_f < 0.85 * avg_f and st_wk <= 2:
                        tag = "DROP WATCH"
                    elif avg_f > 0 and form_f > 1.25 * avg_f and _wr_sustain_factor(r) < 1.0:
                        tag = "SELL HIGH"
                    if tag and tag not in base:
                        return f"{base} | {tag}".strip(" |")
                    return base
                roster_df["Alert"] = roster_df.apply(_tag_alert, axis=1)
            st.dataframe(roster_df.sort_values(by=["Dead_Weight", "WarRoom_Score"], ascending=[False, False])[["Player", "NHL", "Pos", "Slot", "Status", "Share_Pct", "Exp_ThisWk", "Exp_NextWk", "News_Timeline", "Today", "Live_Today", "Avg_FPTS", "Form_FPTS", "Form_Trend", "Starts_ThisWk", "Starts_NextWk", "WarRoom_Score", "Role", "Intel", "Alert", "Regressed_FPTS", "Streak_Signal"]], column_config=col_cfg, use_container_width=True, hide_index=True)
    
    if actionable_fa is not None and "NHL" in actionable_fa.columns: actionable_fa["NHL"] = actionable_fa["NHL"].replace(_ESPN_TEAM_FIX)
    if _ip is not None and actionable_fa is not None and not actionable_fa.empty:
        try:
            def _apply_fa_intel(r):
                base_wr = float(r.get("WarRoom_Score", 0.0) or 0.0)
                if _is_goalie_row(r):
                    m = float(_gm_fa.get(str(r.get("NHL", "")).upper().strip(), 1.0))
                    tag = f"M-Up x{m:.2f}" if abs(m - 1.0) >= 0.01 else "-"
                    return pd.Series([round(base_wr * m, 2), _format_fa_intel(r, tag)], index=["WarRoom_Score", "Intel"])
                pk = "".join(c for c in str(r.get("Player", "")).lower() if c.isalnum())
                info = _mp_fa.get(pk, {})
                mult = float(info.get("mult", 1.0))
                tag = info.get("tag", "-")
                return pd.Series([round(base_wr * mult, 2), _format_fa_intel(r, tag)], index=["WarRoom_Score", "Intel"])
            actionable_fa[["WarRoom_Score", "Intel"]] = actionable_fa.apply(_apply_fa_intel, axis=1)
        except Exception:
            pass
    with t2:
        if actionable_fa is not None and not actionable_fa.empty:
            try:
                actionable_fa["Role"] = actionable_fa.apply(_classify_fa_role, axis=1)
                if "Intel" in actionable_fa.columns:
                    actionable_fa["Intel"] = actionable_fa.apply(lambda r: _format_fa_intel(r, r.get("Intel", "")), axis=1)
            except Exception:
                pass
            actionable_fa = wr_weight_goalie_war_score(actionable_fa)
            if "WarRoom_Score" in actionable_fa.columns and "Avg_FPTS" in actionable_fa.columns and "Form_FPTS" in actionable_fa.columns:
                _s_mult = actionable_fa.apply(_wr_sustain_factor, axis=1)
                actionable_fa["WarRoom_Score"] = (actionable_fa["WarRoom_Score"].astype(float) * _s_mult).round(2)
            if "WarRoom_Score" in actionable_fa.columns:
                actionable_fa = actionable_fa.sort_values(by="WarRoom_Score", ascending=False)
        _render_what_if_sandbox(roster_df, actionable_fa, games_by_date, rem_dates_this_wk, dates_next_wk, slot_caps, today_str, w_this, w_next)
        actionable_fa["Role"] = actionable_fa.apply(_classify_fa_role, axis=1)
        actionable_fa["Intel"] = actionable_fa.apply(lambda r: _format_fa_intel(r, r.get("Intel", "")), axis=1)
        try:
            _g_map = globals().get("dep") or locals().get("dep") or {}
            if isinstance(_g_map, dict) and _g_map:
                def _hydrate_g(r):
                    if not _row_is_goalie(r):
                        return r
                    raw_name = str(r.get("Player") or "").strip().lower()
                    key = " ".join(w for w in "".join(c if c.isalnum() or c.isspace() else " " for c in raw_name).split())
                    info = _g_map.get(key)
                    if not isinstance(info, dict) or not info.get("is_g"):
                        return r
                    for col in ("g_gp", "g_w", "g_l", "g_otl", "g_sv", "g_gaa"):
                        if col in info and _safe_num(r.get(col), float, 0.0) == 0.0:
                            r[col] = info[col]
                    return r
                actionable_fa = actionable_fa.apply(_hydrate_g, axis=1)
        except Exception:
            pass
        st.dataframe(actionable_fa[["Player", "NHL", "Pos", "Status", "News_Timeline", "Today", "GP", "Avg_FPTS", "Form_FPTS", "Form_Trend", "Starts_ThisWk", "Starts_NextWk", "NextWk_Off", "WarRoom_Score", "Role", "Intel", "Alert", "Regressed_FPTS", "Streak_Signal"]].head(60), column_config=col_cfg, use_container_width=True, hide_index=True)
    with t3:
        st.dataframe(pd.DataFrame([{"Date": d, "NHL Games": games_by_date[d]["count"], "Off-Night?": "✅ YES" if games_by_date[d]["is_off_night"] else "Heavy Slate"} for d in sorted(games_by_date.keys())]), use_container_width=True, hide_index=True)
    with t4:
        _offnight_dates = [d for d in sorted(games_by_date.keys()) if d >= today_str and isinstance(games_by_date.get(d), dict) and games_by_date[d].get("is_off_night")]
        _offnight_picks = [f"{d} ({games_by_date[d].get('count')}g)" for d in _offnight_dates[:2]]
        _unconf_cnt = sum(1 for _r in roster_df.to_dict("records") if str(_r.get("Slot", "")).strip().lower() in ("g", "goalie", "f", "d", "util") and str(_r.get("Status", "")).strip().lower() not in ("active", "confirmed", "")) if roster_df is not None and not roster_df.empty else 0
        _lock_times = []
        try:
            _today_solved = _solve_daily_lineup(roster_df, today_str, games_by_date, slot_caps, today_str)
            if _today_solved is not None and not _today_solved.empty:
                for _r in _today_solved.to_dict("records"):
                    _slot = str(_r.get("Optimal_Slot", _r.get("Slot", ""))).strip().upper()
                    _plays = str(_r.get("Plays", "")).strip().upper()
                    _puck = str(_r.get("PuckDrop", "")).strip()
                    if _slot not in ("BN", "BENCH", "IR", "") and "YES" in _plays and _puck and _puck not in ("-", "N/A", "NONE"):
                        _lock_times.append(_puck)
        except Exception:
            pass
        try:
            from datetime import datetime as _dt_lock
            _parsed = sorted((_dt_lock.strptime(_t.replace(" EST", "").replace(" EDT", "").strip(), "%I:%M %p"), _t) for _t in _lock_times)
            _next_lock_str = _parsed[0][1] if _parsed else "7:00 PM EST"
        except Exception:
            _next_lock_str = sorted(_lock_times)[0] if _lock_times else "7:00 PM EST"
        wr_render_offnight_and_prelock_bar(st, next_lock_str=_next_lock_str, unconfirmed_count=_unconf_cnt, offnight_picks=_offnight_picks)
        _render_optimal_lineup_tab(roster_df, games_by_date, slot_caps, today_str)
        # --- Engine v2 Read-Only Bipartite Schedule Audit (Shadow Mode) ---
        try:
            from engine_v2 import audit_schedule_exact
            _v2_dates = [d for d in sorted(games_by_date.keys()) if d >= today_str]
            _v2_benched = audit_schedule_exact(
                roster_df=roster_df,
                games_by_date=games_by_date,
                dates=_v2_dates,
                slot_caps=slot_caps,
                today_str=today_str,
            )
            _v2_lost_rows = [
                (str(roster_df.loc[idx, "Player"]), int(cnt))
                for idx, cnt in _v2_benched.items()
                if cnt > 0 and idx in roster_df.index and "Player" in roster_df.columns
            ]
            _v2_lost_rows.sort(key=lambda x: (-x[1], x[0]))
            _v2_txt = ", ".join(f"{name} ({cnt})" for name, cnt in _v2_lost_rows[:6]) if _v2_lost_rows else "None (0 bench bottlenecks)"
            st.caption(f"🧠 Engine v2 Bipartite Audit (Read-Only): Bench-lost starts remaining → {_v2_txt}")
            try:
                import pandas as _pd_v2
                from engine_v2 import solve_daily_lineup_exact
                _v2_caps = slot_caps if isinstance(slot_caps, dict) else {"F": 9, "D": 4, "UTIL": 1, "G": 2}
                _v2_day_df = roster_df.copy() if roster_df is not None else _pd_v2.DataFrame()
                if not _v2_day_df.empty:
                    _ev_map = {}
                    if "_today_solved" in locals() and _today_solved is not None and not _today_solved.empty and "Player" in _today_solved.columns and "Day_EV" in _today_solved.columns:
                        _ev_map = {str(r["Player"]).strip(): float(r["Day_EV"] or 0.0) for r in _today_solved.to_dict("records")}
                    if "Player" in _v2_day_df.columns:
                        _fallback_col = "WarRoom_Score" if "WarRoom_Score" in _v2_day_df.columns else ("Blended_FPTS" if "Blended_FPTS" in _v2_day_df.columns else None)
                        _v2_day_df["Day_EV"] = [
                            _ev_map.get(str(row.get("Player", "")).strip(), float(row.get(_fallback_col, 0.0) or 0.0) if _fallback_col else 0.0)
                            for _, row in _v2_day_df.iterrows()
                        ]
                    elif "Day_EV" not in _v2_day_df.columns:
                        _v2_day_df["Day_EV"] = 0.0
                if "_ev_map" in locals() and _ev_map and "Player" in _v2_day_df.columns:
                    _v2_day_df["Day_EV"] = [
                        float(_ev_map[k]) if (k := str(row.get("Player", "")).strip()) in _ev_map else -1e6
                        for _, row in _v2_day_df.iterrows()
                    ]
                # ENGINE_V2_PLAY_GATE
                if "_today_solved" in locals() and _today_solved is not None and not _today_solved.empty and "Player" in _today_solved.columns:
                    _playing_names = {
                        str(r["Player"]).strip()
                        for r in _today_solved.to_dict("records")
                        if "YES" in str(r.get("Plays", "")).upper() or float(r.get("Day_EV", 0.0) or 0.0) > 0.0
                    }
                    if _playing_names and "Player" in _v2_day_df.columns:
                        _v2_day_df["Day_EV"] = [
                            float(_ev_map.get(k, 0.0)) if (k := str(row.get("Player", "")).strip()) in _playing_names else -1e6
                            for _, row in _v2_day_df.iterrows()
                        ]
                _v2_assigned, _v2_benched, _v2_total = solve_daily_lineup_exact(_v2_day_df, _v2_caps)
                _v2_total = round(sum(max(0.0, float(_v2_day_df.loc[i, "Day_EV"])) for i in _v2_assigned if i in _v2_day_df.index), 2)
                _v2_total = round(sum(max(0.0, float(_v2_day_df.loc[i, "Day_EV"])) for i in _v2_assigned if i in _v2_day_df.index), 2)
                if _v2_assigned:
                    _v2_rows = []
                    for _idx, _slot_lbl in _v2_assigned.items():
                        _r = _v2_day_df.loc[_idx]
                        _raw_ev = float(_r.get("Day_EV", 0.0) or 0.0)
                        _is_active = _raw_ev > 0.0
                        _v2_rows.append({
                            "Player": str(_r.get("Player", _idx)),
                            "Pos": str(_r.get("Pos", "")),
                            "ESPN_Slot": str(_r.get("Slot", "")),
                            "Exact_Slot": _slot_lbl if _is_active else "BN",
                            "Day_EV": round(_raw_ev, 2) if _is_active else 0.0,
                        })
                    for _idx in _v2_benched:
                        if _idx in _v2_day_df.index:
                            _r = _v2_day_df.loc[_idx]
                            _raw_ev = float(_r.get("Day_EV", 0.0) or 0.0)
                            _v2_rows.append({
                                "Player": str(_r.get("Player", _idx)),
                                "Pos": str(_r.get("Pos", "")),
                                "ESPN_Slot": str(_r.get("Slot", "")),
                                "Exact_Slot": "BN",
                                "Day_EV": round(_raw_ev, 2) if _raw_ev > 0.0 else 0.0,
                            })
                    with st.expander(f"🧠 Engine v2 Exact Bipartite Lineup (Today — {_v2_total:.2f} EV)", expanded=False):
                        st.dataframe(_pd_v2.DataFrame(_v2_rows), use_container_width=True, hide_index=True)
            except Exception as _v2_opt_exc:
                st.caption(f"Engine v2 exact lineup note: {_v2_opt_exc}")
        except Exception as _v2_exc:
            st.caption(f"Engine v2 bipartite audit unavailable: {_v2_exc}")


    with t5:
        from draft_engine import render_draft_war_room
        render_draft_war_room(cfg)

def v2_effective_reserve(win_pct, weekday_idx, rem_adds):
    """Stage 3: Replace static min_reserve floor with matchup-elastic add reserve."""
    rem = int(rem_adds or 0)
    if rem <= 0:
        return 0
    if int(weekday_idx) == 6:
        # Sunday pre-load: don't hoard expiring adds that can't roll over
        return 0
    if float(win_pct) >= 92.0:
        # Blowout cushion: hoarding adds has near-zero marginal value
        return 0
    if float(win_pct) <= 35.0:
        # Desperate catch-up: spend remaining adds for variance/volume
        return 0
    # Contested matchup (35% - 92%): keep 1 reserve if >= 3 adds left, else 0
    return 1 if rem >= 3 else 0

def v2_log_verdict_audit(payload):
    """Stage 4: Deduplicated append-only JSONL telemetry log for Engine v2 calibration."""
    try:
        import json
        from datetime import datetime, timezone
        from pathlib import Path as _P
        import streamlit as _st
        dedupe_key = (
            payload.get("weekday_idx"),
            payload.get("drop"),
            payload.get("add"),
            payload.get("verdict"),
            round(float(payload.get("base_win_pct", 0.0) or 0.0), 1),
            round(float(payload.get("starts_delta", 0.0) or 0.0), 1),
        )
        seen = _st.session_state.setdefault("_v2_audit_seen", [])
        if dedupe_key in seen:
            return
        seen.append(dedupe_key)
        if len(seen) > 200:
            del seen[:-200]
        log_path = _P(__file__).resolve().parent / "v2_verdict_audit.jsonl"
        rec = {"ts_utc": datetime.now(timezone.utc).isoformat(), **payload}
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")
    except Exception:
        pass

def v2_evaluate_move_starts_delta(roster_df, drop_name, add_row, games_by_date, dates, slot_caps, today_str):
    """Stage 2: Exact bipartite starts delta for (roster - drop + add) across remaining dates."""
    try:
        import pandas as _pd
        from engine_v2 import audit_schedule_exact
    except Exception:
        return 0.0, 0, 0
    if roster_df is None or not hasattr(roster_df, "empty") or roster_df.empty or not dates:
        return 0.0, 0, 0
    _caps = slot_caps if isinstance(slot_caps, dict) else {"F": 9, "D": 4, "UTIL": 1, "G": 2}
    try:
        base_benched = audit_schedule_exact(roster_df=roster_df, games_by_date=games_by_date, dates=dates, slot_caps=_caps, today_str=today_str)
        base_lost = sum(int(v) for v in base_benched.values()) if isinstance(base_benched, dict) else 0
        cand_df = roster_df.copy()
        if "Player" in cand_df.columns and drop_name:
            cand_df = cand_df[cand_df["Player"].astype(str).str.strip() != str(drop_name).strip()].copy()
        if add_row is not None:
            _row_dict = add_row.to_dict() if hasattr(add_row, "to_dict") else dict(add_row)
            cand_df = _pd.concat([cand_df, _pd.DataFrame([_row_dict])], ignore_index=True)
        cand_benched = audit_schedule_exact(roster_df=cand_df, games_by_date=games_by_date, dates=dates, slot_caps=_caps, today_str=today_str)
        cand_lost = sum(int(v) for v in cand_benched.values()) if isinstance(cand_benched, dict) else 0
        # Fewer bench-lost starts => positive starts delta
        return float(base_lost - cand_lost), int(base_lost), int(cand_lost)
    except Exception:
        return 0.0, 0, 0

def v2_compute_adjusted_ev_map(roster_df, fa_df=None, pos_priors=None):
    """Stage 1: Empirical Bayes + context-adjusted EV map keyed by normalized player name."""
    out = {}
    try:
        from engine_v2 import empirical_bayes_rate, project_player_adjusted_ev
    except Exception:
        return out

    priors = pos_priors or {"F": 3.8, "D": 3.1, "G": 5.2}
    frames = [df for df in (roster_df, fa_df) if df is not None and hasattr(df, "empty") and not df.empty and "Player" in df.columns]
    for df in frames:
        for _, row in df.iterrows():
            name = str(row.get("Player", "") or "").strip()
            if not name or name in out:
                continue
            pos_raw = str(row.get("Pos", row.get("Grp", "F")) or "F").upper()
            grp = "G" if "G" in pos_raw and pos_raw.strip() in {"G", "GOALIE"} else ("D" if "D" in pos_raw and "F" not in pos_raw else "F")
            gp = float(row.get("GP", row.get("Games", 20)) or 20)
            season_ev = float(row.get("Avg_FPTS", row.get("Blended_FPTS", row.get("WarRoom_Score", 0.0))) or 0.0)
            l15_ev = row.get("L15_FPTS", row.get("Form_FPTS", None))
            l7_ev = row.get("L7_FPTS", None)
            l15_val = float(l15_ev) if l15_ev is not None and str(l15_ev) != "nan" else None
            l7_val = float(l7_ev) if l7_ev is not None and str(l7_ev) != "nan" else None
            prior_rate = float(priors.get(grp, 3.6))
            eb_rate = empirical_bayes_rate(season_ev, gp, prior_rate=prior_rate, prior_weight=10.0)
            is_b2b = bool(row.get("Is_B2B", False) or ("B2B" in str(row.get("Alert", "")).upper()))
            home_ice = bool(row.get("Is_Home", False))
            opp_mult = float(row.get("Opp_Def_Mult", 1.0) or 1.0)
            proj = project_player_adjusted_ev(
                season_fpts_pg=eb_rate,
                games_played=max(1.0, gp),
                l15_fpts_pg=l15_val,
                l7_fpts_pg=l7_val,
                pos_group=grp,
                prior_rate=prior_rate,
                opp_def_mult=opp_mult,
                is_b2b=is_b2b,
                home_ice=home_ice,
            )
            out[name] = float(proj.get("adjusted_ev", eb_rate) if isinstance(proj, dict) else eb_rate)
    return out

def build_two_step_streaming_chains(fa_df, my_roster_df, rem_adds):
    """Pairs a Mon-Thu streamer with a Fri-Sun streamer on complementary off-nights."""
    if rem_adds < 2 or fa_df is None or fa_df.empty:
        return pd.DataFrame()
    skaters = fa_df[fa_df["Pos"] != "G"].copy()
    if skaters.empty or "Proj_FPTS" not in skaters.columns:
        return pd.DataFrame()

    top_pool = skaters.sort_values(by="Proj_FPTS", ascending=False).head(18).to_dict("records")
    chains = []
    for i in range(len(top_pool)):
        for j in range(i + 1, len(top_pool)):
            p1, p2 = top_pool[i], top_pool[j]
            if p1["NHL"] == p2["NHL"]:
                continue
            g1 = int(p1.get("Games_Rem", 0) or 0)
            g2 = int(p2.get("Games_Rem", 0) or 0)
            if g1 < 2 or g2 < 2:
                continue
            # Estimate staggered 2-step value (~65% of p1 early week + ~65% of p2 late week)
            comb_games = min(6, int(round((g1 + g2) * 0.72)))
            comb_fpts = round((float(p1.get("Proj_FPTS", 0)) + float(p2.get("Proj_FPTS", 0))) * 0.72, 1)
            chains.append({
                "Step_1_Mon_Thu": f"{p1['Player']} ({p1['NHL']} - {p1['Pos']})",
                "Step_2_Fri_Sun": f"{p2['Player']} ({p2['NHL']} - {p2['Pos']})",
                "Est_Total_GP": comb_games,
                "Combined_Proj_FPTS": comb_fpts,
                "FPTS_Per_Add": round(comb_fpts / 2.0, 2),
            })
    if not chains:
        return pd.DataFrame()
    return pd.DataFrame(chains).sort_values(by="Combined_Proj_FPTS", ascending=False).drop_duplicates(subset=["Step_1_Mon_Thu"]).head(5)


# === WAR ROOM UPGRADES (NHL Gamecenter + Goalie Share + Off-Night Spotlight + Pre-Lock Check) ===
def wr_fetch_nhl_gamecenter_starters(today_str=None):
    """Fetch official NHL schedule/gamecenter pre-game info without Cloudflare blocks."""
    import datetime as _dt
    import urllib.request as _ur
    import json as _json

    out = {}
    try:
        d_str = today_str or _dt.date.today().isoformat()
        url = f"https://api-web.nhle.com/v1/schedule/{d_str}"
        req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with _ur.urlopen(req, timeout=5) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        for wk in data.get("gameWeek", []):
            if wk.get("date") == d_str:
                for g in wk.get("games", []):
                    gid = g.get("id")
                    for side in ("awayTeam", "homeTeam"):
                        t_info = g.get(side, {})
                        abbr = str(t_info.get("abbrev", "")).upper()
                        if abbr:
                            out[abbr] = {"game_id": gid, "source": "NHL API", "status": "Scheduled"}
    except Exception:
        pass
    return out



def _wr_sustain_factor(row):
    pos = str(row.get("Pos", "") or "").upper()
    if "G" in pos and "D" not in pos and "F" not in pos:
        return 1.0
    avg_f = float(row.get("Avg_FPTS") or 0.0)
    form_f = float(row.get("Form_FPTS") or 0.0)
    if avg_f <= 0 or form_f <= 0:
        return 1.0
    sog_col = "SOG_PG" if "SOG_PG" in row else ("SOG/GP" if "SOG/GP" in row else None)
    sog_pg = float(row.get(sog_col) or 99.0) if sog_col else 99.0
    floor = 1.60 if "D" in pos else 2.00
    ratio = form_f / avg_f
    if sog_pg < floor and ratio > 1.25:
        return 0.90
    if sog_pg < floor and ratio > 1.15:
        return 0.95
    return 1.0

def wr_weight_goalie_war_score(df, gp_col="GP", team_gp_col="Team_GP", score_col="WarRoom_Score", pos_col="Pos"):
    """Discount small-sample backup/tandem goalies by estimated start share (floor 0.35x)."""
    if df is None or getattr(df, "empty", True) or score_col not in df.columns or pos_col not in df.columns:
        return df
    out = df.copy()
    for idx, row in out.iterrows():
        if str(row.get(pos_col, "")).strip().lower() in ("g", "goalie"):
            try:
                gp = float(row.get(gp_col, 0) or 0)
                t_gp = float(row.get(team_gp_col, 0) or 0)
                share_pct = (gp / t_gp * 100.0) if t_gp > 0 else (gp / 22.0 * 100.0)
                mult = min(1.0, max(0.35, share_pct / 60.0))
                out.at[idx, score_col] = round(float(row.get(score_col, 0) or 0) * mult, 2)
            except Exception:
                pass
    return out


def wr_render_offnight_and_prelock_bar(st_mod, next_lock_str="7:00 PM EST", unconfirmed_count=0, offnight_picks=None):
    """Compact Pre-Lock Safety Check + Off-Night Streaming Spotlight."""
    picks_txt = ", ".join(offnight_picks) if offnight_picks else "Check Wed (3 games) & Fri (4 games) open slots"
    lock_badge = f"All active starters locked/confirmed" if unconfirmed_count == 0 else f"{unconfirmed_count} active slot(s) need pre-puck check"
    st_mod.caption(f"Pre-Lock Check: Next Lock {next_lock_str} ({lock_badge}) | Off-Night Spotlight: {picks_txt}")
# === END WAR ROOM UPGRADES ===


@st.cache_data(ttl=900, show_spinner=False)
def _wr_fetch_single_wire_signal(raw_name: str):
    """Fetch a single player's 3-day Google News RSS injury signal (cached 15 min)."""
    import urllib.request as _ur
    import urllib.parse as _up
    import re as _re
    import html as _html
    dtd_kw = (
        "won't return", "will not return", "leaves game", "left game", "leaves loss",
        "day-to-day", "day to day", "undisclosed", "lower-body", "lower body",
        "upper-body", "upper body", "game-time", "doubtful", "questionable",
        "ruled out", "expected to miss", "not on the ice", "held out", "too soon", "until he is 100%",
        "suffers undisclosed", "with injury", "placed on ir", "injured reserve"
    )
    pname = str(raw_name or "").strip().lower()
    if not pname:
        return pname, None
    try:
        q = _up.quote(f'"{raw_name}" NHL injury')
        rss_url = f"https://news.google.com/rss/search?q={q}+when:5d&hl=en-US&gl=US&ceid=US:en"
        req = _ur.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
        with _ur.urlopen(req, timeout=4) as resp:
            xml = _html.unescape(resp.read().decode("utf-8", errors="ignore"))
        for item in _re.findall(r'<item>(.*?)</item>', xml, _re.S)[:10]:
            t_m = _re.search(r'<title>(.*?)</title>', item, _re.S)
            hl = _re.sub(r'<[^>]+>', '', t_m.group(1)).strip() if t_m else ""
            hl_lc = hl.lower()
            if pname in hl_lc and any(k in hl_lc for k in dtd_kw):
                clean_hl = hl.split(" - ")[0].strip()
                short_note = clean_hl[:52] + ("..." if len(clean_hl) > 52 else "")
                return pname, {"status": "DTD", "injury": short_note, "return": ""}
    except Exception:
        pass

# [REGRESSION_ENGINE_V1]
def compute_streak_regression_metrics(df):
    """
    Position-calibrated Bayesian shrinkage (Regressed_FPTS) and
    buy-low / sell-high tags (Streak_Signal) for Forwards, Defensemen, and Goalies.
    """
    if df is None or df.empty:
        return df
    out = df.copy()
    import pandas as pd

    avg_s = pd.to_numeric(out.get("Avg_FPTS", 0), errors="coerce").fillna(0.0)
    form_s = pd.to_numeric(out.get("Form_FPTS", avg_s), errors="coerce").fillna(avg_s)
    gp_s = pd.to_numeric(out.get("GP", 15), errors="coerce").fillna(15.0).clip(lower=1.0)

    # Bayesian shrinkage toward season baseline based on sample size
    prior_k = 12.0
    w_form = (gp_s / (gp_s + prior_k)).clip(0.15, 0.70)
    regressed = (w_form * form_s) + ((1.0 - w_form) * avg_s)
    out["Regressed_FPTS"] = regressed.round(2)

    denom = avg_s.where(avg_s > 0.5, 0.5)
    ratio = (form_s - avg_s) / denom

    pos_col = next((c for c in ("Pos", "Position", "pos") if c in out.columns), None)
    role_col = next((c for c in ("Role", "role") if c in out.columns), None)
    sog_col = next((c for c in ("SOG_PG", "SOG/GP", "sog_pg") if c in out.columns), None)
    toi_col = next((c for c in ("toi_m", "TOI", "TOI_M") if c in out.columns), None)
    gaa_col = next((c for c in ("GAA", "g_gaa", "goalsAgainstAverage") if c in out.columns), None)
    sv_col = next((c for c in ("SV_Pct", "g_sv", "SV%", "savePct") if c in out.columns), None)
    sh_col = next((c for c in ("SH_Pct", "S%", "Shooting_Pct") if c in out.columns), None)
    pdo_col = next((c for c in ("PDO", "oiPDO") if c in out.columns), None)
    intel_s = out.get("Intel", "").astype(str) if "Intel" in out.columns else pd.Series("", index=out.index)
    starts_s = pd.to_numeric(out.get("Starts_ThisWk", 0), errors="coerce").fillna(0.0)

    signals = []
    for idx in out.index:
        r = float(ratio.loc[idx])
        pos = str(out.loc[idx, pos_col]).upper() if pos_col else ""
        role = str(out.loc[idx, role_col]).upper() if role_col else ""
        combined_tag = f"{pos} {role}"

        is_g = ("GOALIE" in combined_tag) or (pos.strip() == "G") or ("/G" in pos) or ("G/" in pos)
        is_d = (not is_g) and (("DEFENSE" in combined_tag) or (pos.strip() == "D") or ("/D" in pos) or ("D/" in pos))

        tag = "NEUTRAL"

        if is_g:
            gaa_val = pd.to_numeric(out.loc[idx, gaa_col], errors="coerce") if gaa_col else None
            sv_raw = pd.to_numeric(out.loc[idx, sv_col], errors="coerce") if sv_col else None
            sv_val = (sv_raw / 100.0) if (sv_raw is not None and pd.notna(sv_raw) and sv_raw > 1.5) else sv_raw
            st_wk = float(starts_s.loc[idx])

            good_sv = (sv_val is not None and pd.notna(sv_val) and sv_val >= 0.895)
            poor_sv = (sv_val is not None and pd.notna(sv_val) and sv_val < 0.890)
            good_gaa = (gaa_val is not None and pd.notna(gaa_val) and gaa_val <= 2.90)
            poor_gaa = (gaa_val is not None and pd.notna(gaa_val) and gaa_val >= 3.25)

            has_eff = good_sv or good_gaa
            has_work = st_wk >= 2

            if r >= 0.20:
                tag = "REAL BREAKOUT (HOLD)" if (has_work and has_eff) else "SELL-HIGH / HOT STREAK"
            elif r <= -0.18:
                if has_work and (has_eff or (sv_val is None and gaa_val is None)):
                    tag = "BUY-LOW / VOLUME REBOUND"
                elif poor_sv or poor_gaa or st_wk <= 1:
                    tag = "COLD / LOW VOL"
        else:
            intel = str(intel_s.loc[idx])
            is_pp1 = "PP1" in intel
            is_hot_sh = "HotSH" in intel

            sog_val = pd.to_numeric(out.loc[idx, sog_col], errors="coerce") if sog_col else None
            toi_val = pd.to_numeric(out.loc[idx, toi_col], errors="coerce") if toi_col else None

            sog_hi = 1.8 if is_d else 2.5
            sog_lo = 1.3 if is_d else 2.2
            toi_hi = 21.0 if is_d else 18.0

            has_sog = sog_val is not None and pd.notna(sog_val)
            has_toi = toi_val is not None and pd.notna(toi_val)
            has_vol_cols = has_sog or has_toi or ("PP1" in intel) or ("PP2" in intel)

            has_high_vol = bool(
                is_pp1
                or (has_sog and sog_val >= sog_hi)
                or (has_toi and toi_val >= toi_hi)
            )
            has_low_vol = bool(
                (has_sog and sog_val < sog_lo)
                and not is_pp1
            )

            if r >= 0.15:
                if is_hot_sh and has_low_vol:
                    tag = "UNSUSTAINABLE HEATER (FADE)"
                elif has_high_vol and not is_hot_sh:
                    tag = "REAL BREAKOUT (HOLD)"
                elif r >= 0.25 or is_hot_sh:
                    tag = "SELL-HIGH / HOT STREAK"
            elif r <= -0.15:
                if has_high_vol:
                    tag = "BUY-LOW / VOLUME REBOUND"
                elif not has_vol_cols and float(starts_s.loc[idx]) >= 2:
                    tag = "BUY-LOW / VOLUME REBOUND"
                else:
                    tag = "COLD / LOW VOL"

            if sh_col is not None:
                sh = pd.to_numeric(out.loc[idx, sh_col], errors="coerce")
                if pd.notna(sh):
                    if sh >= (9.5 if is_d else 18.0) and r > 0.10:
                        tag = "HOT S% (FADE)"
                    elif sh <= (3.0 if is_d else 6.5) and r < -0.05:
                        tag = "LOW S% (REBOUND)"

            if pdo_col is not None:
                pdo = pd.to_numeric(out.loc[idx, pdo_col], errors="coerce")
                if pd.notna(pdo):
                    if pdo >= 103.5:
                        tag = "HIGH PDO (FADE)"
                    elif pdo <= 96.5:
                        tag = "LOW PDO (REBOUND)"

        signals.append(tag)

    out["Streak_Signal"] = signals
    return out

# [SCHEDULE_EFFICIENCY_V1]
def _apply_schedule_efficiency(df):
    """
    Compressed-week schedule-efficiency adjustment for free agents:
    weights open-slot / off-night games and goalie start volume with a
    clamped multiplier (0.92x - 1.10x) before re-sorting.
    """
    if df is None or getattr(df, "empty", True):
        return df
    import pandas as pd
    out = df.copy()
    if "WarRoom_Score" not in out.columns:
        return out

    ws = pd.to_numeric(out["WarRoom_Score"], errors="coerce")
    mult = pd.Series(1.0, index=out.index, dtype="float64")

    if "Starts_ThisWk" in out.columns:
        st = pd.to_numeric(out["Starts_ThisWk"], errors="coerce").fillna(0.0)
        pos_s = out.get("Pos", "").astype(str).str.upper() if "Pos" in out.columns else pd.Series("", index=out.index)
        role_s = out.get("Role", "").astype(str).str.upper() if "Role" in out.columns else pd.Series("", index=out.index)
        combined = pos_s + " " + role_s
        is_g = combined.str.contains("GOALIE|\bG\b|/G|G/", regex=True)
        mult = mult.where(~(is_g & (st >= 2)), mult * 1.04)
        mult = mult.where(~(is_g & (st == 0)), mult * 0.95)

    for col in ("OffNight_Games", "Open_Slot_Games", "Eff_Games", "NextWk_Off"):
        if col in out.columns:
            eff = pd.to_numeric(out[col], errors="coerce").fillna(0.0)
            mult = mult * (1.0 + (eff.clip(0, 4) * 0.015))
            break

    mult = mult.clip(0.92, 1.10)
    out["Sched_Eff_Mult"] = mult.round(3)
    out["WarRoom_Score"] = (ws * mult).round(2)
    return out

try:
    if "fa_df" in locals():
        fa_df = _apply_schedule_efficiency(fa_df)
    if "actionable_fa" in locals():
        actionable_fa = _apply_schedule_efficiency(actionable_fa)
        if actionable_fa is not None and not actionable_fa.empty and "WarRoom_Score" in actionable_fa.columns:
            actionable_fa = actionable_fa.sort_values("WarRoom_Score", ascending=False).reset_index(drop=True)
except Exception:
    pass

# [WIRE_OVERRIDE_GUARD_V1]
if 'wr_apply_wire_injury_overrides' not in globals():
    def wr_apply_wire_injury_overrides(df, _inj_map=None):
        return df
