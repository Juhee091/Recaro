import os
import json
import speech_recognition as sr
from flask import Flask, render_template, request, jsonify
from pydub import AudioSegment
import ollama
import paho.mqtt.client as mqtt

app = Flask(__name__)

MODEL_NAME = "qwen2.5:3b"

# --- HIVEMQ SECURITY & CONFIGURATION MATRIX ---
MQTT_HOST = "c11582af5e8a4f2197cef45d5658f481.s1.eu.hivemq.cloud"
MQTT_PORT = 8883
MQTT_USER = "recaro"
MQTT_PASS = "101Uno101"

MQTT_TOPIC_BACKREST = "recaro/cabin/seat1/backrest"
MQTT_TOPIC_CUSHION  = "recaro/cabin/seat1/cushion"
MQTT_TOPIC_LEGREST  = "recaro/cabin/seat1/legrest"
MQTT_TOPIC_AMBIENT  = "recaro/cabin/seat1/ambient"   # NEW: ambient mode topic
MQTT_TOPIC_AUDIO    = "recaro/cabin/seat1/audio"     # NEW: sleep audio topic

mqtt_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)

def init_mqtt():
    try:
        mqtt_client.username_pw_set(MQTT_USER, MQTT_PASS)
        mqtt_client.tls_set()
        mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
        mqtt_client.loop_start()
        print("[📡 MQTT Broker] Securely connected to HiveMQ Cloud Cluster.")
    except Exception as e:
        print(f"[❌ MQTT Error] Secure handshakes failed: {str(e)}")

# --- FEEDBACK: Gender field added (Heonjung Kim) ---
passenger_profile = {
    "name": "Passenger",
    "age": "Unknown",
    "gender": "Unknown",       # NEW: gender field
    "condition": "None"
}

# --- FEEDBACK: Ambient mode + sleep audio added (Heonjung Kim) ---
current_seat_state = {
    "backrest_angle": -5,
    "cushion_height": 0,
    "cushion_length": 0,
    "legrest_angle": 0,
    "lumbar_heat": False,
    "massage_active": False,
    "active_preset": "Standard",
    "ambient_mode": "standard",  # NEW: standard / rest / sleep / active
    "sleep_audio": "none"        # NEW: none / nature / water / white_noise
}

# --- FEEDBACK: Condition-specific presets (Mijung Cho) ---
CONDITION_PRESETS = {
    "cervical_disc": {
        "backrest_angle": -25,
        "legrest_angle": -15,
        "cushion_length": 5,
        "lumbar_heat": False,
        "preset_name": "Cervical Disc Relief",
        "description": "Gentle recline with reduced neck strain angle"
    },
    "lower_back": {
        "backrest_angle": -45,
        "legrest_angle": -30,
        "cushion_length": 10,
        "lumbar_heat": True,
        "preset_name": "Lower Back Relief",
        "description": "Reclined with lumbar heat therapy activated"
    },
    "knee_pain": {
        "backrest_angle": -20,
        "legrest_angle": -60,
        "cushion_length": 10,
        "lumbar_heat": False,
        "preset_name": "Knee Relief",
        "description": "Elevated legrest to reduce knee joint pressure"
    },
    "circulation": {
        "backrest_angle": -35,
        "legrest_angle": -45,
        "cushion_length": 15,
        "lumbar_heat": False,
        "preset_name": "Circulation Boost",
        "description": "Elevated legs and reclined posture to improve blood flow"
    }
}

# --- FEEDBACK: Context-based ambient color modes (Heonjung Kim) ---
AMBIENT_MODES = {
    "sleep":    {"color": "#0a0a2e", "brightness": 10, "label": "Sleep"},
    "rest":     {"color": "#2a1f0e", "brightness": 35, "label": "Rest"},
    "active":   {"color": "#0e2a1a", "brightness": 80, "label": "Active"},
    "standard": {"color": "#0b0f19", "brightness": 60, "label": "Standard"}
}

# --- FEEDBACK: Sleep audio options (Heonjung Kim) ---
SLEEP_AUDIO_OPTIONS = {
    "nature":      "/static/audio/nature.mp3",
    "water":       "/static/audio/water.mp3",
    "white_noise": "/static/audio/white_noise.mp3",
    "none":        None
}

# --- FEEDBACK: Gender-based baseline cushion adjustment ---
def apply_gender_baseline():
    """Applies subtle baseline adjustments based on passenger gender."""
    if passenger_profile["gender"].lower() in ["female", "f"]:
        current_seat_state["cushion_height"] = 25  # slightly higher baseline for average female stature
    else:
        current_seat_state["cushion_height"] = 0

def apply_condition_preset(condition_key: str):
    """Applies a condition-specific preset to current_seat_state."""
    preset = CONDITION_PRESETS.get(condition_key)
    if preset:
        current_seat_state["backrest_angle"] = preset["backrest_angle"]
        current_seat_state["legrest_angle"]  = preset["legrest_angle"]
        current_seat_state["cushion_length"] = preset["cushion_length"]
        current_seat_state["lumbar_heat"]    = preset["lumbar_heat"]
        current_seat_state["active_preset"]  = preset["preset_name"]
        publish_seat_telemetry()
        print(f"[✅ Condition Preset] Applied: {preset['preset_name']}")
        return preset["preset_name"]
    return None

def detect_condition_from_text(condition_text: str):
    """
    Detects condition keywords from free-text input and maps to a preset.
    FEEDBACK: Mijung Cho — condition-specific positioning presets needed.
    """
    text = condition_text.lower()
    if any(k in text for k in ["cervical", "neck", "목", "목디스크"]):
        return "cervical_disc"
    elif any(k in text for k in ["lower back", "back pain", "허리", "요통", "lumbar"]):
        return "lower_back"
    elif any(k in text for k in ["knee", "무릎", "knie"]):
        return "knee_pain"
    elif any(k in text for k in ["circulation", "blood flow", "혈액순환", "dvt", "leg swelling"]):
        return "circulation"
    return None

def publish_seat_telemetry():
    """Dispatches all seat state parameters across MQTT topics."""
    try:
        mqtt_client.publish(MQTT_TOPIC_BACKREST, str(current_seat_state["backrest_angle"]), qos=1)
        mqtt_client.publish(MQTT_TOPIC_CUSHION,  str(current_seat_state["cushion_length"]), qos=1)
        mqtt_client.publish(MQTT_TOPIC_LEGREST,  str(current_seat_state["legrest_angle"]), qos=1)
        mqtt_client.publish(MQTT_TOPIC_AMBIENT,  current_seat_state["ambient_mode"], qos=1)   # NEW
        mqtt_client.publish(MQTT_TOPIC_AUDIO,    current_seat_state["sleep_audio"], qos=1)    # NEW
        print(f"[📡 Telemetry] Backrest: {current_seat_state['backrest_angle']}° | Cushion: {current_seat_state['cushion_length']}mm | Legrest: {current_seat_state['legrest_angle']}° | Ambient: {current_seat_state['ambient_mode']} | Audio: {current_seat_state['sleep_audio']}")
    except Exception as e:
        print(f"[❌ MQTT Dispatch Failed] {str(e)}")

# --- TOOL FUNCTIONS ---

def set_sleeping_position(audio_type: str = "nature"):
    """
    Activates full flat bed mode.
    FEEDBACK: Added sleep audio (Heonjung Kim) + ambient sleep mode.
    """
    global current_seat_state
    current_seat_state.update({
        "backrest_angle": -90,
        "legrest_angle": -90,
        "cushion_height": 35,
        "cushion_length": 15,
        "lumbar_heat": False,
        "massage_active": False,
        "active_preset": "Flat Bed",
        "ambient_mode": "sleep",        # NEW: auto-switch to sleep lighting
        "sleep_audio": audio_type       # NEW: play ambient audio
    })
    publish_seat_telemetry()
    audio_label = audio_type.replace("_", " ").title()
    return f"Sweet dreams, {passenger_profile['name']}! Converting your suite into a full flat bed and playing {audio_label} sounds through the seat speakers. 🌌✨"

def set_seat_kinematics(backrest: int, legrest: int, cushion_shift: int, heat_zone: bool, preset_name: str):
    """
    Adjusts mechanical components for physical relief, standing assistance, or resetting.
    FEEDBACK: Added ambient mode auto-switching per preset.
    """
    global current_seat_state
    current_seat_state["backrest_angle"] = backrest
    current_seat_state["legrest_angle"]  = legrest
    current_seat_state["cushion_height"] = cushion_shift
    current_seat_state["lumbar_heat"]    = heat_zone
    current_seat_state["active_preset"]  = preset_name
    current_seat_state["sleep_audio"]    = "none"  # stop audio on any manual preset

    if "relief" in preset_name.lower():
        current_seat_state["ambient_mode"] = "rest"    # NEW: warm rest lighting for relief
        msg = f"Relaxing your backrest and activating lower lumbar heat therapy, {passenger_profile['name']}. ❤️🔥"
    elif "extended" in preset_name.lower():
        current_seat_state["ambient_mode"] = "active"  # NEW: active lighting for exit
        current_seat_state["massage_active"] = False
        current_seat_state["cushion_length"] = 30
        msg = "Resetting angles upright and extending the cushion for maximum standing leverage. 🚀"
    elif "exit" in preset_name.lower() or "assist" in preset_name.lower():
        current_seat_state["ambient_mode"] = "active"  # NEW
        current_seat_state["massage_active"] = False
        current_seat_state["cushion_length"] = 0
        msg = "Shifting the seat forward to give you a gentle lift so standing up is effortless. 🚀"
    else:
        current_seat_state["ambient_mode"] = "standard"  # NEW: back to standard
        current_seat_state["massage_active"] = False
        current_seat_state["cushion_length"] = 0
        msg = f"Bringing your seat back to its upright position. Welcome back, {passenger_profile['name']}! ☀️"

    publish_seat_telemetry()
    return msg

def activate_massage_vibration(intensity: str, dynamic_wave: bool):
    """
    Activates the pneumatic wellness massage system.
    FEEDBACK: Added rest ambient mode during massage (Heonjung Kim).
    """
    global current_seat_state
    current_seat_state["massage_active"] = True
    current_seat_state["active_preset"]  = "Massage Active"
    current_seat_state["ambient_mode"]   = "rest"   # NEW: warm lighting during massage
    publish_seat_telemetry()
    return f"Certainly, {passenger_profile['name']}! Turning on your deep-tissue pneumatic wellness massage. Relax and enjoy the cruise! 💆‍♂️🔴"

# NEW: Tool to apply a condition preset via voice
def apply_health_preset(condition_key: str):
    """
    Applies a condition-specific positioning preset.
    FEEDBACK: Mijung Cho — passengers need tailored angle recommendations for health conditions.
    """
    preset_name = apply_condition_preset(condition_key)
    if preset_name:
        preset = CONDITION_PRESETS[condition_key]
        return f"I've applied the {preset_name} configuration for you, {passenger_profile['name']}. {preset['description']}. Let me know if you'd like any adjustments. 💙"
    return f"I'm sorry, I couldn't find a preset for that condition. Please let me know more about your discomfort and I'll adjust manually."

available_tools = {
    'set_sleeping_position':   set_sleeping_position,
    'set_seat_kinematics':     set_seat_kinematics,
    'activate_massage_vibration': activate_massage_vibration,
    'apply_health_preset':     apply_health_preset   # NEW
}

def build_system_prompt():
    # Build condition preset list for the prompt
    condition_list = "\n".join([f"  - '{k}': {v['description']}" for k, v in CONDITION_PRESETS.items()])
    
    return f"""
    You are the RECARO Smart Cabin AI Companion embedded in the R7 Business Class seat controller.
    
    CURRENT PASSENGER PROFILE:
    - Name: {passenger_profile['name']}
    - Age: {passenger_profile['age']} years old
    - Gender: {passenger_profile['gender']}
    - Logged Physical/Medical Conditions: {passenger_profile['condition']}
    
    CRITICAL MEDICAL ADAPTATION:
    Always check the passenger's logged conditions before applying any preset.
    If they have a known condition (cervical disc, lower back, knee pain, circulation issues),
    prioritize the condition-specific preset over generic adjustments.
    Address them warmly by name.
    
    AVAILABLE CONDITION PRESETS (call apply_health_preset with the key):
{condition_list}
    
    CRITICAL INSTRUCTIONS FOR MECHANICAL TOOLS:
    1. Sleep / rest / lie down → call 'set_sleeping_position' with audio_type='nature' (or 'water' / 'white_noise' if requested)
    2. Massage / tense / vibration / muscle relaxation → call 'activate_massage_vibration' with {{"intensity": "medium", "dynamic_wave": true}}
    3. Pain / stiff back / physical discomfort → first check logged condition and call 'apply_health_preset' if a matching key exists, otherwise call 'set_seat_kinematics' with {{"backrest": -45, "legrest": -45, "cushion_shift": 0, "heat_zone": true, "preset_name": "Relief"}}
    4. Circulation / blood flow / leg swelling → call 'apply_health_preset' with condition_key='circulation'
    5. Extended exit / keep cushion out → call 'set_seat_kinematics' with {{"backrest": -5, "legrest": 0, "cushion_shift": 0, "heat_zone": false, "preset_name": "Extended Exit"}}
    6. Exit / toilet / restroom / stand up → call 'set_seat_kinematics' with {{"backrest": -5, "legrest": 0, "cushion_shift": -15, "heat_zone": false, "preset_name": "Exit Assist"}}
    7. Sit up / reset → call 'set_seat_kinematics' with {{"backrest": -5, "legrest": 0, "cushion_shift": 0, "heat_zone": false, "preset_name": "Standard"}}
    
    CONSTRAINT: backrest_angle MUST always be negative, between -5 (upright) and -90 (flat bed).
    """

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify(current_seat_state)

# FEEDBACK: Gender field added to survey endpoint (Heonjung Kim)
@app.route('/api/survey', methods=['POST'])
def save_survey():
    global passenger_profile
    data = request.json
    passenger_profile["name"]   = data.get("name", "Passenger").strip() or "Passenger"
    passenger_profile["age"]    = data.get("age", "Unknown").strip() or "Unknown"
    passenger_profile["gender"] = data.get("gender", "Unknown").strip() or "Unknown"   # NEW
    passenger_profile["condition"] = data.get("condition", "None").strip() or "None"

    # Apply gender baseline adjustments
    apply_gender_baseline()

    # Auto-detect condition and apply preset immediately
    condition_key = detect_condition_from_text(passenger_profile["condition"])
    auto_preset_applied = None
    if condition_key:
        auto_preset_applied = apply_condition_preset(condition_key)
        print(f"[✅ Auto Preset] Condition '{condition_key}' detected → '{auto_preset_applied}' applied on survey submit.")

    return jsonify({
        "status": "success",
        "profile": passenger_profile,
        "auto_preset_applied": auto_preset_applied  # NEW: tell the UI what was auto-applied
    })

@app.route('/api/manual', methods=['POST'])
def manual_update():
    global current_seat_state
    data = request.json
    current_seat_state["backrest_angle"] = int(data.get("backrest_angle", current_seat_state["backrest_angle"]))
    current_seat_state["legrest_angle"]  = int(data.get("legrest_angle", current_seat_state["legrest_angle"]))
    current_seat_state["cushion_length"] = int(data.get("cushion_length", current_seat_state["cushion_length"]))
    current_seat_state["active_preset"]  = "Manual Control"
    publish_seat_telemetry()
    return jsonify(current_seat_state)

@app.route('/api/preset_direct', methods=['POST'])
def preset_direct_update():
    global current_seat_state
    data = request.json
    current_seat_state["backrest_angle"] = int(data.get("backrest_angle", current_seat_state["backrest_angle"]))
    current_seat_state["legrest_angle"]  = int(data.get("legrest_angle", current_seat_state["legrest_angle"]))
    current_seat_state["cushion_length"] = int(data.get("cushion_length", current_seat_state["cushion_length"]))
    current_seat_state["lumbar_heat"]    = bool(data.get("lumbar_heat", current_seat_state["lumbar_heat"]))
    current_seat_state["massage_active"] = bool(data.get("massage_active", current_seat_state["massage_active"]))
    current_seat_state["active_preset"]  = data.get("active_preset", "Manual Control")
    current_seat_state["ambient_mode"]   = data.get("ambient_mode", current_seat_state["ambient_mode"])  # NEW
    current_seat_state["sleep_audio"]    = data.get("sleep_audio", current_seat_state["sleep_audio"])    # NEW
    publish_seat_telemetry()
    return jsonify(current_seat_state)

# NEW: Endpoint to get available condition presets (for UI display)
@app.route('/api/condition_presets', methods=['GET'])
def get_condition_presets():
    return jsonify(CONDITION_PRESETS)

# NEW: Endpoint to get ambient mode config (for UI lighting sync)
@app.route('/api/ambient_modes', methods=['GET'])
def get_ambient_modes():
    return jsonify(AMBIENT_MODES)

@app.route('/api/simulate_fatigue_direct', methods=['POST'])
def simulate_fatigue_direct():
    proactive_care_msg = (
        f"Hi {passenger_profile['name']}, I've noticed high pressure spikes on your seat cushion. "
        f"Given your logged condition ({passenger_profile['condition']}), would you like me to apply your "
        "condition-specific relief configuration, activate lumbar heat, or start a soothing massage cycle?"
    )
    return jsonify({"response": proactive_care_msg, "state": current_seat_state})

# FEEDBACK: Added source_type parameter for headrest mic support (Hyunja Kim)
@app.route('/api/voice', methods=['POST'])
def handle_voice():
    transcribed_text = ""
    text_fallback = request.form.get('text_fallback')
    source_type = request.form.get('source', 'screen')  # NEW: 'screen' or 'headrest'

    if text_fallback:
        transcribed_text = text_fallback
    else:
        if 'audio' not in request.files:
            return jsonify({"error": "No audio file received"}), 400
        audio_file = request.files['audio']
        raw_path   = "temp_raw_stream"
        pcm_wav_path = "temp_pristine_pcm.wav"
        audio_file.save(raw_path)
        try:
            sound = AudioSegment.from_file(raw_path)
            sound.export(pcm_wav_path, format="wav")

            print(f"\n[🎙️ STT Engine] Processing audio from source: {source_type}")
            recognizer = sr.Recognizer()

            # FEEDBACK: Headrest mic uses more sensitive recognition settings (Hyunja Kim)
            if source_type == 'headrest':
                recognizer.energy_threshold = 200
                recognizer.dynamic_energy_threshold = True
                recognizer.pause_threshold = 1.2  # allow slower speech from elderly passengers
            else:
                recognizer.energy_threshold = 300
                recognizer.dynamic_energy_threshold = False

            with sr.AudioFile(pcm_wav_path) as source:
                audio_data = recognizer.record(source)
                transcribed_text = recognizer.recognize_google(audio_data)

            print(f"[✅ Transcribed ({source_type})]: \"{transcribed_text}\"")

            if os.path.exists(raw_path): os.remove(raw_path)
            if os.path.exists(pcm_wav_path): os.remove(pcm_wav_path)
        except Exception:
            if os.path.exists(raw_path): os.remove(raw_path)
            if os.path.exists(pcm_wav_path): os.remove(pcm_wav_path)
            return jsonify({"response": "I didn't quite catch that. Please try again.", "state": current_seat_state})

    try:
        response = ollama.chat(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": build_system_prompt()},
                {"role": "user",   "content": transcribed_text}
            ],
            tools=[set_sleeping_position, set_seat_kinematics, activate_massage_vibration, apply_health_preset],
            options={"temperature": 0.1, "num_predict": 64, "top_k": 20, "top_p": 0.5}
        )

        mcp_triggered   = False
        display_message = ""

        if response.message.tool_calls:
            for tool in response.message.tool_calls:
                function_to_call = available_tools.get(tool.function.name)
                if function_to_call:
                    mcp_triggered = True
                    if tool.function.name == 'set_sleeping_position':
                        display_message = function_to_call()
                    elif tool.function.name == 'apply_health_preset':
                        args = tool.function.arguments
                        display_message = function_to_call(**args)
                    else:
                        args = tool.function.arguments
                        p_name = args.get("preset_name", "Standard")
                        user_utterance = transcribed_text.lower()

                        is_extended_exit = any(w in user_utterance for w in ["extended exit", "long exit", "extend cushion exit"])
                        is_exiting       = any(w in user_utterance for w in ["exit", "toilet", "bathroom", "restroom", "leave", "get up", "stand"])

                        if is_extended_exit or "extended" in p_name.lower():
                            args["preset_name"] = "Extended Exit"; args["backrest"] = -5; args["legrest"] = 0; args["cushion_shift"] = 0
                        elif is_exiting or "exit" in p_name.lower() or "position" in p_name.lower():
                            args["preset_name"] = "Exit Assist"; args["backrest"] = -5; args["legrest"] = 0; args["cushion_shift"] = -15

                        display_message = function_to_call(**args)
        else:
            display_message = response.message.content

        return jsonify({
            "user_said":     transcribed_text,
            "response":      display_message,
            "mcp_triggered": mcp_triggered,
            "state":         current_seat_state,
            "source_type":   source_type   # NEW: echo back source for UI logging
        })
    except Exception as e:
        return jsonify({"response": f"Ollama Core Exception: {str(e)}", "state": current_seat_state})

if __name__ == '__main__':
    init_mqtt()
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
