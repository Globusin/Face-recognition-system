"""Контролируемая запись движений лица с двух камер."""
import argparse
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils.common.config_loader import load_config
from utils.stereo.motion_experiment import CameraManager, create_experiment, capture_trial

# Код, инструкция, длительность активной фазы после сигнала (с).
CONDITIONS = {
    'static': ('Смотрите прямо, не двигайтесь', 2.0),
    'slow_turn_left': ('Поворот влево на 20° за 2 с', 2.0),
    'slow_turn_right': ('Поворот вправо на 20° за 2 с', 2.0),
    'fast_turn_left': ('Поворот влево на 20° за 0,5 с', 0.5),
    'fast_turn_right': ('Поворот вправо на 20° за 0,5 с', 0.5),
    'approach': ('Приблизьтесь с 60 до 50 см за 2 с', 2.0),
    'retreat': ('Отдалитесь с 60 до 70 см за 2 с', 2.0),
    'pitch_up': ('Наклон головы вверх на 15° за 2 с', 2.0),
    'pitch_down': ('Наклон головы вниз на 15° за 2 с', 2.0),
}
GROUPS = (
    ('static',), ('slow_turn_left', 'slow_turn_right'),
    ('fast_turn_left', 'fast_turn_right'), ('approach',),
    ('retreat',), ('pitch_up', 'pitch_down'),
)


def make_schedule(repeats, seed, condition=None):
    if repeats < 1:
        raise ValueError('Нужно хотя бы одно испытание на сценарий')
    if condition is not None:
        return [condition] * repeats
    schedule = [group[i % len(group)] for group in GROUPS for i in range(repeats)]
    random.Random(seed).shuffle(schedule)
    return schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--condition', choices=CONDITIONS)
    parser.add_argument('--repeats', type=int, default=5,
                        help='Число попыток на группу движений (по умолчанию 5)')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--memory-mib', type=int, default=512)
    parser.add_argument('--distance-cm', type=float, default=60)
    parser.add_argument('--notes', default='')
    parser.add_argument('--tft', action='store_true')
    args = parser.parse_args()
    if args.distance_cm != 60:
        parser.error('Для данного протокола исходная дистанция фиксирована: 60 см')
    if args.repeats < 1 or args.memory_mib < 1:
        parser.error('Число попыток и лимит RAM должны быть положительными')
    os.umask(0o077)
    config = load_config()
    manager = CameraManager(config, dual_mode=True)
    display = None
    schedule = make_schedule(args.repeats, args.seed, args.condition)
    try:
        manager.start(require_secondary=True)
        time.sleep(1)
        if args.tft:
            from utils.device.display import initialize_display
            display = initialize_display(config)
        protocol = dict(vars(args), schedule=schedule, conditions=CONDITIONS,
                        baseline_seconds=0.5, duration_seconds=3.0)
        folder = create_experiment(args.name, config, manager, protocol)
        for i, condition in enumerate(schedule, 1):
            instruction, active = CONDITIONS[condition]
            print(f'\n{i}/{len(schedule)}: {instruction}. Затем удерживайте положение.')
            if display:
                display.show_text('Подготовка', f'{i}/{len(schedule)}')
            input('Вернитесь в исходное положение. Enter — начать: ')
            for seconds in (3, 2, 1):
                print(seconds, flush=True)
                if display:
                    display.show_text(str(seconds))
                time.sleep(1)
            if display:
                display.show_text('Запись', 'Ждите сигнала')
            def cue():
                print('\aДВИЖЕНИЕ!', flush=True)
                if display:
                    display.show_text('Действие')
            last_bucket = -1

            def saving(saved, total):
                nonlocal last_bucket
                percent = saved * 100 // total if total else 0
                bucket = percent // 10
                if bucket == last_bucket:
                    return
                last_bucket = bucket
                if saved == 0:
                    print('Захват завершён. Можно двигаться. Сохранение кадров...', flush=True)
                else:
                    print(f'Сохранение: {saved}/{total} ({percent}%)', flush=True)
                if display:
                    # Ограничиваем число обновлений TFT примерно десятью на запись.
                    title = 'Сохранение' if saved == 0 else f'{percent}%'
                    display.show_text(title, 'Можно двигаться')

            try:
                info = capture_trial(manager, folder / f'{i:04d}', condition, i,
                                     duration=3.0, memory_mib=args.memory_mib, cue=cue,
                                     on_save_progress=saving)
            except Exception:
                if display:
                    try:
                        display.show_text('Ошибка', 'Сохранение')
                        time.sleep(1.5)
                    except Exception:
                        pass
                raise
            print(f"Запись: {info['status']}; {info['camera_stats']}")
            if display:
                display.show_text('Сохранено' if info['status']=='complete' else 'Ошибка')
                # Последняя попытка не должна мгновенно исчезать при clear().
                time.sleep(1.5)
        print(f'Данные сохранены: {folder}')
    finally:
        try:
            if display:
                display.clear()
        finally:
            manager.stop()


if __name__ == '__main__':
    main()
