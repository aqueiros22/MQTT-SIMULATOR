import json
import os
from dotenv import load_dotenv
import paho.mqtt.client as mqtt
from supabase import create_client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "pet/+/+/telemetry")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY in .env")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

def on_connect(client, userdata, flags, rc):
    print("MQTT connected with code:", rc)
    client.subscribe(MQTT_TOPIC)
    print("Subscribed to:", MQTT_TOPIC)

def on_message(client, userdata, msg):
    try:
        data = json.loads(msg.payload.decode("utf-8"))

        row = {
            "topic": msg.topic,
            "pet_id": data.get("pet_id"),
            "species": data.get("species"),
            "state": data.get("state"),
            "age_years": data.get("age_years"),
            "weight_kg": data.get("weight_kg"),
            "heart_rate_bpm": data.get("heart_rate_bpm"),
            "temperature_c": data.get("temperature_c"),
            "activity_level": data.get("activity_level"),
            "source_timestamp": data.get("timestamp"),
            "payload": data,
        }

        supabase.table("pet_telemetry").insert(row).execute()
        print("Inserted:", row["pet_id"], row["species"])
    except Exception as e:
        print("Insert error:", e)

def main():
    client = mqtt.Client()
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
    client.loop_forever()

if __name__ == "__main__":
    main()