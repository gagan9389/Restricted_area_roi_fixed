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
from Modules.Live.ptz_tracker import (
    MultiPTZROITracker,
    parse_roi_entries,
    serialize_roi_entries,
    next_roi_identity,
    safe_camera_key,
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
        running_cam = None
        # 1. Try to get frame from active running camera worker
        if self.cameraConf is not None and hasattr(self.cameraConf, "camerDict"):
            if currentCamera in self.cameraConf.camerDict:
                running_cam = self.cameraConf.camerDict[currentCamera]
                raw_f = running_cam.orgFrame
                if raw_f is not None:
                    frame = raw_f.copy()

        # 2. If camera is not active or frame is None, grab a frame directly from the camera URL in DB
        if frame is None:
            safe_cam = str(currentCamera).replace("'", "''")
            cam_data = self.dbr.select(f"SELECT camUrl FROM camera WHERE cameName = '{safe_cam}'")
            if cam_data and len(cam_data) > 0 and cam_data[0][0]:
                cam_url = cam_data[0][0]
                p_cap = int(cam_url) if (isinstance(cam_url, int) or (isinstance(cam_url, str) and str(cam_url).isnumeric())) else cam_url
                cap = cv2.VideoCapture(p_cap)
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

        # Load existing persisted ROI entries for this camera (keeping each ROI's original ref_key intact)
        safe_cam = str(currentCamera).replace("'", "''")
        existing_rows = self.dbr.select(
            f"SELECT xy, x1y1, roi_data, status FROM camera_frame_coordinates WHERE cameName = '{safe_cam}'"
        )
        has_row = bool(existing_rows)
        existing_entries = []
        if existing_rows and len(existing_rows) > 0 and existing_rows[0][3] == 1:
            row = existing_rows[0]
            existing_entries = parse_roi_entries(
                xy_val=row[0],
                x1y1_val=row[1],
                roi_data_val=row[2],
                camera_name=currentCamera,
            )

        # Resolve which existing ROIs are visible in THIS base_frame for visual guide display
        existing_visible = []
        if running_cam is not None and hasattr(running_cam, "get_visible_rois"):
            existing_visible = running_cam.get_visible_rois(frame=base_frame)
        elif existing_entries:
            tmp_tracker = MultiPTZROITracker(camera_name=currentCamera)
            tmp_tracker.set_rois(existing_entries, save_to_disk=False)
            if tmp_tracker.is_active():
                existing_visible = tmp_tracker.track(base_frame)
            else:
                for entry in existing_entries:
                    existing_visible.append({
                        "id": entry.get("id"),
                        "name": entry.get("name"),
                        "label": entry.get("label", "RESTRICTED AREA"),
                        "kind": entry.get("kind", "zone"),
                        "poly": np.asarray(entry["points"], dtype=np.int32).reshape(-1, 2),
                    })

        h_frame, w_frame = base_frame.shape[:2]
        ui_scale = max(1.0, w_frame / 1280.0)
        bar_h = int(round(48 * ui_scale))
        snap_dist = max(20, int(round(18 * ui_scale)))

        # Drawing state
        # modes: "TRIPWIRE", "ZONE"
        state = {
            "mode": initial_mode,
            "current_pts": [],
            "mouse_pos": (0, 0),
            "new_tripwires": [],
            "new_zones": [],
            "cleared_existing": False,
            "save_requested": False,
            "cancelled": False,
        }

        def _btn_rects(w_disp):
            pad = int(round(8 * ui_scale))
            bw_sm = int(round(92 * ui_scale))
            bw_md = int(round(118 * ui_scale))
            bw_lg = int(round(145 * ui_scale))
            y1, y2 = int(round(7 * ui_scale)), bar_h - int(round(7 * ui_scale))
            x = w_disp - pad
            cancel_rect = (x - bw_sm, y1, x, y2)
            x -= bw_sm + pad
            save_rect = (x - bw_md, y1, x, y2)
            x -= bw_md + pad
            reset_rect = (x - bw_sm, y1, x, y2)
            x -= bw_sm + pad
            add_rect = (x - bw_md, y1, x, y2)
            x -= bw_md + pad
            mode_rect = (x - bw_lg, y1, x, y2)
            return mode_rect, add_rect, reset_rect, save_rect, cancel_rect

        def _in_rect(x, y, rect):
            return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

        def _commit_current():
            pts = state["current_pts"]
            if state["mode"] == "ZONE" and len(pts) >= 3:
                state["new_zones"].append({
                    "label": "RESTRICTED AREA",
                    "points": np.array(pts.copy(), dtype=np.int32),
                    "raw_points": pts.copy(),
                })
                pts.clear()
                return True
            elif state["mode"] == "TRIPWIRE" and len(pts) >= 2:
                state["new_tripwires"].append(pts.copy())
                pts.clear()
                return True
            return False

        def mouse_callback(event, x, y, flags, param):
            state["mouse_pos"] = (x, y)

            if event == cv2.EVENT_LBUTTONDOWN:
                if y < bar_h:
                    mode_rect, add_rect, reset_rect, save_rect, cancel_rect = _btn_rects(w_frame)
                    if _in_rect(x, y, cancel_rect):
                        state["cancelled"] = True
                    elif _in_rect(x, y, save_rect):
                        _commit_current()
                        if state["cleared_existing"] or state["new_zones"] or state["new_tripwires"]:
                            state["save_requested"] = True
                        else:
                            state["cancelled"] = True
                    elif _in_rect(x, y, reset_rect):
                        state["new_tripwires"].clear()
                        state["new_zones"].clear()
                        state["current_pts"].clear()
                        state["cleared_existing"] = True
                    elif _in_rect(x, y, add_rect):
                        _commit_current()
                    elif _in_rect(x, y, mode_rect):
                        _commit_current()
                        state["current_pts"].clear()
                        state["mode"] = "TRIPWIRE" if state["mode"] == "ZONE" else "ZONE"
                    return

                if state["mode"] == "TRIPWIRE":
                    state["current_pts"].append([x, y])
                    if len(state["current_pts"]) == 2:
                        state["new_tripwires"].append(state["current_pts"].copy())
                        state["current_pts"].clear()
                elif state["mode"] == "ZONE":
                    # Automatically close polygon loop if clicking near the starting vertex
                    if len(state["current_pts"]) >= 3:
                        p_start = state["current_pts"][0]
                        dist = np.hypot(x - p_start[0], y - p_start[1])
                        if dist < snap_dist:
                            _commit_current()
                            return
                    # Skip near-duplicate vertex from rapid double-click on the last point
                    if state["current_pts"]:
                        p_last = state["current_pts"][-1]
                        if np.hypot(x - p_last[0], y - p_last[1]) < 4:
                            return
                    state["current_pts"].append([x, y])

            elif event == cv2.EVENT_LBUTTONDBLCLK:
                if y >= bar_h:
                    _commit_current()

            elif event == cv2.EVENT_RBUTTONDOWN:
                if not _commit_current():
                    if state["current_pts"]:
                        state["current_pts"].pop()
                    elif state["mode"] == "ZONE" and state["new_zones"]:
                        state["new_zones"].pop()
                    elif state["mode"] == "TRIPWIRE" and state["new_tripwires"]:
                        state["new_tripwires"].pop()

        window_name = f"ROI Setup - {currentCamera} (Multi-ROI Editor)"
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL | cv2.WINDOW_FREERATIO)
        try:
            desktop = QApplication.desktop()
            max_w = int(desktop.width() * 0.86)
            max_h = int(desktop.height() * 0.82)
            fit_scale = min(max_w / float(w_frame), max_h / float(h_frame), 1.0)
            cv2.resizeWindow(window_name, max(640, int(w_frame * fit_scale)), max(400, int(h_frame * fit_scale)))
        except Exception:
            pass
        cv2.setMouseCallback(window_name, mouse_callback)

        print(f"\n--- Multi-ROI Setup for [{currentCamera}] (Saved ROIs: {len(existing_entries)}) ---")
        print("• Click to place vertices; click start point / Double-Click / Right-Click / [N] to finish & add next ROI.")
        print("• [1/T] Tripwire | [2/P] Zone | [C] Clear current | [U/Z/Backspace] Undo | [R] Reset All | [ENTER/S] Save | [ESC/Q] Cancel\n")

        while not state["save_requested"] and not state["cancelled"]:
            if cv2.getWindowProperty(window_name, cv2.WND_PROP_VISIBLE) < 1:
                state["cancelled"] = True
                break

            display_frame = base_frame.copy()

            # 1. Render existing visible ROIs as guides unless user reset all ROIs
            if not state["cleared_existing"] and existing_visible:
                for ex in existing_visible:
                    ex_pts = ex.get("poly")
                    if ex_pts is None:
                        continue
                    ex_kind = ex.get("kind") or ("tripwire" if len(ex_pts) == 2 else "zone")
                    if ex_kind == "tripwire":
                        draw_virtual_tripwire(display_frame, ex_pts.tolist())
                    else:
                        draw_restricted_danger_zone(display_frame, ex_pts, label=ex.get("name", ex.get("label", "RESTRICTED AREA")))

            # 2. Render newly completed Danger Zones in this session
            for z_idx, z in enumerate(state["new_zones"], start=1):
                draw_restricted_danger_zone(display_frame, z["points"], label=f"NEW ZONE #{z_idx}")

            # 3. Render newly completed Tripwires in this session
            for tw in state["new_tripwires"]:
                draw_virtual_tripwire(display_frame, tw)

            # 4. Render current in-progress shape
            cur_pts = state["current_pts"]
            m_pos = state["mouse_pos"]

            if len(cur_pts) > 0:
                if state["mode"] == "TRIPWIRE":
                    for idx in range(len(cur_pts) - 1):
                        cv2.line(display_frame, tuple(cur_pts[idx]), tuple(cur_pts[idx + 1]), (0, 215, 255), max(1, int(round(1.5 * ui_scale))), cv2.LINE_AA)
                    if m_pos[1] >= bar_h:
                        cv2.line(display_frame, tuple(cur_pts[-1]), m_pos, (0, 255, 255), max(1, int(round(1.5 * ui_scale))), cv2.LINE_AA)
                    for pt in cur_pts:
                        cv2.circle(display_frame, tuple(pt), max(4, int(round(4 * ui_scale))), (0, 215, 255), -1, cv2.LINE_AA)
                        cv2.circle(display_frame, tuple(pt), max(2, int(round(2 * ui_scale))), (255, 255, 255), -1, cv2.LINE_AA)
                elif state["mode"] == "ZONE":
                    for idx in range(len(cur_pts) - 1):
                        cv2.line(display_frame, tuple(cur_pts[idx]), tuple(cur_pts[idx + 1]), (0, 0, 255), max(2, int(round(2 * ui_scale))), cv2.LINE_AA)
                    if m_pos[1] >= bar_h:
                        cv2.line(display_frame, tuple(cur_pts[-1]), m_pos, (0, 60, 255), max(1, int(round(1.5 * ui_scale))), cv2.LINE_AA)
                        if len(cur_pts) >= 2:
                            cv2.line(display_frame, m_pos, tuple(cur_pts[0]), (50, 50, 220), 1, cv2.LINE_AA)
                    for idx_p, pt in enumerate(cur_pts):
                        r_outer = max(6, int(round((7 if idx_p == 0 else 5) * ui_scale)))
                        r_inner = max(2, int(round(2 * ui_scale)))
                        c_outer = (0, 165, 255) if idx_p == 0 else (0, 0, 255)
                        cv2.circle(display_frame, tuple(pt), r_outer, c_outer, -1, cv2.LINE_AA)
                        cv2.circle(display_frame, tuple(pt), r_inner, (255, 255, 255), -1, cv2.LINE_AA)
                    if len(cur_pts) >= 3 and m_pos[1] >= bar_h:
                        dist = np.hypot(m_pos[0] - cur_pts[0][0], m_pos[1] - cur_pts[0][1])
                        if dist < snap_dist:
                            cv2.circle(display_frame, tuple(cur_pts[0]), max(12, int(round(14 * ui_scale))), (0, 255, 255), 2, cv2.LINE_AA)
                            cv2.putText(
                                display_frame,
                                "Click to Close ROI",
                                (cur_pts[0][0] + int(round(14 * ui_scale)), cur_pts[0][1] + int(round(18 * ui_scale))),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.55 * ui_scale,
                                (0, 255, 255),
                                max(1, int(round(1.5 * ui_scale))),
                                cv2.LINE_AA,
                            )

            # 5. Top HUD toolbar
            overlay = display_frame.copy()
            cv2.rectangle(overlay, (0, 0), (w_frame, bar_h), (22, 22, 22), -1)
            cv2.addWeighted(overlay, 0.84, display_frame, 0.16, 0, display_frame)

            saved_cnt = 0 if state["cleared_existing"] else len(existing_entries)
            new_cnt = len(state["new_zones"]) + len(state["new_tripwires"])
            can_add = (state["mode"] == "ZONE" and len(cur_pts) >= 3) or (state["mode"] == "TRIPWIRE" and len(cur_pts) >= 2)
            total_ready = saved_cnt + new_cnt + (1 if can_add else 0)
            status_txt = (
                f"Saved:{saved_cnt} New:{new_cnt} Pts:{len(cur_pts)} | "
                f"DblClick/N:+ROI | U:Undo | ENTER/S:Save | ESC:Cancel"
            )
            cv2.putText(
                display_frame,
                status_txt,
                (int(round(10 * ui_scale)), int(round(30 * ui_scale))),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48 * ui_scale,
                (0, 255, 255),
                max(1, int(round(ui_scale))),
                cv2.LINE_AA,
            )

            mode_rect, add_rect, reset_rect, save_rect, cancel_rect = _btn_rects(w_frame)
            mode_label = f"Mode: {state['mode']}"
            buttons = [
                (mode_rect, (150, 100, 30), (200, 220, 255), mode_label),
                (add_rect, (180, 130, 30) if can_add else (65, 65, 65), (200, 200, 200), "+ Add ROI"),
                (reset_rect, (40, 60, 175), (200, 200, 255), "Reset All"),
                (save_rect, (40, 150, 40) if (state["cleared_existing"] or new_cnt > 0 or can_add) else (65, 65, 65), (220, 255, 220), f"Save ({total_ready})"),
                (cancel_rect, (75, 75, 75), (220, 220, 220), "Cancel"),
            ]
            btn_font = 0.45 * ui_scale
            btn_thick = max(1, int(round(ui_scale)))
            for rect, bg, border, label in buttons:
                cv2.rectangle(display_frame, (rect[0], rect[1]), (rect[2], rect[3]), bg, -1)
                cv2.rectangle(display_frame, (rect[0], rect[1]), (rect[2], rect[3]), border, 1)
                cv2.putText(
                    display_frame,
                    label,
                    (rect[0] + int(round(10 * ui_scale)), rect[1] + int(round(22 * ui_scale))),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    btn_font,
                    (255, 255, 255),
                    btn_thick,
                    cv2.LINE_AA,
                )

            cv2.imshow(window_name, display_frame)

            key = cv2.waitKey(20) & 0xFF
            if key in (27, ord('q'), ord('Q')):  # ESC or Q: Cancel without saving
                state["cancelled"] = True
                break
            elif key in (13, ord('s'), ord('S')):  # ENTER or S: Commit current & Save & Exit
                _commit_current()
                state["save_requested"] = True
                break
            elif key in (32, ord('n'), ord('N')):  # SPACE or N: Finish current ROI and stay to draw next ROI
                _commit_current()
            elif key in (ord('1'), ord('t'), ord('T')):
                _commit_current()
                state["current_pts"].clear()
                state["mode"] = "TRIPWIRE"
            elif key in (ord('2'), ord('p'), ord('P')):
                _commit_current()
                state["current_pts"].clear()
                state["mode"] = "ZONE"
            elif key in (ord('d'), ord('D')):
                state["cleared_existing"] = True
                state["new_zones"] = [{
                    "label": DEFAULT_SOLAR_ZONE["label"],
                    "points": np.array(DEFAULT_SOLAR_ZONE["points"], dtype=np.int32),
                    "raw_points": DEFAULT_SOLAR_ZONE["points"]
                }]
                state["new_tripwires"] = [DEFAULT_TRIPWIRE]
                state["current_pts"].clear()
                print(f"Loaded template for {currentCamera}!")
            elif key in (ord('c'), ord('C')):
                state["current_pts"].clear()
            elif key in (8, ord('u'), ord('U'), ord('z'), ord('Z')):
                if state["current_pts"]:
                    state["current_pts"].pop()
                elif state["mode"] == "ZONE" and state["new_zones"]:
                    state["new_zones"].pop()
                elif state["mode"] == "TRIPWIRE" and state["new_tripwires"]:
                    state["new_tripwires"].pop()
            elif key in (ord('r'), ord('R')):
                state["new_tripwires"].clear()
                state["new_zones"].clear()
                state["current_pts"].clear()
                state["cleared_existing"] = True
                print(f"All ROIs cleared for {currentCamera}.")

        try:
            cv2.destroyWindow(window_name)
        except Exception:
            pass

        if state["cancelled"]:
            print(f"ROI setup cancelled for [{currentCamera}].")
            return

        if not state["cleared_existing"] and not state["new_zones"] and not state["new_tripwires"]:
            print(f"No ROI changes made for [{currentCamera}].")
            return

        # Merge preserved existing ROIs (retaining original PTZ ref_keys) with newly drawn ROIs
        roi_entries = [] if state["cleared_existing"] else list(existing_entries)
        ref_key = f"{safe_camera_key(currentCamera)}_{int(time.time() * 1000)}"

        for z in state["new_zones"]:
            pts_list = z.get("raw_points")
            if pts_list is None:
                pts_list = z["points"].tolist() if hasattr(z["points"], "tolist") else list(z["points"])
            z_label = z.get("label", "RESTRICTED AREA")
            rid, rname = next_roi_identity(roi_entries, kind="zone", label=z_label)
            roi_entries.append({
                "id": rid,
                "name": rname,
                "label": z_label,
                "kind": "zone",
                "points": [[int(p[0]), int(p[1])] for p in pts_list],
                "ref_key": ref_key,
            })

        for tw in state["new_tripwires"]:
            rid, rname = next_roi_identity(roi_entries, kind="tripwire")
            roi_entries.append({
                "id": rid,
                "name": rname,
                "label": "TRIPWIRE",
                "kind": "tripwire",
                "points": [[int(p[0]), int(p[1])] for p in tw],
                "ref_key": ref_key,
            })

        has_items = len(roi_entries) > 0
        new_status = 1 if has_items else 0
        xy_val, x1y1_val, roi_save_val = serialize_roi_entries(roi_entries)
        roi_dict = json.loads(roi_save_val) if has_items else {}

        # Upsert into camera_frame_coordinates strictly for currentCamera
        if has_row:
            self.dbr.insert(
                "UPDATE camera_frame_coordinates SET status = %s, roi_data = %s, xy = %s, x1y1 = %s WHERE cameName = %s",
                (new_status, roi_save_val, xy_val, x1y1_val, currentCamera),
            )
        else:
            self.dbr.insert(
                "INSERT INTO camera_frame_coordinates (cameName, status, roi_data, xy, x1y1) VALUES (%s, %s, %s, %s, %s)",
                (currentCamera, new_status, roi_save_val, xy_val, x1y1_val),
            )

        # In-place update active running camera instance & anchor PTZ reference snapshot
        if running_cam is not None:
            if has_items:
                running_cam.apply_multi_rois(roi_entries, frame=base_frame, ref_key=ref_key)
            else:
                running_cam.remove_roi_entry(None, [])
        else:
            tmp_tracker = MultiPTZROITracker(camera_name=currentCamera)
            if has_items:
                tmp_tracker.set_rois(roi_entries, frame_by_ref_key={ref_key: base_frame}, save_to_disk=True)
            else:
                tmp_tracker.delete_all_camera_refs_from_disk(roi_entries=existing_entries)

        if self.cameraConf is not None:
            if hasattr(self.cameraConf, "camera_with_roi"):
                self.cameraConf.camera_with_roi[currentCamera] = [roi_dict] if has_items else []
            if hasattr(self.cameraConf, "camera_with_coordinates"):
                tw_entries = [e for e in roi_entries if e.get("kind") == "tripwire"]
                if tw_entries and len(tw_entries[0]["points"]) >= 2:
                    self.cameraConf.camera_with_coordinates[currentCamera] = [
                        tw_entries[0]["points"][0], tw_entries[0]["points"][1]
                    ]
                else:
                    self.cameraConf.camera_with_coordinates.pop(currentCamera, None)
            if hasattr(self.cameraConf, "listOfLinedDrawnCamera"):
                if has_items and currentCamera not in self.cameraConf.listOfLinedDrawnCamera:
                    self.cameraConf.listOfLinedDrawnCamera.append(currentCamera)
                elif not has_items and currentCamera in self.cameraConf.listOfLinedDrawnCamera:
                    self.cameraConf.listOfLinedDrawnCamera.remove(currentCamera)
            if hasattr(self.mainWidget, "clearLine"):
                idx = self.mainWidget.clearLine.findText(currentCamera)
                if has_items and idx == -1:
                    self.mainWidget.clearLine.addItem(currentCamera)
                elif not has_items and idx != -1:
                    self.mainWidget.clearLine.removeItem(idx)

        self.mainWidget.newCoordinate = (running_cam is None)

        zone_cnt = sum(1 for e in roi_entries if e.get("kind") == "zone")
        tw_cnt = sum(1 for e in roi_entries if e.get("kind") == "tripwire")
        print(f"Dynamic PTZ ROI saved for [{currentCamera}] in DB: status={new_status}, tripwires={tw_cnt}, zones={zone_cnt}")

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
                                                          "background-color : #74C9FF; border:   2px; color: black; border-style: outset;"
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
