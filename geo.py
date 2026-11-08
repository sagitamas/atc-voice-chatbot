"""
geometry helpers
"""

from math import asin, atan2, cos, degrees, radians, sin, sqrt

EARTH_RADIUS_NM = 3440.065
LHBP = (47.4369, 19.2556)# Budapest Liszt Ferenc airport


def distance_bearing(lat, lon, ref=LHBP) -> tuple[float, int]:
    """determine the distance (NM) and bearing (degree) from a reference point to a given lat/lon"""
    la1, lo1, la2, lo2 = map(radians, (ref[0], ref[1], lat, lon))
    d = 2 * EARTH_RADIUS_NM * asin(sqrt(sin((la2 - la1) / 2) ** 2
                                        + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2))
    brg = degrees(atan2(sin(lo2 - lo1) * cos(la2),
                        cos(la1) * sin(la2) - sin(la1) * cos(la2) * cos(lo2 - lo1))) % 360
    return d, round(brg) % 360


def compass(bearing: float) -> str:
    """Bearing -> 8-point compass direction ('N', 'NE', …)."""
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][round(bearing / 45) % 8]
