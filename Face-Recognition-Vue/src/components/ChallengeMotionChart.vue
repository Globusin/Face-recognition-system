<template>
    <div class="my-2">
        <div class="text-caption">{{ angular ? 'Отклонение угла MediaPipe от исходной позы, °' : 'Отклонение yaw_ratio от исходной позы (не градусы)' }}</div>
        <svg v-if="points.length" viewBox="0 0 640 220" role="img"
             aria-label="График движения головы по времени" style="width: 100%; max-height: 260px; color: inherit;">
            <rect x="52" :y="y(neutralLimit)" width="570"
                  :height="y(-neutralLimit)-y(neutralLimit)" fill="#78909c" opacity=".16" />
            <g v-for="tick in ticks" :key="tick">
                <line :x1="x(tick)" :x2="x(tick)" y1="12" y2="184" stroke="currentColor" opacity=".12" />
                <text :x="x(tick)" y="204" text-anchor="middle" fill="currentColor" font-size="12">{{ tick.toFixed(1) }}</text>
            </g>
            <line x1="52" x2="622" :y1="y(0)" :y2="y(0)" stroke="currentColor" opacity=".5" />
            <line x1="52" x2="622" :y1="y(target)" :y2="y(target)" stroke="#d97706" stroke-width="2" stroke-dasharray="6 4" />
            <text x="49" :y="y(target)+4" text-anchor="end" fill="#d97706" font-size="11">{{ target.toFixed(2) }}</text>
            <text x="49" :y="y(0)+4" text-anchor="end" fill="currentColor" font-size="11">0</text>
            <text x="49" y="12" text-anchor="end" fill="currentColor" font-size="11">{{ limit.toFixed(2) }}</text>
            <text x="49" y="184" text-anchor="end" fill="currentColor" font-size="11">{{ (-limit).toFixed(2) }}</text>
            <path :d="path" stroke="#1976d2" stroke-width="2" fill="none" stroke-linejoin="round" />
            <circle v-for="p in points" :key="p.sequence" :cx="x(p.time_s)" :cy="y(delta(p))"
                    r="2.8" :fill="p.active ? '#d97706' : '#1976d2'">
                <title>{{ p.time_s.toFixed(3) }} с · Δ={{ delta(p).toFixed(3) }} · {{ p.stage_after || p.stage_before }} · {{ p.observation_status || '' }} · удержание {{ p.hold_seconds == null ? '—' : p.hold_seconds.toFixed(3) + ' с' }}</title>
            </circle>
            <text x="622" y="218" text-anchor="end" fill="currentColor" font-size="11">Время записи, с</text>
        </svg>
        <span v-else class="text-caption">Нет корректных измерений движения</span>
        <div class="text-caption">Синий — движение · оранжевый — порог поворота и активные кадры · серый — зона возврата.</div>
    </div>
</template>

<script>
export default {
    props: { task: { type: Object, required: true } },
    computed: {
        angular() { return this.task.turn_method === 'mediapipe_angle'; },
        neutralLimit() { return this.task.neutral_threshold ?? this.task.neutral_ratio; },
        points() { return this.task.frame_trace.filter(p => Number.isFinite(this.delta(p)) && Number.isFinite(p.time_s)); },
        duration() { return Math.max(.1, this.task.capture_seconds || 0, ...this.points.map(p => p.time_s)); },
        target() { return (this.task.command === 'TURN_LEFT' ? 1 : -1)*(this.task.turn_threshold ?? this.task.turn_ratio); },
        limit() { return Math.max(.2, Math.abs(this.target), this.neutralLimit, ...this.points.map(p => Math.abs(this.delta(p))))*1.12; },
        ticks() { return Array.from({length: 5}, (_, i) => i*this.duration/4); },
        path() {
            let path = '', previous = null;
            for (const p of this.task.frame_trace) {
                if (!Number.isFinite(this.delta(p)) || !Number.isFinite(p.time_s)) { previous = null; continue; }
                path += (previous === null || p.time_s-previous > .25 ? ' M' : ' L') + this.x(p.time_s) + ' ' + this.y(this.delta(p));
                previous = p.time_s;
            }
            return path;
        }
    },
    methods: {
        delta(p) { return this.angular ? p.motion_delta : p.yaw_delta; },
        x(t) { return 52 + 570*t/this.duration; },
        y(v) { return 98 - 86*v/this.limit; }
    }
};
</script>
