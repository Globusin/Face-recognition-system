"""Измерение ложного объёма плоской доски и разброса глубины"""

import numpy as np


def measure_planarity(points):
    points = np.asarray(points, dtype=np.float64)
    if points.shape != (49, 3) or not np.isfinite(points).all():
        raise ValueError('Нужно 49 корректных 3D-точек доски')

    centered = points - points.mean(axis=0)
    _, singular_values, directions = np.linalg.svd(centered, full_matrices=False)
    if singular_values[1] < 1e-8:
        raise ValueError('Точки не позволяют определить плоскость')

    # Последний вектор SVD — нормаль плоскости с наименьшей ошибкой
    distances = np.abs(centered @ directions[-1])
    return dict(plane_mean_mm=float(distances.mean()),
                plane_rms_mm=float(np.sqrt(np.mean(distances ** 2))),
                plane_p95_mm=float(np.percentile(distances, 95)),
                plane_max_mm=float(distances.max()))


def measure_depth_stability(point_series):
    points = np.asarray(point_series, dtype=np.float64)
    if points.ndim != 3 or points.shape[1:] != (49, 3) or len(points) < 3 or not np.isfinite(points).all():
        raise ValueError('Для оценки стабильности нужны минимум три набора 3D-точек')

    # Сравниваем глубину одних и тех же углов без вычитания движения доски
    depths = points[:, :, 2]
    point_std = depths.std(axis=0, ddof=1)
    center_depths = depths.mean(axis=1)
    return dict(frames=len(points), mean_depth_mm=float(depths.mean()),
                point_depth_std_mean_mm=float(point_std.mean()),
                point_depth_std_max_mm=float(point_std.max()),
                center_depth_std_mm=float(center_depths.std(ddof=1)),
                center_depth_range_mm=float(np.ptp(center_depths)))


def measure_vertical_errors(primary, secondary):
    """Диагностика, не коррекция: знак = y основной минус y дополнительной."""
    primary, secondary = (np.asarray(p, dtype=np.float64) for p in (primary, secondary))
    if any(p.shape != (49, 2) or not np.isfinite(p).all() for p in (primary, secondary)):
        raise ValueError('Нужно 49 ректифицированных соответствий')
    signed = primary[:, 1] - secondary[:, 1]
    absolute = np.abs(signed)
    bias = float(np.median(signed))
    residual = signed - bias
    return dict(vertical_mean_px=float(absolute.mean()),
                vertical_max_px=float(absolute.max()),
                vertical_signed_mean_px=float(signed.mean()),
                vertical_signed_median_px=bias,
                vertical_rms_px=float(np.sqrt(np.mean(signed ** 2))),
                vertical_residual_rms_px=float(np.sqrt(np.mean(residual ** 2))),
                vertical_residual_max_px=float(np.max(np.abs(residual))),
                vertical_errors_px=absolute.tolist(),
                signed_vertical_errors_px=signed.tolist(),
                vertical_residuals_px=residual.tolist(),
                rectified_points={'primary': primary.tolist(), 'secondary': secondary.tolist()})


def summarize_vertical_series(frames):
    """Агрегирование исходных ошибок; повторные кадры не независимые позиции."""
    signed = np.asarray([frame['signed_vertical_errors_px'] for frame in frames], dtype=np.float64)
    if signed.ndim != 2 or signed.shape[1] != 49 or len(signed) < 3 or not np.isfinite(signed).all():
        raise ValueError('Нужно не менее трёх наборов ошибок 49 углов')
    offsets = np.median(signed, axis=1)
    residual = signed - offsets[:, None]
    return dict(vertical_mean_px=float(np.mean(np.abs(signed))),
                vertical_max_px=float(np.max(np.abs(signed))),
                vertical_signed_mean_px=float(np.mean(signed)),
                vertical_signed_median_px=float(np.median(signed)),
                vertical_bias_std_px=float(np.std(offsets, ddof=1)),
                vertical_residual_rms_px=float(np.sqrt(np.mean(residual ** 2))),
                vertical_corner_signed_mean_px=np.mean(signed, axis=0).tolist(),
                vertical_corner_std_px=np.std(signed, axis=0, ddof=1).tolist())


# Минимальный отрыв лучшего порядка от второго по RMS в исходных пикселях.
CORNER_ORDER_MARGIN_PX = 1.0


def align_board_corner_order(corners, reference):
    """Согласует нумерацию с исходной сеткой, не изменяя координат углов.

    Перебираются только четыре циклических поворота 7x7. Отражения,
    перенос, масштаб и подгонка гомографии не допускаются.
    """
    current, reference = (np.asarray(p, dtype=np.float64) for p in (corners, reference))
    if any(p.shape not in ((49, 1, 2), (49, 2)) or not np.isfinite(p).all()
           for p in (current, reference)):
        raise ValueError('Нужно 49 корректных углов для согласования порядка')
    shape = current.shape
    grid = current.reshape(7, 7, 2)
    reference = reference.reshape(49, 2)
    candidates = []
    for rotation in range(4):
        ordered = np.ascontiguousarray(np.rot90(grid, rotation).reshape(49, 2))
        shifts = np.linalg.norm(ordered - reference, axis=1)
        candidates.append((float(np.sqrt(np.mean(shifts ** 2))), rotation, ordered, shifts))
    candidates.sort(key=lambda candidate: candidate[0])
    rms, rotation, ordered, shifts = candidates[0]
    margin = candidates[1][0] - rms
    diagnostics = dict(
        rotation_degrees=rotation * 90,
        rms_shift_px=rms,
        mean_shift_px=float(shifts.mean()),
        max_shift_px=float(shifts.max()),
        worst_corner_number=int(np.argmax(shifts)) + 1,
        shifts_px=shifts.tolist(),
        candidate_rms_px={str(c[1] * 90): c[0] for c in candidates},
        order_margin_px=margin,
        minimum_order_margin_px=CORNER_ORDER_MARGIN_PX,
        ambiguous=margin <= CORNER_ORDER_MARGIN_PX,
    )
    return ordered.reshape(shape), diagnostics
