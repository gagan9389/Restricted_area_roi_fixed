import cv2
import numpy as np

DEFAULT_ZONE = {
    "label": "RESTRICTED AREA",
    "points": [
        [336, 182],
        [508, 166],
        [1128, 258],
        [1124, 390],
        [998, 366],
        [814, 304],
        [716, 296],
        [544, 242],
        [454, 214]
    ]
}
DEFAULT_SOLAR_ZONE = DEFAULT_ZONE

DEFAULT_TRIPWIRE = [
    [38, 350],
    [520, 462],
    [856, 546],
    [1106, 606]
]


def parse_rois(MC_box, line_coordinate=None):
    """
    Robust parser that converts any ROI representation (dict, list of polygons/lines, legacy formats)
    into structured (tripwires, zones).
    tripwires: list of polylines [[p1, p2, ...], ...]
    zones: list of dicts [{'label': str, 'points': np.ndarray, 'raw_points': list}, ...]
    """
    tripwires = []
    zones = []

    def add_tripwire(pts):
        if isinstance(pts, dict):
            pts = pts.get("points", [])
        if isinstance(pts, (list, tuple)) and len(pts) >= 2:
            if all(isinstance(p, (list, tuple)) and len(p) >= 2 for p in pts):
                tripwires.append([list(p[:2]) for p in pts])

    def add_zone(pts, label="RESTRICTED AREA", roi_id=None):
        if isinstance(pts, (list, tuple)) and len(pts) >= 3:
            if all(isinstance(p, (list, tuple)) and len(p) >= 2 for p in pts):
                clean_pts = [list(p[:2]) for p in pts]
                z_dict = {
                    "label": label,
                    "points": np.array(clean_pts, dtype=np.int32),
                    "raw_points": clean_pts
                }
                if roi_id is not None:
                    z_dict["id"] = roi_id
                zones.append(z_dict)

    def process_item(item):
        if item is None:
            return
        if isinstance(item, dict):
            if "tripwires" in item and isinstance(item["tripwires"], (list, tuple)):
                for tw in item["tripwires"]:
                    add_tripwire(tw)
            if "zones" in item and isinstance(item["zones"], (list, tuple)):
                for z in item["zones"]:
                    if isinstance(z, dict):
                        add_zone(z.get("points", []), z.get("label", "RESTRICTED AREA"), roi_id=z.get("id"))
                    elif isinstance(z, (list, tuple)):
                        add_zone(z, "RESTRICTED AREA")
            if "type" in item:
                itype = item.get("type")
                pts = item.get("points", [])
                if itype in ("tripwire", "line"):
                    add_tripwire(pts)
                elif itype in ("zone", "danger_zone", "restricted"):
                    add_zone(pts, item.get("label", "RESTRICTED AREA"), roi_id=item.get("id"))
        elif isinstance(item, (list, tuple)):
            if len(item) == 0:
                return
            # Check if this item is a single point [x, y]
            if len(item) == 2 and all(isinstance(v, (int, float, np.number)) for v in item):
                return
            # Check if this is a list of points [[x, y], [x, y], ...]
            if all(isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(v, (int, float, np.number)) for v in p[:2]) for p in item):
                if len(item) == 2:
                    add_tripwire(item)
                elif len(item) >= 3:
                    add_zone(item, "RESTRICTED AREA")
            else:
                for sub in item:
                    process_item(sub)

    if MC_box:
        process_item(MC_box)
    if line_coordinate and not tripwires:
        process_item(line_coordinate)

    return tripwires, zones


def draw_restricted_danger_zone(frame, zone_pts, label="RESTRICTED AREA", is_alert=False, alert_count=0):
    """
    Renders an attractive, sleek Danger Zone (Restricted Area) polygon on the frame matching the reference image:
    - Translucent red fill (alpha 0.22, alert 0.35)
    - Clean red perimeter border
    - Distinct red vertex ring nodes with white center dots
    - Floating HUD badge with leader line: [ ⚠ RESTRICTED AREA ]
    """
    if len(zone_pts) < 3:
        return

    pts = np.array(zone_pts, dtype=np.int32)
    h, w = frame.shape[:2]

    # 1. Translucent red fill
    overlay = frame.copy()
    fill_color = (20, 20, 220) if not is_alert else (20, 20, 250)
    alpha = 0.22 if not is_alert else 0.35
    cv2.fillPoly(overlay, [pts], fill_color)
    cv2.addWeighted(overlay, alpha, frame, 1.0 - alpha, 0, frame)

    # 2. Sleek perimeter border
    border_color = (0, 0, 255) if not is_alert else (0, 255, 255)
    cv2.polylines(frame, [pts], isClosed=True, color=border_color, thickness=2, lineType=cv2.LINE_AA)

    # 3. Vertex ring nodes with white center dot (matching reference image)
    for pt in pts:
        p = tuple(pt)
        cv2.circle(frame, p, 5, (0, 0, 255), -1, lineType=cv2.LINE_AA)
        cv2.circle(frame, p, 2, (255, 255, 255), -1, lineType=cv2.LINE_AA)

    # 4. Floating HUD Badge: [ ⚠ RESTRICTED AREA ]
    min_x = int(np.min(pts[:, 0]))
    max_x = int(np.max(pts[:, 0]))
    min_y = int(np.min(pts[:, 1]))
    top_pts = pts[pts[:, 1] <= min_y + 45]
    if len(top_pts) > 0:
        anchor_x = int(np.mean(top_pts[:, 0]))
        anchor_y = int(np.min(top_pts[:, 1]))
    else:
        anchor_x = (min_x + max_x) // 2
        anchor_y = min_y

    badge_text = label.upper()
    if is_alert:
        badge_text = f"⚠ INTRUSION ALERT! ({alert_count})"

    badge_cx = max(100, min(w - 100, anchor_x))
    badge_cy = max(22, anchor_y - 32)

    badge_w = max(160, len(badge_text) * 7 + 26)
    badge_h = 22
    bx1 = badge_cx - badge_w // 2
    by1 = badge_cy - badge_h // 2
    bx2 = badge_cx + badge_w // 2
    by2 = badge_cy + badge_h // 2

    # Draw Badge Background & Border
    badge_overlay = frame.copy()
    bg_color = (18, 18, 18) if not is_alert else (0, 0, 180)
    badge_border = (0, 0, 255) if not is_alert else (0, 255, 255)
    cv2.rectangle(badge_overlay, (bx1, by1), (bx2, by2), bg_color, -1)
    cv2.addWeighted(badge_overlay, 0.88, frame, 0.12, 0, frame)
    cv2.rectangle(frame, (bx1, by1), (bx2, by2), badge_border, 1, lineType=cv2.LINE_AA)

    # Warning triangle icon on badge
    tri_x = bx1 + 10
    tri_y = badge_cy
    tri_pts = np.array([
        [tri_x, tri_y - 5],
        [tri_x - 5, tri_y + 5],
        [tri_x + 5, tri_y + 5]
    ], dtype=np.int32)
    cv2.fillPoly(frame, [tri_pts], (0, 0, 255) if not is_alert else (255, 255, 255))
    cv2.line(frame, (tri_x, tri_y - 2), (tri_x, tri_y + 1), (255, 255, 255) if not is_alert else (0, 0, 255), 1, lineType=cv2.LINE_AA)
    cv2.circle(frame, (tri_x, tri_y + 3), 1, (255, 255, 255) if not is_alert else (0, 0, 255), -1, lineType=cv2.LINE_AA)

    # Badge Text
    cv2.putText(frame, badge_text, (bx1 + 19, badge_cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.33, (255, 255, 255), 1, cv2.LINE_AA)

    # Leader Line from badge down to polygon border
    lead_start = (badge_cx, by2)
    lead_end = (badge_cx, min(h - 5, anchor_y))
    cv2.line(frame, lead_start, lead_end, (0, 0, 255), 1, lineType=cv2.LINE_AA)
    cv2.circle(frame, lead_end, 3, (0, 0, 255), -1, lineType=cv2.LINE_AA)


def draw_virtual_tripwire(frame, tripwire_pts, is_alert=False, direction="", crossings=0):
    """
    Renders an attractive Virtual Tripwire (Line Crossing Detection) on the frame:
    - Yellow line (thickness 1, flashes red on alert)
    - Sleek waypoint nodes
    - Directional micro-chevrons (>>) along the line
    - No distracting label text box (as requested)
    """
    if len(tripwire_pts) < 2:
        return

    pts = [tuple(p) for p in tripwire_pts]
    h, w = frame.shape[:2]

    line_color = (0, 215, 255) if not is_alert else (0, 0, 255)

    # 1. Tripwire line segments
    for i in range(len(pts) - 1):
        p1 = pts[i]
        p2 = pts[i + 1]
        cv2.line(frame, p1, p2, line_color, 1, lineType=cv2.LINE_AA)

    # 2. Waypoint nodes with white centers
    for p in pts:
        cv2.circle(frame, p, 4, line_color, -1, lineType=cv2.LINE_AA)
        cv2.circle(frame, p, 2, (255, 255, 255), -1, lineType=cv2.LINE_AA)

    # 3. Directional Chevrons (>>) along each segment
    for i in range(len(pts) - 1):
        p1 = np.array(pts[i], dtype=float)
        p2 = np.array(pts[i + 1], dtype=float)
        seg_len = np.linalg.norm(p2 - p1)
        if seg_len > 40:
            mid = p1 + 0.45 * (p2 - p1)
            v = (p2 - p1) / seg_len
            n = np.array([-v[1], v[0]])

            ch_size = 5
            for offset in [-5, 5]:
                center = mid + offset * v
                tip = center + ch_size * v
                wing1 = center - ch_size * v + (ch_size + 1) * n
                wing2 = center - ch_size * v - (ch_size + 1) * n

                ch_pts = np.array([
                    [int(wing1[0]), int(wing1[1])],
                    [int(tip[0]), int(tip[1])],
                    [int(wing2[0]), int(wing2[1])]
                ], dtype=np.int32)
                cv2.polylines(frame, [ch_pts], isClosed=False,
                              color=(0, 215, 255) if not is_alert else (0, 0, 255),
                              thickness=1, lineType=cv2.LINE_AA)

    if is_alert:
        alert_msg = "CROSSING!"
        cv2.putText(frame, alert_msg, (pts[0][0], max(20, pts[0][1] - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 255), 1, cv2.LINE_AA)
