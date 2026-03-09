import json
import random
import time
from datetime import datetime

import paho.mqtt.client as mqtt


BROKER = "localhost"
PORT = 1883
INTERVAL_SECONDS = 30
STEPS_PER_DAY = int((24 * 60 * 60) / INTERVAL_SECONDS)
INCLUDE_SIM_LABELS = False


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


def classify_size_group(species, weight_kg):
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


def build_pet_profile(species, age_years, weight_kg):
    age_group = classify_age_group(species, age_years)
    size_group = classify_size_group(species, weight_kg)

    if species == "dog":
        activity_factor = round(random.uniform(0.85, 1.15), 2)
        morning_peak = random.randint(7, 10)
        evening_peak = random.randint(17, 21)
    else:
        activity_factor = round(random.uniform(0.75, 1.10), 2)
        morning_peak = random.randint(5, 8)
        evening_peak = random.randint(19, 23)

    return {
        "age_group": age_group,
        "size_group": size_group,
        "activity_factor": activity_factor,
        "circadian_shift_h": random.randint(-2, 2),
        "routine_peaks": [morning_peak, evening_peak],
        "baseline_temp_offset_c": round(random.uniform(-0.25, 0.25), 2),
        "baseline_hr_factor": round(random.uniform(0.92, 1.08), 3),
    }

def build_pets(num_dogs=20, num_cats=20):
    pets = []

    for i in range(1, num_dogs + 1):
        age_years = random.randint(1, 14)
        weight_kg = round(random.uniform(5.0, 40.0), 1)
        profile = build_pet_profile("dog", age_years, weight_kg)
        pets.append({
            "pet_id": f"dog_{i:03d}",
            "species": "dog",
            "age_years": age_years,
            "weight_kg": weight_kg,
            **profile,
        })

    for i in range(1, num_cats + 1):
        age_years = random.randint(1, 18)
        weight_kg = round(random.uniform(2.5, 8.0), 1)
        profile = build_pet_profile("cat", age_years, weight_kg)
        pets.append({
            "pet_id": f"cat_{i:03d}",
            "species": "cat",
            "age_years": age_years,
            "weight_kg": weight_kg,
            **profile,
        })

    return pets


PETS = build_pets(num_dogs=50, num_cats=30)  # total 80 pets

# Per-pet runtime state to avoid unrealistic activity flips every 30 seconds.
PET_RUNTIME = {}

# Species-specific realistic ranges/patterns
SPECIES_PROFILE = {
    "dog": {
        "temp_c": (38.3, 39.2),
        "heart_rate": {
            "sleeping": (55, 80),
            "resting": (70, 105),
            "walking": (95, 130),
            "playing": (120, 170),
        },
        "base_activity_bias": {"sleeping": 0.12, "resting": 0.45, "walking": 0.28, "playing": 0.15},
        "state_duration_steps": {
            "sleeping": (20, 80),
            "resting": (6, 30),
            "walking": (3, 14),
            "playing": (2, 10),
        },
        "transition": {
            "sleeping": {"sleeping": 0.72, "resting": 0.23, "walking": 0.04, "playing": 0.01},
            "resting": {"sleeping": 0.18, "resting": 0.48, "walking": 0.24, "playing": 0.10},
            "walking": {"sleeping": 0.04, "resting": 0.48, "walking": 0.30, "playing": 0.18},
            "playing": {"sleeping": 0.02, "resting": 0.45, "walking": 0.40, "playing": 0.13},
        },
    },
    "cat": {
        "temp_c": (38.0, 39.1),
        "heart_rate": {
            "sleeping": (110, 145),
            "resting": (140, 175),
            "walking": (165, 205),
            "playing": (190, 240),
        },
        "base_activity_bias": {"sleeping": 0.20, "resting": 0.50, "walking": 0.20, "playing": 0.10},
        "state_duration_steps": {
            "sleeping": (18, 90),
            "resting": (8, 36),
            "walking": (2, 10),
            "playing": (1, 8),
        },
        "transition": {
            "sleeping": {"sleeping": 0.76, "resting": 0.20, "walking": 0.03, "playing": 0.01},
            "resting": {"sleeping": 0.20, "resting": 0.47, "walking": 0.22, "playing": 0.11},
            "walking": {"sleeping": 0.06, "resting": 0.51, "walking": 0.27, "playing": 0.16},
            "playing": {"sleeping": 0.03, "resting": 0.50, "walking": 0.34, "playing": 0.13},
        },
    },
}


ANOMALY_PROFILES = {
    "inflammatory_like": {
        "temp_delta_c": (0.4, 1.7),
        "hr_delta_bpm": (6, 26),
        "activity_multiplier": (0.45, 0.85),
        "state_bias": {"sleeping": 1.30, "resting": 1.20, "walking": 0.78, "playing": 0.58},
        "duration_steps": (700, 5200),
        "base_daily_start_rate": 0.006,
    },
    "fatigue_like": {
        "temp_delta_c": (0.1, 0.9),
        "hr_delta_bpm": (4, 18),
        "activity_multiplier": (0.40, 0.75),
        "state_bias": {"sleeping": 1.25, "resting": 1.28, "walking": 0.70, "playing": 0.52},
        "duration_steps": (500, 3600),
        "base_daily_start_rate": 0.004,
    },
    "arousal_like": {
        "temp_delta_c": (0.0, 0.4),
        "hr_delta_bpm": (10, 34),
        "activity_multiplier": (0.65, 1.05),
        "state_bias": {"sleeping": 0.84, "resting": 1.18, "walking": 1.06, "playing": 0.75},
        "duration_steps": (300, 2200),
        "base_daily_start_rate": 0.003,
    },
}


def weighted_choice(weights):
    # weights: dict {"state": probability}
    states = list(weights.keys())
    probs = list(weights.values())
    return random.choices(states, probs, k=1)[0]


def time_of_day_bias(species, hour):
    # Dogs: more active daytime. Cats: crepuscular/nocturnal tendency.
    if species == "dog":
        if 7 <= hour <= 20:
            return {"sleeping": 0.8, "resting": 1.0, "walking": 1.2, "playing": 1.2}
        return {"sleeping": 1.3, "resting": 1.1, "walking": 0.7, "playing": 0.6}
    else:  # cat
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


def activity_adjustment_for_profile(pet):
    age_group = pet["age_group"]
    size_group = pet["size_group"]

    adjust = {"sleeping": 1.0, "resting": 1.0, "walking": 1.0, "playing": 1.0}

    if age_group == "juvenile":
        adjust["sleeping"] *= 0.90
        adjust["resting"] *= 0.95
        adjust["walking"] *= 1.12
        adjust["playing"] *= 1.25
    elif age_group == "senior":
        adjust["sleeping"] *= 1.18
        adjust["resting"] *= 1.15
        adjust["walking"] *= 0.78
        adjust["playing"] *= 0.62

    if pet["species"] == "dog":
        if size_group == "large":
            adjust["sleeping"] *= 1.08
            adjust["resting"] *= 1.05
            adjust["walking"] *= 0.90
            adjust["playing"] *= 0.82
        elif size_group == "small":
            adjust["walking"] *= 1.08
            adjust["playing"] *= 1.10

    factor = pet["activity_factor"]
    adjust["walking"] *= factor
    adjust["playing"] *= factor
    adjust["sleeping"] *= (2.0 - factor)
    adjust["resting"] *= (2.0 - factor * 0.9)

    return adjust


def anomaly_intensity_curve(progress):
    if progress <= 0.25:
        return progress / 0.25
    if progress <= 0.70:
        return 1.0
    return max(0.0, (1.0 - progress) / 0.30)


def anomaly_risk_multiplier(pet):
    mult = 1.0
    if pet["age_group"] == "senior":
        mult *= 1.9
    elif pet["age_group"] == "juvenile":
        mult *= 1.2

    if pet["species"] == "dog" and pet["size_group"] == "large":
        mult *= 1.15
    return mult


def maybe_start_anomaly_episode(pet, runtime):
    if runtime.get("anomaly") is not None:
        return

    risk = anomaly_risk_multiplier(pet)
    weighted_rates = {
        name: model["base_daily_start_rate"] * risk
        for name, model in ANOMALY_PROFILES.items()
    }
    total_daily_rate = sum(weighted_rates.values())
    if random.random() >= (total_daily_rate / STEPS_PER_DAY):
        return

    anomaly_pattern = weighted_choice(weighted_rates)
    model = ANOMALY_PROFILES[anomaly_pattern]
    min_steps, max_steps = model["duration_steps"]

    # Skew toward mild/moderate episodes, with occasional severe ones.
    severity = round(0.35 + (random.random() ** 1.8) * 0.75, 3)
    runtime["anomaly"] = {
        "pattern": anomaly_pattern,
        "step": 0,
        "total_steps": random.randint(min_steps, max_steps),
        "severity": severity,
    }


def anomaly_modifiers(runtime, advance=False):
    episode = runtime.get("anomaly")
    if episode is None:
        return {
            "intensity": 0.0,
            "temp_delta": 0.0,
            "hr_delta": 0,
            "activity_multiplier": 1.0,
            "state_bias": {"sleeping": 1.0, "resting": 1.0, "walking": 1.0, "playing": 1.0},
        }

    model = ANOMALY_PROFILES[episode["pattern"]]
    progress = episode["step"] / max(1, episode["total_steps"] - 1)
    intensity = anomaly_intensity_curve(progress) * episode["severity"]

    temp_min, temp_max = model["temp_delta_c"]
    hr_min, hr_max = model["hr_delta_bpm"]
    act_min, act_max = model["activity_multiplier"]

    temp_delta = random.uniform(temp_min, temp_max) * intensity
    hr_delta = int(round(random.uniform(hr_min, hr_max) * intensity))
    activity_multiplier = 1.0 - (1.0 - random.uniform(act_min, act_max)) * intensity

    state_bias = {
        state: 1.0 + (bias - 1.0) * intensity
        for state, bias in model["state_bias"].items()
    }

    if advance:
        episode["step"] += 1
        if episode["step"] >= episode["total_steps"]:
            runtime["anomaly"] = None

    return {
        "intensity": round(intensity, 3),
        "temp_delta": temp_delta,
        "hr_delta": hr_delta,
        "activity_multiplier": activity_multiplier,
        "state_bias": state_bias,
    }


def choose_state(pet):
    species = pet["species"]
    profile = SPECIES_PROFILE[species]
    now_hour = shifted_hour(datetime.now().hour, pet["circadian_shift_h"])
    base = profile["base_activity_bias"]
    tod = time_of_day_bias(species, now_hour)
    age_size = activity_adjustment_for_profile(pet)
    peak = routine_peak_bias(now_hour, pet["routine_peaks"])
    adjusted = {state: base[state] * tod[state] * age_size[state] for state in base}
    adjusted["walking"] *= peak
    adjusted["playing"] *= peak
    total = sum(adjusted.values())
    normalized = {k: v / total for k, v in adjusted.items()}
    return weighted_choice(normalized)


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
    }


def choose_next_state(pet, current_state):
    species = pet["species"]
    now_hour = shifted_hour(datetime.now().hour, pet["circadian_shift_h"])
    transition = SPECIES_PROFILE[species]["transition"][current_state]
    tod = time_of_day_bias(species, now_hour)
    age_size = activity_adjustment_for_profile(pet)
    peak = routine_peak_bias(now_hour, pet["routine_peaks"])
    runtime = PET_RUNTIME.get(pet["pet_id"])
    anomaly = anomaly_modifiers(runtime, advance=False) if runtime else anomaly_modifiers({})
    adjusted = {
        state: transition[state] * tod[state] * age_size[state] * anomaly["state_bias"][state]
        for state in transition
    }
    adjusted["walking"] *= peak
    adjusted["playing"] *= peak

    total = sum(adjusted.values())
    normalized = {state: value / total for state, value in adjusted.items()}
    return weighted_choice(normalized)


def get_pet_state(pet):
    pet_id = pet["pet_id"]
    if pet_id not in PET_RUNTIME:
        PET_RUNTIME[pet_id] = build_initial_runtime(pet)

    runtime = PET_RUNTIME[pet_id]
    maybe_start_anomaly_episode(pet, runtime)

    if runtime["steps_left"] <= 0:
        next_state = choose_next_state(pet, runtime["state"])
        min_steps, max_steps = SPECIES_PROFILE[pet["species"]]["state_duration_steps"][next_state]
        runtime["state"] = next_state
        runtime["steps_left"] = random.randint(min_steps, max_steps)

    runtime["steps_left"] -= 1
    return runtime


def smooth_metric(previous_value, new_value, alpha=0.35):
    if previous_value is None:
        return new_value
    return previous_value + alpha * (new_value - previous_value)


def generate_telemetry(pet):
    species = pet["species"]
    profile = SPECIES_PROFILE[species]
    runtime = get_pet_state(pet)
    state = runtime["state"]
    anomaly = anomaly_modifiers(runtime, advance=True)

    hr_min, hr_max = profile["heart_rate"][state]
    t_min, t_max = profile["temp_c"]

    baseline_hr = int(round(random.randint(hr_min, hr_max) * pet["baseline_hr_factor"]))
    target_hr = baseline_hr + anomaly["hr_delta"]
    heart_rate = int(round(smooth_metric(runtime["heart_rate_bpm"], target_hr, alpha=0.30)))

    target_temp = round(random.uniform(t_min, t_max) + pet["baseline_temp_offset_c"] + anomaly["temp_delta"], 2)
    temperature = round(smooth_metric(runtime["temperature_c"], target_temp, alpha=0.22), 2)

    # 0.0..1.0 normalized activity level by state
    activity_by_state = {
        "sleeping": (0.00, 0.12),
        "resting": (0.10, 0.35),
        "walking": (0.35, 0.70),
        "playing": (0.65, 1.00),
    }
    a_min, a_max = activity_by_state[state]
    target_activity = round(random.uniform(a_min, a_max) * anomaly["activity_multiplier"], 2)
    target_activity = min(1.0, max(0.0, target_activity))
    activity_level = round(smooth_metric(runtime["activity_level"], target_activity, alpha=0.45), 2)

    runtime["heart_rate_bpm"] = heart_rate
    runtime["temperature_c"] = temperature
    runtime["activity_level"] = activity_level

    payload = {
        "pet_id": pet["pet_id"],
        "species": species,
        "state": state,
        "age_years": pet["age_years"],
        "age_group": pet["age_group"],
        "size_group": pet["size_group"],
        "weight_kg": pet["weight_kg"],
        "heart_rate_bpm": heart_rate,
        "temperature_c": temperature,
        "activity_level": activity_level,
        "timestamp": int(time.time()),
    }

    if INCLUDE_SIM_LABELS:
        payload["sim_latent_event"] = 1 if runtime.get("anomaly") is not None else 0
        payload["sim_event_intensity"] = anomaly["intensity"]

    return payload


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