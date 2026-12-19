#!/usr/bin/env python3
"""Ручная проверка MG90S. Движение возможно только с --actuate."""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.access.lock_controller import initialize_lock_controller
from utils.common.config_loader import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actuate', action='store_true', help='Разрешить реальное движение')
    args = parser.parse_args()
    config = load_config()
    controller = initialize_lock_controller(config)
    try:
        if not args.actuate:
            print(f'Режим: {controller.mode}. GPIO не открывался, движения не было.')
            return 0
        if controller.mode != 'servo':
            parser.error('Для движения требуется lock.mode: servo в config.yaml')
        print('Ручной тест: закрытие → открытие → закрытие. Датчика положения нет.')
        success = False
        locked = False
        try:
            if not controller.lock():
                return 1
            if not controller.unlock():
                return 1
            time.sleep(2)
            success = True
        finally:
            # Включая исключение, Ctrl+C и частичное выполнение unlock().
            locked = controller.lock()
            if not locked:
                print('ОШИБКА: команда закрытия не выполнена; проверьте механизм.', file=sys.stderr)
        return 0 if success and locked else 1
    finally:
        controller.close()


if __name__ == '__main__':
    raise SystemExit(main())
