<template>
    <div class="geometry-diagnostics d-flex flex-column ga-3">
        <h4 class="text-subtitle-1">Трёхмерная геометрия и параллакс</h4>
        <template v-if="geometry">
            <v-alert v-if="geometry.status !== 'geometry_checked'" type="warning" variant="tonal">
                Точки триангулированы, но не прошли все геометрические проверки. Плоскость может отсутствовать.
            </v-alert>
            <div class="text-body-2">Координаты в системе ректифицированной основной камеры, мм.
                X — вправо, Y — вниз, Z — от камеры. Масштаб одинаков по всем осям.</div>
            <div class="controls">
                <label>Поворот: {{ yaw }}° <input v-model.number="yaw" type="range" min="-180" max="180" /></label>
                <label>Наклон: {{ pitch }}° <input v-model.number="pitch" type="range" min="-90" max="90" /></label>
                <label>Масштаб: {{ zoom.toFixed(1) }} <input v-model.number="zoom" type="range" min="0.5" max="2" step="0.1" /></label>
                <v-btn size="small" variant="outlined" @click="resetView">Сбросить вид</v-btn>
                <v-checkbox v-if="geometry.plane" v-model="showPlane" label="Показать плоскость" hide-details density="compact" />
            </div>
            <svg viewBox="0 0 640 440" class="point-view" role="img" aria-label="Трёхмерная реконструкция ключевых точек лица">
                <defs><clipPath id="face-geometry-clip"><rect width="640" height="440" /></clipPath></defs>
                <g clip-path="url(#face-geometry-clip)">
                    <polygon v-if="showPlane && planePolygon" :points="planePolygon" fill="#90a4ae" fill-opacity="0.23"
                        stroke="#78909c" stroke-dasharray="6 4" />
                    <g v-for="axis in axes" :key="axis.name">
                        <line :x1="axis.start.x" :y1="axis.start.y" :x2="axis.end.x" :y2="axis.end.y" :stroke="axis.color" stroke-width="2" />
                        <text :x="axis.end.x + 5" :y="axis.end.y - 5" :fill="axis.color" font-size="12">{{ axis.name }}</text>
                    </g>
                    <g v-for="point in projectedPoints" :key="point.index" @click="selected = point.index">
                        <circle :cx="point.x" :cy="point.y" :r="selected === point.index ? 7 : 4.5"
                            :fill="point.color" :stroke="selected === point.index ? '#ff9800' : '#263238'" stroke-width="1.2" />
                        <text :x="point.x + 7" :y="point.y - 5" font-size="11" fill="currentColor">{{ point.index + 1 }}</text>
                        <title>№{{ point.index + 1 }} · Z {{ format(point.depth) }} мм</title>
                    </g>
                </g>
            </svg>
            <div class="text-body-2">Цвет по глубине Z: <span class="near">ближе</span> —
                <span class="far">дальше</span> ({{ format(depthRange[0]) }}–{{ format(depthRange[1]) }} мм).
                Серый многоугольник — аппроксимирующая плоскость SVD.</div>
        </template>
        <v-alert v-else type="warning" variant="tonal">
            Триангуляция не выполнена или отклонена до восстановления координат. Доступны двумерные соответствия.
        </v-alert>
        <div class="point-table">
            <table>
                <thead><tr><th>№</th><th>Область</th><th>X, мм</th><th>Y, мм</th><th>Z, мм</th>
                    <th>dx, px</th><th>dy, px</th><th>До плоскости, мм</th></tr></thead>
                <tbody>
                    <tr v-for="row in rows" :key="row.index" :class="{ selected: selected === row.index }"
                        @click="selected = row.index">
                        <td>{{ row.index + 1 }}</td><td>{{ row.group }}</td>
                        <td>{{ format(row.xyz?.[0]) }}</td><td>{{ format(row.xyz?.[1]) }}</td><td>{{ format(row.xyz?.[2]) }}</td>
                        <td>{{ format(row.disparity) }}</td><td>{{ format(row.vertical) }}</td><td>{{ format(row.residual) }}</td>
                    </tr>
                </tbody>
            </table>
        </div>
        <div class="text-caption">dx = x₁ − x₂, dy = y₁ − y₂ после ректификации. Расстояния до плоскости знаковые;
            направление нормали SVD условно. Нажмите точку или строку для выделения.</div>
    </div>
</template>

<script>
const groups = [
    ['Левая бровь', 5], ['Правая бровь', 5], ['Переносица', 4],
    ['Низ носа', 5], ['Левый глаз', 6], ['Правый глаз', 6],
].flatMap(([name, count]) => Array.from({ length: count }, () => name));
const dot = (a, b) => a.reduce((sum, value, i) => sum + value * b[i], 0);
const sub = (a, b) => a.map((value, i) => value - b[i]);

export default {
    props: { diagnostics: { type: Object, required: true } },
    data: () => ({ yaw: -25, pitch: 10, zoom: 1, showPlane: true, selected: null }),
    computed: {
        geometry() {
            const g = this.diagnostics.reconstruction_3d;
            return g?.points_mm?.length === 31 ? g : null;
        },
        rows() {
            return this.diagnostics.signed_disparity_px.map((disparity, index) => ({
                index, group: groups[index], disparity, xyz: this.geometry?.points_mm[index],
                vertical: this.diagnostics.signed_vertical_errors_px?.[index],
                residual: this.geometry?.signed_plane_distances_mm?.[index],
            }));
        },
        center() {
            const points = this.geometry?.points_mm || [];
            return points.length ? [0, 1, 2].map(i => points.reduce((sum, p) => sum + p[i], 0) / points.length) : [0, 0, 0];
        },
        radius() {
            return Math.max(1, ...(this.geometry?.points_mm || []).map(p => Math.hypot(...sub(p, this.center))));
        },
        depthRange() {
            const depths = this.geometry.points_mm.map(p => p[2]);
            return [Math.min(...depths), Math.max(...depths)];
        },
        projectedPoints() {
            const [min, max] = this.depthRange;
            return this.geometry.points_mm.map((point, index) => ({
                ...this.project(point), index, depth: point[2],
                color: `hsl(${220 * (point[2] - min) / Math.max(max - min, 1e-9)}, 75%, 48%)`,
            })).sort((a, b) => b.z - a.z);
        },
        planePolygon() {
            const plane = this.geometry?.plane;
            if (!plane) return null;
            const { origin_mm: origin, basis_u: u, basis_v: v } = plane;
            const offsets = this.geometry.points_mm.map(p => sub(p, origin));
            const width = Math.max(1, ...offsets.map(p => Math.abs(dot(p, u)))) * 1.12;
            const height = Math.max(1, ...offsets.map(p => Math.abs(dot(p, v)))) * 1.12;
            return [[-1,-1],[1,-1],[1,1],[-1,1]].map(([a,b]) => {
                const p = this.project(origin.map((value, i) => value + a * width * u[i] + b * height * v[i]));
                return `${p.x},${p.y}`;
            }).join(' ');
        },
        axes() {
            const length = this.radius * 0.6;
            return ['X', 'Y', 'Z'].map((name, i) => ({
                name, color: ['#e53935', '#43a047', '#1e88e5'][i],
                start: this.project(this.center),
                end: this.project(this.center.map((value, j) => value + (i === j ? length : 0))),
            }));
        },
    },
    methods: {
        project(point) {
            const [x,y,z] = sub(point, this.center);
            const a = this.yaw * Math.PI / 180, b = this.pitch * Math.PI / 180;
            const xx = Math.cos(a) * x + Math.sin(a) * z;
            const zz = -Math.sin(a) * x + Math.cos(a) * z;
            const yy = Math.cos(b) * y - Math.sin(b) * zz;
            const scale = 165 * this.zoom / this.radius;
            return { x: 320 + scale * xx, y: 220 + scale * yy, z: Math.sin(b) * y + Math.cos(b) * zz };
        },
        format(value) { return Number.isFinite(value) ? value.toFixed(2) : '—'; },
        resetView() { this.yaw = -25; this.pitch = 10; this.zoom = 1; },
    },
};
</script>

<style scoped>
.geometry-diagnostics { min-width: 0; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.controls label { display: flex; flex-direction: column; min-width: 125px; flex: 1; }
.point-view { width: 100%; max-height: 480px; border: 1px solid #90a4ae; border-radius: 6px; }
.point-view g { cursor: pointer; }
.near { color: #d32f2f; }
.far { color: #1565c0; }
.point-table { overflow: auto; max-height: 440px; }
.point-table table { width: 100%; border-collapse: collapse; white-space: nowrap; font-size: 0.85rem; }
.point-table th, .point-table td { padding: 6px 9px; text-align: right; border-bottom: 1px solid #90a4ae55; }
.point-table th:nth-child(2), .point-table td:nth-child(2) { text-align: left; }
.point-table tbody tr { cursor: pointer; }
.point-table .selected { background: #ff980033; }
</style>
