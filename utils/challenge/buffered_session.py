"""Общий буферный сценарий заданий для диагностики и контроля доступа."""

import math
import time

from utils.challenge.buffered_challenge import BUFFERED_COMMANDS, capture_frames, analyze_frames
from utils.challenge.challenge_display import show_turn, show_processing, show_result
from utils.device.display import DisplayState
from utils.face.face_observations import ObservationRejected


class ChallengeDisplayError(RuntimeError):
    """Без успешно показанной инструкции проверка недействительна."""


def display_call(function, *args):
    try:
        return function(*args)
    except Exception as error:
        raise ChallengeDisplayError(str(error)) from error


def read_prompt(flow, display, seconds, check, publish, *, clock=time.monotonic, wait=time.sleep):
    """Показывает 3 → 2 → 1; кадры ознакомления не входят в запись."""
    check()
    command = BUFFERED_COMMANDS[flow.command]
    shown = math.ceil(seconds)
    if seconds > 0:
        display_call(display.show_state, DisplayState.CHALLENGE,
                     command + f'\nСтарт через {shown} с')
    started = clock()
    while True:
        check()
        remaining = max(0, started + seconds - clock())
        if remaining <= 0:
            break
        whole_seconds = math.ceil(remaining)
        if whole_seconds != shown:
            display_call(display.show_state, DisplayState.CHALLENGE,
                         command + f'\nСтарт через {whole_seconds} с')
            shown = whole_seconds
        publish('instruction', round(remaining, 1))
        wait(min(.2, remaining))
    flow.tasks[-1]['reading_seconds'] = clock() - started


def run_buffered_task(flow, manager, display, check, publish, *, initial_box=None,
                      min_overlap=.25, clock=time.monotonic, wait=time.sleep,
                      analyze_all=False, record_trace=False, annotations=None,
                      on_analysis_finished=None):
    """Отсчёт, запись, анализ и результат; внешний check сохраняет защиту сессии.

    Действие оценивается по времени записанных кадров. Вычисление имеет свой
    таймаут, а внешний check продолжает проверять отмену и живой трек.
    Callback сохранения видео используется только диагностикой, в том числе
    при прерванном анализе. Изображения этот модуль на диск не пишет.
    """
    settings = flow.settings
    read_prompt(flow, display, settings.get('reading_seconds', 3.0), check, publish,
                clock=clock, wait=wait)
    flow.tasks[-1]['prompt_started_s'] = flow.task_time(clock())
    command = flow.command
    display_call(show_turn, display, command, 25)
    check()
    flow.acknowledge_prompt(clock())
    started = flow.stage_started
    duration = settings['capture_seconds']
    action_deadline = started + settings['action_timeout']

    def check_capture():
        check()
        if clock() >= action_deadline:
            raise ObservationRejected('action_timeout')

    def progress_callback(stage, draw, deadline):
        shown = 25

        def update(fraction):
            nonlocal shown
            step = min(100, max(25, int(fraction * 4) * 25))
            if step > shown:
                display_call(draw, step)
                shown = step
            publish(stage, round(max(0, deadline - clock()), 1),
                    min(100, round(fraction * 100)))
        return update

    flow.last_timestamp = None
    publish('recording', duration, 0)
    frames = capture_frames(
        manager, started, duration, check_capture, clock=clock,
        max_frames=240, max_bytes=192 * 1024 * 1024,
        on_progress=progress_callback('recording',
            lambda step: show_turn(display, command, step), started + duration),
    )
    check()
    display_call(show_processing, display, 25)
    processing_timeout = settings.get('processing_timeout', 15.0)
    processing_deadline = clock() + processing_timeout

    def check_processing():
        check()
        if clock() >= processing_deadline:
            raise ObservationRejected('processing_timeout')

    publish('processing', processing_timeout, 0)
    try:
        analyze_frames(
            flow, frames, initial_box, check_processing, min_overlap=min_overlap,
            clock=clock, analyze_all=analyze_all, record_trace=record_trace,
            annotations=annotations,
            on_progress=progress_callback('processing',
                lambda step: show_processing(display, step), processing_deadline),
        )
    finally:
        if on_analysis_finished is not None:
            on_analysis_finished(frames, started)
    check()
    display_call(show_result, display, flow.tasks[-1]['result'] == 'PASS')
    if flow.tasks[-1]['result'] == 'PASS':
        publish('task_passed')
        until = clock() + .5
        while clock() < until:
            check()
            wait(min(.1, until - clock()))
        check()
    return frames[-1].sequence
