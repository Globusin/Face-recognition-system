"""Видео эксперимента из готового буфера; модели повторно не вызываются."""
import os
import tempfile

import cv2


def _number(value):
    return 'n/a' if value is None else f'{value:.3f}'


def annotated_frame(frame, points, entry, started, *, landmark_backend='dlib'):
    # Отдельная нижняя панель: цифры не закрывают лицо.
    image = cv2.copyMakeBorder(frame.image, 0, 98 + frame.image.shape[0] % 2,
                               0, frame.image.shape[1] % 2, cv2.BORDER_CONSTANT,
                               value=(20, 20, 20))
    for x, y in points or ():
        if 0 <= x < frame.image.shape[1] and 0 <= y < frame.image.shape[0]:
            cv2.circle(image, (x, y), 1 if landmark_backend == 'mediapipe' else 2,
                       (0, 255, 0), -1, cv2.LINE_AA)
    expected = 478 if landmark_backend == 'mediapipe' else 68
    lines = [f't={frame.timestamp-started:.3f}s seq={frame.sequence} {landmark_backend} {len(points or ())}/{expected}']
    if entry is None:
        lines.append('Not analyzed')
    else:
        lines.append(f'EAR L={_number(entry.get("left_ear"))}  R={_number(entry.get("right_ear"))}')
        lines.append(f'yaw_ratio={_number(entry.get("yaw_ratio"))}  delta={_number(entry.get("yaw_delta"))}')
        mesh = entry.get('mesh_pose') or {}
        pose = entry.get('head_pose') or {}
        if mesh.get('yaw_deg') is not None:
            pose = mesh
        if pose.get('status') == 'estimated':
            lines.append(f'{"MP" if pose is mesh else "PnP"} deg Y={_number(pose["yaw_deg"])} P={_number(pose["pitch_deg"])} R={_number(pose["roll_deg"])}')
        else:
            lines.append('PnP: not measurable')
        lines.append(str(entry.get('error') or entry.get('observation_status') or 'Incomplete'))
    for i, line in enumerate(lines):
        cv2.putText(image, line, (5, frame.image.shape[0]+16+18*i),
                    cv2.FONT_HERSHEY_SIMPLEX, .43, (240,240,240), 1, cv2.LINE_AA)
    return image


def save_diagnostic_video(path, frames, annotations, trace, started, *, landmark_backend='dlib'):
    """MJPEG AVI, исходный порядок кадров, средняя частота записи; точное t в кадре."""
    path.parent.mkdir(parents=True, exist_ok=True)
    by_sequence = {entry['sequence']: entry for entry in trace}
    fps = (len(frames)-1)/(frames[-1].timestamp-frames[0].timestamp)
    # Временный файл имеет права 0600; окончательное имя появляется лишь после release.
    fd, temporary = tempfile.mkstemp(prefix='.challenge-', suffix='.avi', dir=path.parent)
    os.close(fd)
    writer = None
    try:
        for frame in frames:
            image = annotated_frame(frame, annotations.get(frame.sequence),
                                    by_sequence.get(frame.sequence), started, landmark_backend=landmark_backend)
            if writer is None:
                writer = cv2.VideoWriter(temporary, cv2.VideoWriter_fourcc(*'MJPG'),
                                         fps, (image.shape[1], image.shape[0]))
                if not writer.isOpened():
                    raise OSError('OpenCV не открыл MJPEG VideoWriter')
            writer.write(image)
        writer.release()
        writer = None
        if os.stat(temporary).st_size == 0:
            raise OSError('Пустой видеофайл')
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        return dict(status='saved', filename=path.name, frames=len(frames),
                    annotated_frames=sum(bool(points) for points in annotations.values()),
                    landmark_backend=landmark_backend, fps=fps, format='MJPEG AVI', timing='constant_fps_with_capture_timestamps')
    finally:
        if writer is not None:
            writer.release()
        if os.path.exists(temporary):
            os.unlink(temporary)
