import os
import re
import ast
import json
import threading
import cv2
import numpy as np


def safe_camera_key(name):
    """Sanitizes a camera or anchor identifier for safe filesystem filenames."""
    return re.sub(r'[^a-zA-Z0-9_\-]', '_', str(name).strip()) or "cam"


def _parse_points(raw_pts, min_pts=2):
    """Normalizes a list/array of points into [[x, y], ...] if len >= min_pts, else None."""
    if not isinstance(raw_pts, (list, tuple, np.ndarray)) or len(raw_pts) < min_pts:
        return None
    if not hasattr(raw_pts[0], '__len__') or len(raw_pts[0]) < 2:
        return None
    try:
        pts = [[int(round(float(pt[0]))), int(round(float(pt[1])))] for pt in raw_pts]
    except Exception:
        return None
    return pts if len(pts) >= min_pts else None


def _safe_eval_json_or_literal(raw_val):
    if isinstance(raw_val, (dict, list, tuple)):
        return raw_val
    if not isinstance(raw_val, str):
        return None
    s = raw_val.strip()
    if not s or s in ('""', "''", "None", "null"):
        return None
    for parser in (json.loads, ast.literal_eval):
        try:
            res = parser(s)
            if isinstance(res, str) and not res.strip():
                return None
            return res
        except Exception:
            pass
    return None


def parse_roi_entries(xy_val=None, x1y1_val=None, roi_data_val=None, camera_name=""):
    """
    Parses DB/in-memory ROI coordinates into a normalized list of ROI dicts:
      [{
          "id": str,
          "name": str,
          "label": str,
          "kind": "zone" | "tripwire",
          "points": [[x, y], ...],
          "ref_key": str,
      }, ...]

    Supports:
      - restricted_area_detection format:
        {"tripwires": [[[x1, y1], [x2, y2]], ...],
         "zones": [{"label": ..., "points": [[x, y], ...], "id": ..., "ref_key": ...}],
         "tripwire_meta": [{"id": ..., "name": ..., "ref_key": ...}]}
      - List wrapping one or more dicts (e.g. MC_box = [roi_dict])
      - V2 multi-ROI dict: {"version": 2, "rois": [...]}
      - Single typed dict: {"type": "zone"|"tripwire", "points": [...], "label": ...}
      - Raw polygon (>= 3 pts) or raw polyline (2 pts)
      - Legacy 2-point tripwire from xy / x1y1 or [(x1, y1), (x2, y2)]
    """
    default_ref = safe_camera_key(camera_name)
    entries = []
    zone_counter = 0
    tw_counter = 0

    def add_zone(pts, label="RESTRICTED AREA", roi_id=None, name=None, ref_key=None):
        nonlocal zone_counter
        clean_pts = _parse_points(pts, min_pts=3)
        if clean_pts is None:
            return
        zone_counter += 1
        rid = str(roi_id or f"zone_{zone_counter}")
        rlabel = str(label or "RESTRICTED AREA")
        rname = str(name or f"Zone {zone_counter} ({rlabel})")
        rk = safe_camera_key(ref_key or default_ref)
        entries.append({
            "id": rid,
            "name": rname,
            "label": rlabel,
            "kind": "zone",
            "points": clean_pts,
            "ref_key": rk,
        })

    def add_tripwire(pts, roi_id=None, name=None, ref_key=None):
        nonlocal tw_counter
        clean_pts = _parse_points(pts, min_pts=2)
        if clean_pts is None:
            return
        tw_counter += 1
        rid = str(roi_id or f"tw_{tw_counter}")
        rname = str(name or f"Tripwire {tw_counter}")
        rk = safe_camera_key(ref_key or default_ref)
        entries.append({
            "id": rid,
            "name": rname,
            "label": "TRIPWIRE",
            "kind": "tripwire",
            "points": clean_pts,
            "ref_key": rk,
        })

    def process_item(item):
        if item is None:
            return
        if isinstance(item, dict):
            if "rois" in item and isinstance(item["rois"], list):
                for sub in item["rois"]:
                    if isinstance(sub, dict):
                        pts = sub.get("points")
                        kind = sub.get("kind") or ("tripwire" if pts and len(pts) == 2 else "zone")
                        if kind == "tripwire":
                            add_tripwire(pts, roi_id=sub.get("id"), name=sub.get("name"), ref_key=sub.get("ref_key"))
                        else:
                            add_zone(
                                pts,
                                label=sub.get("label", "RESTRICTED AREA"),
                                roi_id=sub.get("id"),
                                name=sub.get("name"),
                                ref_key=sub.get("ref_key"),
                            )
                return

            if "zones" in item and isinstance(item["zones"], (list, tuple)):
                for z in item["zones"]:
                    if isinstance(z, dict):
                        add_zone(
                            z.get("points", []),
                            label=z.get("label", "RESTRICTED AREA"),
                            roi_id=z.get("id"),
                            name=z.get("name"),
                            ref_key=z.get("ref_key"),
                        )
                    elif isinstance(z, (list, tuple)):
                        add_zone(z, "RESTRICTED AREA")

            if "tripwires" in item and isinstance(item["tripwires"], (list, tuple)):
                tw_meta = item.get("tripwire_meta") if isinstance(item.get("tripwire_meta"), list) else []
                for idx, tw in enumerate(item["tripwires"]):
                    meta = tw_meta[idx] if idx < len(tw_meta) and isinstance(tw_meta[idx], dict) else {}
                    if isinstance(tw, dict):
                        add_tripwire(
                            tw.get("points", []),
                            roi_id=tw.get("id") or meta.get("id"),
                            name=tw.get("name") or meta.get("name"),
                            ref_key=tw.get("ref_key") or meta.get("ref_key"),
                        )
                    else:
                        add_tripwire(
                            tw,
                            roi_id=meta.get("id"),
                            name=meta.get("name"),
                            ref_key=meta.get("ref_key"),
                        )

            if "type" in item:
                itype = str(item.get("type", "")).lower()
                pts = item.get("points", [])
                if itype in ("tripwire", "line"):
                    add_tripwire(pts, roi_id=item.get("id"), name=item.get("name"), ref_key=item.get("ref_key"))
                elif itype in ("zone", "danger_zone", "restricted"):
                    add_zone(
                        pts,
                        label=item.get("label", "RESTRICTED AREA"),
                        roi_id=item.get("id"),
                        name=item.get("name"),
                        ref_key=item.get("ref_key"),
                    )
        elif isinstance(item, (list, tuple)):
            if len(item) == 0:
                return
            if len(item) == 2 and all(isinstance(v, (int, float, np.number)) for v in item):
                return
            if all(
                isinstance(p, (list, tuple))
                and len(p) >= 2
                and all(isinstance(v, (int, float, np.number)) for v in p[:2])
                for p in item
            ):
                if len(item) == 2:
                    add_tripwire(item)
                elif len(item) >= 3:
                    add_zone(item, "RESTRICTED AREA")
            else:
                for sub in item:
                    process_item(sub)

    parsed_roi = _safe_eval_json_or_literal(roi_data_val)
    if parsed_roi is not None:
        process_item(parsed_roi)

    has_tripwire = any(e["kind"] == "tripwire" for e in entries)
    if not has_tripwire:
        p1 = _safe_eval_json_or_literal(xy_val)
        p2 = _safe_eval_json_or_literal(x1y1_val)
        if p1 is not None and p2 is not None and len(p1) >= 2 and len(p2) >= 2:
            add_tripwire([p1[:2], p2[:2]])
        elif isinstance(xy_val, (list, tuple)) and len(xy_val) == 2 and hasattr(xy_val[0], "__len__"):
            add_tripwire(xy_val)

    return entries


def serialize_roi_entries(roi_entries):
    """
    Serializes normalized ROI entries into (xy_str, x1y1_str, roi_json) for MySQL storage,
    preserving full compatibility with roi_renderer.parse_rois and legacy xy/x1y1 columns.
    """
    if not roi_entries:
        return '""', '""', '""'

    tripwires = []
    tripwire_meta = []
    zones = []

    for e in roi_entries:
        pts = [[int(round(p[0])), int(round(p[1]))] for p in e["points"]]
        kind = e.get("kind") or ("tripwire" if len(pts) == 2 else "zone")
        if kind == "tripwire":
            tripwires.append(pts)
            tripwire_meta.append({
                "id": str(e.get("id") or f"tw_{len(tripwires)}"),
                "name": str(e.get("name") or f"Tripwire {len(tripwires)}"),
                "ref_key": str(e.get("ref_key") or ""),
            })
        else:
            zones.append({
                "id": str(e.get("id") or f"zone_{len(zones) + 1}"),
                "name": str(e.get("name") or f"Zone {len(zones) + 1}"),
                "label": str(e.get("label") or "RESTRICTED AREA"),
                "points": pts,
                "ref_key": str(e.get("ref_key") or ""),
            })

    xy_val = '""'
    x1y1_val = '""'
    if tripwires and len(tripwires[0]) >= 2:
        p1, p2 = tripwires[0][0], tripwires[0][1]
        xy_val = f"({int(p1[0])}, {int(p1[1])})"
        x1y1_val = f"({int(p2[0])}, {int(p2[1])})"

    payload = {
        "tripwires": tripwires,
        "zones": zones,
        "tripwire_meta": tripwire_meta,
    }
    return xy_val, x1y1_val, json.dumps(payload)


def next_roi_identity(existing_entries, kind="zone", label="RESTRICTED AREA"):
    """Generates a non-colliding (roi_id, display_name) for the next zone or tripwire."""
    used_ids = {str(e.get("id", "")) for e in existing_entries}
    used_names = {str(e.get("name", "")) for e in existing_entries}
    prefix = "tw" if kind == "tripwire" else "zone"
    name_prefix = "Tripwire" if kind == "tripwire" else "Zone"
    num = sum(1 for e in existing_entries if e.get("kind", "zone") == kind) + 1
    while f"{prefix}_{num}" in used_ids or any(
        n == f"{name_prefix} {num}" or n.startswith(f"{name_prefix} {num} (")
        for n in used_names
    ):
        num += 1
    rid = f"{prefix}_{num}"
    rname = f"{name_prefix} {num}" if kind == "tripwire" else f"{name_prefix} {num} ({label})"
    return rid, rname


def build_mc_box_and_line_coord(visible_rois):
    """
    Converts tracked visible ROIs into (MC_box, line_coordinate) matching
    roi_renderer.parse_rois and ObjectDet.extract_faces.
    """
    zones = []
    tripwires = []
    tripwire_ids = []

    for r in (visible_rois or []):
        poly = r.get("poly")
        if poly is None:
            continue
        pts = np.asarray(poly, dtype=np.int32).reshape(-1, 2).tolist()
        kind = r.get("kind") or ("tripwire" if len(pts) == 2 else "zone")
        if kind == "tripwire" and len(pts) >= 2:
            tripwires.append(pts)
            tripwire_ids.append(str(r.get("id") or f"tw_{len(tripwires)}"))
        elif len(pts) >= 3:
            zones.append({
                "id": str(r.get("id") or f"zone_{len(zones) + 1}"),
                "label": str(r.get("label") or "RESTRICTED AREA"),
                "points": pts,
            })

    mc_box = [{
        "tripwires": tripwires,
        "zones": zones,
        "tripwire_ids": tripwire_ids,
    }]
    line_coord = [tripwires[0][0], tripwires[0][1]] if (tripwires and len(tripwires[0]) >= 2) else None
    return mc_box, line_coord


# Shared CV primitives used by both PTZROITracker and MultiPTZROITracker
_CLAHE = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
_ORB = cv2.ORB_create(nfeatures=5000, scaleFactor=1.2, nlevels=8, fastThreshold=10)
_ORB_SENSITIVE = cv2.ORB_create(nfeatures=5000, scaleFactor=1.2, nlevels=8, fastThreshold=5)
_BF_HAMMING = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
_SIFT = cv2.SIFT_create(nfeatures=600) if hasattr(cv2, "SIFT_create") else None
_BF_SIFT = cv2.BFMatcher(cv2.NORM_L2, crossCheck=False) if _SIFT is not None else None


def _prep_gray(frame, track_width=640):
    h, w = frame.shape[:2]
    if w > track_width:
        scale = track_width / float(w)
        new_h = max(64, int(round(h * scale)))
        small = cv2.resize(frame, (track_width, new_h), interpolation=cv2.INTER_AREA)
    else:
        scale = 1.0
        small = frame

    if len(small.shape) == 3:
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    else:
        gray = small.copy()

    return _CLAHE.apply(gray), scale, w, h


def _detect_grid_orb(gray, n_features=2000):
    kps = _ORB.detect(gray, None)
    if len(kps) < 20:
        kps = _ORB_SENSITIVE.detect(gray, None)
    if not kps:
        return [], None

    h, w = gray.shape[:2]
    rows, cols = 4, 4
    cw = max(1.0, w / float(cols))
    ch = max(1.0, h / float(rows))
    max_per_cell = max(80, n_features // (rows * cols))

    buckets = [[[] for _ in range(cols)] for _ in range(rows)]
    for kp in kps:
        r = min(rows - 1, max(0, int(kp.pt[1] / ch)))
        c = min(cols - 1, max(0, int(kp.pt[0] / cw)))
        buckets[r][c].append(kp)

    selected = []
    for r in range(rows):
        for c in range(cols):
            cell = buckets[r][c]
            if cell:
                cell.sort(key=lambda k: k.response, reverse=True)
                selected.extend(cell[:max_per_cell])

    if not selected:
        return [], None
    return _ORB.compute(gray, selected)


def _match_features(kp1, des1, kp2, des2, matcher, min_inliers):
    if des1 is None or des2 is None or len(kp1) < 8 or len(kp2) < 8:
        return None, 0
    try:
        raw_matches = matcher.knnMatch(des1, des2, k=2)
        good = [m[0] for m in raw_matches if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
    except Exception:
        return None, 0

    if len(good) < min_inliers:
        return None, 0

    src_pts = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst_pts = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)

    H, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 4.0, maxIters=1000)
    if H is None or mask is None:
        return None, 0

    inlier_mask = mask.ravel() == 1
    inliers = int(inlier_mask.sum())
    if inliers < min_inliers:
        return None, inliers

    in_dst = dst_pts[inlier_mask].reshape(-1, 2)
    in_src = src_pts[inlier_mask].reshape(-1, 2)
    if np.ptp(in_dst[:, 0]) < 8.0 or np.ptp(in_dst[:, 1]) < 8.0:
        return None, 0
    if np.ptp(in_src[:, 0]) < 8.0 or np.ptp(in_src[:, 1]) < 8.0:
        return None, 0

    return H, inliers


def _verify_photometric(ref_gray, curr_gray, H_trk):
    """
    Compares structural edge gradients in the warped overlap region at 320px width.
    Rejects false homographies (e.g. stationary OSD timestamps) while tolerating
    brightness shifts and partial occlusion.
    """
    h, w = ref_gray.shape[:2]
    sw = min(320, w)
    sc = sw / float(w)
    sh = max(32, int(round(h * sc)))

    S = np.diag([sc, sc, 1.0])
    S_inv = np.diag([1.0 / sc, 1.0 / sc, 1.0])
    H_s = S @ H_trk @ S_inv
    try:
        H_inv = np.linalg.inv(H_s)
    except np.linalg.LinAlgError:
        return False

    r_sm = cv2.GaussianBlur(cv2.resize(ref_gray, (sw, sh), interpolation=cv2.INTER_AREA), (3, 3), 0.8)
    c_sm = cv2.GaussianBlur(cv2.resize(curr_gray, (sw, sh), interpolation=cv2.INTER_AREA), (3, 3), 0.8)

    warped = cv2.warpPerspective(c_sm, H_inv, (sw, sh))
    ov_raw = cv2.warpPerspective(np.full_like(c_sm, 255), H_inv, (sw, sh)) > 128
    ov = cv2.erode(ov_raw.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0

    ov_ratio = float(ov.sum()) / float(sw * sh)
    if ov_ratio < 0.05:
        return False

    e1 = np.abs(cv2.Sobel(r_sm, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(r_sm, cv2.CV_32F, 0, 1))
    e2 = np.abs(cv2.Sobel(warped, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(warped, cv2.CV_32F, 0, 1))

    v1 = e1[ov]
    v2 = e2[ov]
    if len(v1) < 200:
        return False

    v1m = v1 - v1.mean()
    v2m = v2 - v2.mean()
    denom_g = float(np.linalg.norm(v1m) * np.linalg.norm(v2m))
    if denom_g < 1e-3:
        return False
    global_ncc = float(np.dot(v1m, v2m) / denom_g)

    tile_scores = []
    rows, cols = 4, 6
    bh = max(4, sh // rows)
    bw = max(4, sw // cols)
    for r in range(rows):
        for c in range(cols):
            y0, y1 = r * bh, (r + 1) * bh
            x0, x1 = c * bw, (c + 1) * bw
            m = ov[y0:y1, x0:x1]
            if m.sum() > (bh * bw * 0.35):
                a = e1[y0:y1, x0:x1][m]
                b = e2[y0:y1, x0:x1][m]
                am = a - a.mean()
                bm = b - b.mean()
                denom = float(np.linalg.norm(am) * np.linalg.norm(bm))
                if denom > 1e-3:
                    tile_scores.append(float(np.dot(am, bm) / denom))

    if len(tile_scores) >= 2:
        tile_scores.sort(reverse=True)
        k = max(2, len(tile_scores) // 2)
        top_half = float(np.mean(tile_scores[:k]))
    else:
        top_half = global_ncc

    return (top_half >= 0.36 and global_ncc >= 0.20) or (top_half >= 0.55 and global_ncc >= 0.15)


def _validate_homography_scene(H_trk, ref_gray, curr_gray, ref_scale, curr_scale):
    """Validates homography matrix conditioning and scene edge alignment once per anchor."""
    if H_trk is None or abs(H_trk[2, 2]) < 1e-6:
        return None, None

    H_trk = H_trk.astype(np.float64) / float(H_trk[2, 2])
    A = H_trk[:2, :2]
    det = float(np.linalg.det(A))
    if not (0.04 <= det <= 25.0):
        return None, None

    try:
        s = np.linalg.svd(A, compute_uv=False)
    except np.linalg.LinAlgError:
        return None, None
    if s[1] < 0.18 or s[0] > 5.5 or (s[0] / (s[1] + 1e-6)) > 3.5:
        return None, None

    th, tw = ref_gray.shape[:2]
    if (abs(H_trk[2, 0] * tw) + abs(H_trk[2, 1] * th)) > 2.5:
        return None, None

    S_ref = np.diag([ref_scale, ref_scale, 1.0])
    S_curr_inv = np.diag([1.0 / curr_scale, 1.0 / curr_scale, 1.0])
    H_full = S_curr_inv @ H_trk @ S_ref
    if abs(H_full[2, 2]) < 1e-6:
        return None, None
    H_full = H_full / H_full[2, 2]

    if not _verify_photometric(ref_gray, curr_gray, H_trk):
        return None, None

    return H_trk, H_full


def _project_polygon_and_check_view(ref_corners, ref_poly_area, ref_poly_sign, H_full, orig_w, orig_h):
    """Projects a polygon via H_full and verifies cheirality, area bounds, and viewport overlap."""
    ref_pts = ref_corners.reshape(-1, 2)
    w_vals = H_full[2, 0] * ref_pts[:, 0] + H_full[2, 1] * ref_pts[:, 1] + 1.0
    if np.any(w_vals <= 0.15):
        return None

    try:
        pts = cv2.perspectiveTransform(ref_corners, H_full).reshape(-1, 2)
    except Exception:
        return None

    if not np.all(np.isfinite(pts)):
        return None

    signed_area = float(cv2.contourArea(pts.astype(np.float32), oriented=True))
    if signed_area * ref_poly_sign <= 0.0:
        return None

    curr_area = abs(signed_area)
    if curr_area < 100.0 or curr_area > ref_poly_area * 25.0 or curr_area < ref_poly_area * 0.04:
        return None

    x_min, x_max = float(np.min(pts[:, 0])), float(np.max(pts[:, 0]))
    y_min, y_max = float(np.min(pts[:, 1])), float(np.max(pts[:, 1]))
    if x_max < 0 or x_min >= orig_w or y_max < 0 or y_min >= orig_h:
        return None

    mw = 160
    mh = max(40, int(round(mw * orig_h / float(orig_w))))
    sx = mw / float(orig_w)
    sy = mh / float(orig_h)
    pts_sm = np.column_stack([pts[:, 0] * sx, pts[:, 1] * sy])
    poly_area_sm = abs(float(cv2.contourArea(pts_sm.astype(np.float32))))
    mask = np.zeros((mh, mw), dtype=np.uint8)
    cv2.fillPoly(mask, [np.round(pts_sm).astype(np.int32)], 1)
    vis_px = int(mask.sum())
    min_vis_px = max(8, int(0.08 * min(poly_area_sm, float(mw * mh))))
    if vis_px < min_vis_px:
        return None

    return pts


def _project_polyline_and_check_view(ref_corners, ref_len, H_full, orig_w, orig_h):
    """Projects a tripwire polyline via H_full and verifies cheirality, length bounds, and viewport intersection."""
    ref_pts = ref_corners.reshape(-1, 2)
    w_vals = H_full[2, 0] * ref_pts[:, 0] + H_full[2, 1] * ref_pts[:, 1] + 1.0
    if np.any(w_vals <= 0.15):
        return None

    try:
        pts = cv2.perspectiveTransform(ref_corners, H_full).reshape(-1, 2)
    except Exception:
        return None

    if not np.all(np.isfinite(pts)) or np.max(np.abs(pts)) > 1e6:
        return None

    curr_len = float(sum(np.linalg.norm(pts[i + 1] - pts[i]) for i in range(len(pts) - 1)))
    if curr_len < 10.0 or curr_len > ref_len * 10.0 or curr_len < ref_len * 0.1:
        return None

    rect = (0, 0, int(orig_w), int(orig_h))
    in_view = False
    for i in range(len(pts) - 1):
        p1 = (int(round(pts[i][0])), int(round(pts[i][1])))
        p2 = (int(round(pts[i + 1][0])), int(round(pts[i + 1][1])))
        clipped, _, _ = cv2.clipLine(rect, p1, p2)
        if clipped:
            in_view = True
            break

    if not in_view:
        return None
    return pts


def _adaptive_smooth(pts, prev_corners, is_visible, smooth_alpha):
    if prev_corners is not None and is_visible:
        prev_pts = prev_corners.reshape(-1, 2)
        max_disp = float(np.max(np.linalg.norm(pts - prev_pts, axis=1)))
        if max_disp > 25.0:
            alpha = 1.0
        elif max_disp > 8.0:
            alpha = min(1.0, max(smooth_alpha, 0.92))
        elif max_disp < 2.5:
            alpha = min(smooth_alpha, 0.45)
        else:
            alpha = smooth_alpha
        return alpha * pts + (1.0 - alpha) * prev_pts
    return pts


def _pts_to_box(pts, orig_w, orig_h):
    bx = int(max(0, min(orig_w - 1, np.min(pts[:, 0]))))
    by = int(max(0, min(orig_h - 1, np.min(pts[:, 1]))))
    x2 = int(max(0, min(orig_w, np.max(pts[:, 0]))))
    y2 = int(max(0, min(orig_h, np.max(pts[:, 1]))))
    return (bx, by, max(1, x2 - bx), max(1, y2 - by))


def _parse_roi_geometry(roi_box, kind=None):
    """Parses polygon, polyline, [(x, y), (w, h)], or (x, y, w, h) into (ref_corners, ref_box, kind)."""
    if isinstance(roi_box, (list, tuple, np.ndarray)) and len(roi_box) >= 2 and hasattr(roi_box[0], '__len__'):
        pts = np.float32(roi_box).reshape(-1, 2)
        if kind is None:
            kind = "tripwire" if len(pts) == 2 else "zone"
        ref_corners = pts.reshape(-1, 1, 2)
        x_min, y_min = int(np.min(pts[:, 0])), int(np.min(pts[:, 1]))
        x_max, y_max = int(np.max(pts[:, 0])), int(np.max(pts[:, 1]))
        ref_box = (x_min, y_min, max(1, x_max - x_min), max(1, y_max - y_min))
    else:
        x, y, w, h = [int(v) for v in roi_box]
        kind = kind or "zone"
        ref_box = (x, y, w, h)
        ref_corners = np.float32([[x, y], [x + w, y], [x + w, y + h], [x, y + h]]).reshape(-1, 1, 2)
    return ref_corners, ref_box, kind


class _AnchorScene:
    """Tracks one physical reference snapshot shared by one or more ground ROIs."""

    def __init__(self, ref_key, ref_frame, n_features=2000):
        self.ref_key = ref_key
        self.ref_frame = ref_frame.copy()
        self.ref_gray, self.ref_scale, orig_w, orig_h = _prep_gray(ref_frame)
        self.ref_orig_size = (orig_w, orig_h)
        self.ref_kp, self.ref_des = _detect_grid_orb(self.ref_gray, n_features=n_features)

        self.ref_sift_kp, self.ref_sift_des = (None, None)
        if _SIFT is not None:
            try:
                self.ref_sift_kp, self.ref_sift_des = _SIFT.detectAndCompute(self.ref_gray, None)
            except Exception:
                self.ref_sift_kp, self.ref_sift_des = (None, None)

        self.orb_count = len(self.ref_kp) if self.ref_des is not None else 0
        self.sift_count = len(self.ref_sift_kp) if self.ref_sift_des is not None else 0
        self.has_features = (self.orb_count >= 8) or (self.sift_count >= 8)

        self.is_visible = False
        self.consecutive_lost = 0
        self._last_H = np.eye(3, dtype=np.float64)
        self._klt_frames = 0
        self._prefer_sift = (self.orb_count < 8 <= self.sift_count)

    def match_frame(self, curr_gray, curr_scale, prev_gray, min_inliers, get_orb_fn, get_sift_fn, allow_sift_search=True):
        """Returns (H_trk, H_full, inliers) or (None, None, 0)."""
        if not self.has_features:
            return None, None, 0

        H_trk = None
        H_full = None
        inliers = 0
        used_klt = False
        used_sift = False

        # 1. Fast primary ORB match
        if not self._prefer_sift and self.ref_des is not None:
            kp, des = get_orb_fn()
            H_cand, inl_orb = _match_features(self.ref_kp, self.ref_des, kp, des, _BF_HAMMING, min_inliers)
            if H_cand is not None:
                H_trk, H_full = _validate_homography_scene(H_cand, self.ref_gray, curr_gray, self.ref_scale, curr_scale)
                if H_trk is not None:
                    inliers = inl_orb

        # 2. Short-term KLT optical flow bridge (verified against ref_gray)
        if H_trk is None and self.is_visible and not self._prefer_sift and prev_gray is not None and self._klt_frames < 6:
            try:
                p0 = cv2.goodFeaturesToTrack(prev_gray, maxCorners=150, qualityLevel=0.01, minDistance=12)
                if p0 is not None and len(p0) >= 12:
                    p1, st1, _ = cv2.calcOpticalFlowPyrLK(prev_gray, curr_gray, p0, None, winSize=(21, 21), maxLevel=3)
                    p0_back, st2, _ = (None, None, None)
                    if p1 is not None and st1 is not None:
                        p0_back, st2, _ = cv2.calcOpticalFlowPyrLK(curr_gray, prev_gray, p1, None, winSize=(21, 21), maxLevel=3)
                    if p0_back is not None and st2 is not None:
                        fb_err = np.linalg.norm(p0.reshape(-1, 2) - p0_back.reshape(-1, 2), axis=1)
                        valid = (st1.ravel() == 1) & (st2.ravel() == 1) & (fb_err < 1.5)
                        if int(valid.sum()) >= max(10, min_inliers):
                            H_delta, mask = cv2.findHomography(p0[valid], p1[valid], cv2.RANSAC, 3.0, maxIters=500)
                            if H_delta is not None and mask is not None and int(mask.sum()) >= max(10, min_inliers):
                                H_cand = H_delta @ self._last_H
                                H_trk, H_full = _validate_homography_scene(H_cand, self.ref_gray, curr_gray, self.ref_scale, curr_scale)
                                if H_trk is not None:
                                    inliers = int(mask.sum())
                                    used_klt = True
            except Exception:
                pass

        # 3. SIFT zoom / oblique fallback
        if H_trk is None and _SIFT is not None and self.ref_sift_des is not None:
            should_try_sift = self._prefer_sift or self.is_visible or allow_sift_search
            if should_try_sift:
                skp, sdes = get_sift_fn()
                H_cand, inl_sift = _match_features(self.ref_sift_kp, self.ref_sift_des, skp, sdes, _BF_SIFT, min_inliers)
                if H_cand is not None:
                    H_trk, H_full = _validate_homography_scene(H_cand, self.ref_gray, curr_gray, self.ref_scale, curr_scale)
                    if H_trk is not None:
                        inliers = inl_sift
                        used_sift = True

        # 4. Re-check ORB if _prefer_sift was set and camera zoomed back out
        if H_trk is None and self._prefer_sift and self.ref_des is not None:
            kp, des = get_orb_fn()
            H_cand, inl_orb = _match_features(self.ref_kp, self.ref_des, kp, des, _BF_HAMMING, min_inliers)
            if H_cand is not None:
                H_trk, H_full = _validate_homography_scene(H_cand, self.ref_gray, curr_gray, self.ref_scale, curr_scale)
                if H_trk is not None:
                    inliers = inl_orb
                    self._prefer_sift = False

        if H_trk is None:
            self.is_visible = False
            self.consecutive_lost += 1
            self._klt_frames = 0
            if self.consecutive_lost > 8:
                self._prefer_sift = False
            return None, None, inliers

        self.is_visible = True
        self.consecutive_lost = 0
        self._last_H = H_trk
        self._klt_frames = (self._klt_frames + 1) if used_klt else 0
        if used_sift:
            self._prefer_sift = True
        elif not used_klt:
            self._prefer_sift = False

        return H_trk, H_full, inliers


class PTZROITracker:
    """
    High-performance real-time ground-locked PTZ ROI Tracker (single-ROI interface).
    """

    def __init__(self, camera_name="", n_features=2000, min_inliers=10, smooth_alpha=0.75, track_width=640):
        self.camera_name = camera_name
        self.n_features = max(600, int(n_features))
        self.min_inliers = max(6, int(min_inliers))
        self.smooth_alpha = max(0.1, min(1.0, float(smooth_alpha)))
        self.track_width = max(320, int(track_width))

        self._lock = threading.RLock()
        self.orb = _ORB
        self.bf = _BF_HAMMING

        self.ref_frame = None
        self.ref_gray = None
        self.ref_kp = None
        self.ref_des = None
        self.ref_corners = None
        self.ref_box = None
        self.ref_kind = "zone"
        self.ref_poly_area = 0.0
        self.ref_poly_sign = 1.0
        self.ref_len = 0.0

        self.current_corners = None
        self.current_box = None
        self.is_visible = False
        self.inlier_count = 0
        self.consecutive_lost = 0

        self._anchor = None
        self._prev_gray = None
        self.ref_dir = os.path.join(os.getcwd(), "config", "ptz_refs")

    def _safe_name(self):
        return safe_camera_key(self.camera_name)

    def _ref_paths(self):
        safe_n = self._safe_name()
        return (
            os.path.join(self.ref_dir, f"{safe_n}_ref.jpg"),
            os.path.join(self.ref_dir, f"{safe_n}_meta.txt"),
        )

    def has_saved_reference(self):
        img_path, meta_path = self._ref_paths()
        return os.path.exists(img_path) and os.path.exists(meta_path)

    def update_params(self, min_inliers=None, smooth_alpha=None):
        with self._lock:
            if min_inliers is not None:
                self.min_inliers = max(6, int(min_inliers))
            if smooth_alpha is not None:
                self.smooth_alpha = max(0.1, min(1.0, float(smooth_alpha)))

    def delete_reference_from_disk(self):
        with self._lock:
            img_path, meta_path = self._ref_paths()
            for p in (img_path, meta_path):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except Exception as e:
                    print(f"[{self.camera_name}] [PTZ Tracker] Error removing {p}: {e}")

    def reset(self, delete_from_disk=False):
        with self._lock:
            self.ref_frame = None
            self.ref_gray = None
            self.ref_kp = None
            self.ref_des = None
            self.ref_box = None
            self.ref_corners = None
            self.ref_kind = "zone"
            self.ref_poly_area = 0.0
            self.ref_poly_sign = 1.0
            self.ref_len = 0.0
            self.current_corners = None
            self.current_box = None
            self.is_visible = False
            self.inlier_count = 0
            self.consecutive_lost = 0
            self._anchor = None
            self._prev_gray = None
            if delete_from_disk:
                self.delete_reference_from_disk()

    def is_active(self):
        with self._lock:
            return (self._anchor is not None and self._anchor.has_features and self.ref_corners is not None)

    def set_reference(self, frame, roi_box, save_to_disk=True, kind=None):
        if roi_box is None or frame is None:
            return False

        try:
            ref_corners, ref_box, resolved_kind = _parse_roi_geometry(roi_box, kind=kind)
        except Exception as e:
            print(f"[{self.camera_name}] Error parsing ROI geometry for PTZ tracker: {e}")
            return False

        pts2d = ref_corners.reshape(-1, 2)
        if resolved_kind == "tripwire":
            line_len = float(sum(np.linalg.norm(pts2d[i + 1] - pts2d[i]) for i in range(len(pts2d) - 1)))
            if line_len < 10.0:
                return False
            signed_area, poly_area = 0.0, 0.0
        else:
            if ref_box[2] < 5 or ref_box[3] < 5:
                return False
            signed_area = float(cv2.contourArea(ref_corners.astype(np.float32), oriented=True))
            poly_area = abs(signed_area)
            if poly_area < 25.0:
                return False
            line_len = 0.0

        anchor = _AnchorScene(self._safe_name(), frame, n_features=self.n_features)
        if not anchor.has_features:
            print(f"[{self.camera_name}] [PTZ Tracker] Warning: Low feature count in reference frame (ORB={anchor.orb_count}, SIFT={anchor.sift_count})")
            return False

        with self._lock:
            self._anchor = anchor
            self._anchor.is_visible = True
            self.ref_frame = anchor.ref_frame
            self.ref_gray = anchor.ref_gray
            self.ref_kp = anchor.ref_kp
            self.ref_des = anchor.ref_des
            self.ref_corners = ref_corners
            self.ref_box = ref_box
            self.ref_kind = resolved_kind
            self.ref_poly_area = poly_area
            self.ref_poly_sign = 1.0 if signed_area >= 0.0 else -1.0
            self.ref_len = line_len

            self.current_corners = ref_corners.copy()
            self.current_box = ref_box
            self.is_visible = True
            self.inlier_count = max(anchor.orb_count, anchor.sift_count)
            self.consecutive_lost = 0
            self._prev_gray = anchor.ref_gray.copy()

            if save_to_disk:
                self.save_reference_to_disk()

        print(f"[{self.camera_name}] [PTZ Tracker] Reference set ({resolved_kind}). ORB={anchor.orb_count}, SIFT={anchor.sift_count}, Vertices={len(ref_corners)}")
        return True

    def save_reference_to_disk(self):
        with self._lock:
            if self.ref_frame is None or self.ref_corners is None:
                return
            try:
                os.makedirs(self.ref_dir, exist_ok=True)
                img_path, meta_path = self._ref_paths()
                cv2.imwrite(img_path, self.ref_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
                with open(meta_path, "w") as f:
                    corners_list = self.ref_corners.reshape(-1, 2).tolist()
                    f.write(json.dumps(corners_list) + "\n")
                print(f"[{self.camera_name}] [PTZ Tracker] Reference saved to {img_path}")
            except Exception as e:
                print(f"[{self.camera_name}] [PTZ Tracker] Error saving reference to disk: {e}")

    def load_reference_from_disk(self):
        with self._lock:
            try:
                img_path, meta_path = self._ref_paths()
                if os.path.exists(img_path) and os.path.exists(meta_path):
                    frame = cv2.imread(img_path)
                    with open(meta_path, "r") as f:
                        line = f.readline().strip()
                    if frame is not None and line:
                        if line.startswith("["):
                            coords = json.loads(line)
                            return self.set_reference(frame, coords, save_to_disk=False)
                        coords = [int(v) for v in line.split(",")]
                        if len(coords) == 4:
                            return self.set_reference(frame, coords, save_to_disk=False)
            except Exception as e:
                print(f"[{self.camera_name}] [PTZ Tracker] Error loading reference from disk: {e}")
            return False

    def track(self, frame):
        with self._lock:
            if frame is None or not self.is_active():
                return None, False, None

            curr_gray, curr_scale, orig_w, orig_h = _prep_gray(frame, self.track_width)
            orb_cache = [None]
            sift_cache = [None]

            def get_orb():
                if orb_cache[0] is None:
                    orb_cache[0] = _detect_grid_orb(curr_gray, self.n_features)
                return orb_cache[0]

            def get_sift():
                if sift_cache[0] is None:
                    sift_cache[0] = _SIFT.detectAndCompute(curr_gray, None) if _SIFT is not None else ([], None)
                return sift_cache[0]

            allow_sift = (self.consecutive_lost % 4 == 0)
            _, H_full, inliers = self._anchor.match_frame(
                curr_gray, curr_scale, self._prev_gray, self.min_inliers,
                get_orb, get_sift, allow_sift_search=allow_sift
            )

            pts = None
            if H_full is not None:
                if self.ref_kind == "tripwire":
                    pts = _project_polyline_and_check_view(self.ref_corners, self.ref_len, H_full, orig_w, orig_h)
                else:
                    pts = _project_polygon_and_check_view(
                        self.ref_corners, self.ref_poly_area, self.ref_poly_sign, H_full, orig_w, orig_h
                    )

            self._prev_gray = curr_gray
            if pts is None:
                self._anchor.is_visible = False
                self.is_visible = False
                self.inlier_count = inliers
                self.consecutive_lost += 1
                return None, False, None

            self.inlier_count = inliers
            smoothed_pts = _adaptive_smooth(pts, self.current_corners, self.is_visible, self.smooth_alpha)
            self.current_corners = smoothed_pts.reshape(-1, 1, 2)
            self.is_visible = True
            self.consecutive_lost = 0

            bx, by, bw, bh = _pts_to_box(smoothed_pts, orig_w, orig_h)
            self.current_box = (bx, by, bw, bh)
            return [(bx, by), (bw, bh)], True, np.round(smoothed_pts).astype(np.int32)


class MultiPTZROITracker:
    """
    Ground-locked tracker supporting multiple independent Zones and Tripwires per camera
    (across one or multiple PTZ ground views). Extracts current-frame features once
    per frame and projects all matching reference anchors simultaneously.
    """

    def __init__(self, camera_name="", n_features=2000, min_inliers=10, smooth_alpha=0.75, track_width=640):
        self.camera_name = camera_name
        self.n_features = max(600, int(n_features))
        self.min_inliers = max(6, int(min_inliers))
        self.smooth_alpha = max(0.1, min(1.0, float(smooth_alpha)))
        self.track_width = max(320, int(track_width))

        self._lock = threading.RLock()
        self.ref_dir = os.path.join(os.getcwd(), "config", "ptz_refs")

        self._rois = []       # list of dicts with id, name, label, kind, ref_key, ref_corners, ...
        self._anchors = {}    # ref_key -> _AnchorScene
        self._prev_gray = None
        self._frame_idx = 0

    def _ref_paths_for_key(self, ref_key):
        sk = safe_camera_key(ref_key)
        return (
            os.path.join(self.ref_dir, f"{sk}_ref.jpg"),
            os.path.join(self.ref_dir, f"{sk}_meta.txt"),
        )

    def has_saved_reference_for_key(self, ref_key):
        img_path, _ = self._ref_paths_for_key(ref_key)
        return os.path.exists(img_path)

    def update_params(self, min_inliers=None, smooth_alpha=None):
        with self._lock:
            if min_inliers is not None:
                self.min_inliers = max(6, int(min_inliers))
            if smooth_alpha is not None:
                self.smooth_alpha = max(0.1, min(1.0, float(smooth_alpha)))

    def _delete_key_files(self, ref_key):
        img_path, meta_path = self._ref_paths_for_key(ref_key)
        for p in (img_path, meta_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception as e:
                print(f"[{self.camera_name}] [MultiPTZ] Error removing {p}: {e}")

    def delete_all_camera_refs_from_disk(self, roi_entries=None):
        """Deletes persisted reference images for this camera's legacy key and any listed ref_keys."""
        with self._lock:
            keys = {safe_camera_key(self.camera_name)}
            for r in self._rois:
                keys.add(r["ref_key"])
            if roi_entries:
                for e in roi_entries:
                    if e.get("ref_key"):
                        keys.add(e["ref_key"])
            if os.path.isdir(self.ref_dir):
                cam_prefix = safe_camera_key(self.camera_name) + "_"
                for fn in os.listdir(self.ref_dir):
                    if fn.startswith(cam_prefix) and (fn.endswith("_ref.jpg") or fn.endswith("_meta.txt")):
                        try:
                            os.remove(os.path.join(self.ref_dir, fn))
                        except Exception:
                            pass
            for k in keys:
                self._delete_key_files(k)

    def reset(self, delete_from_disk=False, roi_entries=None):
        with self._lock:
            if delete_from_disk:
                self.delete_all_camera_refs_from_disk(roi_entries=roi_entries)
            self._rois.clear()
            self._anchors.clear()
            self._prev_gray = None
            self._frame_idx = 0

    def is_active(self):
        with self._lock:
            return any(r["ref_key"] in self._anchors and self._anchors[r["ref_key"]].has_features for r in self._rois)

    def has_unanchored_rois(self):
        with self._lock:
            return any(r["ref_key"] not in self._anchors for r in self._rois)

    def _save_anchor_group_to_disk(self, ref_key):
        anchor = self._anchors.get(ref_key)
        if anchor is None or anchor.ref_frame is None:
            return
        group_rois = [r for r in self._rois if r["ref_key"] == ref_key]
        if not group_rois:
            return
        try:
            os.makedirs(self.ref_dir, exist_ok=True)
            img_path, meta_path = self._ref_paths_for_key(ref_key)
            cv2.imwrite(img_path, anchor.ref_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
            payload = [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "label": r["label"],
                    "kind": r["kind"],
                    "points": r["ref_corners"].reshape(-1, 2).astype(int).tolist(),
                }
                for r in group_rois
            ]
            with open(meta_path, "w") as f:
                f.write(json.dumps(payload) + "\n")
        except Exception as e:
            print(f"[{self.camera_name}] [MultiPTZ] Error saving ref {ref_key}: {e}")

    def set_rois(self, roi_entries, frame_by_ref_key=None, save_to_disk=True):
        """
        Loads/updates the full list of ROI entries (zones & tripwires) for this camera.
        Existing anchors already in memory are preserved; any ref_key supplied in
        `frame_by_ref_key` creates/updates that anchor; remaining ref_keys load from disk if saved.
        """
        with self._lock:
            frame_by_ref_key = frame_by_ref_key or {}
            prev_visible = {r["id"]: (r["current_corners"], r["is_visible"]) for r in self._rois}
            new_rois = []
            needed_keys = set()

            for e in (roi_entries or []):
                try:
                    ref_corners, ref_box, kind = _parse_roi_geometry(e["points"], kind=e.get("kind"))
                except Exception:
                    continue

                pts2d = ref_corners.reshape(-1, 2)
                if kind == "tripwire":
                    line_len = float(sum(np.linalg.norm(pts2d[i + 1] - pts2d[i]) for i in range(len(pts2d) - 1)))
                    if line_len < 10.0:
                        continue
                    signed_area, poly_area = 0.0, 0.0
                else:
                    if ref_box[2] < 5 or ref_box[3] < 5:
                        continue
                    signed_area = float(cv2.contourArea(ref_corners.astype(np.float32), oriented=True))
                    poly_area = abs(signed_area)
                    if poly_area < 25.0:
                        continue
                    line_len = 0.0

                rk = safe_camera_key(e.get("ref_key") or self.camera_name)
                needed_keys.add(rk)
                rid = str(e.get("id") or f"roi_{len(new_rois) + 1}")
                prev_c, prev_v = prev_visible.get(rid, (None, False))

                new_rois.append({
                    "id": rid,
                    "name": str(e.get("name") or f"ROI {len(new_rois) + 1}"),
                    "label": str(e.get("label") or ("TRIPWIRE" if kind == "tripwire" else "RESTRICTED AREA")),
                    "kind": kind,
                    "ref_key": rk,
                    "ref_corners": ref_corners,
                    "ref_poly_area": poly_area,
                    "ref_poly_sign": 1.0 if signed_area >= 0.0 else -1.0,
                    "ref_len": line_len,
                    "current_corners": prev_c if prev_c is not None else ref_corners.copy(),
                    "is_visible": prev_v,
                })

            # Remove obsolete anchors no longer referenced by any ROI
            for old_key in list(self._anchors.keys()):
                if old_key not in needed_keys:
                    del self._anchors[old_key]

            # Build/refresh anchors from supplied frames or disk
            for rk in needed_keys:
                if rk in frame_by_ref_key and frame_by_ref_key[rk] is not None:
                    anchor = _AnchorScene(rk, frame_by_ref_key[rk], n_features=self.n_features)
                    if anchor.has_features:
                        anchor.is_visible = True
                        self._anchors[rk] = anchor
                elif rk not in self._anchors:
                    img_path, _ = self._ref_paths_for_key(rk)
                    if os.path.exists(img_path):
                        disk_frame = cv2.imread(img_path)
                        if disk_frame is not None:
                            anchor = _AnchorScene(rk, disk_frame, n_features=self.n_features)
                            if anchor.has_features:
                                self._anchors[rk] = anchor

            self._rois = new_rois
            for r in self._rois:
                rk = r["ref_key"]
                if rk in frame_by_ref_key and frame_by_ref_key[rk] is not None and rk in self._anchors:
                    r["current_corners"] = r["ref_corners"].copy()
                    r["is_visible"] = True

            if save_to_disk:
                for rk in frame_by_ref_key:
                    if rk in self._anchors:
                        self._save_anchor_group_to_disk(rk)

            return len(self._rois) > 0

    def ensure_unanchored_with_frame(self, raw_frame):
        """
        Anchors any ROIs whose ref_key is not yet in memory and missing from disk
        (e.g. legacy DB ROI loaded before PTZ references were saved).
        """
        with self._lock:
            if raw_frame is None or not self._rois:
                return False
            missing_keys = {
                r["ref_key"]
                for r in self._rois
                if r["ref_key"] not in self._anchors and not self.has_saved_reference_for_key(r["ref_key"])
            }
            if not missing_keys:
                return False
            anchored_any = False
            for rk in missing_keys:
                anchor = _AnchorScene(rk, raw_frame, n_features=self.n_features)
                if anchor.has_features:
                    anchor.is_visible = True
                    self._anchors[rk] = anchor
                    self._save_anchor_group_to_disk(rk)
                    anchored_any = True
            return anchored_any

    def remove_roi(self, roi_id, delete_orphan_ref=True):
        """Removes a single ROI by ID, cleaning up its disk ref if no other ROI uses it."""
        with self._lock:
            removed_keys = {r["ref_key"] for r in self._rois if r["id"] == roi_id}
            self._rois = [r for r in self._rois if r["id"] != roi_id]
            active_keys = {r["ref_key"] for r in self._rois}
            for rk in removed_keys:
                if rk not in active_keys:
                    self._anchors.pop(rk, None)
                    if delete_orphan_ref:
                        self._delete_key_files(rk)
                else:
                    self._save_anchor_group_to_disk(rk)

    def get_visible_rois_snapshot(self):
        with self._lock:
            res = []
            for r in self._rois:
                if r["is_visible"] and r["current_corners"] is not None:
                    res.append({
                        "id": r["id"],
                        "name": r["name"],
                        "label": r["label"],
                        "kind": r["kind"],
                        "poly": np.round(r["current_corners"].reshape(-1, 2)).astype(np.int32),
                    })
            return res

    def track(self, frame):
        """
        Tracks all ground-locked ROIs in `frame`.
        Returns list of visible ROI dicts:
          [{"id": str, "name": str, "label": str, "kind": str, "box": [(bx, by), (bw, bh)], "poly": np.ndarray(N, 2) int32}, ...]
        """
        with self._lock:
            if frame is None or not self._rois or not self._anchors:
                return []

            self._frame_idx += 1
            curr_gray, curr_scale, orig_w, orig_h = _prep_gray(frame, self.track_width)

            orb_cache = [None]
            sift_cache = [None]

            def get_orb():
                if orb_cache[0] is None:
                    orb_cache[0] = _detect_grid_orb(curr_gray, self.n_features)
                return orb_cache[0]

            def get_sift():
                if sift_cache[0] is None:
                    sift_cache[0] = _SIFT.detectAndCompute(curr_gray, None) if _SIFT is not None else ([], None)
                return sift_cache[0]

            # Round-robin SIFT search budget across hidden anchors so many views stay fast
            # without phase-lock skipping when multiple hidden views exist.
            hidden_keys = [k for k, a in self._anchors.items() if not a.is_visible]
            sift_search_key = hidden_keys[self._frame_idx % len(hidden_keys)] if hidden_keys else None

            anchor_transforms = {}
            for rk, anchor in self._anchors.items():
                allow_sift = (rk == sift_search_key) and (len(hidden_keys) > 1 or anchor.consecutive_lost % 3 == 0)
                _, H_full, _ = anchor.match_frame(
                    curr_gray, curr_scale, self._prev_gray, self.min_inliers,
                    get_orb, get_sift, allow_sift_search=allow_sift
                )
                anchor_transforms[rk] = H_full

            self._prev_gray = curr_gray
            visible_rois = []

            for r in self._rois:
                H_full = anchor_transforms.get(r["ref_key"])
                pts = None
                if H_full is not None:
                    if r["kind"] == "tripwire":
                        pts = _project_polyline_and_check_view(
                            r["ref_corners"], r["ref_len"], H_full, orig_w, orig_h
                        )
                    else:
                        pts = _project_polygon_and_check_view(
                            r["ref_corners"], r["ref_poly_area"], r["ref_poly_sign"], H_full, orig_w, orig_h
                        )

                if pts is None:
                    r["is_visible"] = False
                    continue

                smoothed_pts = _adaptive_smooth(pts, r["current_corners"], r["is_visible"], self.smooth_alpha)
                r["current_corners"] = smoothed_pts.reshape(-1, 1, 2)
                r["is_visible"] = True

                bx, by, bw, bh = _pts_to_box(smoothed_pts, orig_w, orig_h)
                visible_rois.append({
                    "id": r["id"],
                    "name": r["name"],
                    "label": r["label"],
                    "kind": r["kind"],
                    "box": [(bx, by), (bw, bh)],
                    "poly": np.round(smoothed_pts).astype(np.int32),
                })

            return visible_rois
