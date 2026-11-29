"""Парное офлайн-сравнение dlib и SFace без записи биометрии в БД."""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.face import recognition as rec


def rates(samples, threshold):
    genuine = [distance for same, distance in samples if same]
    impostor = [distance for same, distance in samples if not same]
    return {
        'fmr': sum(d < threshold for d in impostor) / len(impostor) if impostor else None,
        'fnmr': sum(d >= threshold for d in genuine) / len(genuine) if genuine else None,
        'genuine_pairs': len(genuine), 'impostor_pairs': len(impostor),
    }


def estimate_eer(samples):
    if not any(same for same, _ in samples) or not any(not same for same, _ in samples):
        return None
    thresholds = np.linspace(0, 2.00001, 2001)
    best = min(((float(t), rates(samples, t)) for t in thresholds),
               key=lambda item: abs(item[1]['fmr']-item[1]['fnmr']))
    return {'threshold': best[0], 'eer_approx': (best[1]['fmr']+best[1]['fnmr'])/2,
            'fmr': best[1]['fmr'], 'fnmr': best[1]['fnmr']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path, help='JSONL: left, right, same (bool)')
    parser.add_argument('--threads', type=int, default=1)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('threads должен быть положительным')
    cv2.setNumThreads(args.threads)
    rows = [json.loads(line) for line in args.manifest.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not rows or any(type(row['same']) is not bool for row in rows):
        parser.error('Нужны размеченные genuine и impostor пары')
    images = list(dict.fromkeys(row[key] for row in rows for key in ('left','right')))
    original = rec.config
    vectors = {name: {} for name in ('dlib','sface')}
    times = {name: [] for name in vectors}
    thresholds = {}
    try:
        # Парные измерения на одной выборке, чередуем порядок моделей.
        for index, image in enumerate(images):
            frame = cv2.imread(str(args.manifest.parent / image))
            if frame is None:
                raise ValueError(f'Не читается изображение: {image}')
            names = list(vectors)
            if index % 2:
                names.reverse()
            for name in names:
                rec.config = {**original, 'embedding_model': {
                    **original.get('embedding_model', {}), 'backend': name}}
                thresholds[name] = rec.similarity_threshold()
                rec.preload_embedding_model()
                if index == 0:
                    rec.get_embeddings_from_frame(frame)  # прогрев
                started = time.perf_counter()
                embeddings = rec.get_embeddings_from_frame(frame)
                times[name].append((time.perf_counter()-started)*1000)
                if embeddings is not None and len(embeddings) == 1:
                    vector = np.asarray(embeddings[0], dtype=float)
                    norm = np.linalg.norm(vector)
                    if vector.shape == (128,) and np.isfinite(vector).all() and norm > 0:
                        vectors[name][image] = vector/norm
    finally:
        rec.config = original

    common_rows = [r for r in rows if all(r[key] in cache
                   for cache in vectors.values() for key in ('left','right'))]
    result = {}
    for name, cache in vectors.items():
        valid = [r for r in rows if r['left'] in cache and r['right'] in cache]
        def samples(items):
            return [(r['same'], float(np.clip(1-np.dot(cache[r['left']],cache[r['right']]),0,2))) for r in items]
        own = samples(valid)
        threshold = thresholds[name]
        result[name] = {
            'images': len(images), 'failed_images': len(images)-len(cache),
            'failed_pairs': len(rows)-len(valid),
            'mean_ms': float(np.mean(times[name])),
            'p50_ms': float(np.median(times[name])),
            'p95_ms': float(np.percentile(times[name],95)),
            'threshold': threshold, 'own_pairs': rates(own,threshold),
            'common_pairs': rates(samples(common_rows),threshold),
            'common_pairs_eer': estimate_eer(samples(common_rows)),
        }
    print(json.dumps({'platform': platform.platform(),'opencv':cv2.__version__,
                      'opencv_threads':cv2.getNumThreads(),'results':result},
                     ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
