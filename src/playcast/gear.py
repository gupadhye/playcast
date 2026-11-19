"""Gear suggestions based on the sport and the conditions."""

from __future__ import annotations

from .scoring import normalize_sport


def wetsuit_for(water_f: float) -> str:
    if water_f < 52:
        return "5/4 mm hooded wetsuit, booties and gloves"
    if water_f < 58:
        return "4/3 mm wetsuit (booties if you run cold)"
    if water_f < 64:
        return "3/2 mm wetsuit"
    if water_f < 72:
        return "spring suit or 2 mm top"
    return "boardshorts or a swimsuit, plus a rash guard"


def gear_for(sport: str, hour: dict) -> list[str]:
    sport = normalize_sport(sport)
    tips: list[str] = []
    temp = hour.get("feels_like_f") if hour.get("feels_like_f") is not None else hour.get("temp_f")
    uv = hour.get("uv_index") or 0
    rain = hour.get("precip_prob_pct") or 0
    wind = hour.get("wind_mph") or 0
    aqi = hour.get("aqi")

    if sport == "surfing":
        water = hour.get("water_temp_f")
        if water is not None:
            tips.append(f"Water is {round(water)}°F: {wetsuit_for(water)}.")
        wave = hour.get("wave_ft")
        if wave is not None and wave >= 8:
            tips.append(f"Waves around {round(wave)} ft: bring a longer/step-up board and know your limits.")
        elif wave is not None and wave < 3:
            tips.append("Small waves: a longboard or foamie will catch more.")
    elif temp is not None:
        if temp < 40:
            tips.append("Cold: thermal base layer, gloves and a hat or ear warmer.")
        elif temp < 55:
            tips.append("Cool: long sleeves or a light jacket you can shed once warm.")
        elif temp > 85:
            tips.append("Hot: light breathable clothing and extra water (and electrolytes).")

    if sport == "cycling":
        if wind >= 12:
            tips.append(f"Wind {round(wind)} mph: plan to ride out into the wind and home with a tailwind.")
        if rain >= 30:
            tips.append("Rain possible: fenders, a rain shell, and lights for visibility.")
        if hour.get("is_day") == 0:
            tips.append("Dark: front and rear lights are a must.")
    if sport == "running":
        if hour.get("is_day") == 0:
            tips.append("Dark: wear something reflective or a headlamp.")
        if (hour.get("humidity_pct") or 0) > 75 and (temp or 0) > 70:
            tips.append("Humid: slow your pace and hydrate before you head out.")
    if sport == "soccer":
        if rain >= 40:
            tips.append("Wet field likely: soft-ground cleats (or studs) and a spare pair of socks.")
        if (temp or 0) > 80:
            tips.append("Hot: drink water before kickoff and plan water breaks.")
        if hour.get("is_day") == 0:
            tips.append("Dark: pick a lit field.")
    if sport in ("tennis", "pickleball"):
        if uv >= 6 or (temp or 0) > 80:
            tips.append("Hat or visor and sunglasses for serving into the sun.")
        if wind >= 10:
            tips.append("Windy: use heavier outdoor balls and play the wind (lob with it, drive into it).")

    if uv >= 6 and hour.get("is_day"):
        tips.append(f"UV index {round(uv)}: SPF 30+ sunscreen{' (reef-safe)' if sport == 'surfing' else ''}.")
    if aqi is not None and aqi > 100:
        tips.append(f"AQI {round(aqi)} is unhealthy for sensitive groups: consider going indoors or shortening the session.")
    if not tips:
        tips.append("Conditions are mild: your usual kit is fine.")
    return tips
