"""Оценка движения по соседнему кадру той же камеры (без коррекции геометрии)."""
import cv2
import numpy as np


def estimate_motion(previous, current, points, elapsed_seconds):
    if previous is None or elapsed_seconds <= 0 or elapsed_seconds > 0.25:
        return None
    gray = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
    old = cv2.cvtColor(previous, cv2.COLOR_BGR2GRAY)
    current_points = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
    back, ok, _ = cv2.calcOpticalFlowPyrLK(gray, old, current_points, None)
    if back is None or ok is None:
        return None
    forward, ok2, _ = cv2.calcOpticalFlowPyrLK(old, gray, back, None)
    if forward is None or ok2 is None:
        return None
    fb = np.linalg.norm((forward-current_points).reshape(-1, 2), axis=1)
    valid = (ok.ravel() == 1) & (ok2.ravel() == 1) & (fb <= 1.5)
    valid &= np.isfinite(back.reshape(-1, 2)).all(axis=1)
    if valid.sum() < 15:
        return None
    speed = np.linalg.norm((current_points-back).reshape(-1, 2), axis=1)[valid] / elapsed_seconds
    return dict(valid_points=int(valid.sum()), median_px_s=float(np.median(speed)),
                p90_px_s=float(np.percentile(speed, 90)), interval_seconds=elapsed_seconds)
