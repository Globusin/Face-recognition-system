"""Настраивает автономный Domovoy через hostapd и systemd-networkd.

Запуск на Pi из Ethernet-SSH: sudo venv/bin/python scripts/setup_hotspot.py
Wi-Fi-клиент отключится. Ethernet-конфигурация сохраняется.
"""

import getpass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import time

import yaml


def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    path.chmod(0o600)


def main():
    if os.geteuid() != 0:
        raise RuntimeError('Запустите через sudo')
    # Переключение Wi-Fi допускается только при резервном SSH по Ethernet.
    client = os.environ.get('SSH_CONNECTION', '').split()
    if not client or 'dev eth0' not in run('ip', 'route', 'get', client[0]):
        raise RuntimeError('Подключитесь по SSH через Ethernet и используйте sudo --preserve-env=SSH_CONNECTION')
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'NetworkManager']).returncode == 0:
        raise RuntimeError('Этот скрипт рассчитан на Netplan + networkd, NetworkManager активен')
    if Path('/etc/systemd/system/domovoy-hotspot.service').exists():
        raise RuntimeError('Domovoy уже настроен; повторная установка не требуется')

    country = input('Код страны Wi-Fi (две латинские буквы, например RU): ').strip().upper()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise RuntimeError('Некорректный код страны')
    password = getpass.getpass('Новый пароль Wi-Fi Domovoy (8–63 ASCII символа): ')
    if not 8 <= len(password) <= 63 or not all(32 <= ord(char) <= 126 for char in password):
        raise RuntimeError('Пароль должен содержать 8–63 печатных ASCII символа')
    if password != getpass.getpass('Повторите пароль: '):
        raise RuntimeError('Пароли не совпадают')

    print('Установка hostapd, dnsmasq-base и iw…', flush=True)
    # Не устанавливаем общий dnsmasq.service: DHCP обслуживает только наш wlan0.
    subprocess.run(['apt-get', 'update'], check=True)
    subprocess.run(['apt-get', 'install', '-y', 'hostapd', 'dnsmasq-base', 'iw'], check=True)
    if '* AP\n' not in run('iw', 'list'):
        raise RuntimeError('Драйвер не сообщил поддержку режима AP')

    netplan_files = sorted(Path('/etc/netplan').glob('*.yaml'))
    if list(Path('/etc/netplan').glob('*.yml')):
        raise RuntimeError('Найдены .yml файлы Netplan: требуется ручная проверка')
    configs = {path: yaml.safe_load(path.read_text()) for path in netplan_files}
    for path, config in configs.items():
        if not isinstance(config, dict) or not isinstance(config.get('network'), dict):
            raise RuntimeError(f'Некорректный Netplan: {path}')
        wifis = config['network'].get('wifis', {})
        if any(name != 'wlan0' for name in wifis):
            raise RuntimeError('Дополнительные Wi-Fi интерфейсы требуют ручной настройки')

    network_file = Path('/etc/systemd/network/05-domovoy.network')
    hostapd_file = Path('/etc/hostapd/domovoy.conf')
    dhcp_file = Path('/etc/domovoy-dhcp.conf')
    ap_unit = Path('/etc/systemd/system/domovoy-hotspot.service')
    dhcp_unit = Path('/etc/systemd/system/domovoy-dhcp.service')
    new_files = [network_file, hostapd_file, dhcp_file, ap_unit, dhcp_unit]
    if any(path.exists() for path in new_files):
        raise RuntimeError('Найдены файлы предыдущей настройки Domovoy; проверьте их вручную')
    backup = Path('/var/backups') / ('domovoy-' + time.strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(mode=0o700)
    for path in netplan_files:
        shutil.copy2(path, backup / path.name)
    print(f'Резервная копия Netplan: {backup}', flush=True)

    # hostapd получает производный PSK вместо открытого пароля.
    psk = hashlib.pbkdf2_hmac('sha1', password.encode(), b'Domovoy', 4096, 32).hex()
    try:
        for path, config in configs.items():
            wifis = config['network'].get('wifis', {})
            wifis.pop('wlan0', None)
            if not wifis:
                config['network'].pop('wifis', None)
            write(path, yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        write(network_file, '[Match]\nName=wlan0\n\n[Network]\nAddress=10.42.0.1/24\nDHCP=no\nLinkLocalAddressing=no\nIPv6AcceptRA=no\n\n[Link]\nRequiredForOnline=no\n')
        write(hostapd_file, f'''interface=wlan0
driver=nl80211
ssid=Domovoy
country_code={country}
ieee80211d=1
hw_mode=g
channel=6
wmm_enabled=1
auth_algs=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_psk={psk}
''')
        # Локальная сеть без обещания доступа в интернет; DNS не поднимаем.
        write(dhcp_file, '''interface=wlan0
bind-dynamic
port=0
dhcp-range=10.42.0.20,10.42.0.200,255.255.255.0,12h
dhcp-option=3
dhcp-option=6
dhcp-leasefile=/run/domovoy-dhcp/leases
''')
        write(ap_unit, '''[Unit]
Description=Domovoy Wi-Fi access point
After=systemd-networkd.service
Wants=systemd-networkd.service

[Service]
ExecStart=/usr/sbin/hostapd /etc/hostapd/domovoy.conf
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
''')
        write(dhcp_unit, '''[Unit]
Description=Domovoy local DHCP
After=domovoy-hotspot.service
Requires=domovoy-hotspot.service

[Service]
RuntimeDirectory=domovoy-dhcp
ExecStart=/usr/sbin/dnsmasq --keep-in-foreground --conf-file=/etc/domovoy-dhcp.conf
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
''')
        # networkd читает конфигурацию от непривилегированного пользователя.
        for path in (network_file, ap_unit, dhcp_unit):
            path.chmod(0o644)
        run('netplan', 'generate')
        run('systemctl', 'daemon-reload')
        run('netplan', 'apply')
        run('systemctl', 'enable', '--now', 'domovoy-hotspot.service', 'domovoy-dhcp.service')
        time.sleep(3)
        run('systemctl', 'is-active', 'domovoy-hotspot.service', 'domovoy-dhcp.service')
        if '10.42.0.1/24' not in run('ip', '-4', '-o', 'addr', 'show', 'dev', 'wlan0'):
            raise RuntimeError('wlan0 не получил адрес 10.42.0.1/24')
        if shutil.which('ufw') and 'Status: active' in run('ufw', 'status'):
            run('ufw', 'allow', 'in', 'on', 'wlan0', 'proto', 'udp', 'to', 'any', 'port', '67')
            for port in ('22', '8443'):
                run('ufw', 'allow', 'in', 'on', 'wlan0', 'from', '10.42.0.0/24',
                    'to', 'any', 'port', port, 'proto', 'tcp')
        print(run('ip', '-br', 'addr', 'show', 'wlan0'))
        print('Domovoy включён. Подключитесь телефоном и проверьте SSH pi@10.42.0.1.')
        print('Веб-сервер скрипт не запускает. Далее проверим TLS и доступ к админке.')
    except BaseException:
        print('Ошибка настройки — восстанавливаю Netplan из резервной копии.', flush=True)
        subprocess.run(['systemctl', 'disable', '--now', 'domovoy-dhcp.service', 'domovoy-hotspot.service'], capture_output=True)
        for path in new_files:
            path.unlink(missing_ok=True)
        for path in netplan_files:
            shutil.copy2(backup / path.name, path)
        subprocess.run(['systemctl', 'daemon-reload'], capture_output=True)
        subprocess.run(['netplan', 'apply'])
        raise


if __name__ == '__main__':
    main()
