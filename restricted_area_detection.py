import sys
import os

# FFmpeg / OpenCV thread stability across concurrent multi-camera streams
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "threads;1"

import cv2
import torch

# Hardware & OpenCL / Threading Optimizations
if cv2.ocl.haveOpenCL():
    cv2.ocl.setUseOpenCL(True)
if not torch.cuda.is_available():
    try:
        torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
    except Exception:
        pass
import qdarkstyle
from Modules.Live.cameraMgr import *
from Modules.Live.configRead import *
from Modules.Analytics.AnalyticsData import *
from Modules.DB.DbManagerMysql import *
from gui.FaceMaster import *
from PyQt5.QtWidgets import QWidget, QMenu
import time
import json
import requests

from Modules.Live.roi_renderer import (
    parse_rois,
    draw_restricted_danger_zone,
    draw_virtual_tripwire, 
    DEFAULT_SOLAR_ZONE,
    DEFAULT_TRIPWIRE
)

class DrawLinesUI(QWidget):
    def __init__(self, cameraConf, dbr, parent=None, initial_mode="ZONE"):
        super(DrawLinesUI, self).__init__(parent)

        self.dbr = dbr
        self.cameraConf = cameraConf
        self.mainWidget = parent

        currentCamera = self.mainWidget.camList.currentText()
        if not currentCamera or currentCamera.strip() in ("", "Select Camera"):
            return

        frame = None
        # 1. Try to get frame from active running camera worker
        if self.cameraConf is not None and hasattr(self.cameraConf, "camerDict"):
            if currentCamera in self.cameraConf.camerDict:
                running_cam = self.cameraConf.camerDict[currentCamera]
                if running_cam.orgFrame is not None:
                    frame = running_cam.orgFrame.copy()

        # 2. If camera is not active or frame is None, grab a frame directly from the camera URL in DB
        if frame is None:
            cam_data = self.dbr.select(f"SELECT camUrl FROM camera WHERE cameName = '{currentCamera}'")
            if cam_data and len(cam_data) > 0 and cam_data[0][0]:
                cam_url = cam_data[0][0]
                cap = cv2.VideoCapture(cam_url)
                if cap.isOpened():
                    ret, sample_frame = cap.read()
                    if ret and sample_frame is not None:
                        frame = sample_frame
                cap.release()

        if frame is None:
            QMessageBox.warning(self.mainWidget, "Camera Frame Error",
                                f"Could not capture frame from {currentCamera}. Please ensure camera is connected.")
            return

        base_frame = frame.copy()
        h, w = base_frame.shape[:2]

        # Load existing ROIs ONLY for this specific camera from DB
        existing_rows = self.dbr.select(
            f"SELECT roi_data, xy, x1y1, status FROM camera_frame_coordinates WHERE cameName = '{currentCamera}'"
        )
        tripwires = []
        zones = []
        if existing_rows and len(existing_rows) > 0 and existing_rows[0][3] == 1:
            raw_roi = existing_rows[0][0]
            if raw_roi and str(raw_roi).strip() not in ('', '""', "''", "None"):
                try:
                    parsed = json.loads(raw_roi)
                except Exception:
                    try:
                        import ast
                        parsed = ast.literal_eval(raw_roi)
                    except Exception:
                        parsed = None
                if parsed:
                    tripwires, zones = parse_rois(parsed)
            # If no zones/tripwires in roi_data, check legacy xy, x1y1
            if not tripwires and not zones and existing_rows[0][1] and existing_rows[0][2]:
                xy_s = str(existing_rows[0][1]).strip()
                x1y1_s = str(existing_rows[0][2]).strip()
                if xy_s not in ('', '""', "''") and x1y1_s not in ('', '""', "''"):
                    try:
                        import ast
                        p1 = list(ast.literal_eval(xy_s))
                        p2 = list(ast.literal_eval(x1y1_s))
                        tripwires = [[p1, p2]]
                    except Exception:
                        pass

        # Drawing state
        # modes: "TRIPWIRE", "ZONE"
        state = {
            "mode": initial_mode,
            "current_pts": [],
            "mouse_pos": (0, 0),
            "tripwires": tripwires,
            "zones": zones
        }

        def mouse_callback(event, x, y, flags, param):
            state["mouse_pos"] = (x, y)

            if event == cv2.EVENT_LBUTTONDOWN:
                if state["mode"] == "TRIPWIRE":
                    state["current_pts"].append([x, y])
                    if len(state["current_pts"]) == 2:
                        state["tripwires"].append(state["current_pts"].copy())
                        state["current_pts"].clear()
                elif state["mode"] == "ZONE":
                    # Automatically close polygon loop if clicking near the starting vertex!
                    if len(state["current_pts"]) >= 3:
                        p_start = state["current_pts"][0]
                        dist = np.hypot(x - p_start[0], y - p_start[1])
                        if dist < 22:
                            state["zones"].append({
                                "label": "RESTRICTED AREA",
                                "points": np.array(state["current_pts"].copy(), dtype=np.int32),
                                "raw_points": state["current_pts"].copy()
                            })
                            state["current_pts"].clear()
                            return
                    state["current_pts"].append([x, y])

            elif event == cv2.EVENT_RBUTTONDOWN:
                if state["mode"] == "ZONE" and len(state["current_pts"]) >= 3:
                    state["zones"].append({
                        "label": "RESTRICTED AREA",
                        "points": np.array(state["current_pts"].copy(), dtype=np.int32),
                        "raw_points": state["current_pts"].copy()
                    })
                    state["current_pts"].clear()
                elif state["mode"] == "TRIPWIRE" and len(state["current_pts"]) >= 2:
                    state["tripwires"].append(state["current_pts"].copy())
                    state["current_pts"].clear()

        mode_name = "Restriction Area" if state["mode"] == "ZONE" else "Virtual Tripwire"
        window_name = f"ROI Setup - {currentCamera} ({mode_name})"
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        cv2.setMouseCallback(window_name, mouse_callback)

        print(f"\n--- ROI Setup for [{currentCamera}] - Mode: {mode_name} ---")
        if state["mode"] == "ZONE":
            print("• Left-click to add polygon vertices around the danger area.")
            print("• Click near the first vertex, Right-click, or press Enter to close the loop!")
        else:
            print("• Left-click 2 points to draw the virtual tripwire crossing line.")
        print("• [C] Clear current points | [R] Reset camera ROIs | [S] or [ESC] Save & Exit\n")

        while True:
            display_frame = base_frame.copy()

            # 1. Render all completed Danger Zones (with translucent red fill & reference HUD badge)
            for z in state["zones"]:
                draw_restricted_danger_zone(display_frame, z["points"], label=z.get("label", "RESTRICTED AREA"))

            # 2. Render all completed Tripwires (clean lines without label box)
            for tw in state["tripwires"]:
                draw_virtual_tripwire(display_frame, tw)

            # 3. Render current in-progress shape
            cur_pts = state["current_pts"]
            m_pos = state["mouse_pos"]

            if len(cur_pts) > 0:
                if state["mode"] == "TRIPWIRE":
                    for idx in range(len(cur_pts) - 1):
                        cv2.line(display_frame, tuple(cur_pts[idx]), tuple(cur_pts[idx + 1]), (0, 215, 255), 1, cv2.LINE_AA)
                    cv2.line(display_frame, tuple(cur_pts[-1]), m_pos, (0, 255, 255), 1, cv2.LINE_AA)
                    for pt in cur_pts:
                        cv2.circle(display_frame, tuple(pt), 4, (0, 215, 255), -1, cv2.LINE_AA)
                        cv2.circle(display_frame, tuple(pt), 2, (255, 255, 255), -1, cv2.LINE_AA)
                elif state["mode"] == "ZONE":
                    for idx in range(len(cur_pts) - 1):
                        cv2.line(display_frame, tuple(cur_pts[idx]), tuple(cur_pts[idx + 1]), (0, 0, 255), 2, cv2.LINE_AA)
                    cv2.line(display_frame, tuple(cur_pts[-1]), m_pos, (0, 60, 255), 1, cv2.LINE_AA)
                    # Closing guide line from mouse to start vertex
                    if len(cur_pts) >= 2:
                        cv2.line(display_frame, m_pos, tuple(cur_pts[0]), (50, 50, 220), 1, cv2.LINE_AA)
                    for pt in cur_pts:
                        cv2.circle(display_frame, tuple(pt), 5, (0, 0, 255), -1, cv2.LINE_AA)
                        cv2.circle(display_frame, tuple(pt), 2, (255, 255, 255), -1, cv2.LINE_AA)

            cv2.imshow(window_name, display_frame)

            key = cv2.waitKey(20) & 0xFF
            if key == 27 or key == ord('s') or key == ord('S'):  # ESC or S: Save & Exit
                break
            elif key in (ord('1'), ord('t'), ord('T')):
                state["mode"] = "TRIPWIRE"
            elif key in (ord('2'), ord('p'), ord('P')):
                state["mode"] = "ZONE"
            elif key in (ord('d'), ord('D')):
                state["zones"] = [{
                    "label": DEFAULT_SOLAR_ZONE["label"],
                    "points": np.array(DEFAULT_SOLAR_ZONE["points"], dtype=np.int32),
                    "raw_points": DEFAULT_SOLAR_ZONE["points"]
                }]
                state["tripwires"] = [DEFAULT_TRIPWIRE]
                state["current_pts"].clear()
                print(f"Loaded template for {currentCamera}!")
            elif key in (ord('c'), ord('C')):
                state["current_pts"].clear()
            elif key in (ord('r'), ord('R')):
                state["tripwires"].clear()
                state["zones"].clear()
                state["current_pts"].clear()
                print(f"All ROIs cleared for {currentCamera}.")
            elif key == 13:  # Enter key
                if state["mode"] == "ZONE" and len(state["current_pts"]) >= 3:
                    state["zones"].append({
                        "label": "RESTRICTED AREA",
                        "points": np.array(state["current_pts"].copy(), dtype=np.int32),
                        "raw_points": state["current_pts"].copy()
                    })
                    state["current_pts"].clear()
                elif state["mode"] == "TRIPWIRE" and len(state["current_pts"]) >= 2:
                    state["tripwires"].append(state["current_pts"].copy())
                    state["current_pts"].clear()
                else:
                    break

        cv2.destroyWindow(window_name)

        # Format zones for JSON storage
        serializable_zones = []
        for z in state["zones"]:
            pts_list = z.get("raw_points")
            if pts_list is None:
                pts_list = z["points"].tolist() if hasattr(z["points"], "tolist") else list(z["points"])
            serializable_zones.append({
                "label": z.get("label", "RESTRICTED AREA"),
                "points": pts_list
            })

        has_items = (len(state["tripwires"]) > 0 or len(serializable_zones) > 0)
        new_status = 1 if has_items else 0

        roi_dict = {
            "tripwires": state["tripwires"],
            "zones": serializable_zones
        }
        roi_json = json.dumps(roi_dict)
        roi_save_val = roi_json if has_items else '""'

        # Store xy, x1y1 for first tripwire (legacy DB coordinates support)
        xy_val = '""'
        x1y1_val = '""'
        if len(state["tripwires"]) > 0 and len(state["tripwires"][0]) >= 2:
            p1 = state["tripwires"][0][0]
            p2 = state["tripwires"][0][1]
            xy_val = f"({int(p1[0])}, {int(p1[1])})"
            x1y1_val = f"({int(p2[0])}, {int(p2[1])})"

        # Upsert into camera_frame_coordinates strictly for currentCamera
        existing = self.dbr.select(f"SELECT id FROM camera_frame_coordinates WHERE cameName = '{currentCamera}'")
        if existing and len(existing) > 0:
            update_sql = f"""
                UPDATE camera_frame_coordinates
                SET status = {new_status}, roi_data = '{roi_save_val}', xy = '{xy_val}', x1y1 = '{x1y1_val}'
                WHERE cameName = '{currentCamera}';
            """
        else:
            update_sql = f"""
                INSERT INTO camera_frame_coordinates (cameName, status, roi_data, xy, x1y1)
                VALUES ('{currentCamera}', {new_status}, '{roi_save_val}', '{xy_val}', '{x1y1_val}');
            """
        self.dbr.execute(update_sql)

        # In-place update active running camera instance (if running in background)
        if self.cameraConf is not None and hasattr(self.cameraConf, "camerDict"):
            if currentCamera in self.cameraConf.camerDict:
                cam_obj = self.cameraConf.camerDict[currentCamera]
                cam_obj.MC_box = [roi_dict] if has_items else []
                if xy_val != '""' and x1y1_val != '""':
                    cam_obj.lineCoordinate = [state["tripwires"][0][0], state["tripwires"][0][1]]
                else:
                    cam_obj.lineCoordinate = None
                if hasattr(cam_obj, "tracker"):
                    if hasattr(cam_obj.tracker, "alerted_ids"):
                        cam_obj.tracker.alerted_ids.clear()
                    if hasattr(cam_obj.tracker, "alerted_tripwires"):
                        cam_obj.tracker.alerted_tripwires.clear()
                    if hasattr(cam_obj.tracker, "alerted_zones"):
                        cam_obj.tracker.alerted_zones.clear()

            if hasattr(self.cameraConf, "camera_with_roi"):
                self.cameraConf.camera_with_roi[currentCamera] = [roi_dict] if has_items else []
            if hasattr(self.cameraConf, "camera_with_coordinates"):
                if xy_val != '""' and x1y1_val != '""':
                    self.cameraConf.camera_with_coordinates[currentCamera] = [
                        state["tripwires"][0][0], state["tripwires"][0][1]
                    ]
                else:
                    self.cameraConf.camera_with_coordinates.pop(currentCamera, None)

        self.mainWidget.newCoordinate = True

        print(f"Dynamic ROI saved for [{currentCamera}] in DB: status={new_status}, tripwires={len(state['tripwires'])}, zones={len(serializable_zones)}")

    def mouseDoubleClickEvent(self, event):
        event.accept()


class ImageFrame(QFrame):
    def __init__(self):
        super().__init__()
        self.image_label = QLabel()
        self.image_label.setFixedSize(120, 110)
        self.image_label.setStyleSheet("border: 1px solid white;")
        layout = QVBoxLayout()
        layout.addWidget(self.image_label)
        self.setLayout(layout)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)


class FaceRecogApp(QtWidgets.QMainWindow):
    def __init__(self):
        try:
            super(FaceRecogApp, self).__init__()
            self.mainWidget = TabWindow()
            self.mainWidget.drawLine.clicked.connect(self.drawLinesInFrame)
            self.setCentralWidget(self.mainWidget)
            self.setWindowTitle("Entry in Restricted area Detection")
            self.mainWidget.CameraConf.clicked.connect(self.configCamera)
            self.Config = ConfigData(os.getcwd())

            # self.dbMysqlMgr = Databasemgr(self.Config.get_db_path())
            self.dbMysqlMgr = DatabaseMysqlmgr(self.Config.get_db_name())
            self.analytics = AnalyticData(self.dbMysqlMgr, self.mainWidget.Analyticstab, self.mainWidget)
            self.cameraList = []
            self.cameraConf = None
            self.display_cam_list()
            self.set_bottom_frame()
            desktop = QApplication.desktop()
            width = desktop.width()
            height = desktop.height()
            self.setFixedSize(width - 10, height - 75)
            # widget_geometry = self.geometry()
            # print(f"Widget geometry: {widget_geometry}")
            # widget_width = widget_geometry.width()  # 354
            # widget_height = widget_geometry.height()  # 406
            
            # Automatically start cameras with status = 1
            auto_start_cameras = [row[1] for row in self.cameraList if len(row) > 4 and row[4] == 1]
            if auto_start_cameras:
                print("Opening Camera Manager Automatically...")
                if self.cameraConf is None:
                    self.cameraConf = CameraMgr(self.dbMysqlMgr, self.cameraList, auto_start_cameras, self.Config, self.mainWidget)
                print("Auto restoring previous cameras according to database status...")
                for cam_name in auto_start_cameras:
                    print(f"Auto activating: {cam_name}")
                self.cameraConf.startCamera()

            # Connect to ConfigManager database change
            self.Config.database_changed.connect(self.on_database_changed)

            self.show()

        except Exception as e:
            print(e)
            exit(1)

    def drawLinesInFrame(self):
        currentCamera = self.mainWidget.camList.currentText()
        if not currentCamera or currentCamera.strip() in ("", "Select Camera"):
            QMessageBox.warning(self, "Camera Selection", "Please select a camera from the camera dropdown first before drawing ROI.")
            return
                # Present 2 distinct options: Restriction Area (Danger Zone) & Virtual Tripwire
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #313131;
                color: #ffffff;
                border: 2px solid #455364;
                border-style: outset;
                border-radius: 4px;
                font-family: "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif;
                font-size: 13px;
                padding: 4px;
            }
            QMenu::item {
                background-color: transparent;
                color: #ffffff;
                padding: 8px 24px;
                margin: 2px 4px;
                border-radius: 3px;
                font-family: "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif;
            }
            QMenu::item:selected {
                background-color: #455364;
                color: #72C9FF;
                border: 1px solid #72C9FF;
                font-weight: 600;
            }
            QMenu::separator {
                height: 1px;
                background-color: #455364;
                margin: 4px 6px;
            }
        """)

        action_zone = menu.addAction("Draw Restriction Area (Danger Zone)")
        action_tripwire = menu.addAction("Draw Virtual Tripwire (Line Crossing)")

        button_rect = self.mainWidget.drawLine.rect()
        pos = self.mainWidget.drawLine.mapToGlobal(button_rect.bottomLeft())

        selected_action = menu.exec_(pos)
        if selected_action == action_zone:
            DrawLinesUI(self.cameraConf, self.dbMysqlMgr, self.mainWidget, initial_mode="ZONE")
        elif selected_action == action_tripwire:
            DrawLinesUI(self.cameraConf, self.dbMysqlMgr, self.mainWidget, initial_mode="TRIPWIRE")

    def set_bottom_frame(self):
        # self.DetectLayout = QtWidgets.QHBoxLayout()
        detectLayoutButton = QHBoxLayout()
        for f in range(10):
            image_frame = ImageFrame()
            detectLayoutButton.addWidget(image_frame)
        self.mainWidget.FrmDetect.setLayout(detectLayoutButton)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.WindowStateChange:  # Check for state change
            if self.windowState() & Qt.WindowMinimized:  # If the window is minimized
                                self.mainWidget.hideAndShow.setStyleSheet("QPushButton"
                                                          "{"
                                                          "background-color : #74C9FF; border: 2px; color: black; border-style: outset;"
                                                          "}"
                                                          )
            elif not self.windowState() & Qt.WindowMinimized:  # If the window is restored
                                self.mainWidget.hideAndShow.setStyleSheet("QPushButton"
                                                          "{"
                                                          "background-color : #313131; border: 2px; color: white; border-style: outset;"
                                                          "}"
                                                          )
        super(FaceRecogApp, self).changeEvent(event)

    def display_cam_list(self):
        self.cameraList.clear()
        data = self.dbMysqlMgr.select("select id, cameName, camUrl, location, status from camera")
        self.mainWidget.camList.clear()
        self.mainWidget.camList.addItem("Select Camera")
        if self.mainWidget.clearLine.count() == 0:
            self.mainWidget.clearLine.addItem("Clear Line")
        active_cams = []
        for i, row in enumerate(data):
            self.cameraList.append(row)
            cam_name = row[1]
            cam_status = row[4] if len(row) > 4 else 0
            if cam_status == 1:
                active_cams.append(cam_name)
            try:
                check_coords = self.dbMysqlMgr.select(f"SELECT id FROM camera_frame_coordinates WHERE cameName = '{cam_name}'")
                if not check_coords:
                    self.dbMysqlMgr.execute(f"INSERT INTO camera_frame_coordinates (cameName, status, roi_data, xy, x1y1) VALUES ('{cam_name}', 0, '\"\"', '\"\"', '\"\"')")
            except Exception as e:
                pass

        # Only display the selected/activated camera(s) in the dropdown
        if active_cams:
            for cname in active_cams:
                self.mainWidget.camList.addItem(cname)
            self.mainWidget.camList.setCurrentIndex(1)
        else:
            self.mainWidget.camList.setCurrentIndex(0)

    def configCamera(self):
        data = self.dbMysqlMgr.select("select id, cameName, camUrl, location, status from camera")
        if data:
            self.cameraList = data
        active_cams = [row[1] for row in self.cameraList if len(row) > 4 and row[4] == 1]
        if self.cameraConf is None:
            self.cameraConf = CameraMgr(self.dbMysqlMgr, self.cameraList, active_cams, self.Config, self.mainWidget)
        else:
            self.cameraConf.cameraList = self.cameraList
            self.cameraConf.selected_camera = list(active_cams)
            self.cameraConf.display_cam_list()
        if self.cameraConf is not None:
            self.cameraConf.show()
            self.cameraConf.raise_()
            self.cameraConf.activateWindow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mainWidget.videoPlay_Widh = self.mainWidget.videoPlay.size().width()
        self.mainWidget.videoPlay_Height = self.mainWidget.videoPlay.size().height()

    def on_database_changed(self, new_db):
        print(f"[FaceRecogApp] Reconnecting to database: {new_db}")
        self.dbMysqlMgr = DatabaseMysqlmgr(new_db)
        if self.cameraConf is not None:
            self.cameraConf.dbr = self.dbMysqlMgr
            self.cameraConf.crud.dbr = self.dbMysqlMgr
        if hasattr(self, "analytics") and self.analytics is not None:
            self.analytics.dbr = self.dbMysqlMgr
        self.display_cam_list()

    def closeEvent(self, event):
        result = QMessageBox.question(self,
                                      "Confirm Exit...",
                                      "Are you sure you want to exit ?",
                                      QMessageBox.Yes | QtWidgets.QMessageBox.No)
        event.ignore()
        if result == QtWidgets.QMessageBox.Yes:
            if hasattr(self, "Config") and self.Config is not None:
                self.Config.stop_watcher()
            if self.cameraConf is not None:
                self.cameraConf.stopCamera()
            time.sleep(1)
            event.accept()


if __name__ == "__main__":
    app = QtWidgets.QApplication([])
    app.setStyleSheet(qdarkstyle.load_stylesheet_pyqt5())
    app.setStyle(QtWidgets.QStyleFactory.create("Fusion"))
    window = FaceRecogApp()
    sys.exit(app.exec_())
