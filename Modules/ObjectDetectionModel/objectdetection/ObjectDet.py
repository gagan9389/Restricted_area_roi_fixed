import sys
import os
from pathlib import Path
import torch



# self.capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
# ---------------------------
# Dynamically set ROOT path
# ---------------------------
FILE = Path(__file__).resolve()                # Absolute path of this file
ROOT = FILE.parents[0]                         # YoloLib directory (where models folder exists)

# Add ROOT to sys.path if not already present
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))             # insert at front to prioritize

# Optional: relative path for clarity (not necessary, but nice)
ROOT = Path(os.path.relpath(ROOT, Path.cwd()))

# ---------------------------
# Import your local models
# ---------------------------
import models
import models.yolo

from ultralytics.utils.plotting import Annotator, colors, save_one_box
from models.common import DetectMultiBackend
from utils.dataloaders import LoadImages
from utils.general import (
    Profile,
    check_img_size,
    cv2,
    non_max_suppression,
    scale_boxes,

)
from utils.torch_utils import select_device

# Hardware & Threading Optimizations
if cv2.ocl.haveOpenCL():
    cv2.ocl.setUseOpenCL(True)
if not torch.cuda.is_available():
    try:
        torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
    except Exception:
        pass
from datetime import datetime
################
import pathlib

temp = pathlib.PosixPath
pathlib.PosixPath = pathlib.WindowsPath
################
# from tracker import *
from collections import deque

deque = deque(maxlen=1)
is_drawing = False
# tracker = Tracker()
org_frame = None
# E:\Cairo\GUI\2_Object_Detection\Version_09
weights_path = os.getcwd() + r"\Modules\ObjectDetectionModel\objectdetection\best.pt"
coco_path = os.getcwd() + r"\Modules\ObjectDetectionModel\objectdetection\data\coco128.yaml"
source_path = os.getcwd() + r"\Modules\ObjectDetectionModel\objectdetection\video_01.mp4"
# D:\Cairo\GUI\Version_07\Modules\ObjectDetectionModel\objectdetection\yolov5s.pt
parameters_dict = {
    "weights": weights_path,
    # model path or triton URL
    "source": source_path,
    # file/dir/URL/glob/screen/0(webcam)
    "data": coco_path,
    # dataset.yaml path
    "imgsz": (640, 640),  # inference size (height, width)
    "conf_thres": 0.55,  # confidence threshold
    "iou_thres": 0.45,  # NMS IOU threshold
    "max_det": 1000,  # maximum detections per image
    "device": None,  # cuda device, i.e. 0 or 0,1,2,3 or cpu
    "view_img": False,  # show results
    "save_txt": False,  # save results to *.txt
    "save_csv": False,  # save results in CSV format
    "save_conf": False,  # save confidences in --save-txt labels
    "save_crop": False,  # save cropped prediction boxes
    "nosave": False,  # do not save images/videos
    "classes": None,  # filter by class: --class 0, or --class 0 2 3
    "agnostic_nms": False,  # class-agnostic NMS
    "augment": False,  # augmented inference
    "visualize": False,  # visualize features
    "update": False,  # update all models
    "project": ROOT / "runs/detect",  # save results to project/name
    "name": "exp",  # save results to project/name
    "exist_ok": False,  # existing project/name ok, do not increment
    "line_thickness": 1,  # bounding box thickness (pixels)
    "font_scale": 0.32,  # detection label font scale
    "hide_labels": False,  # hide labels
    "hide_conf": False,  # hide confidences
    "half": False,  # use FP16 half-precision inference
    "dnn": False,  # use OpenCV DNN for ONNX inference
    "vid_stride": 1,  # video frame-rate stride
}


def get_model(myModel, coco):
    device = select_device("")
    if getattr(device, "type", "") != "cpu" and hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.benchmark = True
    model_ = DetectMultiBackend(myModel, device=device, dnn=False,
                                data=coco, fp16=(getattr(device, 'type', '') != 'cpu'))
    # model_ = DetectMultiBackend(parameters_dict.get("weights"), device=device, dnn=False,
    #                             data=parameters_dict.get("data"), fp16=False)

    return device, model_


def find_img_size(stride):
    return check_img_size((640, 640), s=stride)


def get_dataset(source, imgsz, stride, pt):
    return LoadImages(source, img_size=imgsz, stride=stride, auto=pt, vid_stride=5)


def get_profile(device):
    return Profile(device=device), Profile(device=device), Profile(device=device)


def ccw(A, B, C):
    return (C[1]-A[1]) * (B[0]-A[0]) > (B[1]-A[1]) * (C[0]-A[0])

def intersect(A, B, C, D):
    return ccw(A, C, D) != ccw(B, C, D) and ccw(A, B, C) != ccw(A, B, D)


def check_object_touches_zone(rect, zone_pts, bbox_pts, prev_center=None, current_center=None):
    """
    Checks if a detected object touches, overlaps, crosses, or enters a restricted zone:
    1. Bounding box edge intersects any polygon perimeter segment (cv2.clipLine)
    2. Movement trajectory crosses any polygon perimeter segment (intersect)
    3. Any key bounding box point (corners, center, feet, edges) is inside/on the polygon
    4. Any polygon vertex is inside the bounding box rectangle
    """
    rx, ry, rw, rh = rect
    rx2, ry2 = rx + rw, ry + rh
    n_pts = len(zone_pts)

    # 1. Edge intersection with bounding box & trajectory crossing
    for k in range(n_pts):
        pA = (int(zone_pts[k][0]), int(zone_pts[k][1]))
        pB = (int(zone_pts[(k + 1) % n_pts][0]), int(zone_pts[(k + 1) % n_pts][1]))
        intersects, _, _ = cv2.clipLine(rect, pA, pB)
        if intersects:
            return True
        if prev_center and current_center:
            if intersect(prev_center, current_center, pA, pB):
                return True

    # 2. Key bounding box points inside or on polygon
    for pt in bbox_pts:
        if cv2.pointPolygonTest(zone_pts, (float(pt[0]), float(pt[1])), False) >= 0:
            return True

    # 3. Polygon vertex inside bounding box rectangle
    for v in zone_pts:
        if rx <= v[0] <= rx2 and ry <= v[1] <= ry2:
            return True

    return False

try:
    from Modules.Live.roi_renderer import (
        parse_rois,
        draw_restricted_danger_zone,
        draw_virtual_tripwire,
        DEFAULT_SOLAR_ZONE,
        DEFAULT_TRIPWIRE
    )
except ImportError:
    sys.path.insert(0, str(FILE.parents[2]))
    from Modules.Live.roi_renderer import (
        parse_rois,
        draw_restricted_danger_zone,
        draw_virtual_tripwire,
        DEFAULT_SOLAR_ZONE,
        DEFAULT_TRIPWIRE
    )

# Global tracking variables
roi_person_ids = {}
roi_tripwire_crossings = {}
roi_zone_intrusions = {}
previous_centers = {}
alert_frames = {}
alert_frames_tripwires = {}
alert_frames_zones = {}
cross_direction = {}
already_counted = {}

HUMAN_CLASSES = {"human", "humans", "person", "people"}
ANIMAL_CLASSES = {
    "animal", "animals",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe"
}
COCO_HUMAN_CLASSES = {"person", "human"}
COCO_ANIMAL_CLASSES = ANIMAL_CLASSES
TARGET_INTRUSION_CLASSES = HUMAN_CLASSES | ANIMAL_CLASSES


@torch.inference_mode()
def extract_faces(model, names, dt, im, im0s, tracker,
                  line_coordinate=None, bag_got=0,
                  object_list=None, thres_h=0.1,
                  truck_thres=0.85, MC_box=None, person_lmt_cnt=0,
                  ptz_out_of_view=False):

    global org_frame
    global roi_person_ids
    global roi_tripwire_crossings
    global roi_zone_intrusions
    global previous_centers
    global alert_frames
    global alert_frames_tripwires
    global alert_frames_zones
    global cross_direction
    global already_counted

    # Ensure isolated per-camera tracking state on tracker instance
    if tracker is not None:
        if not hasattr(tracker, "roi_person_ids"):
            tracker.roi_person_ids = {}
        if not hasattr(tracker, "roi_tripwire_crossings"):
            tracker.roi_tripwire_crossings = {}
        if not hasattr(tracker, "roi_zone_intrusions"):
            tracker.roi_zone_intrusions = {}
        if not hasattr(tracker, "alert_frames_tripwires"):
            tracker.alert_frames_tripwires = {}
        if not hasattr(tracker, "alert_frames_zones"):
            tracker.alert_frames_zones = {}
        if not hasattr(tracker, "cross_direction"):
            tracker.cross_direction = {}
        if not hasattr(tracker, "already_counted"):
            tracker.already_counted = {}
        if not hasattr(tracker, "alerted_tripwires"):
            tracker.alerted_tripwires = set()
        if not hasattr(tracker, "alerted_zones"):
            tracker.alerted_zones = set()
        if not hasattr(tracker, "alerted_ids"):
            tracker.alerted_ids = set()

        c_roi_person_ids = tracker.roi_person_ids
        c_roi_tripwire_crossings = tracker.roi_tripwire_crossings
        c_roi_zone_intrusions = tracker.roi_zone_intrusions
        c_alert_frames_tripwires = tracker.alert_frames_tripwires
        c_alert_frames_zones = tracker.alert_frames_zones
        c_cross_direction = tracker.cross_direction
        c_already_counted = tracker.already_counted
    else:
        c_roi_person_ids = roi_person_ids
        c_roi_tripwire_crossings = roi_tripwire_crossings
        c_roi_zone_intrusions = roi_zone_intrusions
        c_alert_frames_tripwires = alert_frames_tripwires
        c_alert_frames_zones = alert_frames_zones
        c_cross_direction = cross_direction
        c_already_counted = already_counted

    crowd_threshold = person_lmt_cnt  # Crowd threshold

    # -------------------- Preprocess --------------------
    with dt[0]:
        im = torch.from_numpy(im).to(model.device, non_blocking=True)
        im = im.half() if model.fp16 else im.float()
        im /= 255
        if len(im.shape) == 3:
            im = im[None]

    # -------------------- Inference --------------------
    with dt[1]:
        pred = model(im, augment=parameters_dict.get("augment"), visualize=False)

    # -------------------- NMS --------------------
    with dt[2]:
        pred = non_max_suppression(
            pred,
            thres_h,
            parameters_dict.get("iou_thres"),
            None,
            parameters_dict.get("agnostic_nms"),
            max_det=parameters_dict.get("max_det")
        )

    # Normalize target classes for animals and humans
    active_target_classes = set()
    if object_list:
        clean_objs = {str(o).strip().lower() for o in object_list if str(o).strip()}
        if "all" in clean_objs:
            active_target_classes = set(TARGET_INTRUSION_CLASSES)
        else:
            for obj in clean_objs:
                if obj in HUMAN_CLASSES:
                    active_target_classes.update(HUMAN_CLASSES)
                elif obj in ANIMAL_CLASSES:
                    active_target_classes.update(ANIMAL_CLASSES)
                else:
                    active_target_classes.add(obj)
    if not active_target_classes:
        active_target_classes = set(TARGET_INTRUSION_CLASSES)

    # Parse both Virtual Tripwires and Restricted Danger Zones (skip when PTZ target is out of view)
    tripwire_ids = []
    if ptz_out_of_view:
        tripwires, zones = [], []
    else:
        tripwires, zones = parse_rois(MC_box, line_coordinate)
        if isinstance(MC_box, list):
            for mc_item in MC_box:
                if isinstance(mc_item, dict) and isinstance(mc_item.get("tripwire_ids"), list):
                    tripwire_ids.extend(mc_item["tripwire_ids"])

    for i, det in enumerate(pred):
        im0 = im0s.copy()
        annotator = Annotator(
            im0,
            line_width=parameters_dict.get("line_thickness", 1),
            example=str(names)
        )

        # -------------------- Detection Handling --------------------
        detected_boxes = []
        if len(det):
            det[:, :4] = scale_boxes(im.shape[2:], det[:, :4], im0.shape).round()

            for *xyxy, conf, cls in reversed(det):
                cls_idx = int(cls)
                cls_name = names[cls_idx].lower() if cls_idx < len(names) else str(cls_idx).lower()

                # Filter for human and animal targets
                if cls_name in active_target_classes:
                    bbox = [
                        int(xyxy[0]),
                        int(xyxy[1]),
                        int(xyxy[2]),
                        int(xyxy[3]),
                        cls_name,
                        float(conf)
                    ]
                    detected_boxes.append(bbox)

        # -------------------- Multi-Object Tracking --------------------
        has_active_roi = (not ptz_out_of_view) and (len(tripwires) > 0 or len(zones) > 0)
        tracked_objects = tracker.update(detected_boxes if has_active_roi else [])

        new_intrusions = []
        new_intrusions_details = []

        for tracked_item in tracked_objects:
            if len(tracked_item) >= 6:
                x3, y3, x4, y4, obj_id, cls_name, conf = tracked_item[:7]
            else:
                x3, y3, x4, y4, obj_id = tracked_item[:5]
                cls_name = "person"
                conf = 1.0

            cx = (x3 + x4) / 2
            cy = (y3 + y4) / 2
            feet_y = y4
            current_center = (cx, cy)
            prev_center = getattr(tracker, "previous_centers", {}).get(obj_id, current_center)
            rect = (int(x3), int(y3), int(x4 - x3), int(y4 - y3))

            # Deduplication check: if this object ID has already been detected and alerted,
            # it should not trigger another alert. Each object is detected and alerted ONLY ONE TIME.
            already_alerted = hasattr(tracker, "alerted_ids") and (obj_id in tracker.alerted_ids)
            in_roi = False
            crop_target = None

            def _get_crop():
                nonlocal crop_target
                if crop_target is None:
                    h_f, w_f = im0s.shape[:2]
                    pad_y = max(8, int((y4 - y3) * 0.15))
                    pad_x = max(8, int((x4 - x3) * 0.15))
                    cy1, cy2 = max(0, int(y3 - pad_y)), min(h_f, int(y4 + pad_y))
                    cx1, cx2 = max(0, int(x3 - pad_x)), min(w_f, int(x4 + pad_x))
                    if cy2 > cy1 and cx2 > cx1:
                        crop_target = im0s[cy1:cy2, cx1:cx2].copy()
                return crop_target

            # 1. Virtual Tripwire crossing & touch detection
            for tw_idx, tw in enumerate(tripwires):
                tw_key = tripwire_ids[tw_idx] if tw_idx < len(tripwire_ids) else tuple(tuple(p) for p in tw)
                for seg_i in range(len(tw) - 1):
                    p1 = tuple(tw[seg_i])
                    p2 = tuple(tw[seg_i + 1])
                    p1_int = (int(p1[0]), int(p1[1]))
                    p2_int = (int(p2[0]), int(p2[1]))

                    intersects, _, _ = cv2.clipLine(rect, p1_int, p2_int)
                    crosses = intersect(prev_center, current_center, p1, p2)

                    if intersects or crosses:
                        in_roi = True
                        alerted_tw_set = getattr(tracker, "alerted_tripwires", None)
                        if alerted_tw_set is None:
                            tracker.alerted_tripwires = set()
                            alerted_tw_set = tracker.alerted_tripwires

                        if not already_alerted and (obj_id, tw_key) not in alerted_tw_set:
                            alerted_tw_set.add((obj_id, tw_key))
                            if hasattr(tracker, "alerted_ids"):
                                tracker.alerted_ids.add(obj_id)
                            c_roi_tripwire_crossings[tw_key] = c_roi_tripwire_crossings.get(tw_key, 0) + 1
                            c_alert_frames_tripwires[tw_key] = 35

                            # Crossing direction
                            v_line = (p2[0] - p1[0], p2[1] - p1[1])
                            v_move = (current_center[0] - prev_center[0], current_center[1] - prev_center[1])
                            cross_prod = v_line[0] * v_move[1] - v_line[1] * v_move[0]
                            c_cross_direction[tw_key] = "Forward" if cross_prod > 0 else "Backward"
                            new_intrusions.append((obj_id, cls_name.capitalize(), conf))
                            new_intrusions_details.append({
                                "id": obj_id,
                                "class_name": cls_name.capitalize(),
                                "title": f"{cls_name.capitalize()} Detected",
                                "conf": float(conf),
                                "zone": "Restricted Area",
                                "crop": _get_crop(),
                                "time": datetime.now().strftime("%H:%M:%S")
                            })
                            already_alerted = True
                            break

            # 2. Restricted Danger Zone intrusion & touch detection
            if zones:
                bbox_pts = [
                    (cx, cy),
                    (cx, feet_y),
                    (cx, y3),
                    (x3, y3), (x4, y3),
                    (x3, y4), (x4, y4),
                    (x3, cy), (x4, cy)
                ]
                for zone in zones:
                    zone_pts = zone["points"]
                    zone_label = zone.get("label", "RESTRICTED AREA")
                    z_key = zone["id"] if zone.get("id") else (zone_label, tuple(tuple(p) for p in zone["raw_points"]))

                    # Robust touch check: edge intersection, trajectory crossing, key points inside, or vertices inside bbox
                    touches_zone = check_object_touches_zone(
                        rect, zone_pts, bbox_pts, prev_center, current_center
                    )

                    if touches_zone:
                        in_roi = True
                        alerted_zone_set = getattr(tracker, "alerted_zones", None)
                        if alerted_zone_set is None:
                            tracker.alerted_zones = set()
                            alerted_zone_set = tracker.alerted_zones

                        if not already_alerted and (obj_id, z_key) not in alerted_zone_set:
                            alerted_zone_set.add((obj_id, z_key))
                            if hasattr(tracker, "alerted_ids"):
                                tracker.alerted_ids.add(obj_id)
                            c_roi_zone_intrusions[z_key] = c_roi_zone_intrusions.get(z_key, 0) + 1
                            c_alert_frames_zones[z_key] = 35
                            new_intrusions.append((obj_id, cls_name.capitalize(), conf))
                            new_intrusions_details.append({
                                "id": obj_id,
                                "class_name": cls_name.capitalize(),
                                "title": f"{cls_name.capitalize()} Detected",
                                "conf": float(conf),
                                "zone": zone.get("label", "Restricted Area").title(),
                                "crop": _get_crop(),
                                "time": datetime.now().strftime("%H:%M:%S")
                            })
                            already_alerted = True
                            break
                        if already_alerted:
                            break

            # Draw bounding box ONLY when the object is inside/touching an active ROI
            if in_roi:
                lower_cls = str(cls_name).lower()
                if lower_cls in HUMAN_CLASSES:
                    annotator.lw = 1
                    annotator.tf = 1
                    annotator.sf = 0.40
                    label = f"human {conf:.2f}"
                    box_color = (255, 140, 0)  # Bright cyan/blue
                    annotator.box_label([x3, y3, x4, y4], label, color=box_color)
                elif lower_cls in ANIMAL_CLASSES:
                    annotator.lw = 1
                    annotator.tf = 1
                    annotator.sf = float(parameters_dict.get("font_scale", 0.35))
                    label = f"animal {conf:.2f}"
                    box_color = (0, 0, 255)  # Crisp red
                    annotator.box_label([x3, y3, x4, y4], label, color=box_color)
                else:
                    annotator.lw = 1
                    annotator.tf = 1
                    annotator.sf = float(parameters_dict.get("font_scale", 0.35))
                    annotator.box_label([x3, y3, x4, y4], f"{cls_name} {conf:.2f}", color=(0, 255, 0))

        # -------------------- Render Attractive ROIs --------------------
        if ptz_out_of_view:
            cv2.putText(
                im0,
                "PTZ ROI: Target Out of View",
                (25, 45),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 165, 255),
                2,
                cv2.LINE_AA
            )
        else:
            # 1. Render all Restricted Danger Zones (fill & borders behind lines)
            for zone in zones:
                z_key = zone["id"] if zone.get("id") else (zone.get("label", "RESTRICTED AREA"), tuple(tuple(p) for p in zone["raw_points"]))
                is_z_alert = c_alert_frames_zones.get(z_key, 0) > 0
                z_count = c_roi_zone_intrusions.get(z_key, 0)
                draw_restricted_danger_zone(
                    im0,
                    zone["points"],
                    label=zone.get("label", "RESTRICTED AREA"),
                    is_alert=is_z_alert,
                    alert_count=z_count
                )
                if is_z_alert:
                    c_alert_frames_zones[z_key] -= 1

            # 2. Render all Virtual Tripwires
            for tw_idx, tw in enumerate(tripwires):
                tw_key = tripwire_ids[tw_idx] if tw_idx < len(tripwire_ids) else tuple(tuple(p) for p in tw)
                is_tw_alert = c_alert_frames_tripwires.get(tw_key, 0) > 0
                tw_count = c_roi_tripwire_crossings.get(tw_key, 0)
                tw_dir = c_cross_direction.get(tw_key, "")
                draw_virtual_tripwire(
                    im0,
                    tw,
                    is_alert=is_tw_alert,
                    direction=tw_dir,
                    crossings=tw_count
                )
                if is_tw_alert:
                    c_alert_frames_tripwires[tw_key] -= 1

        org_frame = im0

        if tracker is not None:
            tracker.latest_intrusion_details = list(new_intrusions_details)

        if len(new_intrusions) > 0:
            seen_ids = set()
            alert_descs = []
            for oid, cname, _ in new_intrusions:
                if oid not in seen_ids:
                    seen_ids.add(oid)
                    if cname not in alert_descs:
                        alert_descs.append(cname)
            display_name = " | ".join(alert_descs)
            return im0, display_name, getattr(tracker, "bag_count", 0), True, new_intrusions_details
        else:
            return im0, None, getattr(tracker, "bag_count", 0), False, []
