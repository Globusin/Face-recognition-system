"""Интерактивные задания как проверка сессии аутентификации

Результат относится только к текущей сессии: кадры берутся из того же источника
наблюдений, что и распознавание, а команда выбирается заново при каждой попытке
"""

import time

from utils.access.authentication import CheckResult, CheckStatus
from utils.capture.camera_manager import CameraUnavailableError
from utils.challenge.challenge_response import (
    COMMANDS, ChallengeFlow, challenge_settings, observe_face,
)
from utils.common.logger import log_error, log_warning, log_info
from utils.challenge.buffered_challenge import BUFFERED_COMMANDS
from utils.challenge.buffered_session import ChallengeDisplayError, display_call, run_buffered_task
from utils.challenge.challenge_display import show_result
from utils.challenge.mediapipe_landmarks import scoped_video
from utils.device.display import DisplayState, NullDisplay
from utils.face.face_observations import ObservationRejected
from utils.face.recognition import get_embeddings_from_frame, match_embedding

PROMPT_BASELINE = 'Смотрите\nпрямо\nГлаза открыты'
PROMPT_RETURN = 'Вернитесь\nв исходное\nположение'


class UnavailableChallengeCheck:
    """Обязательная проверка при ошибке конфигурации

    Не отключает задание молча: каждый допуск запрещается, пока конфигурация
    не исправлена
    """

    def __init__(self, reason):
        self.reason = reason

    def should_run(self, session):
        return True

    def __call__(self, session):
        return CheckResult(CheckStatus.NOT_AVAILABLE, self.reason)


def build_challenge_check(config, display, policy, on_progress=None, *, embedding_worker=None):
    """Создаёт адаптер заданий или None, если политика явно отключена

    Ошибка конфигурации при непустой политике не считается отключением:
    возвращается недоступная проверка, чтобы доступ оставался запрещён
    """
    if policy.challenge_mode == 'disabled':
        return None

    section = config.get('challenge_response', {}) or {}
    try:
        settings = challenge_settings(section)
        if settings['landmark_backend'] == 'mediapipe':
            from utils.challenge.mediapipe_landmarks import preload
            preload()
    except (ValueError, RuntimeError) as error:
        log_error(f'Задания: ошибка конфигурации, проверка недоступна: {error}')
        return UnavailableChallengeCheck(f'challenge_config_error: {error}')

    settings['count'] = policy.challenge_count
    settings['identity_timeout'] = config.get('authentication', {}).get('identity_timeout_seconds', 10.0)
    return ChallengeCheck(settings, policy, display, on_progress=on_progress,
                          embedding_worker=embedding_worker)


class ChallengeCheck:
    """Проверка заданиями для одной сессии аутентификации

    Кадры берутся из источника наблюдений распознавания: они принадлежат треку,
    по которому принято решение, поэтому кадры до команды не засчитываются,
    а потеря лица отменяет попытку. После выполнения задания один новый
    эмбеддинг подтверждает, что перед камерой тот же пользователь. Повторно
    результат той же сессии не используется
    """

    def __init__(self, settings, policy, display, on_progress=None,
                 clock=time.monotonic, *, embedding_worker=None, wait=None):
        self.settings = settings
        self.policy = policy
        self.display = display
        self.clock = clock
        self.wait = wait if wait is not None else time.sleep
        self.source = None
        self.on_progress = on_progress
        self._used_sessions = set()
        self.embedding_worker = embedding_worker

    def bind(self, source):
        """Привязывает источник наблюдений текущей попытки"""
        if self.source is not None:
            raise RuntimeError('Источник наблюдений уже привязан')
        self.source = source

    def release(self):
        self.source = None

    def should_run(self, session):
        """Нужно ли задание по политике и данным проверки объёма"""
        return self.policy.challenge_required(session)

    def __call__(self, session):
        if self.source is None:
            return CheckResult(CheckStatus.NOT_AVAILABLE, 'source_missing')
        if session.session_id in self._used_sessions:
            return CheckResult(CheckStatus.FAIL, 'challenge_reused')
        self._used_sessions.add(session.session_id)
        if self._prior_failure(session):
            # Задание не может компенсировать уже обнаруженный провал
            return CheckResult(CheckStatus.FAIL, 'prior_check_failed')
        if self.display is None or isinstance(self.display, NullDisplay):
            return CheckResult(CheckStatus.NOT_AVAILABLE, 'display_unavailable')
        # Непрерывность личности обеспечивает трек источника наблюдений;
        # embeddings на каждом кадре задания слишком дороги для Raspberry Pi
        flow = ChallengeFlow(self.settings, now=self.clock(), verify_identity=False)
        return self._run(session, flow)

    def _prior_failure(self, session):
        return any(
            result.status == CheckStatus.FAIL
            for name, result in session.checks.items() if name != 'challenge'
        )

    @scoped_video
    def _run(self, session, flow):
        last_stage = None
        last_observation = None
        self._publish_progress(session, flow)
        published_stage = flow.stage
        try:
            while not flow.finished:
                now = self.clock()
                if now >= session.deadline:
                    flow.fail('timeout', now)
                    break
                flow.check_timeout(now)
                if flow.finished:
                    break

                try:
                    baseline = flow.stage == 'baseline'
                    limit = self.settings['baseline_timeout' if baseline else 'action_timeout']
                    stage_deadline = flow.stage_started + limit
                    observation = self.source.next(min(session.deadline, stage_deadline))
                except ObservationRejected as error:
                    reason = str(error)
                    if reason == 'timeout' and stage_deadline < session.deadline:
                        reason = 'baseline_timeout' if baseline else 'action_timeout'
                    flow.fail(reason, self.clock())
                    break
                except CameraUnavailableError:
                    flow.fail('camera_unavailable', self.clock())
                    break
                if observation is None:
                    flow.fail('face_lost', self.clock())
                    break
                if observation.track_id != session.tracked_face_id:
                    flow.fail('track_changed', self.clock())
                    break

                kwargs = ({'landmark_backend': self.settings['landmark_backend']}
                          if self.settings.get('landmark_backend', 'dlib') != 'dlib' else {})
                if flow.angular:
                    kwargs['include_solvepnp'] = False
                face = observe_face(
                    observation.primary.image,
                    observation.primary.timestamp_ns / 1e9,
                    face_box=observation.face_box,
                    verify_identity=False, **kwargs,
                )
                if flow.stage != last_stage:
                    self._show_stage(flow)
                    last_stage = flow.stage

                flow.feed(face, self.clock())
                last_observation = observation
                if flow.stage != published_stage:
                    self._publish_progress(session, flow)
                    published_stage = flow.stage
                if flow.stage == 'prompt':
                    if self.settings['processing_mode'] == 'buffered':
                        self._run_buffered_task(session, flow, observation)
                        last_stage = None
                    else:
                        if flow.tasks:
                            flow.tasks[-1]['prompt_started_s'] = flow.task_time(self.clock())
                        self._show_command(flow.command)
                        flow.acknowledge_prompt(self.clock())
                        last_stage = 'action'
                        self._publish_progress(session, flow)
                    published_stage = flow.stage
        except ObservationRejected as error:
            flow.fail(str(error), self.clock())
        except CameraUnavailableError:
            flow.fail('camera_unavailable', self.clock())
        except ChallengeDisplayError:
            flow.fail('display_error', self.clock())
        except Exception as error:
            flow.fail('processing_error', self.clock())
            log_warning(f'Задания: ошибка выполнения: {type(error).__name__}: {error}')

        self._publish_progress(session, flow)
        if flow.stage != 'passed':
            if self.settings['processing_mode'] == 'buffered':
                try:
                    display_call(show_result, self.display, False)
                except ChallengeDisplayError:
                    return CheckResult(CheckStatus.FAIL, 'display_error')
            return CheckResult(CheckStatus.FAIL, flow.reason or 'challenge_failed')
        if last_observation is None:
            return CheckResult(CheckStatus.FAIL, 'identity_not_measured')
        deadline = min(session.deadline, self.clock() + self.settings.get('identity_timeout', 10.0))
        if self.settings['processing_mode'] == 'buffered':
            try:
                last_observation = self.source.next(deadline, not_before=self.clock())
                if last_observation is None:
                    return CheckResult(CheckStatus.FAIL, 'face_lost')
                if last_observation.track_id != session.tracked_face_id:
                    return CheckResult(CheckStatus.FAIL, 'track_changed')
            except ObservationRejected as error:
                return CheckResult(CheckStatus.FAIL, str(error))
            except CameraUnavailableError:
                return CheckResult(CheckStatus.FAIL, 'camera_unavailable')
        failure = self._identity_failure(last_observation, session, deadline)
        if self.clock() >= deadline:
            return CheckResult(CheckStatus.FAIL, 'identity_timeout')
        if failure is not None:
            return CheckResult(CheckStatus.FAIL, failure)
        return CheckResult(CheckStatus.PASS, 'challenge_passed')

    def _run_buffered_task(self, session, flow, observation):
        def check():
            if self.clock() >= session.deadline:
                raise ObservationRejected('session_timeout')
            self.source.check_cancelled(session.deadline)

        run_buffered_task(
            flow, self.source.manager, self.display, check,
            lambda stage, remaining=None, progress=None: self._publish_progress(
                session, flow, stage, remaining, progress),
            initial_box=observation.face_box, min_overlap=self.source.min_overlap,
            clock=self.clock, wait=self.wait,
        )
        task = flow.tasks[-1]
        log_info(f"Задание: записано {task['captured_frames']}, "
                 f"проанализировано {task['analyzed_frames']} кадров; "
                 f"обработка {task['processing_seconds']:.2f} с, "
                 f"результат {task['result']}")
        self._publish_progress(session, flow)

    def _publish_progress(self, session, flow, stage=None, remaining=None, progress=None):
        """Отдаёт панели текущую стадию задания, не мешая автомату"""
        if self.on_progress is None:
            return
        snapshot = flow.snapshot(self.clock())
        self.on_progress(session.session_id, {
            'stage': stage or snapshot['stage'],
            'command': (flow.tasks[-1]['command'] if stage is not None and flow.tasks
                        else snapshot['command']),
            'completed': snapshot['completed'],
            'total': snapshot['total'],
            'remaining_seconds': remaining if stage is not None else snapshot['remaining_seconds'],
            'stage_progress': progress,
            'result': None if stage is not None else snapshot['result'],
        })

    def _identity_failure(self, observation, session, deadline):
        """Один эмбеддинг после задания должен принадлежать тому же пользователю"""
        try:
            if self.embedding_worker is None:
                embeddings = get_embeddings_from_frame(
                    observation.primary.image, observation.face_box,
                )
            else:
                embeddings = self.embedding_worker.compute(
                    observation.primary.image, observation.face_box,
                    lambda: self.source.check_cancelled(deadline),
                )
            if not embeddings:
                return 'identity_not_measured'
            user_id, distance = match_embedding(embeddings[0])
        except Exception as error:
            log_warning(f'Задания: не удалось подтвердить личность: {error}')
            return 'identity_not_measured'

        session.diagnostics['challenge_identity'] = dict(
            user_id=user_id, distance=distance,
        )
        if user_id is None:
            return 'identity_not_measured'
        if user_id != session.user_id:
            # Подмена человека между распознаванием и заданием
            return 'identity_changed'
        return None

    def _show_stage(self, flow):
        if flow.stage == 'baseline':
            self._show_state(PROMPT_BASELINE)
        elif flow.stage == 'return':
            self._show_state(PROMPT_RETURN)

    def _show_command(self, command):
        commands = BUFFERED_COMMANDS if self.settings['processing_mode'] == 'buffered' else COMMANDS
        self._show_state(commands[command])

    def _show_state(self, detail):
        try:
            self.display.show_state(DisplayState.CHALLENGE, detail)
        except Exception as error:
            raise ChallengeDisplayError(str(error)) from error
