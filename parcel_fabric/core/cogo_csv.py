"""Read traverse courses from the COGO Workbench CSV format."""

import csv
import math
import re

from . import cogo as C
from . import units as U


HEADERS = ["kind", "direction", "distance", "radius", "measure", "side", "basis"]
CURVE_BASES = {"Chord": C.DIR_CHORD, "Tangent": C.DIR_TANGENT}
ANGLE = re.compile(r"""(\d+(?:\.\d+)?)(?:[\s:°-]+(\d+(?:\.\d+)?)(?:[\s:'′-]+(\d+(?:\.\d+)?))?[\s"″'′]*)?""")


def _angle(value):
    match = ANGLE.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid angle: {value!r}. Use decimal degrees or separated DMS.")
    degrees, minutes, seconds = (float(part or 0) for part in match.groups())
    if (not math.isfinite(degrees) or minutes >= 60 or seconds >= 60
            or (match[2] and not degrees.is_integer()) or (match[3] and not minutes.is_integer())):
        raise ValueError(f"Invalid degrees, minutes or seconds: {value!r}.")
    return U.dms_to_deg(degrees, minutes, seconds)


def _bearing(value):
    value = value.upper()
    if value in ("N", "E", "S", "W"):
        return U.parse_bearing(value)
    quadrant = re.fullmatch(r"([NS])\s*(.*?)\s*([EW])", value)
    if quadrant:
        start, angle, end = quadrant.groups()
        return U.parse_bearing(f"{start}{_angle(angle):.16f}{end}", packed_dms=False)
    azimuth = _angle(value)
    if azimuth > 360:
        raise ValueError("Azimuth must be between 0 and 360 degrees.")
    return math.radians(azimuth % 360)


def _length(value, factor, label):
    try:
        length = float(value) * factor
    except ValueError:
        raise ValueError(f"{label} must be a number.") from None
    if not math.isfinite(length) or length <= 0:
        raise ValueError(f"{label} must be positive and finite.")
    return length


def _course(row, factor):
    azimuth = _bearing(row["direction"])
    if row["kind"] == "Line":
        return C.Course(C.LINE, azimuth, _length(row["distance"], factor, "Distance"))
    if row["kind"] != "Curve":
        raise ValueError("Course type must be Line or Curve.")
    if row["side"] not in ("R", "L") or row["basis"] not in CURVE_BASES:
        raise ValueError("Curve side must be R or L and bearing basis must be Tangent or Chord.")
    radius = _length(row["radius"], factor, "Radius")
    measure = row["measure"]
    if measure == "Delta":
        arc = C.arc_length_from_delta(radius, math.radians(_angle(row["distance"])))
    elif measure == "Chord":
        chord = _length(row["distance"], factor, "Chord")
        if chord / 2 > radius:
            raise ValueError("Chord cannot exceed the diameter.")
        arc = C.arc_length_from_chord(radius, chord)
    elif measure == "Arc":
        arc = _length(row["distance"], factor, "Arc length")
    else:
        raise ValueError("Curve measure must be Arc, Chord or Delta.")
    return C.Course(C.CURVE, azimuth, None, radius if row["side"] == "R" else -radius,
                    arc, CURVE_BASES[row["basis"]])


def read_courses(stream, factor=1.0):
    """Read and validate the whole CSV before the caller replaces any courses."""
    reader = csv.DictReader(stream, strict=True)
    if reader.fieldnames != HEADERS:
        raise ValueError("CSV header must be: " + ",".join(HEADERS))
    courses = []
    for index, row in enumerate(reader, 1):
        if index > 10000:
            raise ValueError("CSV must contain 1–10000 courses.")
        try:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("CSV row has missing or extra columns.")
            course = _course({key: value.strip() for key, value in row.items()}, factor)
            course.validate()
        except ValueError as error:
            raise ValueError(f"Course {index}: {error}") from None
        courses.append(course)
    if not courses:
        raise ValueError("CSV must contain 1–10000 courses.")
    result = C.compute((0, 0), courses, close_to=False)
    if not math.isfinite(result.perimeter) or any(
            not all(math.isfinite(value) for value in leg.end) for leg in result.legs):
        raise ValueError("Traverse exceeds numeric range.")
    return courses
