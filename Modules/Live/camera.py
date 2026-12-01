import os

# FFmpeg / OpenCV thread stability across concurrent multi-camera streams
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "threads;1"

import re
import json
import threading
from collections import deque
import numpy as np
import cv2
import ast
from datetime import datetime

from playsound import playsound

from Modules.ObjectDetectionModel.ObjectDetection import *
# from Modules.tracker import *
from Modules.Live.tracker import *
from Modules.Live.ptz_tracker import (
    MultiPTZROITracker,
    parse_roi_entries,
    serialize_roi_entries,
    build_mc_box_and_line_coord,
)
import requests


class Camera(QObject):
    finished = pyqtSignal()
    progress = pyqtSignal()
    # faceDetect = pyqtSignal(str)
    startRecog = pyqtSignal(np.ndarray)

    def __init__(self, id, cam_Name, camUrl, camLocation, configData, mainWidgt, db,all_box, lineCoordinate=None, deque_size=1):
        super(Camera, self).__init__()
        try:
            self.camIndex = id
            self.cName = cam_Name
            self.camUrl = camUrl
            self.camLocation = camLocation
            self.mainWidgt = mainWidgt
            self.configData = configData
            self.db = db
            self.myModel = self.configData.get_model_path()
            self.coco_file = self.configData.get_coco_path()
            self.object_list = self.configData.get_object_list().split(',')
            self.threshold = float(self.configData.get_threshold())
            self.person_lmt_cnt = int(self.configData.get_person_limit_count())
            self.detectedFramePath = self.configData.get_detected_frame_path()
            self.telegramTokenId = self.configData.get_telegram_token_id()
            self.telegramChatId = self.configData.get_telegram_chat_id()
            self.chunkTimeToSaveImage = self.configData.get_time_chunks()
            self.alertStartTime = self.configData.get_alert_start_time()
            self.alertEndTime = self.configData.get_alert_end_time()
            self.wholeDayAlert = self.configData.get_whole_day_alert().capitalize()
            self.truckThreshold = float(self.configData.get_truck_thrsh())
            self.lineCoordinate = lineCoordinate
            self.MC_box = all_box if all_box is not None else []
            self.online = False
            self.capture = None
            self.inPregress = False
            self.deque = deque(maxlen=deque_size)
            self.dequeLabelFrame = deque(maxlen=deque_size)
            self.uniqueBagFrame = deque(maxlen=deque_size)
            self.dequeLabelAllFrame = deque(maxlen=deque_size)
            self.objName = deque(maxlen=deque_size)
            self.bag_count = deque(maxlen=deque_size)
            self.bag_stitch = deque(maxlen=deque_size)
            self.found_bag = dict()
            self.saveImage = deque(maxlen=deque_size)
            self.pending_alerts = deque(maxlen=20)
            self.FaceRecog = FaceRecog()
            self.tracker = Tracker()
            self.writer = None
            self.orgFrame = None
            self.totalBagCounted = None
            self.lastBagCount = 0
            self.totalPersonCount = 0
            self.coordinatesOfFrames = []
            self._roi_lock = threading.RLock()

            # If no box was provided, load this specific camera's own ROI from database
            if not self.MC_box and self.db is not None:
                try:
                    safe_cam = str(self.cName).replace("'", "''")
                    rows = self.db.select(f"SELECT roi_data, xy, x1y1 FROM camera_frame_coordinates WHERE cameName = '{safe_cam}' AND status = 1")
                    if rows and len(rows) > 0 and rows[0][0] and str(rows[0][0]).strip() not in ('', '""', "''", "None"):
                        try:
                            self.MC_box = [json.loads(rows[0][0])]
                        except Exception:
                            self.MC_box = [ast.literal_eval(rows[0][0])]
                    if rows and len(rows) > 0 and rows[0][1] and rows[0][2]:
                        xy_val = rows[0][1]
                        x1y1_val = rows[0][2]
                        if xy_val and x1y1_val and str(xy_val).strip() not in ('', '""', "''") and str(x1y1_val).strip() not in ('', '""', "''"):
                            self.lineCoordinate = [ast.literal_eval(xy_val), ast.literal_eval(x1y1_val)]
                except Exception as e:
                    print(f"Error loading initial ROI for {self.cName}: {e}")

            # Initialize multi-ROI ground-locked PTZ Tracker
            min_inliers = self.configData.get_ptz_min_inliers() if hasattr(self.configData, "get_ptz_min_inliers") else 10
            smooth_alpha = self.configData.get_ptz_smoothing_factor() if hasattr(self.configData, "get_ptz_smoothing_factor") else 0.75
            self.ptz_tracker = MultiPTZROITracker(camera_name=self.cName, min_inliers=min_inliers, smooth_alpha=smooth_alpha)
            self.is_ptz_camera = self._read_ptz_camera_flag()
            self.roi_entries = self._parse_current_roi_entries()
            self.current_visible_rois = []
            self.ptz_out_of_view = False
            if self.roi_entries and self.is_ptz_camera:
                self.ptz_tracker.set_rois(self.roi_entries, save_to_disk=False)
        except Exception as e:
            print(f"Error in Camera __init__: {e}")

    def _read_ptz_camera_flag(self):
        """Determines whether PTZ ground-locked ROI tracking is active for this camera."""
        ptz_enabled = self.configData.get_ptz_tracking_enabled() if hasattr(self.configData, "get_ptz_tracking_enabled") else False
        if not ptz_enabled:
            return False
        ptz_cfg_path = os.path.join(os.getcwd(), "config", "ptz_cameras.json")
        if os.path.exists(ptz_cfg_path):
            try:
                with open(ptz_cfg_path, "r") as f:
                    cam_map = json.load(f)
                if self.cName in cam_map:
                    val = cam_map[self.cName]
                    if isinstance(val, dict):
                        return bool(val.get("is_ptz", True))
                    return bool(val)
            except Exception:
                pass
        return True

    def _parse_current_roi_entries(self):
        xy_arg = None
        x1y1_arg = None
        if isinstance(self.lineCoordinate, (list, tuple)) and len(self.lineCoordinate) >= 2:
            xy_arg, x1y1_arg = self.lineCoordinate[0], self.lineCoordinate[1]
        return parse_roi_entries(
            xy_val=xy_arg,
            x1y1_val=x1y1_arg,
            roi_data_val=self.MC_box,
            camera_name=self.cName,
        )

    def verify_network_stream(self, link):
        """Attempts to receive a frame from given link"""
        if getattr(self, "dataset", None) is not None and getattr(self.dataset, "cap", None) is not None:
            if self.dataset.cap.isOpened():
                return True
        try:
            p_cap = int(link) if (isinstance(link, int) or (isinstance(link, str) and str(link).isnumeric())) else link
            cap = cv2.VideoCapture(p_cap)
            if not cap.isOpened():
                return False
            cap.release()
            return True
        except Exception:
            return False

    def selectROI(self):
        frame = self.get_frame()
        rois = cv2.selectROIs("Select ROIs", frame, showCrosshair=False, fromCenter=False)
        # Display the selected ROIs
        print(rois)
        for roi in rois:
            x, y, w, h = roi
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)

        # Show the updated image
        cv2.imshow("Selected ROIs", frame)
        cv2.waitKey(0)
        cv2.destroyAllWindows()

        # Print ROI coordinates
        print("Selected ROIs:")
        for i, roi in enumerate(rois):
            print(f"ROI {i + 1}: x={roi[0]}, y={roi[1]}, width={roi[2]}, height={roi[3]}")

    # def getCurrentFrame(self):
    #     frame = None
    #     for camname, Cameraobj in self.camerDict.items():
    #         print(camname)
    #         print(self.selected_camera)
    #         if camname in self.selected_camera:
    #             frame = Cameraobj.orgFrame
    #             break
    #     return frame

    # def insertImageIntoFolder(self, save_img_path, detected_image):
    #     cv2.imwrite(save_img_path, detected_image)
    def gotRestrictedZonePicture(self, cropped_img):
        cwd = os.getcwd()
        cn = re.sub(r'(?<=[A-Za-z]) (?=\d)|(?<=\d) (?=[A-Za-z])', '_', self.cName)
        cn = cn.strip()
        dirPath = fr"{cwd}\RestrictedZone\{cn}"
        if not os.path.exists(dirPath):
            os.makedirs(dirPath)
        temp_img_path = fr"{cwd}\RestrictedZone\{cn}\temp_cropped.jpg"
        # cv2.imwrite(temp_img_path, cropped_img)
        cv2.imwrite(temp_img_path, cropped_img, [cv2.IMWRITE_JPEG_QUALITY, 30])  # quality range: 0–100

    def load_network_stream(self):
        try:
            device, model, dataset, dt = self.FaceRecog.ExtractDeviceModelDataset(self.camUrl, self.myModel, self.coco_file)
            self.device = device
            self.model = model
            self.dataset = dataset
            self.dt = dt
            if self.verify_network_stream(self.camUrl):
                import datetime
                start_time_chunk = datetime.datetime.now()
                self.capture = None

                time_chunk = int(self.chunkTimeToSaveImage)
                self.online = True
                frame_cnt = 1

                static_time = datetime.datetime.now()
                seconds = int(static_time.second)
                self.found_bag["current_second"] = seconds

                coordinate_exists = True
                if self.lineCoordinate:
                    try:
                        y, y1 = self.lineCoordinate[0][0], self.lineCoordinate[1][0]
                        x, x1 = self.lineCoordinate[0][1], self.lineCoordinate[1][1]
                    except Exception:
                        pass

                try:
                    if coordinate_exists:
                        check_list = [False]
                        for path, im, im0s, vid_cap, s in self.dataset:
                            if not self.online:
                                break
                            if self.mainWidgt.newCoordinate:
                                current_camera = self.mainWidgt.camList.currentText()
                                if current_camera == self.cName:
                                    self._reload_coordinate_from_db()
                                    self.mainWidgt.newCoordinate = False

                            frame_cnt += 1
                            if self.online == False:
                                break
                            self.orgFrame = im0s
                            ptz_enabled = self.configData.get_ptz_tracking_enabled() if hasattr(self.configData, "get_ptz_tracking_enabled") else False
                            eff_mc_box, eff_line_coord, ptz_out_of_view = self._resolve_roi_for_frame(im0s, ptz_enabled)
                            res_tuple = self.FaceRecog.getFinalLabelImage(
                                self.model, self.model.names, self.dt, im, im0s,
                                self.tracker, eff_line_coord, sum(check_list),
                                self.object_list, self.threshold, self.truckThreshold,
                                eff_mc_box, self.person_lmt_cnt,
                                ptz_out_of_view=ptz_out_of_view,
                            )
                            final_image, objName, current_bag_count, current_coordinate = res_tuple[0], res_tuple[1], \
                                res_tuple[2], res_tuple[3]

                            if current_coordinate and objName:
                                self.totalPersonCount += 1
                                self.gotRestrictedZonePicture(final_image)
                                self.uniqueBagFrame.append(True)

                                # Collect intrusion alert details for popup alerts
                                raw_alerts = res_tuple[4] if len(res_tuple) > 4 else getattr(self.tracker, "latest_intrusion_details", [])
                                if not raw_alerts and objName:
                                    raw_alerts = [{
                                        "id": 0,
                                        "class_name": objName.split()[0] if objName else "Object",
                                        "title": f"{objName.split()[0] if objName else 'Object'} Detected",
                                        "conf": 0.92,
                                        "zone": "Restricted Area",
                                        "crop": None,
                                        "time": datetime.datetime.now().strftime("%H:%M:%S")
                                    }]
                                for a in raw_alerts:
                                    a_item = dict(a)
                                    a_item["camera_name"] = self.cName
                                    self.pending_alerts.append(a_item)
                            else:
                                self.uniqueBagFrame.append(False)
                            self.deque.append(final_image)

                            self.dequeLabelAllFrame.append(final_image)
                            self.objName.append(objName)
                            self.progress.emit()
                    else:
                        for path, im, im0s, vid_cap, s in self.dataset:
                            if not self.online:
                                break
                            frame_cnt += 1
                            if frame_cnt % 10 != 0:  # frame skip setting
                                continue
                            self.orgFrame = im0s

                            final_image = self.FaceRecog.getFinalLabelImage(self.model, self.model.names, self.dt, im, im0s,
                                                                            self.tracker, self.lineCoordinate, 0,
                                                                            self.object_list, self.threshold, self.truckThreshold)
                            final_image, objName, current_bag_count, current_coordinate = final_image[0], final_image[1], \
                                final_image[2], final_image[3]

                            self.uniqueBagFrame.append(False)
                            self.deque.append(final_image)

                            self.dequeLabelAllFrame.append(final_image)
                            self.objName.append(objName)
                            self.progress.emit()
                except Exception as e:
                    print(f"[Camera {self.cName}] Stream ended or stopped: {e}")
                finally:
                    self.online = False
                    self.finished.emit()
            else:
                print(f"[Camera {self.cName}] Network stream verification failed: {self.camUrl}")
                self.online = False
                self.finished.emit()
        except Exception as e:
            print(f"[Camera {self.cName}] Error in load_network_stream: {e}")
            self.online = False
            self.finished.emit()

    def stop(self):
        """Safely stops camera processing and releases all buffers and capture handles."""
        self.online = False
        if hasattr(self, "dataset") and hasattr(self.dataset, "close"):
            try:
                self.dataset.close()
            except Exception:
                pass
        self.deque.clear()
        self.dequeLabelAllFrame.clear()
        self.objName.clear()
        self.uniqueBagFrame.clear()
        if hasattr(self, "pending_alerts"):
            self.pending_alerts.clear()
        import gc
        gc.collect()

    def _clear_tracker_alerts(self):
        if hasattr(self, "tracker") and self.tracker is not None:
            if hasattr(self.tracker, "alerted_ids"):
                self.tracker.alerted_ids.clear()
            if hasattr(self.tracker, "alerted_tripwires"):
                self.tracker.alerted_tripwires.clear()
            if hasattr(self.tracker, "alerted_zones"):
                self.tracker.alerted_zones.clear()

    def _reload_coordinate_from_db(self):
        """Reloads active ROI coordinates from camera_frame_coordinates and updates PTZ tracker."""
        with self._roi_lock:
            safe_cam = str(self.cName).replace("'", "''")
            try:
                rows = self.db.select(
                    f"SELECT xy, x1y1, roi_data FROM camera_frame_coordinates WHERE cameName='{safe_cam}' AND status=1"
                )
            except Exception as e:
                print(f"Error reloading coordinates for {self.cName}: {e}")
                rows = []

            if rows:
                row = rows[0]
                xy_val = row[0] if len(row) > 0 else None
                x1y1_val = row[1] if len(row) > 1 else None
                roi_val = row[2] if len(row) > 2 else None

                if xy_val and x1y1_val and str(xy_val).strip() not in ('', '""', "''") and str(x1y1_val).strip() not in ('', '""', "''"):
                    try:
                        self.lineCoordinate = [ast.literal_eval(xy_val), ast.literal_eval(x1y1_val)]
                    except Exception:
                        self.lineCoordinate = None
                else:
                    self.lineCoordinate = None

                if roi_val and str(roi_val).strip() not in ('', '""', "''", "None"):
                    try:
                        self.MC_box = [json.loads(roi_val)]
                    except Exception:
                        try:
                            self.MC_box = [ast.literal_eval(roi_val)]
                        except Exception:
                            self.MC_box = []
                else:
                    self.MC_box = []
            else:
                self.lineCoordinate = None
                self.MC_box = []

            self.roi_entries = self._parse_current_roi_entries()
            self._clear_tracker_alerts()

            if not self.roi_entries:
                self.current_visible_rois = []
                self.ptz_out_of_view = False
                if hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                    self.ptz_tracker.reset()
            elif self.is_ptz_camera and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                self.ptz_tracker.set_rois(self.roi_entries, save_to_disk=False)

    def _resolve_roi_for_frame(self, raw_frame, ptz_enabled):
        """
        Resolves active ground-locked PTZ ROIs (or static fallback) for raw_frame.
        Returns (effective_MC_box, effective_line_coordinate, ptz_out_of_view).
        """
        with self._roi_lock:
            if not self.roi_entries:
                self.current_visible_rois = []
                self.ptz_out_of_view = False
                return self.MC_box, self.lineCoordinate, False

            if ptz_enabled and self.is_ptz_camera and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                if self.ptz_tracker.has_unanchored_rois():
                    self.ptz_tracker.set_rois(self.roi_entries, save_to_disk=False)
                    self.ptz_tracker.ensure_unanchored_with_frame(raw_frame)

                if self.ptz_tracker.is_active():
                    visible_rois = self.ptz_tracker.track(raw_frame)
                    self.current_visible_rois = visible_rois
                    self.ptz_out_of_view = (len(visible_rois) == 0)
                    if self.ptz_out_of_view:
                        return [], None, True
                    eff_mc, eff_line = build_mc_box_and_line_coord(visible_rois)
                    return eff_mc, eff_line, False

            # Static fallback when PTZ tracking is disabled or scene has insufficient features yet
            static_rois = []
            for entry in self.roi_entries:
                try:
                    pts = np.asarray(entry["points"], dtype=np.int32).reshape(-1, 2)
                    if (entry.get("kind") == "tripwire" and len(pts) >= 2) or len(pts) >= 3:
                        static_rois.append({
                            "id": entry.get("id"),
                            "name": entry.get("name"),
                            "label": entry.get("label", "RESTRICTED AREA"),
                            "kind": entry.get("kind", "zone"),
                            "poly": pts,
                        })
                except Exception:
                    pass
            self.current_visible_rois = static_rois
            self.ptz_out_of_view = False
            return self.MC_box, self.lineCoordinate, False

    def apply_multi_rois(self, roi_entries, frame=None, ref_key=None):
        """Applies updated multi-ROI list and anchors new ref_key snapshot in real time."""
        with self._roi_lock:
            self.roi_entries = list(roi_entries or [])
            if self.roi_entries:
                xy_str, x1y1_str, roi_json = serialize_roi_entries(self.roi_entries)
                self.MC_box = [json.loads(roi_json)] if roi_json not in ('""', "") else []
                tws = [e["points"] for e in self.roi_entries if e.get("kind") == "tripwire" and len(e.get("points", [])) >= 2]
                self.lineCoordinate = [tws[0][0], tws[0][1]] if tws else None
            else:
                self.MC_box = []
                self.lineCoordinate = None

            self._clear_tracker_alerts()
            self.is_ptz_camera = self._read_ptz_camera_flag()

            if self.is_ptz_camera and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                frame_map = {ref_key: frame} if (frame is not None and ref_key) else None
                ok = self.ptz_tracker.set_rois(self.roi_entries, frame_by_ref_key=frame_map, save_to_disk=True)
                self.ptz_out_of_view = False
                self.current_visible_rois = self.ptz_tracker.get_visible_rois_snapshot()
                return ok
            elif hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                self.ptz_tracker.reset(delete_from_disk=True, roi_entries=self.roi_entries)
                self.current_visible_rois = []
                self.ptz_out_of_view = False
            return False

    def remove_roi_entry(self, roi_id, remaining_entries):
        """Removes a single ROI by ID or clears all if remaining_entries is empty."""
        with self._roi_lock:
            self.roi_entries = list(remaining_entries or [])
            if self.roi_entries:
                _, _, roi_json = serialize_roi_entries(self.roi_entries)
                self.MC_box = [json.loads(roi_json)] if roi_json not in ('""', "") else []
                tws = [e["points"] for e in self.roi_entries if e.get("kind") == "tripwire" and len(e.get("points", [])) >= 2]
                self.lineCoordinate = [tws[0][0], tws[0][1]] if tws else None
            else:
                self.MC_box = []
                self.lineCoordinate = None

            self._clear_tracker_alerts()
            if hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                if not self.roi_entries:
                    self.ptz_tracker.reset(delete_from_disk=True)
                    self.current_visible_rois = []
                    self.ptz_out_of_view = False
                else:
                    self.ptz_tracker.remove_roi(roi_id, delete_orphan_ref=True)
                    self.current_visible_rois = self.ptz_tracker.get_visible_rois_snapshot()

    def get_visible_rois(self, frame=None):
        """Returns currently visible ROI polygons/tripwires for visual setup guides."""
        with self._roi_lock:
            if self.is_ptz_camera and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None and self.ptz_tracker.is_active():
                if frame is not None:
                    return self.ptz_tracker.track(frame)
                return self.ptz_tracker.get_visible_rois_snapshot()
            if self.current_visible_rois:
                return list(self.current_visible_rois)
            res = []
            for entry in (self.roi_entries or []):
                try:
                    pts = np.asarray(entry["points"], dtype=np.int32).reshape(-1, 2)
                    res.append({
                        "id": entry.get("id"),
                        "name": entry.get("name"),
                        "label": entry.get("label", "RESTRICTED AREA"),
                        "kind": entry.get("kind", "zone"),
                        "poly": pts,
                    })
                except Exception:
                    pass
            return res

    def update_roi(self, roi_data):
        """Update this camera's ROI immediately in-memory."""
        with self._roi_lock:
            if roi_data and str(roi_data).strip() not in ('', '""', "''", "None"):
                if isinstance(roi_data, dict):
                    self.MC_box = [roi_data]
                elif isinstance(roi_data, list):
                    self.MC_box = roi_data
                else:
                    try:
                        self.MC_box = [json.loads(roi_data)]
                    except Exception:
                        self.MC_box = [ast.literal_eval(roi_data)]
            else:
                self.MC_box = []

            self.roi_entries = self._parse_current_roi_entries()
            self._clear_tracker_alerts()
            if not self.roi_entries and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                self.ptz_tracker.reset(delete_from_disk=True)
                self.current_visible_rois = []
                self.ptz_out_of_view = False
            elif self.is_ptz_camera and hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                self.ptz_tracker.set_rois(self.roi_entries, save_to_disk=False)

    @pyqtSlot(np.ndarray)
    def get_frame(self):
        """get video frame"""
        if self.deque and self.online:
            # Grab latest frame
            return self.deque.pop()
        else:
            return None

    def get_frame_with_label(self):
        """get labelled frame"""
        if self.dequeLabelFrame:
            # Grab latest frame
            return self.dequeLabelFrame.pop()
        else:
            return None

    def get_bag_unique_bag_count(self):
        """get labelled frame"""
        if self.uniqueBagFrame:
            # Grab latest frame
            return self.uniqueBagFrame.pop()
        else:
            return None

    def get_all_frame_label(self):
        if self.dequeLabelAllFrame:
            # Grab latest frame
            return self.dequeLabelAllFrame.pop()
        else:
            return None

    def get_object_name(self):
        if self.objName:
            return self.objName.pop()
        else:
            return None

    def get_bag_count_number(self):
        if self.bag_count:
            return self.bag_count.pop()
        else:
            return None

    def get_save_image_path(self):
        if self.saveImage:
            return self.saveImage.pop()
        else:
            return None

    def get_pending_alerts(self):
        """Retrieve and drain all pending intrusion alert detail items."""
        alerts = []
        if hasattr(self, "pending_alerts"):
            while self.pending_alerts:
                alerts.append(self.pending_alerts.popleft())
        return alerts

    def update_config_in_place(self, modified=None, added=None, removed=None):
        """
        Dynamically update runtime camera configuration in-place without restarting thread.
        """
        try:
            self.threshold = float(self.configData.get_threshold())
            self.truckThreshold = float(self.configData.get_truck_thrsh())
            self.person_lmt_cnt = int(self.configData.get_person_limit_count())
            self.object_list = [o.strip() for o in self.configData.get_object_list().split(',') if o.strip()]
            self.detectedFramePath = self.configData.get_detected_frame_path()
            self.telegramTokenId = self.configData.get_telegram_token_id()
            self.telegramChatId = self.configData.get_telegram_chat_id()
            self.chunkTimeToSaveImage = self.configData.get_time_chunks()
            self.alertStartTime = self.configData.get_alert_start_time()
            self.alertEndTime = self.configData.get_alert_end_time()
            self.wholeDayAlert = self.configData.get_whole_day_alert().capitalize()
            with self._roi_lock:
                self.is_ptz_camera = self._read_ptz_camera_flag()
                if hasattr(self, "ptz_tracker") and self.ptz_tracker is not None:
                    min_inliers = self.configData.get_ptz_min_inliers() if hasattr(self.configData, "get_ptz_min_inliers") else 10
                    smooth_alpha = self.configData.get_ptz_smoothing_factor() if hasattr(self.configData, "get_ptz_smoothing_factor") else 0.75
                    self.ptz_tracker.update_params(min_inliers=min_inliers, smooth_alpha=smooth_alpha)
                    if self.is_ptz_camera and self.roi_entries and not self.ptz_tracker.is_active():
                        self.ptz_tracker.set_rois(self.roi_entries, save_to_disk=False)
                    elif not self.is_ptz_camera:
                        self.ptz_out_of_view = False
            print(f"Camera [{self.cName}] updated in-place: threshold={self.threshold}, truck_thrs={self.truckThreshold}, ptz={self.is_ptz_camera}")
        except Exception as e:
            print(f"Error updating config in-place for camera [{self.cName}]: {e}")

    def reload_model(self, model_path=None, coco_path=None):
        """
        Safely reload detection model and coco file at runtime without duplicate threads.
        """
        try:
            if model_path:
                self.myModel = model_path
            if coco_path:
                self.coco_file = coco_path
            device, model, dataset, dt = self.FaceRecog.ExtractDeviceModelDataset(self.camUrl, self.myModel, self.coco_file)
            self.device = device
            self.model = model
            self.dt = dt
            print(f"Model safely reloaded for camera [{self.cName}]: {self.myModel}")
        except Exception as e:
            print(f"Error reloading model for camera [{self.cName}]: {e}")

