"""Запись одной последовательности двух камер, без запуска аутентификации."""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils.common.config_loader import load_config
from utils.stereo.motion_experiment import CameraManager, create_experiment, capture_trial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--condition', default='static')
    parser.add_argument('--duration', type=float, default=3.0)
    parser.add_argument('--memory-mib', type=int, default=512)
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config()
    manager = CameraManager(config, dual_mode=True)
    try:
        manager.start(require_secondary=True)
        time.sleep(1)
        folder = create_experiment(args.name, config, manager, vars(args))
        input('Приготовьтесь. Enter — начать запись: ')
        info = capture_trial(manager, folder / '0001', args.condition, 1,
                             duration=args.duration, memory_mib=args.memory_mib,
                             cue=lambda: print('\\aДвижение!', flush=True))
        print(info)
    finally:
        manager.stop()


if __name__ == '__main__':
    main()
