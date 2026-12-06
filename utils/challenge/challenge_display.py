"""Кадры прогресса диагностического стенда, без задержек анимации."""
from utils.device.display import DisplayState


def show_turn(display, command, percent):
    prefix = {'TURN_LEFT': 'turn_left', 'TURN_RIGHT': 'turn_right'}.get(command)
    if prefix is None:
        display.show_state(DisplayState.CHALLENGE, 'Моргните\nдвумя глазами')
        return
    direction = 'влево' if command == 'TURN_LEFT' else 'вправо'
    display.show_challenge_image(f'{prefix}_{percent:03d}.png',
                                 f'Выполняйте: поворот\n{direction}\nи обратно')


def show_processing(display, percent):
    display.show_challenge_image(f'processing_{percent:03d}.png',
                                 'Обработка...\nСмотрите прямо')


def show_result(display, passed):
    display.show_challenge_image('challenge_success.png' if passed else 'challenge_failed.png',
                                 'Задание\nвыполнено' if passed else 'Задание\nне выполнено')
