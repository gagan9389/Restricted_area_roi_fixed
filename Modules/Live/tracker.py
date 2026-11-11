import math


def compute_iou(boxA, boxB):
    """Computes Intersection over Union between two bounding boxes [x1, y1, x2, y2]."""
    xA = max(boxA[0], boxB[0])
    yA = max(boxA[1], boxB[1])
    xB = min(boxA[2], boxB[2])
    yB = min(boxA[3], boxB[3])
    interArea = max(0, xB - xA) * max(0, yB - yA)
    boxAArea = max(1, (boxA[2] - boxA[0]) * (boxA[3] - boxA[1]))
    boxBArea = max(1, (boxB[2] - boxB[0]) * (boxB[3] - boxB[1]))
    denom = float(boxAArea + boxBArea - interArea)
    return interArea / denom if denom > 0 else 0.0


class Tracker:
    """
    Multi-object tracker for animals and humans with unique ID tracking
    and persistent intrusion deduplication.
    """
    def __init__(self, max_disappeared=30, distance_threshold=85):
        self.center_points = {}       # id -> (cx, cy)
        self.last_bboxes = {}         # id -> [x1, y1, x2, y2]
        self.object_classes = {}      # id -> class_name
        self.previous_centers = {}    # id -> (cx, cy)
        self.disappeared = {}         # id -> count of frames missing
        self.id_count = 1             # Unique monotonic ID for every animal and human
        self.alerted_ids = set()      # IDs that have already triggered an alert (strictly 1 alert per ID)
        self.alerted_tripwires = set() # (obj_id, tw_key)
        self.alerted_zones = set()     # (obj_id, z_key)
        self.crossed_ids = set()      # Compatibility with existing code
        self.bag_count = 0
        self.same_object_detected = False
        self.max_disappeared = max_disappeared
        self.distance_threshold = distance_threshold

    def update(self, objects_rect):
        """
        Receives list of detected boxes:
        - [x1, y1, x2, y2, class_name, conf] or
        - [x1, y1, x2, y2]
        Returns:
        - [[x1, y1, x2, y2, obj_id, class_name, conf], ...]
        """
        objects_bbs_ids = []

        if len(objects_rect) == 0:
            # Mark disappeared for all existing objects
            for obj_id in list(self.disappeared.keys()):
                self.disappeared[obj_id] += 1
                if self.disappeared[obj_id] > self.max_disappeared:
                    self.center_points.pop(obj_id, None)
                    self.last_bboxes.pop(obj_id, None)
                    self.object_classes.pop(obj_id, None)
                    self.previous_centers.pop(obj_id, None)
                    self.disappeared.pop(obj_id, None)
            return objects_bbs_ids

        # Parse incoming boxes
        input_data = []
        for item in objects_rect:
            if len(item) >= 6:
                x1, y1, x2, y2, cls_name, conf = item[:6]
            elif len(item) == 5:
                x1, y1, x2, y2, cls_name = item[:5]
                conf = 1.0
            else:
                x1, y1, x2, y2 = item[:4]
                cls_name = "person"
                conf = 1.0

            cx = int((x1 + x2) / 2)
            cy = int((y1 + y2) / 2)
            input_data.append({
                "bbox": [int(x1), int(y1), int(x2), int(y2)],
                "center": (cx, cy),
                "cls_name": str(cls_name),
                "conf": float(conf)
            })

        # Match with existing objects using IoU and adaptive distance
        used_ids = set()
        matched_inputs = set()

        matches = []
        for in_idx, inp in enumerate(input_data):
            cx, cy = inp["center"]
            curr_box = inp["bbox"]
            bw = curr_box[2] - curr_box[0]
            bh = curr_box[3] - curr_box[1]
            max_dist = max(self.distance_threshold, max(bw, bh) * 1.0, 95)

            for obj_id, pt in self.center_points.items():
                dist = math.hypot(cx - pt[0], cy - pt[1])
                prev_box = self.last_bboxes.get(obj_id, curr_box)
                iou = compute_iou(curr_box, prev_box)

                # Prioritize bounding box overlap (IoU) first, then adaptive distance
                if iou >= 0.15:
                    score = (1.0 - iou) * 40.0
                    matches.append((score, in_idx, obj_id))
                elif dist < max_dist:
                    score = dist
                    matches.append((score, in_idx, obj_id))

        # Sort matches by lowest score (highest IoU / closest distance)
        matches.sort(key=lambda m: m[0])

        for score, in_idx, obj_id in matches:
            if in_idx in matched_inputs or obj_id in used_ids:
                continue

            inp = input_data[in_idx]
            x1, y1, x2, y2 = inp["bbox"]
            cls_name = inp["cls_name"]
            conf = inp["conf"]

            # Update existing object
            self.previous_centers[obj_id] = self.center_points[obj_id]
            self.center_points[obj_id] = inp["center"]
            self.last_bboxes[obj_id] = inp["bbox"]
            self.object_classes[obj_id] = cls_name
            self.disappeared[obj_id] = 0

            used_ids.add(obj_id)
            matched_inputs.add(in_idx)

            objects_bbs_ids.append([x1, y1, x2, y2, obj_id, cls_name, conf])

        # Register new objects for unmatched inputs
        for in_idx, inp in enumerate(input_data):
            if in_idx not in matched_inputs:
                new_id = self.id_count
                self.id_count += 1

                x1, y1, x2, y2 = inp["bbox"]
                cls_name = inp["cls_name"]
                conf = inp["conf"]

                self.previous_centers[new_id] = inp["center"]
                self.center_points[new_id] = inp["center"]
                self.last_bboxes[new_id] = inp["bbox"]
                self.object_classes[new_id] = cls_name
                self.disappeared[new_id] = 0

                used_ids.add(new_id)
                objects_bbs_ids.append([x1, y1, x2, y2, new_id, cls_name, conf])

        # Update disappeared counter for unmatched existing tracks
        for obj_id in list(self.center_points.keys()):
            if obj_id not in used_ids:
                self.disappeared[obj_id] = self.disappeared.get(obj_id, 0) + 1
                if self.disappeared[obj_id] > self.max_disappeared:
                    self.center_points.pop(obj_id, None)
                    self.last_bboxes.pop(obj_id, None)
                    self.object_classes.pop(obj_id, None)
                    self.previous_centers.pop(obj_id, None)
                    self.disappeared.pop(obj_id, None)

        return objects_bbs_ids
