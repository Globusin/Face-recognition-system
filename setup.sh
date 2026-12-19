#!/bin/bash

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$PROJECT_DIR/venv"
VENV_PYTHON="$VENV_DIR/bin/python"
FRONTEND_DIR="$PROJECT_DIR/Face-Recognition-Vue"
NODE_VERSION="22.23.5"

show_error() {
    echo "Ошибка на строке $1"
    echo "Исправьте ошибку и запустите setup.sh ещё раз"
}

trap 'show_error "$LINENO"' ERR

if [ "${EUID}" -eq 0 ]; then
    echo "Запускайте скрипт без sudo: ./setup.sh"
    exit 1
fi

if [ ! -f "$PROJECT_DIR/config.yaml" ]; then
    echo "Не найден config.yaml"
    exit 1
fi

if [ ! -f /etc/os-release ]; then
    echo "Не удалось определить операционную систему"
    exit 1
fi

. /etc/os-release

if [ "${ID:-}" != "ubuntu" ]; then
    echo "Скрипт рассчитан на Ubuntu"
    exit 1
fi

echo "Ubuntu ${VERSION_ID:-unknown}, архитектура $(uname -m)"

# Для Pi 4 проверена связка Python 3.12 и MediaPipe 0.10.18.
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
    echo "Для этой конфигурации нужен Python 3.12 (Ubuntu 24.04 LTS)" >&2
    exit 1
fi

# Сохраняем права sudo на время установки
sudo -v

echo "Установка системных пакетов"
sudo apt-get update
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    build-essential \
    ca-certificates \
    cmake \
    curl \
    git \
    gpiod \
    libgpiod-dev \
    libjpeg-dev \
    liblapack-dev \
    libopenblas-dev \
    libpng-dev \
    libportaudio2 \
    libegl1 \
    libgles2 \
    libgl1 \
    libglib2.0-0t64 \
    libatomic1 \
    openssl \
    pkg-config \
    postgresql \
    postgresql-contrib \
    python3 \
    python3-dev \
    python3-venv \
    v4l-utils \
    xz-utils

SYSTEM_PYTHON_VERSION="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
VENV_PYTHON_VERSION=""

if [ -x "$VENV_PYTHON" ]; then
    VENV_PYTHON_VERSION="$("$VENV_PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
fi

if [ "$VENV_PYTHON_VERSION" != "$SYSTEM_PYTHON_VERSION" ]; then
    if [ -e "$VENV_DIR" ]; then
        echo "Существующее venv несовместимо или повреждено. Переименуйте его и повторите установку." >&2
        exit 1
    fi
    echo "Создание виртуального окружения Python"
    python3 -m venv "$VENV_DIR"
fi

echo "Установка Python-зависимостей"
"$VENV_PYTHON" -m pip install --disable-pip-version-check --upgrade pip wheel

# Все варианты OpenCV используют один namespace cv2. Не смешиваем их.
for package in opencv-python opencv-python-headless opencv-contrib-python-headless; do
    if "$VENV_PYTHON" -m pip show "$package" >/dev/null 2>&1; then
        "$VENV_PYTHON" -m pip uninstall -y "$package" opencv-contrib-python
    fi
done

echo "Установка NumPy"
"$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: numpy==1.26.4
echo "Установка OpenCV"
"$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: opencv-contrib-python==4.11.0.86
"$VENV_PYTHON" -c 'import cv2, numpy; print("OpenCV:", cv2.__version__, "NumPy:", numpy.__version__)'

echo "Установка dlib (при сборке ограничиваем параллелизм)"
CMAKE_BUILD_PARALLEL_LEVEL=1 DLIB_NO_GUI_SUPPORT=ON DLIB_USE_CUDA=OFF \
    "$VENV_PYTHON" -m pip install --disable-pip-version-check -v dlib
"$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=numpy,opencv-contrib-python,lgpio -r "$PROJECT_DIR/requirements.txt"

# Проверенные на Pi 4 версии. Устанавливаем тяжёлые пакеты последовательно.
echo "Установка MediaPipe Face Landmarker"
if [ "$(uname -m)" = "aarch64" ] || [ "$(uname -m)" = "x86_64" ]; then
    "$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: numpy==1.26.4 jaxlib==0.4.38
    "$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: numpy==1.26.4 jax==0.4.38 jaxlib==0.4.38
    "$VENV_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: \
        mediapipe==0.10.18 numpy==1.26.4 opencv-contrib-python==4.11.0.86 \
        jax==0.4.38 jaxlib==0.4.38
    "$VENV_PYTHON" -m pip check
    "$VENV_PYTHON" -c 'import mediapipe as mp; print("MediaPipe:", mp.__version__)'
    "$VENV_PYTHON" "$PROJECT_DIR/scripts/install_mediapipe.py"
    echo "MediaPipe Face Landmarker установлен"
else
    echo "ПРЕДУПРЕЖДЕНИЕ: установка MediaPipe пропущена для архитектуры $(uname -m)" >&2
fi

echo "Установка модели детектора YuNet"
"$VENV_PYTHON" "$PROJECT_DIR/scripts/install_yunet.py"
echo "Установка модели SFace"
"$VENV_PYTHON" "$PROJECT_DIR/scripts/install_sface.py"

mapfile -t DB_SETTINGS < <(
    "$VENV_PYTHON" - "$PROJECT_DIR/config.yaml" <<'PY'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as config_file:
    database = yaml.safe_load(config_file).get("database", {})

print(database.get("host", "localhost"))
print(database.get("port", 5433))
print(database.get("name", "face-recognition"))
print(database.get("user", "postgres"))
print(database.get("password", ""))
PY
)

DB_HOST="${DB_SETTINGS[0]}"
DB_PORT="${DB_SETTINGS[1]}"
DB_NAME="${DB_SETTINGS[2]}"

if [ "$DB_HOST" != "localhost" ] && [ "$DB_HOST" != "127.0.0.1" ]; then
    echo "setup.sh поддерживает только локальную PostgreSQL"
    exit 1
fi

CLUSTER_INFO="$(
    pg_lsclusters --no-header | awk -v port="$DB_PORT" '$3 == port {print $1, $2; exit}'
)"

if [ -z "$CLUSTER_INFO" ]; then
    CLUSTER_INFO="$(pg_lsclusters --no-header | awk 'NR == 1 {print $1, $2}')"
fi

read -r PG_VERSION PG_CLUSTER <<< "$CLUSTER_INFO"

if [ -z "${PG_VERSION:-}" ] || [ -z "${PG_CLUSTER:-}" ]; then
    echo "Не найден кластер PostgreSQL"
    exit 1
fi

PGVECTOR_PACKAGE="postgresql-${PG_VERSION}-pgvector"

PGVECTOR_INSTALLED=false
if dpkg-query -W -f='${Status}' "$PGVECTOR_PACKAGE" 2>/dev/null | grep -q "install ok installed"; then
    PGVECTOR_INSTALLED=true
fi

if [ "$PGVECTOR_INSTALLED" = false ] && ! apt-cache show "$PGVECTOR_PACKAGE" >/dev/null 2>&1; then
    echo "Не найден пакет $PGVECTOR_PACKAGE"
    echo "Проверьте, что для Ubuntu включён репозиторий universe"
    exit 1
fi

if [ "$PGVECTOR_INSTALLED" = false ]; then
    echo "Установка pgvector для PostgreSQL $PG_VERSION"
    sudo apt-get install -y "$PGVECTOR_PACKAGE"
fi

echo "Настройка PostgreSQL на порту $DB_PORT"
sudo pg_conftool "$PG_VERSION" "$PG_CLUSTER" set port "$DB_PORT"
sudo systemctl enable postgresql
sudo systemctl restart postgresql

if ! pg_isready --host localhost --port "$DB_PORT" >/dev/null; then
    echo "PostgreSQL не отвечает на порту $DB_PORT"
    exit 1
fi

echo "Создание пользователя и базы данных"
"$VENV_PYTHON" - "$PROJECT_DIR/config.yaml" <<'PY' | \
    sudo -u postgres psql --port "$DB_PORT" --dbname postgres --set ON_ERROR_STOP=1
import sys

import yaml

with open(sys.argv[1], encoding="utf-8") as config_file:
    database = yaml.safe_load(config_file).get("database", {})

database_name = str(database.get("name", "face-recognition"))
database_user = str(database.get("user", "postgres"))
database_password = str(database.get("password", ""))

def sql_text(value):
    return "'" + value.replace("'", "''") + "'"


def sql_name(value):
    return '"' + value.replace('"', '""') + '"'


print(
    "SELECT format('CREATE ROLE %I LOGIN', {user}) "
    "WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = {user});"
    .format(user=sql_text(database_user))
)
print("\\gexec")
print(
    "ALTER ROLE {user} PASSWORD {password};".format(
        user=sql_name(database_user),
        password=sql_text(database_password),
    )
)
print(
    "SELECT format('CREATE DATABASE %I OWNER %I', {name}, {user}) "
    "WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = {name});"
    .format(name=sql_text(database_name), user=sql_text(database_user))
)
print("\\gexec")
PY

sudo -u postgres psql \
    --port "$DB_PORT" \
    --dbname "$DB_NAME" \
    --set ON_ERROR_STOP=1 \
    --command "CREATE EXTENSION IF NOT EXISTS vector"

echo "Создание таблиц"
cd "$PROJECT_DIR"
"$VENV_PYTHON" -m utils.storage.db_connect

node_supported() {
    command -v node >/dev/null && command -v npm >/dev/null && node -e '
        const [major, minor] = process.versions.node.split(".").map(Number)
        const supported = (major === 20 && minor >= 19) || (major === 22 && minor >= 12) || major > 22
        process.exit(supported ? 0 : 1)
    '
}

install_node() {
    local machine arch archive url node_dir tmp name checksum
    machine="$(uname -m)"

    if [ "$machine" = "aarch64" ]; then
        arch="arm64"
        checksum="2babb9eb5264860d540849f4b064a6fbdebcdc323657d9d382ce23d313fd5e09"
    elif [ "$machine" = "x86_64" ]; then
        arch="x64"
        checksum="cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8"
    else
        echo "Нет настроенной сборки Node.js для $machine" >&2
        return 1
    fi

    archive="node-v${NODE_VERSION}-linux-${arch}.tar.xz"
    url="https://nodejs.org/dist/v${NODE_VERSION}"
    node_dir="/opt/node-v${NODE_VERSION}-linux-${arch}"

    if [ ! -x "$node_dir/bin/node" ] || [ ! -x "$node_dir/bin/npm" ]; then
        echo "Загрузка Node.js ${NODE_VERSION} ($arch)"
        tmp="$(mktemp -d)"
        (
            trap 'rm -rf -- "$tmp"' EXIT
            cd "$tmp"
            curl --fail --location --retry 3 --output "$archive" "$url/$archive"
            # SHA-256 опубликован в официальном релизе Node.js 22.23.5.
            printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check -
            sudo tar -xJf "$archive" -C /opt --no-same-owner
        )
    fi

    if [ ! -x "$node_dir/bin/node" ] || [ ! -x "$node_dir/bin/npm" ]; then
        echo "Не удалось установить Node.js в $node_dir" >&2
        return 1
    fi

    if [ "$("$node_dir/bin/node" --version)" != "v${NODE_VERSION}" ]; then
        echo "Версия установленного Node.js не соответствует ${NODE_VERSION}" >&2
        return 1
    fi

    for name in node npm npx; do
        sudo ln -sfn "$node_dir/bin/$name" "/usr/local/bin/$name"
    done
    export PATH="/usr/local/bin:$PATH"
    hash -r
}

if [ -f "$FRONTEND_DIR/package-lock.json" ]; then
    if ! node_supported; then
        install_node
    fi
    if ! node_supported; then
        echo "Для Vue нужен Node.js 20.19 или 22.12 и новее" >&2
        exit 1
    fi
    echo "Node.js: $(node --version), npm: $(npm --version)"

    echo "Установка Vue-зависимостей"
    npm --prefix "$FRONTEND_DIR" ci

    echo "Проверка сборки Vue"
    npm --prefix "$FRONTEND_DIR" run build
fi

# GPIO для Raspberry Pi
if [[ "$(uname -m)" == "aarch64" ]] && grep -qi "Raspberry Pi" /proc/device-tree/model; then
    # gpiozero и lgpio устанавливаются из requirements.txt именно в venv.
    echo "Проверка GPIO-библиотек (без обращения к GPIO)"
    "$VENV_PYTHON" -c 'from gpiozero import AngularServo; from gpiozero.pins.lgpio import LGPIOFactory; import lgpio; print("gpiozero / lgpio: импорт успешен")'
    # Ubuntu может назначить gpiochip0 группе dialout вместо gpio.
    if [ -e /dev/gpiochip0 ]; then
        GPIO_GROUP="$(stat -c '%G' /dev/gpiochip0)"
        if [ "$GPIO_GROUP" != root ]; then
            sudo usermod -aG "$GPIO_GROUP" "$USER"
        fi
    fi
    echo "Установка RPi.GPIO"
    "$VENV_PYTHON" -m pip install RPi.GPIO==0.7.1
fi

# Даём пользователю доступ к камерам и аппаратным интерфейсам
for group in video gpio spi; do
    if getent group "$group" >/dev/null; then
        sudo usermod -aG "$group" "$USER"
    fi
done

echo
"$VENV_PYTHON" "$PROJECT_DIR/scripts/setup_https.py"

echo "Установка завершена"
echo "Запуск backend: ./start_sudo.sh"
echo "Vue и API доступны по HTTPS на порту 8443"
echo "Административный доступ по умолчанию только через localhost или SSH-туннель"

if [ ! -e /dev/spidev0.0 ]; then
    echo "SPI пока недоступен, TFT нужно проверить отдельно"
fi
