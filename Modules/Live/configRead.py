import os
import ast
import logging
import configparser
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

logger = logging.getLogger("ConfigManager")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter("[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

DEFAULT_CONFIG = {
    "TELEGRAM": {
        "APITOKEN": "8349630547:AAFkbDuNCKotUOf1Czh-qr8MTyFDwKBxU50",
        "CHAT_ID": "5948464209",
    },
    "MYSQL_DB_NAME": {
        "DB_NAME": "intrusion_db",
    },
    "MODEL": {
        "MODEL_PATH": r".\Detection\model\animal_human_detection.pt",
    },
    "THRESHOLD": {
        "MIN_THRESHOLD": "0.10",
    },
    "COCO_PATH": {
        "CLASS_FILE": r".\Detection\data\coco.yaml",
    },
    "OBJECTS": {
        "TARGET_OBJECTS": "animal,human",
    },
    "LIVE_FRAME_RESOLUTION": {
        "WIDTH_AND_HEIGHT": "[1150,720]",
    },
    "DEFAULT_POPUP_GIF": {
        "DEFAULT_GIF": "over_manning",
    },
    "EMAIL_CONFIGRATION": {
        "SMPT_SERVER": "smtp.gmail.com",
        "SMPT_PORT": "587",
        "SENDER_EMAIL": "visionscairo487@gmail.com",
        "SENDER_PASSWORD": "qaym mjxg fplg odrz",
        "RECICPIENT_EMAIL": "ramesh.cairovisions@gmail.com",
    },
    "DETECTED_DATA": {
        "DETECTED_DATA_PATH": r".\DetectedData",
    },
    "TIME_CHUNKS": {
        "TIME_LIMIT": "5",
        "SOUND_TIME_LIMIT": "5",
    },
    "ALERT_24_HOUR": {
        "DAY_NAME": "Sunday",
    },
    "TRUCK_THRESHOLD": {
        "TRUCK_THRS": "0.85",
    },
    "PERSON_CONFIGRATION": {
        "PERSON_LIMIT": "0",
    },
    "PTZ_TRACKING": {
        "ENABLE_PTZ_ROI_TRACKING": "True",
        "MIN_INLIERS": "10",
        "SMOOTHING_FACTOR": "0.75",
    },
}


class ConfigData(QObject):
    """
    Central Configuration Manager shared by startup and runtime.
    Monitors settings.ini non-blockingly with a PyQt QTimer, validates updates,
    preserves the last valid config on error, and notifies running components.
    """
    _instance = None

    # Signals for dynamic runtime propagation
    config_reloaded = pyqtSignal(dict, dict, dict)  # (modified, added, removed)
    model_changed = pyqtSignal(str, str)            # (model_path, coco_path)
    database_changed = pyqtSignal(str)              # (db_name)
    camera_config_changed = pyqtSignal()            # trigger camera worker recreation

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(ConfigData, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    @classmethod
    def get_instance(cls, cur_path=None):
        if cls._instance is None:
            cls._instance = ConfigData(cur_path or os.getcwd())
        return cls._instance

    def __init__(self, cur_path=None):
        if getattr(self, "_initialized", False):
            return
        super(ConfigData, self).__init__()
        self._initialized = True

        self.cur_path = cur_path or os.getcwd()
        self._conf_path = self._resolve_config_path(self.cur_path)
        self._last_mtime = None
        self._last_size = None
        self._config_dict = {}
        self._listeners = []

        # Load initial configuration from disk or defaults
        self._load_initial_config()

        # Non-blocking PyQt QTimer for file monitoring
        self._timer = QTimer(self)
        self._timer.setInterval(1000)  # Check every 1000ms
        self._timer.timeout.connect(self._check_file_update)
        self._timer.start()
        logger.info(f"Central Config Manager initialized. Monitoring: {self._conf_path}")

    def _resolve_config_path(self, base_path):
        candidate_1 = os.path.join(base_path, "config", "settings.ini")
        candidate_2 = os.path.join(base_path, "config", "setting.ini")
        if os.path.exists(candidate_1):
            return candidate_1
        elif os.path.exists(candidate_2):
            return candidate_2
        return candidate_1

    def _load_initial_config(self):
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        loaded_dict = {}

        if os.path.exists(self._conf_path):
            try:
                config.read(self._conf_path, encoding="utf-8")
                for sec in config.sections():
                    loaded_dict[sec] = dict(config.items(sec))
                self._last_mtime = os.path.getmtime(self._conf_path)
                self._last_size = os.path.getsize(self._conf_path)
            except Exception as e:
                logger.error(f"Error reading initial config from {self._conf_path}: {e}")

        # Fill any missing keys from DEFAULT_CONFIG
        merged = {}
        for sec, sec_defaults in DEFAULT_CONFIG.items():
            merged[sec] = {}
            for key, def_val in sec_defaults.items():
                if sec in loaded_dict and key in loaded_dict[sec]:
                    merged[sec][key] = loaded_dict[sec][key]
                else:
                    merged[sec][key] = def_val

        # Preserve unknown keys from file
        for sec in loaded_dict:
            if sec not in merged:
                merged[sec] = {}
            for key, val in loaded_dict[sec].items():
                if key not in merged[sec]:
                    merged[sec][key] = val
                    logger.warning(f"Detected unknown configuration key at startup: [{sec}] {key} = {val}")

        self._config_dict = merged
        self._sync_attributes()

    def _validate_config(self, new_dict):
        """
        Validate new configuration. Returns (is_valid, error_message).
        """
        try:
            # Check Threshold
            if "THRESHOLD" in new_dict and "MIN_THRESHOLD" in new_dict["THRESHOLD"]:
                th = float(new_dict["THRESHOLD"]["MIN_THRESHOLD"])
                if not (0.0 <= th <= 1.0):
                    return False, f"MIN_THRESHOLD must be between 0.0 and 1.0, got {th}"

            # Check Truck Threshold
            if "TRUCK_THRESHOLD" in new_dict and "TRUCK_THRS" in new_dict["TRUCK_THRESHOLD"]:
                tth = float(new_dict["TRUCK_THRESHOLD"]["TRUCK_THRS"])
                if not (0.0 <= tth <= 1.0):
                    return False, f"TRUCK_THRS must be between 0.0 and 1.0, got {tth}"

            # Check Person Limit
            if "PERSON_CONFIGRATION" in new_dict and "PERSON_LIMIT" in new_dict["PERSON_CONFIGRATION"]:
                pl = int(new_dict["PERSON_CONFIGRATION"]["PERSON_LIMIT"])
                if pl < 0:
                    return False, f"PERSON_LIMIT must be non-negative, got {pl}"

            # Check Time Limit
            if "TIME_CHUNKS" in new_dict and "TIME_LIMIT" in new_dict["TIME_CHUNKS"]:
                tl = float(new_dict["TIME_CHUNKS"]["TIME_LIMIT"])
                if tl <= 0:
                    return False, f"TIME_LIMIT must be positive, got {tl}"

            # Check SMTP Port
            if "EMAIL_CONFIGRATION" in new_dict and "SMPT_PORT" in new_dict["EMAIL_CONFIGRATION"]:
                port = int(new_dict["EMAIL_CONFIGRATION"]["SMPT_PORT"])
                if not (1 <= port <= 65535):
                    return False, f"SMPT_PORT must be between 1 and 65535, got {port}"

            # Check Live Frame Resolution
            if "LIVE_FRAME_RESOLUTION" in new_dict and "WIDTH_AND_HEIGHT" in new_dict["LIVE_FRAME_RESOLUTION"]:
                res_val = ast.literal_eval(new_dict["LIVE_FRAME_RESOLUTION"]["WIDTH_AND_HEIGHT"])
                if not (isinstance(res_val, (list, tuple)) and len(res_val) == 2 and res_val[0] > 0 and res_val[1] > 0):
                    return False, f"WIDTH_AND_HEIGHT must be [width, height] positive ints, got {res_val}"

            # Check DB Name
            if "MYSQL_DB_NAME" in new_dict and "DB_NAME" in new_dict["MYSQL_DB_NAME"]:
                db = str(new_dict["MYSQL_DB_NAME"]["DB_NAME"]).strip()
                if not db:
                    return False, "DB_NAME cannot be empty"

            # Check Model Path
            if "MODEL" in new_dict and "MODEL_PATH" in new_dict["MODEL"]:
                mp = str(new_dict["MODEL"]["MODEL_PATH"]).strip()
                if not mp:
                    return False, "MODEL_PATH cannot be empty"

            # Check PTZ Tracking parameters
            if "PTZ_TRACKING" in new_dict:
                ptz_sec = new_dict["PTZ_TRACKING"]
                if "MIN_INLIERS" in ptz_sec:
                    mi = int(ptz_sec["MIN_INLIERS"])
                    if mi < 6:
                        return False, f"MIN_INLIERS must be >= 6, got {mi}"
                if "SMOOTHING_FACTOR" in ptz_sec:
                    sf = float(ptz_sec["SMOOTHING_FACTOR"])
                    if not (0.1 <= sf <= 1.0):
                        return False, f"SMOOTHING_FACTOR must be between 0.1 and 1.0, got {sf}"

            return True, ""
        except Exception as e:
            return False, f"Exception during validation: {e}"

    def _check_file_update(self):
        """
        Polls file modification timestamp non-blockingly.
        """
        if not os.path.exists(self._conf_path):
            return

        try:
            mtime = os.path.getmtime(self._conf_path)
            size = os.path.getsize(self._conf_path)
        except OSError:
            return

        if self._last_mtime is not None and mtime == self._last_mtime and size == self._last_size:
            return

        if size == 0:
            # File is being written or emptied temporarily; preserve last valid config
            logger.warning("Config file is currently 0 bytes (busy write). Preserving last valid configuration.")
            return

        # Attempt to parse
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        try:
            config.read(self._conf_path, encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to parse config file ({e}). Preserving last valid configuration.")
            return

        raw_new_dict = {}
        for sec in config.sections():
            raw_new_dict[sec] = dict(config.items(sec))

        # Validate
        is_valid, err_msg = self._validate_config(raw_new_dict)
        if not is_valid:
            logger.warning(f"Config validation failed: {err_msg}. Preserving last valid configuration.")
            return

        # Build complete new dict with defaults for missing keys
        new_dict = {}
        removed_keys = {}
        added_keys = {}
        modified_keys = {}

        for sec, sec_defaults in DEFAULT_CONFIG.items():
            new_dict[sec] = {}
            for key, def_val in sec_defaults.items():
                if sec in raw_new_dict and key in raw_new_dict[sec]:
                    new_val = raw_new_dict[sec][key]
                    new_dict[sec][key] = new_val
                    old_val = self._config_dict.get(sec, {}).get(key)
                    if old_val is not None and old_val != new_val:
                        modified_keys[(sec, key)] = (old_val, new_val)
                    elif old_val is None:
                        added_keys[(sec, key)] = new_val
                else:
                    # Key was removed! Fallback to default
                    new_dict[sec][key] = def_val
                    if sec in self._config_dict and key in self._config_dict[sec]:
                        old_val = self._config_dict[sec][key]
                        removed_keys[(sec, key)] = old_val
                        logger.info(f"Key [{sec}] {key} removed. Reverting to default: {def_val}")

        # Check for unknown added keys
        for sec in raw_new_dict:
            if sec not in new_dict:
                new_dict[sec] = {}
            for key, val in raw_new_dict[sec].items():
                if key not in new_dict[sec]:
                    new_dict[sec][key] = val
                    if sec not in self._config_dict or key not in self._config_dict[sec]:
                        added_keys[(sec, key)] = val
                        logger.warning(f"Unknown configuration key added: [{sec}] {key} = {val}. Logging without action.")
                    elif self._config_dict[sec][key] != val:
                        modified_keys[(sec, key)] = (self._config_dict[sec][key], val)

        self._last_mtime = mtime
        self._last_size = size

        if not modified_keys and not added_keys and not removed_keys:
            return

        logger.info(
            f"Configuration changes detected: Modified={len(modified_keys)}, "
            f"Added={len(added_keys)}, Removed={len(removed_keys)}"
        )
        for (s, k), (o, n) in modified_keys.items():
            logger.info(f"  [MODIFIED] [{s}] {k}: '{o}' -> '{n}'")
        for (s, k), v in added_keys.items():
            logger.info(f"  [ADDED] [{s}] {k}: '{v}'")
        for (s, k), o in removed_keys.items():
            logger.info(f"  [REMOVED] [{s}] {k} (was '{o}')")

        # Update current configuration and synchronized attributes
        self._config_dict = new_dict
        self._sync_attributes()

        # Emit specific signals
        if ("MODEL", "MODEL_PATH") in modified_keys or ("COCO_PATH", "CLASS_FILE") in modified_keys:
            new_model = self.get_model_path()
            new_coco = self.get_coco_path()
            logger.info(f"Emitting model_changed signal: model={new_model}, coco={new_coco}")
            self.model_changed.emit(new_model, new_coco)

        if ("MYSQL_DB_NAME", "DB_NAME") in modified_keys:
            new_db = self.get_db_name()
            logger.info(f"Emitting database_changed signal: db={new_db}")
            self.database_changed.emit(new_db)

        # Emit general reload signal
        self.config_reloaded.emit(modified_keys, added_keys, removed_keys)

        # Notify custom listeners
        for listener in list(self._listeners):
            try:
                listener(modified_keys, added_keys, removed_keys)
            except Exception as e:
                logger.error(f"Error in config listener callback: {e}")

    def _sync_attributes(self):
        """
        Keeps legacy direct class attributes in sync for 100% backward compatibility.
        """
        c = self._config_dict
        self.telegramTokenId = c.get("TELEGRAM", {}).get("APITOKEN", DEFAULT_CONFIG["TELEGRAM"]["APITOKEN"])
        self.telegramChatId = c.get("TELEGRAM", {}).get("CHAT_ID", DEFAULT_CONFIG["TELEGRAM"]["CHAT_ID"])
        self.dbPath = c.get("MYSQL_DB_NAME", {}).get("DB_NAME", DEFAULT_CONFIG["MYSQL_DB_NAME"]["DB_NAME"])
        self.modelPath = c.get("MODEL", {}).get("MODEL_PATH", DEFAULT_CONFIG["MODEL"]["MODEL_PATH"])
        self.threshold = c.get("THRESHOLD", {}).get("MIN_THRESHOLD", DEFAULT_CONFIG["THRESHOLD"]["MIN_THRESHOLD"])
        self.cocoPath = c.get("COCO_PATH", {}).get("CLASS_FILE", DEFAULT_CONFIG["COCO_PATH"]["CLASS_FILE"])
        self.objectList = c.get("OBJECTS", {}).get("TARGET_OBJECTS", DEFAULT_CONFIG["OBJECTS"]["TARGET_OBJECTS"])
        self.liveFrameResolution = c.get("LIVE_FRAME_RESOLUTION", {}).get("WIDTH_AND_HEIGHT", DEFAULT_CONFIG["LIVE_FRAME_RESOLUTION"]["WIDTH_AND_HEIGHT"])
        self.SMPT_SERVER = c.get("EMAIL_CONFIGRATION", {}).get("SMPT_SERVER", DEFAULT_CONFIG["EMAIL_CONFIGRATION"]["SMPT_SERVER"])
        self.SMPT_PORT = c.get("EMAIL_CONFIGRATION", {}).get("SMPT_PORT", DEFAULT_CONFIG["EMAIL_CONFIGRATION"]["SMPT_PORT"])
        self.SENDER_EMAIL = c.get("EMAIL_CONFIGRATION", {}).get("SENDER_EMAIL", DEFAULT_CONFIG["EMAIL_CONFIGRATION"]["SENDER_EMAIL"])
        self.SENDER_PASSWORD = c.get("EMAIL_CONFIGRATION", {}).get("SENDER_PASSWORD", DEFAULT_CONFIG["EMAIL_CONFIGRATION"]["SENDER_PASSWORD"])
        self.RECICPIENT_EMAIL = c.get("EMAIL_CONFIGRATION", {}).get("RECICPIENT_EMAIL", DEFAULT_CONFIG["EMAIL_CONFIGRATION"]["RECICPIENT_EMAIL"])
        self.defaultGif = c.get("DEFAULT_POPUP_GIF", {}).get("DEFAULT_GIF", DEFAULT_CONFIG["DEFAULT_POPUP_GIF"]["DEFAULT_GIF"])
        self.detectedDataPath = c.get("DETECTED_DATA", {}).get("DETECTED_DATA_PATH", DEFAULT_CONFIG["DETECTED_DATA"]["DETECTED_DATA_PATH"])
        time_sec = c.get("TIME_CHUNKS", {})
        self.timeChunkToSaveFrame = time_sec.get("TIME_LIMIT") or time_sec.get("time_limit", "5")
        self.soundTimeLimit = time_sec.get("SOUND_TIME_LIMIT") or time_sec.get("sound_time_limit", "5") or self.timeChunkToSaveFrame
        self.alertStartTime = c.get("ALERT_TIME_ZONE", {}).get("START_TIME", None)
        self.alertEndTime = c.get("ALERT_TIME_ZONE", {}).get("END_TIME", None)
        self.wholeDayAlert = c.get("ALERT_24_HOUR", {}).get("DAY_NAME", DEFAULT_CONFIG["ALERT_24_HOUR"]["DAY_NAME"])
        self.truckThreshold = c.get("TRUCK_THRESHOLD", {}).get("TRUCK_THRS", DEFAULT_CONFIG["TRUCK_THRESHOLD"]["TRUCK_THRS"])
        self.person_limit_count = c.get("PERSON_CONFIGRATION", {}).get("PERSON_LIMIT", DEFAULT_CONFIG["PERSON_CONFIGRATION"]["PERSON_LIMIT"])
        ptz_cfg = c.get("PTZ_TRACKING", {})
        self.enable_ptz_tracking = str(ptz_cfg.get("ENABLE_PTZ_ROI_TRACKING", DEFAULT_CONFIG["PTZ_TRACKING"]["ENABLE_PTZ_ROI_TRACKING"])).strip().lower() in ("true", "1", "yes")
        self.ptz_min_inliers = ptz_cfg.get("MIN_INLIERS", DEFAULT_CONFIG["PTZ_TRACKING"]["MIN_INLIERS"])
        self.ptz_smoothing_factor = ptz_cfg.get("SMOOTHING_FACTOR", DEFAULT_CONFIG["PTZ_TRACKING"]["SMOOTHING_FACTOR"])

    def register_listener(self, callback):
        if callback not in self._listeners:
            self._listeners.append(callback)

    def unregister_listener(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def stop_watcher(self):
        """
        Stops the QTimer watcher cleanly on application shutdown.
        """
        if hasattr(self, "_timer") and self._timer.isActive():
            self._timer.stop()
            logger.info("Config watcher timer stopped cleanly.")

    def trigger_reload_check(self):
        """
        Manually trigger a check for testing or programmatic changes.
        """
        self._check_file_update()

    # Getters
    def get_db_name(self):
        return self.dbPath

    def get_model_path(self):
        return self.modelPath

    def get_threshold(self):
        return self.threshold

    def get_default_gif(self):
        return self.defaultGif

    def get_coco_path(self):
        return self.cocoPath

    def get_object_list(self):
        return self.objectList

    def get_frame_resolution(self):
        return self.liveFrameResolution

    def get_smpt_server(self):
        return self.SMPT_SERVER

    def get_smpt_port(self):
        return self.SMPT_PORT

    def get_sender_email(self):
        return self.SENDER_EMAIL

    def get_sender_password(self):
        return self.SENDER_PASSWORD

    def get_recipient_email(self):
        return self.RECICPIENT_EMAIL

    def get_detected_frame_path(self):
        return self.detectedDataPath

    def get_time_chunks(self):
        return self.timeChunkToSaveFrame

    def get_sound_time_chunks(self):
        return getattr(self, "soundTimeLimit", self.timeChunkToSaveFrame)

    def get_telegram_token_id(self):
        return self.telegramTokenId

    def get_telegram_chat_id(self):
        return self.telegramChatId

    def get_alert_start_time(self):
        return self.alertStartTime

    def get_alert_end_time(self):
        return self.alertEndTime

    def get_whole_day_alert(self):
        return self.wholeDayAlert

    def get_truck_thrsh(self):
        return self.truckThreshold

    def get_person_limit_count(self):
        return self.person_limit_count

    def get_ptz_tracking_enabled(self):
        return bool(getattr(self, "enable_ptz_tracking", True))

    def get_ptz_min_inliers(self):
        try:
            return max(6, int(getattr(self, "ptz_min_inliers", 10)))
        except Exception:
            return 10

    def get_ptz_smoothing_factor(self):
        try:
            val = float(getattr(self, "ptz_smoothing_factor", 0.75))
            return max(0.1, min(1.0, val))
        except Exception:
            return 0.75

    def get_raw_config(self):
        return dict(self._config_dict)
