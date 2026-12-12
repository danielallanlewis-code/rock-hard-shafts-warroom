import os
import sys
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine import (
    load_config,
    get_nhl_schedule_matrix,
    fetch_espn_league_meta,
    fetch_nhl_intelligence_maps,
    fetch_starting_goalies_map,
)
from espn_api.hockey import League


def send_windows_toast(title, message):
    safe_title = title.replace('"', "'").replace("`", "")
    safe_msg = message.replace('"', "'").replace("`", "")
    ps_script = f'''
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
    $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $textNodes = $template.GetElementsByTagName("text")
    $textNodes.Item(0).AppendChild($template.CreateTextNode("{safe_title}")) > $null
    $textNodes.Item(1).AppendChild($template.CreateTextNode("{safe_msg}")) > $null
    $toast = [Windows.UI.Notifications.ToastNotification]::new($template)
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("Rock Hard Shafts War Room").Show($toast)
    '''
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True)


def run_morning_briefing():
    tz_et = ZoneInfo("America/New_York")
    now_et = datetime.now(tz_et)
    cfg = load_config()

    games_by_date, active_days_this_week, _, puck_drop_str, _, rem_dates_this_wk, _, today_str, _ = get_nhl_schedule_matrix()
    used_adds, max_adds, _ = fetch_espn_league_meta(cfg, active_days_this_week)
    rem_adds = max(0, max_adds - used_adds)
    opp_mult_map, skater_deploy_map = fetch_nhl_intelligence_maps()
    goalie_start_map = fetch_starting_goalies_map()

    lg = League(league_id=cfg["league_id"], year=cfg["year"], espn_s2=cfg["espn_s2"], swid=cfg["swid"])
    my_team = next((t for t in lg.teams if t.team_id == cfg["team_id"]), None)
    if not my_team:
        return

    alerts = []
    ir_candidates = []
    goalie_notes = []

    for p in my_team.roster:
        p_name = getattr(p, "name", "")
        pkey = "".join(c for c in p_name.lower() if c.isalnum())
        pos = getattr(p, "position", "")
        inj = str(getattr(p, "injuryStatus", "ACTIVE") or "ACTIVE").upper()
        slot = str(getattr(p, "lineupSlot", "") or "")
        nhl_tm = getattr(p, "proTeam", "")
        plays_today = nhl_tm in games_by_date.get(today_str, {}).get("teams", set())

        if inj in ["IR", "OUT", "LTIR"] and slot != "IR":
            ir_candidates.append(f"{p_name} ({inj})")

        if pos == "G" and plays_today:
            st_lbl = goalie_start_map.get(pkey, "Unconfirmed")
            goalie_notes.append(f"{p_name}: {st_lbl}")

    if ir_candidates:
        alerts.append("IR Stash Open: " + ", ".join(ir_candidates))
    if goalie_notes:
        alerts.append("Goalies Today: " + " | ".join(goalie_notes))

    # Top waiver wire check (PP1 / TOI surge + remaining week games)
    top_fas = []
    for fa in lg.free_agents(size=60):
        fa_name = getattr(fa, "name", "")
        fa_key = "".join(c for c in fa_name.lower() if c.isalnum())
        fa_tm = getattr(fa, "proTeam", "")
        fa_pos = getattr(fa, "position", "")
        avg_pts = float(getattr(fa, "avg_points", 0) or 0)
        rem_gp = sum(1 for d in rem_dates_this_wk if fa_tm in games_by_date.get(d, {}).get("teams", set()))
        deploy = skater_deploy_map.get(fa_key, {})
        boost = float(deploy.get("boost", 1.0) or 1.0)
        tag = deploy.get("tag", "")
        proj_wk = round(avg_pts * rem_gp * boost, 1)
        if rem_gp >= 3 and proj_wk >= 8.5:
            top_fas.append((proj_wk, f"{fa_name} ({fa_tm} {fa_pos}, {rem_gp} GP, {proj_wk} proj{' ' + tag if tag else ''})"))

    top_fas.sort(reverse=True, key=lambda x: x[0])
    if top_fas and rem_adds > 0:
        alerts.append(f"Top Streamer ({rem_adds}/{max_adds} adds): " + top_fas[0][1])

    summary = f"[{now_et.strftime('%Y-%m-%d %I:%M %p EST')}] Lock: {puck_drop_str} | Adds: {used_adds}/{max_adds}\n"
    summary += ("\n".join(f"- {a}" for a in alerts) if alerts else "- No urgent IR or waiver triggers today.")

    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "morning_briefing.log")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(summary + "\n" + ("-" * 60) + "\n")

    print(summary)
    if alerts:
        send_windows_toast(f"War Room Briefing ({rem_adds} Adds Left)", " | ".join(alerts[:2]))


if __name__ == "__main__":
    run_morning_briefing()
