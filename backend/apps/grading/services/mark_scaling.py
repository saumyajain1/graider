"""Scale live and saved rubric rows without modifying the source data."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def scale_marks(value, old_max, new_max):
    if value is None:
        return None
    return (Decimal(value) * new_max / old_max).quantize(CENT, rounding=ROUND_HALF_UP)


def scale_criteria(rows, old_max, new_max):
    if not rows or old_max == new_max:
        return rows
    if not old_max or old_max < 0 or new_max <= 0:
        raise ValueError("Set positive question marks before adjusting the rubric.")

    # Allocate whole hundredths first. Largest remainders receive the spare
    # hundredths, with original criterion order breaking ties.
    points = [Decimal(row["max_points"]) for row in rows]
    total = sum(points)
    target = scale_marks(total, old_max, new_max)
    if target < len(rows) * CENT:
        raise ValueError("Each criterion needs at least 0.01 marks. Increase the question marks.")

    quotas = [point * new_max / (old_max * CENT) for point in points]
    units = [max(1, int(quota)) for quota in quotas]
    difference = int(target / CENT) - sum(units)
    while difference:
        if difference > 0:
            index = max(range(len(rows)), key=lambda i: quotas[i] - units[i])
            units[index] += 1
            difference -= 1
        else:
            index = max(
                (i for i in range(len(rows)) if units[i] > 1),
                key=lambda i: units[i] - quotas[i],
            )
            units[index] -= 1
            difference += 1

    adjusted = []
    for row, count in zip(rows, units):
        maximum = count * CENT
        updated = {**row, "max_points": str(maximum)}
        if row.get("score") is not None:
            award = Decimal(row["score"])
            scaled = scale_marks(award, old_max, new_max)
            if award == Decimal(row["max_points"]):
                scaled = maximum
            updated["score"] = str(min(maximum, scaled))
        adjusted.append(updated)
    return adjusted
