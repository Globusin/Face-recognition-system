<template>
    <section class="d-flex flex-column ga-4" style="max-width: 860px; width: 100%">
        <h2 class="text-h5">
            Проверка действий
        </h2>
        <p class="text-body-2 text-medium-emphasis">Эксперимент: замок не управляется, личность не устанавливается.</p>
        <v-alert
            type="warning"
            variant="tonal"
        >
            Подмена участника не контролируется · проверка действий без эмбеддингов
        </v-alert>
        <v-checkbox v-model="consent" hide-details :disabled="active || busy"
            label="Участник согласен на проверку лица" />
        <v-switch v-model="preparationMode" hide-details :disabled="active || busy"
            label="Настройка исходного положения · без таймаута подготовки" />
        <v-card variant="outlined" class="pa-3">
            <v-select v-model="options.command" :items="commands" label="Тип задания"
                :disabled="active || busy" />
            <v-slider v-model="options.reading_seconds" :min="0" :max="5" :step="1"
                label="Ознакомление, с" thumb-label="always" :disabled="active || busy" />
            <v-slider v-model="options.capture_seconds" :min="2" :max="8" :step="1"
                label="Выполнение, с" thumb-label="always" :disabled="active || busy" />
            <v-switch v-model="options.analyze_all_frames" label="Анализировать все записанные кадры"
                :disabled="active || busy" hide-details />
            <v-select v-model="options.landmark_backend" :items="landmarkModels" label="Модель ключевых точек"
                :disabled="active || busy" hide-details />
            <v-select v-if="options.landmark_backend === 'mediapipe'" v-model="options.turn_method" :items="turnMethods"
                label="Метод проверки поворота" :disabled="active || busy" hide-details />
            <v-checkbox v-model="options.record_video" :disabled="active || busy" hide-details
                label="Сохранить видео с ключевыми точками (с согласия участника)" />
            <p v-if="options.record_video" class="text-caption mb-3">Видео лица сохраняется локально на устройстве до ручного удаления. Для точек на каждом кадре включите анализ всех кадров.</p>
            <v-slider v-model="options.processing_timeout" :min="5" :max="30" :step="5"
                label="Лимит обработки, с" thumb-label="always" :disabled="active || busy" />
            <v-select v-model="options.count" :items="[1, 2, 3]" label="Количество заданий"
                :disabled="active || busy" hide-details />
        </v-card>
        <div class="d-flex flex-wrap ga-3">
            <v-btn prepend-icon="mdi-play" :disabled="active || !consent || busy" @click="start">Начать проверку</v-btn>
            <v-btn prepend-icon="mdi-stop" variant="outlined" :disabled="!active || busy" @click="cancel">Остановить</v-btn>
        </div>
        <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
        <v-alert v-if="result.display_available === false" type="warning" variant="tonal">TFT недоступен</v-alert>
        <div aria-live="polite" class="d-flex flex-column ga-3">
            <h3 class="text-h6">{{ instruction }}</h3>
            <div v-if="result.mesh_pose?.status === 'estimated' && result.mesh_pose.yaw_deg != null" class="d-flex flex-wrap ga-3">
                <span>MediaPipe Yaw: {{ result.mesh_pose.yaw_deg.toFixed(1) }}°</span>
                <span>Pitch: {{ result.mesh_pose.pitch_deg.toFixed(1) }}°</span>
                <span>Roll: {{ result.mesh_pose.roll_deg.toFixed(1) }}°</span>
            </div>
            <div v-if="result.head_pose?.status === 'estimated'" class="d-flex flex-wrap ga-3">
                <span>Оценка yaw: {{ result.head_pose.yaw_deg.toFixed(1) }}°</span>
                <span>Pitch: {{ result.head_pose.pitch_deg.toFixed(1) }}°</span>
                <span>Roll: {{ result.head_pose.roll_deg.toFixed(1) }}°</span>
                <span>Приближённая модель · не эталонные углы</span>
            </div>
            <v-alert v-if="result.observation_status" :type="['face_lost', 'multiple_faces', 'landmarks_not_detected'].includes(result.observation_status) ? 'warning' : 'info'" variant="tonal">
                {{ observationLabel }}
            </v-alert>
            <v-progress-linear v-if="['recording', 'processing'].includes(result.stage)"
                :model-value="result.stage_progress ?? 0" />
            <span v-if="result.total">Выполнено {{ result.completed || 0 }} из {{ result.total }}</span>
            <v-progress-linear v-if="result.total" :model-value="100 * (result.completed || 0) / result.total" />
            <span v-if="active && (result.remaining_seconds != null || (result.preparation_mode && result.stage === 'baseline'))">{{ result.preparation_mode && result.stage === 'baseline' ? 'Подготовка без ограничения времени' : `Осталось на этап: ${result.remaining_seconds} с` }}</span>
            <div v-if="result.stage === 'baseline' && result.diagnostics" class="d-flex flex-column ga-2">
                <span>{{ preparationReason }}</span>
                <template v-if="result.diagnostics.left_ear != null">
                    <span>EAR: левый {{ result.diagnostics.left_ear.toFixed(3) }} · правый {{ result.diagnostics.right_ear.toFixed(3) }} · пределы {{ result.diagnostics.ear_min }}–{{ result.diagnostics.ear_max }}</span>
                    <span>Положение головы: {{ result.diagnostics.yaw.toFixed(3) }}{{ result.diagnostics.motion_unit === 'deg' ? '°' : '' }} · модуль меньше {{ result.diagnostics.yaw_limit }}</span>
                    <span>Наблюдений: {{ result.diagnostics.samples || 0 }} / минимум 3 · длительность {{ (result.diagnostics.duration_seconds || 0).toFixed(2) }} с / {{ result.diagnostics.required_seconds ?? '—' }} с</span>
                </template>
            </div>
            <v-alert v-if="result.result" :type="result.result === 'PASS' ? 'success' : 'warning'" variant="tonal">
                {{ result.result === 'PASS' ? 'Задания выполнены · личность не установлена' : reason }}
            </v-alert>
            <span v-if="result.session_id" style="overflow-wrap: anywhere">Сессия: {{ result.session_id }}</span>
            <span v-if="result.landmark_backend">Модель: {{ result.landmark_backend }} · {{ result.turn_method === 'mediapipe_angle' ? 'угол MediaPipe' : 'yaw_ratio' }}</span>
            <div v-if="result.report_available && result.session_id && !active">
                <v-btn prepend-icon="mdi-download" variant="outlined"
                    :href="downloadUrl('report')">Скачать JSON</v-btn>
            </div>
            <v-alert v-else-if="result.result && result.report_available === false" type="warning" variant="tonal">
                Отчёт не удалось сохранить
            </v-alert>
            <div v-for="task in result.tasks || []" :key="task.number" class="d-flex flex-column ga-1">
                <strong>Задание {{ task.number }} · {{ task.command === 'TURN_LEFT' ? 'Влево' : task.command === 'TURN_RIGHT' ? 'Вправо' : 'Моргание' }}</strong>
                <span>Реакция: {{ task.reaction_seconds == null ? '—' : task.reaction_seconds.toFixed(2) + ' с' }} · Подтверждение: {{ task.confirmation_seconds == null ? '—' : task.confirmation_seconds.toFixed(2) + ' с' }} · Возврат: {{ task.return_seconds == null ? '—' : task.return_seconds.toFixed(2) + ' с' }}</span>
                <span>Результат: {{ task.result || 'В процессе' }}{{ task.reason ? ' · ' + (reasonLabels[task.reason] || task.reason) : '' }}</span>
                <span v-if="task.captured_frames != null">Кадры: {{ task.captured_frames }} записано · {{ task.selected_frames ?? '—' }} выбрано · {{ task.analyzed_frames ?? '—' }} обработано</span>
                <span v-if="task.processing_seconds != null">Ознакомление: {{ (task.reading_seconds ?? 0).toFixed(2) }} с · запись: {{ task.capture_seconds.toFixed(2) }} с · обработка: {{ task.processing_seconds.toFixed(2) }} с</span>
                <span v-if="task.motion_status">{{ motionLabels[task.motion_status] }}</span>
                <ChallengeMotionChart v-if="task.frame_trace?.length" :task="task" />
                <div v-if="task.video?.status === 'saved' && result.report_available && !active">
                    <v-btn prepend-icon="mdi-download" variant="outlined"
                        :href="downloadUrl('video-' + task.number)">Скачать видео задания {{ task.number }}</v-btn>
                    <div class="text-caption">{{ task.video.annotated_frames }} / {{ task.video.frames }} кадров с точками · AVI</div>
                </div>
                <span v-else-if="task.video?.status === 'error'" class="text-caption">Не удалось сохранить видео задания</span>
            </div>
            <div v-if="result.reason === 'stale_frame' && result.frame_timing" class="d-flex flex-column ga-2">
                <span>Причина: {{ timingReason }}</span>
                <span v-for="[key, label] in timingFields" :key="key">
                    {{ label }}: {{ result.frame_timing[key] == null ? '—' : result.frame_timing[key].toFixed(1) + ' мс' }}
                </span>
                <span v-for="(value, key) in result.frame_timing.stages_ms" :key="key">
                    {{ ({ image_preparation: 'Подготовка изображения', face_detection: 'Поиск лица', landmarks: 'Ключевые точки', embedding: 'Эмбеддинг', head_pose: 'Оценка углов' })[key] || key }}: {{ value.toFixed(1) }} мс
                </span>
            </div>
        </div>
    </section>
</template>

<script>
import ChallengeMotionChart from './ChallengeMotionChart.vue';
const instructions = {
    BLINK: 'Моргните двумя глазами', TURN_LEFT: 'Поверните голову влево', TURN_RIGHT: 'Поверните голову вправо'
};
const reasons = {
    cancelled: 'Проверка остановлена', timeout: 'Время выполнения задания истекло',
    baseline_timeout: 'Не удалось получить исходное положение: смотрите прямо, глаза открыты',
    face_lost: 'Лицо потеряно', multiple_faces: 'В кадре несколько лиц',
    landmarks_not_detected: 'Не удалось определить точки лица', stale_frame: 'Кадры устарели или приходят слишком редко',
    identity_changed: 'Нарушена непрерывность наблюдения за участником',
    camera_unavailable: 'Камера недоступна', processing_error: 'Ошибка обработки или дисплея',
    capture_gap: 'Пропуск кадров при записи', capture_overflow: 'Буфер кадров переполнен',
    pose_not_measurable: 'Не удалось определить угол MediaPipe', pose_roi_changed: 'Область лица изменилась после исходного положения',
    action_not_completed: 'Движение не подтверждено', processing_timeout: 'Истёк лимит обработки кадров'
};
export default {
    components: { ChallengeMotionChart },
    data() { return { consent: false, preparationMode: false, options: { command: 'random', count: 1, reading_seconds: 3, capture_seconds: 4, analyze_all_frames: true, processing_timeout: 15, record_video: false, landmark_backend: 'dlib', turn_method: 'yaw_ratio' }, turnMethods: [{title:'yaw_ratio',value:'yaw_ratio'},{title:'Угол MediaPipe (градусы)',value:'mediapipe_angle'}], landmarkModels: [{title:'dlib (68 точек)',value:'dlib'},{title:'MediaPipe Face Landmarker (478 точек)',value:'mediapipe'}], commands: [{title:'Случайное',value:'random'},{title:'Влево',value:'TURN_LEFT'},{title:'Вправо',value:'TURN_RIGHT'}], busy: false, error: '', result: { stage: 'idle' }, timer: null, controller: null, disposed: false }; },
    watch: { 'options.landmark_backend'(value) { if (value !== 'mediapipe') this.options.turn_method = 'yaw_ratio'; } },
    computed: {
        reasonLabels() { return reasons; },
        motionLabels() { return { threshold_not_crossed: 'Порог поворота не пересечён', turn_not_held: 'Поворот не удержан достаточно долго', return_not_detected: 'Возврат не обнаружен', interrupted: 'Анализ прерван' }; },
        observationLabel() {
            if (['instruction', 'recording', 'processing', 'saving_video', 'task_passed'].includes(this.result.stage)) return this.instruction;
            if (this.result.observation_status === 'action_detected' && this.result.command !== 'BLINK') {
                return `Голова повёрнута ${this.result.command === 'TURN_LEFT' ? 'влево' : 'вправо'} · удерживайте положение`;
            }
            return ({ waiting_for_face: 'Ожидание первого наблюдения', face_found: 'Лицо найдено · проверяется исходное положение',
                face_lost: 'Лицо не найдено · поиск продолжается', multiple_faces: 'Обнаружено несколько лиц · проверка остановлена',
                landmarks_not_detected: 'Не удалось определить точки лица · поиск продолжается',
                waiting_for_action: 'Лицо найдено · ожидается выполнение команды',
                action_detected: 'Действие обнаружено · удерживайте положение',
                action_confirmed: 'Действие подтверждено · вернитесь в исходное положение',
                waiting_for_return: 'Лицо найдено · ожидается возврат в исходное положение',
                returned_to_neutral: 'Исходное положение восстановлено' })[this.result.observation_status]
                || reasons[this.result.observation_status] || this.result.observation_status;
        },
        timingFields() {
            return [['age_before_processing_ms', 'Возраст до обработки'], ['age_after_processing_ms', 'Возраст после обработки'],
                ['processing_ms', 'Обработка кадра'], ['observation_gap_ms', 'Интервал наблюдений'],
                ['frame_age_limit_ms', 'Предел возраста до обработки'], ['observation_limit_ms', 'Предел возраста после обработки и интервала']];
        },
        timingReason() {
            return ({ non_increasing_sequence: 'Повторный номер кадра', future_frame_timestamp: 'Время кадра в будущем',
                frame_too_old_before_processing: 'Кадр устарел до обработки', future_observation_timestamp: 'Время наблюдения в будущем',
                observation_too_old: 'Кадр устарел после обработки', non_increasing_observation_timestamp: 'Время наблюдения не увеличилось',
                observation_gap_exceeded: 'Превышен интервал между наблюдениями' })[this.result.frame_timing.failure] || this.result.frame_timing.failure;
        },
        active() { return ['starting', 'baseline', 'prompt', 'action', 'return', 'instruction', 'recording', 'processing', 'saving_video', 'task_passed'].includes(this.result.stage); },
        preparationReason() {
            return ({ eyes_not_open: 'Не выполнены условия открытия глаз', head_not_straight: 'Голова не в исходном положении',
                collecting: 'Накопление исходных наблюдений', face_lost: 'Ожидание лица',
                landmarks_not_detected: 'Ожидание корректных точек лица', pose_not_measurable: 'Ожидание корректной оценки угла' })[this.result.diagnostics?.reason] || 'Ожидание наблюдений';
        },
        instruction() {
            if (this.result.stage === 'instruction') return 'Прочитайте: ' + (instructions[this.result.command] || '') + ' и обратно. Ждите сигнала';
            if (this.result.stage === 'recording') return (instructions[this.result.command] || '') + (this.result.command === 'BLINK' ? '' : ' и обратно');
            if (this.result.stage === 'processing') return 'Обработка… Смотрите прямо';
            if (this.result.stage === 'saving_video') return 'Сохранение диагностического видео…';
            if (this.result.stage === 'task_passed') return 'Задание выполнено';
            if (this.result.stage === 'baseline') return 'Смотрите прямо, держите глаза открытыми';
            if (this.result.stage === 'return') return 'Вернитесь в исходное положение';
            return instructions[this.result.command] || ({ idle: 'Ожидание', starting: 'Подготовка', passed: 'Проверка завершена', failed: 'Проверка не пройдена' }[this.result.stage]) || 'Подготовка';
        },
        reason() { return reasons[this.result.reason] || 'Проверка не пройдена'; }
    },
    mounted() { this.poll(); },
    beforeUnmount() {
        this.disposed = true;
        clearTimeout(this.timer);
        this.controller?.abort();
        if (this.active && this.result.session_id) fetch('/api/challenge/cancel', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: this.result.session_id }), keepalive: true
        }).catch(() => {});
    },
    methods: {
        downloadUrl(kind) { return '/api/challenge/download/' + encodeURIComponent(this.result.session_id) + '/' + encodeURIComponent(kind); },
        async request(path, body, signal) {
            const response = await fetch(`/api/challenge/${path}`, body === undefined ? { signal } : {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal
            });
            if (!(response.headers.get('content-type') || '').includes('application/json')) throw new Error(`API вернул не JSON (HTTP ${response.status})`);
            const data = await response.json();
            if (!response.ok) throw new Error(data.message || 'Операция не выполнена');
            return data;
        },
        async poll() {
            try {
                if (!this.busy) {
                    this.controller = new AbortController();
                    const result = await this.request('status', undefined, this.controller.signal);
                    if (!this.disposed && !this.busy) this.result = result;
                }
            } catch (error) { if (!this.disposed && error.name !== 'AbortError') this.error = error.message; }
            finally { if (!this.disposed) this.timer = setTimeout(() => this.poll(), 300); }
        },
        async start() { await this.command('start', { consent_confirmed: this.consent, preparation_mode: this.preparationMode, options: { ...this.options } }); },
        async cancel() { await this.command('cancel', { session_id: this.result.session_id }); },
        async command(action, body) {
            this.busy = true; this.error = ''; this.controller?.abort();
            try { this.result = await this.request(action, body); }
            catch (error) { this.error = error.message; }
            finally { this.busy = false; }
        }
    }
};
</script>
