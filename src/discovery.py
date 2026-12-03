"""Read-only system discovery."""
import subprocess
CANDIDATES = {'cups.service': ('Drukowanie', 'Printing'), 'cups-browsed.service': ('Wykrywanie drukarek', 'Printer discovery'), 'ipp-usb.service': ('Drukarki USB IPP', 'USB IPP printers'), 'saned.socket': ('Udostępnianie skanerów', 'Scanner sharing'), 'colord.service': ('Profile kolorów', 'Colour management'), 'switcheroo-control.service': ('Przełączanie grafiki', 'Graphics switching'), 'bolt.service': ('Thunderbolt', 'Thunderbolt'), 'ModemManager.service': ('Modemy LTE/5G', 'Mobile modems'), 'iio-sensor-proxy.service': ('Czujniki światła i orientacji', 'Light and orientation sensors'), 'usbmuxd.service': ('Urządzenia Apple przez USB', 'Apple USB devices'), 'fprintd.service': ('Czytnik linii papilarnych', 'Fingerprint reader'), 'pcscd.service': ('Karty inteligentne', 'Smart cards'), 'gpsd.service': ('Odbiorniki GPS', 'GPS receivers'), 'geoclue.service': ('Lokalizacja', 'Location'), 'brltty.service': ('Monitory brajlowskie', 'Braille displays'), 'avahi-daemon.service': ('Wykrywanie urządzeń sieciowych', 'Network discovery'), 'smbd.service': ('Serwer SMB', 'SMB server'), 'nmbd.service': ('NetBIOS', 'NetBIOS'), 'wsdd.service': ('Wykrywanie przez Windows', 'Windows discovery'), 'nfs-server.service': ('Serwer NFS', 'NFS server'), 'ssh.service': ('Serwer SSH', 'SSH server'), 'rsync.service': ('Serwer rsync', 'rsync server'), 'xrdp.service': ('Zdalny pulpit RDP', 'Remote desktop RDP'), 'xrdp-sesman.service': ('Sesje RDP', 'RDP sessions'), 'minidlna.service': ('Serwer DLNA', 'DLNA server'), 'rygel.service': ('Serwer Rygel', 'Rygel server'), 'plexmediaserver.service': ('Serwer Plex', 'Plex server'), 'jellyfin.service': ('Serwer Jellyfin', 'Jellyfin server'), 'emby-server.service': ('Serwer Emby', 'Emby server'), 'mpd.service': ('Serwer muzyki MPD', 'MPD music server'), 'shairport-sync.service': ('Odbiornik AirPlay', 'AirPlay receiver'), 'speech-dispatcher.service': ('Synteza mowy', 'Speech synthesis'), 'transmission-daemon.service': ('Serwer Transmission', 'Transmission server'), 'apache2.service': ('Serwer Apache', 'Apache server'), 'nginx.service': ('Serwer Nginx', 'Nginx server'), 'lighttpd.service': ('Serwer Lighttpd', 'Lighttpd server'), 'vsftpd.service': ('Serwer FTP', 'FTP server'), 'mariadb.service': ('Baza MariaDB', 'MariaDB database'), 'mysql.service': ('Baza MySQL', 'MySQL database'), 'postgresql.service': ('Baza PostgreSQL', 'PostgreSQL database'), 'redis-server.service': ('Serwer Redis', 'Redis server'), 'mosquitto.service': ('Serwer MQTT', 'MQTT server'), 'docker.service': ('Kontenery Docker', 'Docker containers'), 'containerd.service': ('Containerd', 'Containerd'), 'libvirtd.service': ('Wirtualizacja libvirt', 'Libvirt virtualisation'), 'virtqemud.service': ('Wirtualizacja QEMU', 'QEMU virtualisation'), 'lxc.service': ('Kontenery LXC', 'LXC containers'), 'incus.service': ('Kontenery Incus', 'Incus containers'), 'apt-daily.timer': ('Harmonogram sprawdzania APT', 'APT refresh timer'), 'apt-daily-upgrade.timer': ('Harmonogram aktualizacji APT', 'APT upgrade timer'), 'wifi-radio': ('Radio Wi-Fi', 'Wi-Fi radio'), 'bluetooth-radio': ('Radio Bluetooth', 'Bluetooth radio'), 'lan-connection': ('Połączenie przewodowe LAN', 'Wired LAN connection')}

def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
def discover(include_unavailable=False):
    # One systemctl query for the catalog, including absent units.
    result = run("systemctl", "show", "--property=Id,LoadState,ActiveState", "--", *CANDIDATES)
    found = {}
    for block in result.stdout.strip().split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = props.get("Id")
        if unit not in CANDIDATES:
            continue
        load = props.get("LoadState")
        if load == "loaded":
            found[unit] = props.get("ActiveState", "unknown")
        elif load == "not-found":
            if include_unavailable: found[unit] = "not-installed"
        elif load == "masked":
            if include_unavailable: found[unit] = "masked"
        elif include_unavailable:
            found[unit] = "unknown"
    if not found and result.returncode and "LoadState=not-found" not in result.stdout:
        raise RuntimeError(result.stderr.strip() or "Cannot inspect services")
    if include_unavailable:
        return {unit: found.get(unit, "unknown") for unit in CANDIDATES}
    return found

def power_profiles():
    result = run("powerprofilesctl", "list")
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    available = {line.strip().lstrip("* ").rstrip(":") for line in result.stdout.splitlines()}
    return [p for p in ("performance", "balanced", "power-saver") if p in available]
