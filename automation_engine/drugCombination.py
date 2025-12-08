import re
from typing import Dict, Optional

# -----------------------------------------------------------------------------
# Constants & precompiled regexes
# -----------------------------------------------------------------------------
MASS_UNITS = r"(mg|g|mcg|µg|ug|iu|meq|mmol|%)"
VOLUME_UNITS = r"(ml|l|dl)"
AREA_MASS_UNITS = r"(g|cm2|cm²)"
COUNT_UNITS = r"(actuation|spray|drop|puff|tablet|tab|capsule|cap|suppository|sachet|patch|unit|u|dose)"

# Pattern for multiple components: "500mg/125mg", "5%/10%", "500mg+125mg"
RE_MULTI_COMPONENTS = re.compile(
    rf"(\d+(?:\.\d+)?)\s*{MASS_UNITS}\s*([/+])\s*(\d+(?:\.\d+)?)\s*{MASS_UNITS}",
    re.I
)

# Pattern for concentration (single component): "10mg/ml", "5mg/actuation", "2%w/w"
RE_CONCENTRATION = re.compile(
    rf"(\d+(?:\.\d+)?)\s*{MASS_UNITS}\s*/\s*(\d*(?:\.\d+)?)\s*({VOLUME_UNITS}|{COUNT_UNITS}|{AREA_MASS_UNITS})",
    re.I
)

# Pattern to find all numeric + unit pairs
RE_NUMERIC_UNITS = re.compile(
    rf"(\d+(?:\.\d+)?)\s*({MASS_UNITS}|{VOLUME_UNITS}|%)",
    re.I
)

# Pattern for ratio-like strength without explicit units on denominator: "5/10"
RE_NUMERIC_RATIO = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", re.I)

RE_MULTI_SPACE = re.compile(r"\s+")


# -----------------------------------------------------------------------------
# Helper functions
# -----------------------------------------------------------------------------
def _normalize(s: str) -> str:
    """Normalize whitespace in string."""
    return RE_MULTI_SPACE.sub(" ", (s or "").strip())


def _count_mass_components(strength: str) -> int:
    """
    Count distinct mass/percent values in strength string.
    Excludes denominators in concentration formats (e.g., "/ml" in "10mg/ml").
    """
    # Find all mass/percent values
    all_matches = RE_NUMERIC_UNITS.findall(strength)

    # Filter out values that are part of concentration denominators
    concentrations = RE_CONCENTRATION.findall(strength)
    denominator_positions = set()

    for match in concentrations:
        # match[1] is the denominator numeric value (could be empty)
        # match[2] is the denominator unit (ml, actuation, etc.)
        if match[1]:  # If there's a numeric value in denominator
            denominator_positions.add(match[1])

    # Count only numerators (exclude denominators)
    mass_count = 0
    for value, unit in all_matches:
        # Skip if this is a volume/count unit (denominator)
        if re.match(rf"^({VOLUME_UNITS}|{COUNT_UNITS})$", unit, re.I):
            continue
        # Skip if this value appears in a denominator
        if value not in denominator_positions:
            mass_count += 1

    return mass_count


# -----------------------------------------------------------------------------
# Main classifier - Strength-based only
# -----------------------------------------------------------------------------
def classify_combination_by_strength(
        strength: str,
        logger,
        generic_name: Optional[str] = None,
) -> Dict:
    """
    Classify a drug as fixed-dose combination using ONLY the strength string.

    Args:
        strength: Drug strength (e.g., "500mg/125mg", "10mg/ml", "50mg")
        generic_name: Optional name for logging context only
        logger: list = None

    Returns:
        Dict with keys:
            - is_combination: bool
            - confidence: float (0.0 to 1.0)
            - reason: str
            - component_count: int (estimated number of active ingredients)
    """
    strn = _normalize(strength)

    if not strn:
        return {
            "is_combination": False,
            "confidence": 0.0,
            "reason": "Empty strength string.",
            "component_count": 0
        }

    log_context = f"{generic_name} - " if generic_name else ""

    # -------------------------------------------------------------------------
    # Rule 1: Multiple mass components with explicit separator (HIGHEST PRIORITY)
    # Examples: "500mg/125mg", "5%+10%", "250mcg/50mcg"
    # -------------------------------------------------------------------------
    multi_match = RE_MULTI_COMPONENTS.search(strn)
    if multi_match:
        component_count = _count_mass_components(strn)
        result = {
            "is_combination": True,
            "confidence": 0.98,
            "reason": "Multiple mass/percent values separated by '/' or '+' (e.g., 500mg/125mg).",
            "component_count": max(component_count, 2)
        }
        logger.info(f"[COMBO] {log_context}{strn} | {result}")
        return result

    # -------------------------------------------------------------------------
    # Rule 2: Check for concentration format (EXCLUSION RULE)
    # Examples: "10mg/ml", "200mcg/actuation", "5mg/g", "2%w/w"
    # -------------------------------------------------------------------------
    conc_match = RE_CONCENTRATION.search(strn)
    if conc_match:
        result = {
            "is_combination": False,
            "confidence": 0.95,
            "reason": "Strength represents concentration (mass per volume/count/area), not multiple actives.",
            "component_count": 1
        }
        logger.info(f"[SINGLE] {log_context}{strn} | {result}")
        return result

    # -------------------------------------------------------------------------
    # Rule 3: Multiple mass values without clear separator
    # Examples: "500mg 125mg", "50 mg 12.5 mg"
    # -------------------------------------------------------------------------
    component_count = _count_mass_components(strn)
    if component_count >= 2:
        result = {
            "is_combination": True,
            "confidence": 0.85,
            "reason": f"Found {component_count} distinct mass/percent values suggesting multiple actives.",
            "component_count": component_count
        }
        logger.info(f"[COMBO] {log_context}{strn} | {result}")
        return result

    # -------------------------------------------------------------------------
    # Rule 4: Numeric ratio without units (AMBIGUOUS - lean toward combination)
    # Examples: "5/10", "100/25"
    # Only if no other patterns matched
    # -------------------------------------------------------------------------
    if RE_NUMERIC_RATIO.search(strn) and not RE_NUMERIC_UNITS.search(strn):
        result = {
            "is_combination": True,
            "confidence": 0.60,
            "reason": "Numeric ratio without units may indicate multiple components.",
            "component_count": 2
        }
        logger.info(f"[COMBO?] {log_context}{strn} | {result}")
        return result

    # -------------------------------------------------------------------------
    # Rule 5: Default to single component
    # -------------------------------------------------------------------------
    result = {
        "is_combination": False,
        "confidence": 0.80,
        "reason": "Single mass/percent value detected, no evidence of combination.",
        "component_count": 1
    }
    logger.info(f"[SINGLE] {log_context}{strn} | {result}")
    return result


# Backward compatibility wrapper
def classify_fixed_dose_combo(generic_name: str, strength: str, logger) -> bool:
    """Legacy function - returns bool for backward compatibility."""
    result = classify_combination_by_strength(strength, logger, generic_name)
    return result["is_combination"]
