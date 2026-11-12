# AI-Powered Intrusion & Restricted Area Detection System

An enterprise-grade, real-time perimeter security and computer vision application built with **Python**, **PyQt5**, **YOLOv5 (PyTorch)**, and **OpenCV**. The system monitors multiple RTSP IP camera streams or local video feeds, accurately detects intruders (humans, animals, vehicles), verifies violations against custom-defined **Regions of Interest (ROI)** and **Virtual Tripwires**, and triggers multi-channel alerts instantly.

---

## Key Features

- **Multi-Camera Management:** Connect and simultaneously process multiple live RTSP/CCTV camera feeds and recorded video streams.
- **YOLOv5 Target Detection & Tracking:** Real-time deep learning detection optimized for CPU multi-threading and CUDA GPU acceleration.
- **Custom ROI & Tripwire Drawing:** Define custom polygon danger zones and virtual crossing tripwires directly on the live camera canvas.
- **Multi-Channel Alert System:**
  - **Live Floating HUD Popups:** Compact, non-overlapping alert cards on the live video stream showing a clear target thumbnail crop, confidence score, zone label, and auto-dismiss timer.
  - **Audio / Buzzer Alerts:** Local sound alerts triggered immediately upon intrusion detection.
  - **Telegram Bot Notifications:** Automatic instant dispatch of intrusion alert messages with event timestamps.
  - **Email Alerts:** Automated SMTP email alerts with intrusion logs.
- **Analytics & Incident Records:** Intrusion event logging, snapshot captures saved locally, and historical reporting tab.

---

## Region of Interest (ROI) & Tripwire Setup

The application allows users to restrict specific sensitive areas on camera feeds without requiring manual code adjustments:

### 1. Restricted Danger Zones (Polygons)
- Mark sensitive or hazard zones (e.g., equipment enclosures, solar fields, perimeters).
- An intrusion alarm is raised when a detected object's bounding box intersects or enters the defined polygon boundary.

### 2. Virtual Tripwires (Boundary Lines)
- Draw directional virtual tripwires across gates, pathways, or fence lines.
- The system monitors object centroids across consecutive frames and detects crossing events.

### How to Configure ROIs in the Application:
1. Select the desired camera from the **Camera dropdown** list.
2. Click the **`Draw Lines`** button on the bottom control panel.
3. An interactive canvas opens:
   - **Click** points on the camera frame to create polygon boundary vertices or line endpoints.
   - Complete the zone to lock in the coordinates.
4. The coordinates are automatically stored in the database (`settings.ini` / MySQL) and rendered in real-time on the camera view.
5. To reset or clear configured boundaries, click **`Remove Lines`**.

---

## Quick Start Guide

### Prerequisites
- **Operating System:** Windows 10/11 or Linux
- **Python:** Python 3.8 to 3.10
- **Database:** MySQL Server installed and running

### 1. Clone the Repository
```bash
git clone https://github.com/your-username/intrusion-detection-system.git
cd intrusion-detection-system
```

### 2. Set Up Virtual Environment (Recommended)
```bash
# Create virtual environment
python -m venv venv

# Activate on Windows:
.\venv\Scripts\activate

# Activate on Linux/macOS:
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

> **Note (PyTorch with GPU):** If you have an NVIDIA GPU and CUDA installed, install the CUDA-enabled PyTorch build from [pytorch.org](https://pytorch.org/).

### 4. Configuration
Open `config/settings.ini` and verify or customize your parameters:
- **Model Path:** Path to your YOLO weights file (`MODEL_PATH = .\Detection\model\animal_human_detection.pt`).
- **Target Objects:** Objects to detect (`TARGET_OBJECTS = animal,human`).
- **Detection Threshold:** Confidence cutoff (`MIN_THRESHOLD = 0.50`).
- **Telegram Notifications:** Set your bot `APITOKEN` and `CHAT_ID`.
- **Database:** Set your MySQL credentials and database name (`intrusion_db`).
- **Email (Optional):** Configure SMTP credentials for email alerts.

### 5. Launch the Application
```bash
python restricted_area_detection.py
```

---

## Project Structure

```text
├── config/
│   └── settings.ini                 # Central application configuration
├── Detection/
│   ├── model/                       # Trained YOLOv5 model weights (.pt)
│   └── data/                        # Dataset / class definitions (coco.yaml)
├── Modules/
│   ├── Live/
│   │   ├── alert_popup.py           # In-stream HUD floating alert popup cards
│   │   ├── cameraMgr.py             # Multi-stream camera orchestration
│   │   ├── camera.py                # RTSP/Video stream capture & inference worker
│   │   ├── roi_renderer.py          # Real-time polygon zone & tripwire rendering
│   │   └── tracker.py               # Object tracking & trajectory estimation
│   ├── Analytics/                   # Historical data, search, and reports
│   └── DB/                          # Database connection and CRUD manager
├── gui/                             # PyQt5 graphical interface components
├── DetectedData/                    # Auto-saved intrusion crop images & snapshots
├── requirements.txt                 # Project dependencies
├── restricted_area_detection.py     # Main application entry point
└── README.md                        # Documentation
```

---

## License

This project is licensed under the [MIT License](LICENSE).

