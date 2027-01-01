"""Plain-English meanings for the numeric codes shown in the console (every code gets a tooltip)."""
from __future__ import annotations

GLOSSARY = {
    6711: ("F1 Race Weekend", "Push subscription: weekend-ahead, qualifying and race result. The same number is also the pull command's format ID (known clash, Roadmap R25)."),
    6712: ("F1 Race Weekend (greylist version)", "Greylist tier version of 6711."),
    6731: ("F1 Standings Update", "Push subscription: standings after each race (also a pull format ID)."),
    6741: ("F1 News Digest", "Inactive subscription (also the format ID of `f1 schedule`)."),
    7111: ("National Rugby - Next Match", "Push subscription: 7-day and 1-day previews."),
    7112: ("National Rugby - Next Match (greylist version)", "Greylist tier version of 7111."),
    7121: ("National Rugby - Result", "Push subscription: match result."),
    7131: ("National Rugby - News", "Inactive subscription."),
    7501: ("Morning reminder (Admin)", "07:00 daily. NOT wired: nothing schedules it today."),
    7502: ("Morning reminder (Adult2)", "NOT wired."),
    7503: ("Morning reminder (Child1)", "NOT wired."),
    7511: ("Weekly summary (Admin)", "Sunday 18:00. NOT wired."),
    7512: ("Weekly summary (Adult2)", "NOT wired."),
    7513: ("Weekly summary (Child1)", "NOT wired."),
    7601: ("Team selection alert (Admin)", "Sent when a new team sheet appears. Wired."),
    7602: ("Team selection alert (Adult2)", "Wired."),
    7603: ("Team selection alert (Child1)", "Wired."),
    7611: ("Fixture alert (Admin)", "Eve of a match. Wired."),
    7612: ("Fixture alert (Adult2)", "Wired."),
    7613: ("Fixture alert (Child1)", "Wired."),
    7621: ("NAS mount failure alert", "Ops alert. Admin only. The builder asks for a data source no contact has, so it reaches nobody today."),
    7631: ("Watchdog health alert", "Ops alert. Admin only (decision D9). The builder reaches nobody today; Admin is alerted by the watchdog directly."),
    7641: ("Collector failure alert", "Ops alert. Admin only."),
}
OPS_ALERT_CODES = (7621, 7631, 7641)


def as_dict():
    return {str(k): {"name": v[0], "note": v[1], "ops_alert": k in OPS_ALERT_CODES} for k, v in GLOSSARY.items()}
