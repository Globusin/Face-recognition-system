<template>
    <div class="d-flex justify-center w-100 h-100">
        <div
            class="d-flex flex-column ga-4 border-md rounded pa-4"
            style="width: 100%"
        >
            <div class="w-100 d-flex justify-space-between align-center flex-wrap ga-2">
                <span class="text-h5">Пользователи</span>

                <v-btn @click="openRegistration()" variant="elevated" color="primary"> Добавить </v-btn>
            </div>

            <v-alert variant="tonal" type="info" v-if="backend">Регистрация выполняется с моделью {{ backend }} из конфигурации. Шаблоны dlib и SFace хранятся отдельно.</v-alert>
            <v-divider  />
            <v-alert v-if="status" variant="tonal" role="status">{{ status }}</v-alert>

            <v-data-table :headers="headers" :items="users" :items-per-page="10" class="custom-table">
                <template v-slot:item.embedding_models="{ item }">
                    {{ (item.embedding_models || []).join(", ") || "Нет шаблона" }}
                </template>
                <template v-slot:item.actions="{ item }">
                    <v-btn v-if="backend" variant="text" size="small" @click="openRegistration(item)">Добавить {{ backend }}</v-btn>
                    <v-btn color="error" variant="text" size="small" @click="deleteUser(item.id)" class="delete-btn"> Удалить </v-btn>
                </template>
            </v-data-table>
        </div>
        <v-dialog v-model="dialogVisible" :persistent="registering" max-width="500">
            <v-card>
                <v-card-title class="text-h5">{{ selectedUser ? `Регистрация шаблона ${backend}` : "Регистрация нового пользователя" }}</v-card-title>

                <v-card-text>
                    <p class="mb-4">Модель шаблона: {{ backend }}.</p>
                    <div v-if="registering" class="text-center py-4" role="status" aria-live="polite">
                        <div :class="registrationStage === 'countdown' ? 'text-h2' : 'text-h6'">{{ registrationMessage }}</div>
                        <v-progress-linear v-if="registrationStage !== 'countdown'" indeterminate class="mt-4" />
                    </div>
                    <p v-else class="mb-4">Встаньте перед камерой. После отсчёта 1, 2, 3 будет сделан снимок.</p>

                    <p v-if="selectedUser" class="mb-4">Пользователь: {{ selectedUser.name }}. Старые шаблоны сохраняются.</p>
                    <v-text-field
                        v-if="!selectedUser && !registering"
                        v-model="newUserName"
                        label="Введите имя пользователя"
                        placeholder="Иван Иванов"
                        variant="outlined"
                        color="primary"
                        @keyup.enter="addUser"
                    ></v-text-field>
                </v-card-text>

                <v-card-actions>
                    <v-spacer></v-spacer>
                    <v-btn :disabled="registering" color="grey-darken-1" variant="text" @click="() => (dialogVisible = false)"> Отмена </v-btn>
                    <v-btn :loading="registering" :disabled="registering" color="primary" variant="elevated" @click="addUser"> Зарегистрировать </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>

<script>
export default {
    name: 'UsersManagement',
    data() {
        return {
            status: '',
            backend: null,
            selectedUser: null,
            registering: false,
            registrationStage: null,
            registrationMessage: "",
            registrationTimer: null,
            registrationPollPending: false,

            headers: [
                { title: 'ID', key: 'id' },
                { title: 'Имя', key: 'name' },
                { title: 'Дата регистрации', key: 'date_registered' },
                { title: 'Модели шаблонов', key: 'embedding_models', sortable: false },
                { title: 'Действия', key: 'actions', sortable: false },
            ],

            users: [],

            newUserName: '',

            dialogVisible: false,
        };
    },
    mounted() {
        this.loadUsers();
    },
    beforeUnmount() {
        window.clearInterval(this.registrationTimer);
    },
    methods: {
        async pollRegistration() {
            if (!this.registering || this.registrationPollPending) return;
            this.registrationPollPending = true;
            try {
                const response = await fetch("/api/authentication/state", { cache: "no-store" });
                if (!response.ok) return;
                const { registration } = await response.json();
                if (this.registering && registration?.active) {
                    this.registrationStage = registration.stage;
                    this.registrationMessage = registration.message;
                }
            } catch (_) {
                // POST остаётся источником итогового результата.
            } finally {
                this.registrationPollPending = false;
            }
        },
        openRegistration(user = null) {
            if (this.registering) return;
            this.selectedUser = user;
            this.newUserName = "";
            this.dialogVisible = true;
        },
        async loadUsers() {
            try {
                const modelResponse = await fetch('/api/embedding-model');
                this.backend = modelResponse.ok ? (await modelResponse.json()).backend : null;
                const response = await fetch('/api/get_users');
                if (!response.ok) {
                    throw new Error(`HTTP error! status: ${response.status}`);
                }
                const data = await response.json();
                this.users = data;
            } catch (error) {
                console.error('Ошибка загрузки пользователей:', error);
                this.status = 'Ошибка загрузки пользователей';
            }
        },

        async addUser() {
            if (this.registering) return;
            this.registering = true;
            this.registrationStage = 'waiting';
            this.registrationMessage = 'Останавливаем мониторинг…';
            this.status = '';
            this.registrationTimer = window.setInterval(this.pollRegistration, 250);

            try {
                const query = this.selectedUser ? `user_id=${encodeURIComponent(this.selectedUser.id)}` : `name=${encodeURIComponent(this.newUserName)}`;
                const response = await fetch(`/api/add_user?${query}`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                    },
                });

                const data = await response.json();

                if (data.status === 'success') {
                    this.status = data.message;
                    // Обновляем список пользователей
                    this.loadUsers();
                } else {
                    this.status = data.message || 'Не удалось добавить пользователя';
                }
            } catch (error) {
                this.status = 'Ошибка соединения';
            } finally {
                window.clearInterval(this.registrationTimer);
                this.registrationTimer = null;
                this.registering = false;
                this.dialogVisible = false;
            }
        },

        async deleteUser(userId) {
            if (confirm('Вы уверены, что хотите удалить этого пользователя?')) {
                try {
                    const response = await fetch(`/api/delete_user/${userId}`, { method: 'DELETE' });
                    const data = await response.json();

                    if (data.status === 'success') {
                        // Обновляем список пользователей
                        this.users = this.users.filter((user) => user.id !== userId);
                    } else {
                        alert(data.message || 'Не удалось удалить пользователя');
                    }
                } catch (error) {
                    alert('Ошибка соединения');
                }
            }
        },
    },
};
</script>

<style scoped>
.custom-table { border: 1px solid #dce1e5; }
.custom-table :deep(th) { background: #f3f5f7; font-weight: 600; }
.custom-table :deep(td) { border-bottom: 1px solid #e2e6ea; }
.delete-btn { text-transform: none; }
</style>
