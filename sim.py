import json
import random
import time
from collections import deque
from datetime import datetime

import paho.mqtt.client as mqtt


BROKER = "localhost"
PORT = 1883
INTERVAL_SECONDS = 30
STEPS_PER_DAY = int((24 * 60 * 60) / INTERVAL_SECONDS)
INCLUDE_SIM_LABELS = False

# How many telemetry steps to keep in rolling history per pet
HISTORY_WINDOW = 120  # ~1 hour at 30s intervals


# ---------------------------------------------------------------------------
# Breed definitions with physiological modifiers
# ---------------------------------------------------------------------------

DOG_BREEDS = [
    {"breed": "labrador",     "size_override": "large",  "hr_factor": 1.00, "temp_offset": 0.00, "activity_bias": 1.05},
    {"breed": "bulldog",      "size_override": "medium", "hr_factor": 1.08, "temp_offset": 0.10, "activity_bias": 0.80},
    {"breed": "greyhound",    "size_override": "large",  "hr_factor": 0.88, "temp_offset": -0.05, "activity_bias": 1.10},
    {"breed": "chihuahua",    "size_override": "small",  "hr_factor": 1.18, "temp_offset": 0.05, "activity_bias": 1.00},
    {"breed": "golden_retriever", "size_override": "large", "hr_factor": 0.97, "temp_offset": 0.00, "activity_bias": 1.08},
    {"breed": "poodle",       "size_override": "medium", "hr_factor": 1.02, "temp_offset": 0.00, "activity_bias": 1.05},
    {"breed": "boxer",        "size_override": "large",  "hr_factor": 1.05, "temp_offset": 0.08, "activity_bias": 1.12},
    {"breed": "mixed",        "size_override": None,     "hr_factor": 1.00, "temp_offset": 0.00, "activity_bias": 1.00},
]

CAT_BREEDS = [
    {"breed": "persian",      "size_override": "medium", "hr_factor": 1.05, "temp_offset": 0.05, "activity_bias": 0.80},
    {"breed": "siamese",      "size_override": "small",  "hr_factor": 0.98, "temp_offset": 0.00, "activity_bias": 1.15},
    {"breed": "maine_coon",   "size_override": "large",  "hr_factor": 0.95, "temp_offset": -0.05, "activity_bias": 1.05},
    {"breed": "bengal",       "size_override": "medium", "hr_factor": 0.97, "temp_offset": 0.00, "activity_bias": 1.20},
    {"breed": "british_shorthair", "size_override": "medium", "hr_factor": 1.03, "temp_offset": 0.05, "activity_bias": 0.90},
    {"breed": "mixed",        "size_override": None,     "hr_factor": 1.00, "temp_offset": 0.00, "activity_bias": 1.00},
]


# ---------------------------------------------------------------------------
# Disease profiles — mapped to realistic clinical presentations
# ---------------------------------------------------------------------------

DISEASE_PROFILES = {
    # ---- Previously generic profiles, now clinically mapped ----

    # Infectious / inflammatory (e.g. parvovirus, distemper, FIP)
    "infectious_disease": {
        "species": ["dog", "cat"],
        "temp_delta_c": (0.8, 2.2),          # high fever
        "hr_delta_bpm": (10, 30),             # tachycardia
        "activity_multiplier": (0.25, 0.65),  # marked lethargy
        "appetite_multiplier": (0.10, 0.50),  # significant anorexia
        "hydration_multiplier": (0.20, 0.60), # reduced drinking
        "state_bias": {"sleeping": 1.40, "resting": 1.25, "walking": 0.65, "playing": 0.40},
        "duration_steps": (700, 5200),
        "base_daily_start_rate": 0.005,
        "contagion_radius": 3,               # can spread to nearby pets
    },

    # Chronic kidney disease (CKD) — more common in cats/senior dogs
    "renal_disease": {
        "species": ["dog", "cat"],
        "temp_delta_c": (-0.3, 0.4),          # mild or sub-normal temp
        "hr_delta_bpm": (5, 18),
        "activity_multiplier": (0.40, 0.75),
        "appetite_multiplier": (0.30, 0.70),  # chronic inappetence
        "hydration_multiplier": (1.40, 2.20), # polydipsia (drinks more)
        "state_bias": {"sleeping": 1.30, "resting": 1.20, "walking": 0.72, "playing": 0.50},
        "duration_steps": (2000, 10000),       # chronic — long duration
        "base_daily_start_rate": 0.003,
        "contagion_radius": 0,
    },

    # Cardiac disease (e.g. DCM in large dogs, HCM in cats)
    "cardiac_disease": {
        "species": ["dog", "cat"],
        "temp_delta_c": (0.0, 0.3),
        "hr_delta_bpm": (15, 45),             # arrhythmia / tachycardia
        "activity_multiplier": (0.30, 0.70),
        "appetite_multiplier": (0.50, 0.85),
        "hydration_multiplier": (0.80, 1.10),
        "state_bias": {"sleeping": 1.20, "resting": 1.30, "walking": 0.65, "playing": 0.38},
        "duration_steps": (3000, 15000),
        "base_daily_start_rate": 0.002,
        "contagion_radius": 0,
    },

    # Gastrointestinal upset (e.g. gastroenteritis, pancreatitis)
    "gastrointestinal": {
        "species": ["dog", "cat"],
        "temp_delta_c": (0.3, 1.2),
        "hr_delta_bpm": (5, 20),
        "activity_multiplier": (0.45, 0.80),
        "appetite_multiplier": (0.05, 0.40),  # near-complete anorexia
        "hydration_multiplier": (0.30, 0.80),
        "state_bias": {"sleeping": 1.25, "resting": 1.20, "walking": 0.80, "playing": 0.55},
        "duration_steps": (400, 2000),
        "base_daily_start_rate": 0.006,
        "contagion_radius": 0,
    },

    # Anxiety / arousal (e.g. separation anxiety, noise phobia)
    "anxiety_arousal": {
        "species": ["dog", "cat"],
        "temp_delta_c": (0.0, 0.5),
        "hr_delta_bpm": (12, 38),
        "activity_multiplier": (0.70, 1.10),
        "appetite_multiplier": (0.60, 0.95),
        "hydration_multiplier": (0.80, 1.05),
        "state_bias": {"sleeping": 0.80, "resting": 1.15, "walking": 1.10, "playing": 0.80},
        "duration_steps": (300, 2200),
        "base_daily_start_rate": 0.004,
        "contagion_radius": 0,
    },

    # Hypothyroidism (dogs) / Hyperthyroidism (cats)
    "thyroid_disorder": {
        "species": ["dog", "cat"],
        "temp_delta_c": (-0.4, 0.6),          # hypo→low temp, hyper→elevated
        "hr_delta_bpm": (-10, 25),
        "activity_multiplier": (0.35, 0.80),
        "appetite_multiplier": (0.50, 1.60),  # hyper→polyphagia
        "hydration_multiplier": (0.90, 1.30),
        "state_bias": {"sleeping": 1.15, "resting": 1.10, "walking": 0.85, "playing": 0.70},
        "duration_steps": (4000, 20000),       # chronic
        "base_daily_start_rate": 0.002,
        "contagion_radius": 0,
    },

    # Fatigue / post-exercise (retained from original, renamed)
    "fatigue_recovery": {
        "species": ["dog", "cat"],
        "temp_delta_c": (0.1, 0.8),
        "hr_delta_bpm": (4, 16),
        "activity_multiplier": (0.45, 0.78),
        "appetite_multiplier": (0.70, 1.00),
        "hydration_multiplier": (1.10, 1.50),  # increased thirst post-exercise
        "state_bias": {"sleeping": 1.20, "resting": 1.25, "walking": 0.72, "playing": 0.55},
        "duration_steps": (500, 2000),
        "base_daily_start_rate": 0.004,
        "contagion_radius": 0,
    },
}


# ---------------------------------------------------------------------------
# Helper: classify age / size
# ---------------------------------------------------------------------------

def classify_age_group(species, age_years):
    if species == "dog":
        if age_years <= 1:
            return "juvenile"
        if age_years >= 10:
            return "senior"
    else:
        if age_years <= 1:
            return "juvenile"
        if age_years >= 12:
            return "senior"
    return "adult"


def classify_size_group(species, weight_kg, size_override=None):
    if size_override:
        return size_override
    if species == "dog":
        if weight_kg < 10:
            return "small"
        if weight_kg < 25:
            return "medium"
        return "large"
    if weight_kg < 3.5:
        return "small"
    if weight_kg < 6.0:
        return "medium"
    return "large"


# ---------------------------------------------------------------------------
# Build pet profiles
# ---------------------------------------------------------------------------

def build_pet_profile(species, age_years, weight_kg, breed_info):
    age_group = classify_age_group(species, age_years)
    size_group = classify_size_group(species, weight_kg, breed_info.get("size_override"))

    if species == "dog":
        activity_factor = round(random.uniform(0.85, 1.15) * breed_info["activity_bias"], 2)
        morning_peak = random.randint(7, 10)
        evening_peak = random.randint(17, 21)
    else:
        activity_factor = round(random.uniform(0.75, 1.10) * breed_info["activity_bias"], 2)
        morning_peak = random.randint(5, 8)
        evening_peak = random.randint(19, 23)

    # Baseline appetite and hydration (0.0–1.0 normalized scale)
    baseline_appetite = round(random.uniform(0.75, 1.0), 2)
    baseline_hydration = round(random.uniform(0.75, 1.0), 2)

    return {
        "age_group": age_group,
        "size_group": size_group,
        "activity_factor": activity_factor,
        "circadian_shift_h": random.randint(-2, 2),
        "routine_peaks": [morning_peak, evening_peak],
        "baseline_temp_offset_c": round(random.uniform(-0.25, 0.25) + breed_info["temp_offset"], 2),
        "baseline_hr_factor": round(random.uniform(0.92, 1.08) * breed_info["hr_factor"], 3),
        "baseline_appetite": baseline_appetite,
        "baseline_hydration": baseline_hydration,
    }


def build_pets(num_dogs=20, num_cats=20):
    pets = []

    for i in range(1, num_dogs + 1):
        age_years = random.randint(1, 14)
        weight_kg = round(random.uniform(5.0, 40.0), 1)
        breed_info = random.choice(DOG_BREEDS)
        profile = build_pet_profile("dog", age_years, weight_kg, breed_info)
        pets.append({
            "pet_id": f"dog_{i:03d}",
            "species": "dog",
            "breed": breed_info["breed"],
            "age_years": age_years,
            "weight_kg": weight_kg,
            **profile,
        })

    for i in range(1, num_cats + 1):
        age_years = random.randint(1, 18)
        weight_kg = round(random.uniform(2.5, 8.0), 1)
        breed_info = random.choice(CAT_BREEDS)
        profile = build_pet_profile("cat", age_years, weight_kg, breed_info)
        pets.append({
            "pet_id": f"cat_{i:03d}",
            "species": "cat",
            "breed": breed_info["breed"],
            "age_years": age_years,
            "weight_kg": weight_kg,
            **profile,
        })

    return pets


PETS = build_pets(num_dogs=50, num_cats=30)  # total 80 pets

# Quick lookup by pet_id
PETS_BY_ID = {p["pet_id"]: p for p in PETS}

# Per-pet runtime state
PET_RUNTIME = {}

# Per-pet rolling telemetry history  {pet_id: deque([payload, ...])}
PET_HISTORY = {}


# ---------------------------------------------------------------------------
# Species-specific physiological ranges
# ---------------------------------------------------------------------------

SPECIES_PROFILE = {
    "dog": {
        "temp_c": (38.3, 39.2),
        "heart_rate": {
            "sleeping": (55, 80),
            "resting":  (70, 105),
            "walking":  (95, 130),
            "playing":  (120, 170),
        },
        "base_activity_bias": {"sleeping": 0.12, "resting": 0.45, "walking": 0.28, "playing": 0.15},
        "state_duration_steps": {
            "sleeping": (20, 80),
            "resting":  (6, 30),
            "walking":  (3, 14),
            "playing":  (2, 10),
        },
        "transition": {
            "sleeping": {"sleeping": 0.72, "resting": 0.23, "walking": 0.04, "playing": 0.01},
            "resting":  {"sleeping": 0.18, "resting": 0.48, "walking": 0.24, "playing": 0.10},
            "walking":  {"sleeping": 0.04, "resting": 0.48, "walking": 0.30, "playing": 0.18},
            "playing":  {"sleeping": 0.02, "resting": 0.45, "walking": 0.40, "playing": 0.13},
        },
    },
    "cat": {
        "temp_c": (38.0, 39.1),
        "heart_rate": {
            "sleeping": (110, 145),
            "resting":  (140, 175),
            "walking":  (165, 205),
            "playing":  (190, 240),
        },
        "base_activity_bias": {"sleeping": 0.20, "resting": 0.50, "walking": 0.20, "playing": 0.10},
        "state_duration_steps": {
            "sleeping": (18, 90),
            "resting":  (8, 36),
            "walking":  (2, 10),
            "playing":  (1, 8),
        },
        "transition": {
            "sleeping": {"sleeping": 0.76, "resting": 0.20, "walking": 0.03, "playing": 0.01},
            "resting":  {"sleeping": 0.20, "resting": 0.47, "walking": 0.22, "playing": 0.11},
            "walking":  {"sleeping": 0.06, "resting": 0.51, "walking": 0.27, "playing": 0.16},
            "playing":  {"sleeping": 0.03, "resting": 0.50, "walking": 0.34, "playing": 0.13},
        },
    },
}


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def weighted_choice(weights):
    states = list(weights.keys())
    probs = list(weights.values())
    return random.choices(states, probs, k=1)[0]


def smooth_metric(previous_value, new_value, alpha=0.35):
    if previous_value is None:
        return new_value
    return previous_value + alpha * (new_value - previous_value)


# ---------------------------------------------------------------------------
# Time-of-day & routine helpers
# ---------------------------------------------------------------------------

def time_of_day_bias(species, hour):
    if species == "dog":
        if 7 <= hour <= 20:
            return {"sleeping": 0.8, "resting": 1.0, "walking": 1.2, "playing": 1.2}
        return {"sleeping": 1.3, "resting": 1.1, "walking": 0.7, "playing": 0.6}
    else:
        if 6 <= hour <= 9 or 18 <= hour <= 23:
            return {"sleeping": 0.8, "resting": 0.9, "walking": 1.3, "playing": 1.4}
        if 0 <= hour <= 4:
            return {"sleeping": 0.9, "resting": 0.9, "walking": 1.2, "playing": 1.2}
        return {"sleeping": 1.2, "resting": 1.1, "walking": 0.8, "playing": 0.8}


def shifted_hour(base_hour, shift_h):
    return (base_hour + shift_h) % 24


def routine_peak_bias(hour, peaks):
    bias = 1.0
    for peak in peaks:
        distance = min((hour - peak) % 24, (peak - hour) % 24)
        if distance <= 1:
            bias += 0.22
        elif distance <= 2:
            bias += 0.10
    return bias


# ---------------------------------------------------------------------------
# Age / size activity adjustment
# ---------------------------------------------------------------------------

def activity_adjustment_for_profile(pet):
    age_group = pet["age_group"]
    size_group = pet["size_group"]

    adjust = {"sleeping": 1.0, "resting": 1.0, "walking": 1.0, "playing": 1.0}

    if age_group == "juvenile":
        adjust["sleeping"] *= 0.90
        adjust["resting"]  *= 0.95
        adjust["walking"]  *= 1.12
        adjust["playing"]  *= 1.25
    elif age_group == "senior":
        adjust["sleeping"] *= 1.18
        adjust["resting"]  *= 1.15
        adjust["walking"]  *= 0.78
        adjust["playing"]  *= 0.62

    if pet["species"] == "dog":
        if size_group == "large":
            adjust["sleeping"] *= 1.08
            adjust["resting"]  *= 1.05
            adjust["walking"]  *= 0.90
            adjust["playing"]  *= 0.82
        elif size_group == "small":
            adjust["sleeping"] *= 0.92
            adjust["resting"]  *= 0.95
            adjust["walking"]  *= 1.10
            adjust["playing"]  *= 1.15

    return adjust


# ---------------------------------------------------------------------------
# Disease / anomaly engine
# ---------------------------------------------------------------------------

def disease_intensity_curve(progress):
    """Ramp-up → plateau → ramp-down."""
    if progress <= 0.25:
        return progress / 0.25
    if progress <= 0.70:
        return 1.0
    return max(0.0, (1.0 - progress) / 0.30)


def disease_risk_multiplier(pet):
    mult = 1.0
    if pet["age_group"] == "senior":
        mult *= 1.9
    elif pet["age_group"] == "juvenile":
        mult *= 1.2
    if pet["species"] == "dog" and pet["size_group"] == "large":
        mult *= 1.15
    return mult


def eligible_diseases(pet):
    """Return disease profiles valid for this pet's species."""
    return {
        name: model
        for name, model in DISEASE_PROFILES.items()
        if pet["species"] in model["species"]
    }


def maybe_start_disease_episode(pet, runtime):
    if runtime.get("disease") is not None:
        return

    risk = disease_risk_multiplier(pet)
    eligible = eligible_diseases(pet)
    weighted_rates = {
        name: model["base_daily_start_rate"] * risk
        for name, model in eligible.items()
    }
    total_daily_rate = sum(weighted_rates.values())
    if random.random() >= (total_daily_rate / STEPS_PER_DAY):
        return

    disease_name = weighted_choice(weighted_rates)
    model = eligible[disease_name]
    min_steps, max_steps = model["duration_steps"]
    severity = round(0.35 + (random.random() ** 1.8) * 0.75, 3)

    runtime["disease"] = {
        "name": disease_name,
        "step": 0,
        "total_steps": random.randint(min_steps, max_steps),
        "severity": severity,
    }

    # Contagion: attempt to spread to nearby pets
    contagion_radius = model.get("contagion_radius", 0)
    if contagion_radius > 0:
        _maybe_spread_contagion(pet, disease_name, severity, contagion_radius)


def _maybe_spread_contagion(source_pet, disease_name, severity, radius):
    """Spread a contagious disease to up to `radius` other pets."""
    candidates = [p for p in PETS if p["pet_id"] != source_pet["pet_id"]]
    targets = random.sample(candidates, min(radius, len(candidates)))
    for target in targets:
        if random.random() < 0.35:  # 35% chance of transmission per contact
            t_runtime = PET_RUNTIME.get(target["pet_id"])
            if t_runtime and t_runtime.get("disease") is None:
                model = DISEASE_PROFILES[disease_name]
                min_steps, max_steps = model["duration_steps"]
                t_runtime["disease"] = {
                    "name": disease_name,
                    "step": 0,
                    "total_steps": random.randint(min_steps, max_steps),
                    "severity": round(severity * random.uniform(0.6, 1.0), 3),
                    "source": source_pet["pet_id"],
                }


def disease_modifiers(runtime, advance=False):
    episode = runtime.get("disease")
    if episode is None:
        return {
            "intensity": 0.0,
            "temp_delta": 0.0,
            "hr_delta": 0,
            "activity_multiplier": 1.0,
            "appetite_multiplier": 1.0,
            "hydration_multiplier": 1.0,
            "state_bias": {"sleeping": 1.0, "resting": 1.0, "walking": 1.0, "playing": 1.0},
        }

    model = DISEASE_PROFILES[episode["name"]]
    progress = episode["step"] / max(1, episode["total_steps"] - 1)
    intensity = disease_intensity_curve(progress) * episode["severity"]

    t_min, t_max = model["temp_delta_c"]
    hr_min, hr_max = model["hr_delta_bpm"]
    act_min, act_max = model["activity_multiplier"]
    app_min, app_max = model["appetite_multiplier"]
    hyd_min, hyd_max = model["hydration_multiplier"]

    temp_delta         = random.uniform(t_min, t_max) * intensity
    hr_delta           = int(round(random.uniform(hr_min, hr_max) * intensity))
    activity_mult      = 1.0 - (1.0 - random.uniform(act_min, act_max)) * intensity
    appetite_mult      = 1.0 - (1.0 - random.uniform(app_min, app_max)) * intensity
    hydration_mult     = 1.0 + (random.uniform(hyd_min, hyd_max) - 1.0) * intensity

    state_bias = {
        state: 1.0 + (bias - 1.0) * intensity
        for state, bias in model["state_bias"].items()
    }

    if advance:
        episode["step"] += 1
        if episode["step"] >= episode["total_steps"]:
            runtime["disease"] = None

    return {
        "intensity": round(intensity, 3),
        "temp_delta": temp_delta,
        "hr_delta": hr_delta,
        "activity_multiplier": activity_mult,
        "appetite_multiplier": appetite_mult,
        "hydration_multiplier": hydration_mult,
        "state_bias": state_bias,
    }


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------

def build_initial_runtime(pet):
    state = random.choice(["sleeping", "resting", "walking"])
    species = pet["species"]
    min_steps, max_steps = SPECIES_PROFILE[species]["state_duration_steps"][state]
    return {
        "state": state,
        "steps_left": random.randint(min_steps, max_steps),
        "heart_rate_bpm": None,
        "temperature_c": None,
        "activity_level": None,
        "appetite_level": None,
        "hydration_level": None,
        "disease": None,
    }


def choose_next_state(pet, current_state):
    species = pet["species"]
    now_hour = shifted_hour(datetime.now().hour, pet["circadian_shift_h"])
    transition = SPECIES_PROFILE[species]["transition"][current_state]
    tod = time_of_day_bias(species, now_hour)
    age_size = activity_adjustment_for_profile(pet)
    peak = routine_peak_bias(now_hour, pet["routine_peaks"])
    runtime = PET_RUNTIME.get(pet["pet_id"])
    dis = disease_modifiers(runtime, advance=False) if runtime else disease_modifiers({})

    adjusted = {
        state: transition[state] * tod[state] * age_size[state] * dis["state_bias"][state]
        for state in transition
    }
    adjusted["walking"] *= peak
    adjusted["playing"] *= peak
    total = sum(adjusted.values())
    normalized = {s: v / total for s, v in adjusted.items()}
    return weighted_choice(normalized)


def get_pet_state(pet):
    pet_id = pet["pet_id"]
    if pet_id not in PET_RUNTIME:
        PET_RUNTIME[pet_id] = build_initial_runtime(pet)

    runtime = PET_RUNTIME[pet_id]
    maybe_start_disease_episode(pet, runtime)

    if runtime["steps_left"] <= 0:
        next_state = choose_next_state(pet, runtime["state"])
        min_steps, max_steps = SPECIES_PROFILE[pet["species"]]["state_duration_steps"][next_state]
        runtime["state"] = next_state
        runtime["steps_left"] = random.randint(min_steps, max_steps)

    runtime["steps_left"] -= 1
    return runtime


# ---------------------------------------------------------------------------
# Temporal context helpers (rolling history)
# ---------------------------------------------------------------------------

def get_history(pet_id):
    if pet_id not in PET_HISTORY:
        PET_HISTORY[pet_id] = deque(maxlen=HISTORY_WINDOW)
    return PET_HISTORY[pet_id]


def compute_temporal_context(pet_id):
    """
    Compute rolling statistics over the history window.
    Returns dict with mean/std for key vitals — useful for agent anomaly detection.
    """
    history = get_history(pet_id)
    if len(history) < 5:
        return {}

    hrs   = [h["heart_rate_bpm"] for h in history]
    temps = [h["temperature_c"]  for h in history]
    acts  = [h["activity_level"] for h in history]
    apps  = [h["appetite_level"] for h in history]
    hyds  = [h["hydration_level"] for h in history]

    def mean(lst):  return round(sum(lst) / len(lst), 3)
    def std(lst):
        m = mean(lst)
        variance = sum((x - m) ** 2 for x in lst) / len(lst)
        return round(variance ** 0.5, 3)

    return {
        "window_steps": len(history),
        "hr_mean":   mean(hrs),   "hr_std":   std(hrs),
        "temp_mean": mean(temps), "temp_std": std(temps),
        "act_mean":  mean(acts),  "act_std":  std(acts),
        "app_mean":  mean(apps),  "app_std":  std(apps),
        "hyd_mean":  mean(hyds),  "hyd_std":  std(hyds),
    }


# ---------------------------------------------------------------------------
# Telemetry generation
# ---------------------------------------------------------------------------

def generate_telemetry(pet):
    species = pet["species"]
    profile = SPECIES_PROFILE[species]
    runtime = get_pet_state(pet)
    state = runtime["state"]
    dis = disease_modifiers(runtime, advance=True)

    # --- Heart rate ---
    hr_min, hr_max = profile["heart_rate"][state]
    baseline_hr = int(round(random.randint(hr_min, hr_max) * pet["baseline_hr_factor"]))
    target_hr   = baseline_hr + dis["hr_delta"]
    heart_rate  = int(round(smooth_metric(runtime["heart_rate_bpm"], target_hr, alpha=0.30)))

    # --- Temperature ---
    t_min, t_max = profile["temp_c"]
    target_temp  = round(
        random.uniform(t_min, t_max) + pet["baseline_temp_offset_c"] + dis["temp_delta"], 2
    )
    temperature = round(smooth_metric(runtime["temperature_c"], target_temp, alpha=0.22), 2)

    # --- Activity level (0.0–1.0) ---
    activity_by_state = {
        "sleeping": (0.00, 0.12),
        "resting":  (0.10, 0.35),
        "walking":  (0.35, 0.70),
        "playing":  (0.65, 1.00),
    }
    a_min, a_max   = activity_by_state[state]
    target_activity = round(random.uniform(a_min, a_max) * dis["activity_multiplier"], 2)
    target_activity = min(1.0, max(0.0, target_activity))
    activity_level  = round(smooth_metric(runtime["activity_level"], target_activity, alpha=0.45), 2)

    # --- Appetite level (0.0–1.0) ---
    # Feeding events are sparse — only ~4 times per day, rest is 0
    is_feeding_window = random.random() < (4 / STEPS_PER_DAY)
    if is_feeding_window:
        raw_appetite = pet["baseline_appetite"] * dis["appetite_multiplier"]
    else:
        raw_appetite = 0.0
    appetite_level = round(
        smooth_metric(runtime["appetite_level"], min(1.0, max(0.0, raw_appetite)), alpha=0.50), 2
    )

    # --- Hydration level (0.0–1.0) ---
    is_drinking_window = random.random() < (8 / STEPS_PER_DAY)
    if is_drinking_window:
        raw_hydration = pet["baseline_hydration"] * dis["hydration_multiplier"]
    else:
        raw_hydration = 0.0
    hydration_level = round(
        smooth_metric(runtime["hydration_level"], min(1.0, max(0.0, raw_hydration)), alpha=0.40), 2
    )

    # Persist back to runtime
    runtime["heart_rate_bpm"]  = heart_rate
    runtime["temperature_c"]   = temperature
    runtime["activity_level"]  = activity_level
    runtime["appetite_level"]  = appetite_level
    runtime["hydration_level"] = hydration_level

    # --- Assemble payload ---
    payload = {
        "pet_id":          pet["pet_id"],
        "species":         species,
        "breed":           pet["breed"],
        "state":           state,
        "age_years":       pet["age_years"],
        "age_group":       pet["age_group"],
        "size_group":      pet["size_group"],
        "weight_kg":       pet["weight_kg"],
        "heart_rate_bpm":  heart_rate,
        "temperature_c":   temperature,
        "activity_level":  activity_level,
        "appetite_level":  appetite_level,
        "hydration_level": hydration_level,
        "timestamp":       int(time.time()),
    }

    # Attach rolling temporal context for agent consumption
    temporal_ctx = compute_temporal_context(pet["pet_id"])
    if temporal_ctx:
        payload["temporal_context"] = temporal_ctx

    # Optional ground-truth labels for supervised training
    if INCLUDE_SIM_LABELS:
        episode = runtime.get("disease")
        payload["sim_disease_active"]    = 1 if episode is not None else 0
        payload["sim_disease_name"]      = episode["name"] if episode else None
        payload["sim_disease_severity"]  = episode["severity"] if episode else 0.0
        payload["sim_disease_intensity"] = dis["intensity"]

    # Append to rolling history
    get_history(pet["pet_id"]).append({
        "heart_rate_bpm":  heart_rate,
        "temperature_c":   temperature,
        "activity_level":  activity_level,
        "appetite_level":  appetite_level,
        "hydration_level": hydration_level,
        "timestamp":       payload["timestamp"],
    })

    return payload


# ---------------------------------------------------------------------------
# MQTT main loop
# ---------------------------------------------------------------------------

def main():
    client = mqtt.Client()
    client.connect(BROKER, PORT)

    while True:
        for pet in PETS:
            data = generate_telemetry(pet)
            topic = f"pet/{pet['species']}/{pet['pet_id']}/telemetry"
            payload = json.dumps(data)
            client.publish(topic, payload)
            print(f"[{topic}] {payload}")

        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()