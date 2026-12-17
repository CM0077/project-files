"""Fail closed outside the years verified against NSE equity circulars."""
VERIFIED_YEARS = {2026}


def session_status(day, holidays):
    if day.weekday() >= 5:
        return False, "Weekend (special sessions not scheduled)"
    if day.year not in VERIFIED_YEARS or not holidays:
        return False, "NSE equity holiday calendar not verified for this year"
    if day.isoformat() in holidays:
        return False, holidays[day.isoformat()]
    return True, "Scheduled regular NSE equity session"

