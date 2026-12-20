import os
import shlex
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib

from arrera_blue_lynx.core.state import SetupState, UserAccount

EDU_COPR = "arrera-software/education-suite"
EDU_COPR_REPO_ID = "copr:copr.fedorainfracloud.org:arrera-software:education-suite"

OFFICE_COMMANDS: dict[str, tuple[str, list[str]]] = {
    "libreoffice": (
        "LibreOffice",
        ["abpm", "install", "--dnf", "--progress", "libreoffice"],
    ),
    "onlyoffice": (
        "OnlyOffice",
        ["abpm", "install", "--flatpak", "--progress", "org.onlyoffice.desktopeditors"],
    ),
}

EDU_DNF_PACKAGES: list[str] = [
    # Fedora
    "gcompris-qt",
    "klettres",
    "ktuberling",
    "stellarium",
    "goldendict",
    "minetest",
    "audacity",
    "vlc",
    "openshot",
    "pinta",
    "gimp",
    # Copr arrera-software/arrera-blue
    "webapp-manager",
    # Copr arrera-software/education-suite
    "achats",
    "alacampagne",
    "eduactiv8",
    "jclic",
    "numberrace",
    "webapp-sugarizer",
    "webapp-calculatice",
    "webapp-blockly-games",
    "webapp-leconjugueur",
]

EDU_FLATPAK_APPS: list[str] = [
    "org.tuxpaint.Tuxpaint",
    "com.tux4kids.tuxmath",
    "lol.siembra.tuxtypeplus",
    "edu.mit.Scratch",
    "org.geogebra.GeoGebra",
    "ch.openboard.OpenBoard",
    "com.github.xournalpp.xournalpp",
    "org.onlyoffice.desktopeditors",
]

# Noms affichés à l'utilisateur quand une application n'a pas pu être installée
APP_LABELS: dict[str, str] = {
    "libreoffice": "LibreOffice",
    "org.tuxpaint.Tuxpaint": "Tux Paint",
    "com.tux4kids.tuxmath": "TuxMath",
    "lol.siembra.tuxtypeplus": "Tux Typing",
    "edu.mit.Scratch": "Scratch",
    "org.geogebra.GeoGebra": "GeoGebra",
    "ch.openboard.OpenBoard": "OpenBoard",
    "com.github.xournalpp.xournalpp": "Xournal++",
    "org.onlyoffice.desktopeditors": "OnlyOffice",
}

INSTALL_LOG_PATH = "/root/arrera-blue-lynx-install.log"


def _emit_step(start_pct: int, end_pct: int, msg: str) -> str:
    return f"echo {shlex.quote(f'STEP:{start_pct}:{end_pct}:{msg}')}"


def _build_flatpak_retry_helper() -> list[str]:
    """Définit une fonction bash résiliente (détection archi dynamique + 3 tentatives)."""
    return [
        "",
        "install_flatpak_with_retry() {",
        '  local app="$1"',
        '  local arch="$(uname -m)"',
        "  if command -v flatpak >/dev/null 2>&1; then",
        '    local info_err',
        '    if ! info_err=$(flatpak remote-info --system flathub "$app" --arch="$arch" 2>&1 >/dev/null); then',
        '      if printf "%s" "$info_err" | grep -qiE "no such ref|not found|unable to find"; then',
        '        echo "[INFO] Flatpak \'${app}\' indisponible pour l\'architecture ${arch} sur flathub — ignoré."',
        "        return 0",
        "      fi",
        "    fi",
        "  fi",
        "  local attempt",
        "  for attempt in 1 2 3; do",
        '    if abpm install --flatpak --progress "$app"; then',
        "      return 0",
        "    fi",
        '    echo "[WARN] Échec installation Flatpak \'${app}\' (tentative ${attempt}/3), nouvelle tentative dans 3s..."',
        "    sleep 3",
        "  done",
        '  echo "[WARN] Impossible d\'installer \'${app}\' après 3 tentatives (ignoré)."',
        '  echo "MISSING:${app}"',
        "  return 0",
        "}",
    ]


def _build_user_commands(user: UserAccount) -> list[str]:
    full_name = f"{user.first_name} {user.last_name}".strip()
    cmd = ["useradd", "-m", "-c", full_name]
    if user.is_admin:
        cmd.extend(["-G", "wheel"])
    cmd.append(user.username)

    q_user = shlex.quote(user.username)
    useradd_cmd = " ".join(shlex.quote(arg) for arg in cmd)
    lines = [
        f"if ! id -u {q_user} >/dev/null 2>&1; then",
        f"  {useradd_cmd}",
        "fi",
        f"printf '%s:%s\\n' {q_user} {shlex.quote(user.password)} | chpasswd",
    ]

    if user.avatar_path:
        q_avatar = shlex.quote(user.avatar_path)
        lines.extend(
            [
                f"if [ -f {q_avatar} ]; then",
                "  mkdir -p /var/lib/AccountsService/icons /var/lib/AccountsService/users",
                f"  cp {q_avatar} /var/lib/AccountsService/icons/{q_user}",
                f"  chmod 644 /var/lib/AccountsService/icons/{q_user}",
                f"  printf '[User]\\nIcon=/var/lib/AccountsService/icons/%s\\nSystemAccount=false\\n' {q_user} > /var/lib/AccountsService/users/{q_user}",
                "fi",
            ]
        )
    return lines


def _build_log_commands() -> list[str]:
    return [
        'if [ -d /root ] && [ "$(id -u)" -eq 0 ]; then',
        f"  touch {INSTALL_LOG_PATH}",
        f"  chmod 600 {INSTALL_LOG_PATH}",
        f"  exec > >(tee -a {INSTALL_LOG_PATH}) 2>&1",
        "fi",
    ]


def _build_base_system_commands(
    state: SetupState,
    *,
    edition: str,
    locale_range: tuple[int, int],
    users_range: tuple[int, int],
    log_to_root: bool = True,
) -> list[str]:
    """Génère le socle commun : logs root, langue, création des comptes et mot de passe root."""
    usernames = ", ".join(u.username for u in state.users) or "aucun"
    lines: list[str] = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'trap \'case "$0" in /tmp/arrera-lynx-*.sh) rm -f -- "$0" ;; esac\' EXIT',
        "",
    ]

    if log_to_root:
        lines.extend(_build_log_commands())

    lines.extend(
        [
            'trap \'echo "[ERREUR] Commande échouée à la ligne ${LINENO} (code $?)"\' ERR',
            f'echo "=== [$(date -Iseconds)] Début installation ({edition}) ==="',
            f"echo {shlex.quote(f'Config: lang={state.language} | users=[{usernames}] | office={state.office_suite}')}",
            "",
            _emit_step(*locale_range, "Configuration de la langue du système"),
            f"localectl set-locale LANG={shlex.quote(state.language)}",
            "",
            _emit_step(*users_range, "Création des comptes utilisateurs"),
        ]
    )

    for user in state.users:
        lines.extend(_build_user_commands(user))

    if state.root_password:
        lines.append(
            f"printf 'root:%s\\n' {shlex.quote(state.root_password)} | chpasswd"
        )

    return lines


NETWORK_CHECK = (
    "if ip route show default 2>/dev/null | grep -q . || "
    'nmcli -t -f CONNECTIVITY general 2>/dev/null | grep -qiE "^(full|limited|portal)$"; then'
)


def _install_or_report_missing(cmd: list[str], app_id: str) -> str:
    """Un échec ne bloque pas le premier démarrage : l'application est signalée à la fin."""
    return f"{' '.join(shlex.quote(arg) for arg in cmd)} || echo {shlex.quote(f'MISSING:{app_id}')}"


def _build_system_update_commands(update_range: tuple[int, int]) -> list[str]:
    """Met à jour le système et les applications via abpm si Internet est disponible."""
    return [
        "",
        _emit_step(*update_range, "Mise à jour du système via abpm"),
        NETWORK_CHECK,
        "  abpm clean expire-cache || true",
        "  abpm update -y --progress || true",
        "else",
        '  echo "Pas de connexion réseau active — mise à jour système ignorée."',
        "fi",
    ]


def _build_office_commands(state: SetupState, office_range: tuple[int, int]) -> list[str]:
    office_entry = OFFICE_COMMANDS.get(state.office_suite or "")
    if office_entry is None:
        return []
    label, office_cmd = office_entry
    if "--flatpak" in office_cmd:
        app_id = office_cmd[-1]
        return [
            *_build_flatpak_retry_helper(),
            "",
            _emit_step(*office_range, f"Installation de {label}"),
            f"install_flatpak_with_retry {shlex.quote(app_id)}",
        ]
    return [
        "",
        _emit_step(*office_range, f"Installation de {label}"),
        _install_or_report_missing(office_cmd, office_cmd[-1]),
    ]


def generate_home_install_script(state: SetupState, *, log_to_root: bool = True) -> str:
    """Génère le script bash complet de configuration pour l'édition Home."""
    lines = _build_base_system_commands(
        state,
        edition="home",
        locale_range=(5, 10),
        users_range=(10, 20),
        log_to_root=log_to_root,
    )
    lines.extend(_build_system_update_commands((20, 65)))
    lines.extend(_build_office_commands(state, (65, 98)))
    lines.extend(
        [
            "",
            'echo "=== [$(date -Iseconds)] Fin installation (home) ==="',
            _emit_step(100, 100, "Installation terminée"),
            "",
        ]
    )
    return "\n".join(lines)


def generate_enterprise_install_script(state: SetupState, *, log_to_root: bool = True) -> str:
    """Génère le script bash complet de configuration pour l'édition Enterprise."""
    lines = _build_base_system_commands(
        state,
        edition="enterprise",
        locale_range=(5, 10),
        users_range=(10, 30),
        log_to_root=log_to_root,
    )
    lines.extend(_build_system_update_commands((30, 98)))
    lines.extend(
        [
            "",
            'echo "=== [$(date -Iseconds)] Fin installation (enterprise) ==="',
            _emit_step(100, 100, "Installation terminée"),
            "",
        ]
    )
    return "\n".join(lines)


def generate_education_install_script(state: SetupState, *, log_to_root: bool = True) -> str:
    """Génère le script bash complet de configuration pour l'édition Education."""
    lines = _build_base_system_commands(
        state,
        edition="education",
        locale_range=(5, 10),
        users_range=(10, 18),
        log_to_root=log_to_root,
    )
    lines.extend(_build_system_update_commands((18, 35)))

    dnf_cmd = ["abpm", "install", "--dnf", "--progress", *EDU_DNF_PACKAGES]
    flatpak_apps = list(EDU_FLATPAK_APPS)

    lines.extend(
        [
            *_build_flatpak_retry_helper(),
            "",
            # Les logiciels de l'édition sont tous téléchargés ici : Internet est obligatoire
            NETWORK_CHECK,
            "  :",
            "else",
            '  echo "PROGRESS:ERROR:Connexion Internet requise pour installer les logiciels Education."',
            "  exit 1",
            "fi",
            _emit_step(35, 40, "Activation du dépôt Education Suite"),
            f"if [ ! -f {shlex.quote(f'/etc/yum.repos.d/_{EDU_COPR_REPO_ID}.repo')} ]; then",
            f"  abpm repo add {shlex.quote(EDU_COPR)}",
            "fi",
            "abpm clean expire-cache",
            "",
            _emit_step(40, 70, "Installation des logiciels système Education"),
            " ".join(shlex.quote(arg) for arg in dnf_cmd),
            "",
        ]
    )

    total_fp = max(1, len(flatpak_apps))
    for idx, app_id in enumerate(flatpak_apps):
        step_start = 70 + int((28 * idx) / total_fp)
        step_end = 70 + int((28 * (idx + 1)) / total_fp)
        app_short = app_id.rsplit(".", 1)[-1]
        lines.append(_emit_step(step_start, step_end, f"Installation Flathub : {app_short}"))
        lines.append(f"install_flatpak_with_retry {shlex.quote(app_id)}")

    lines.extend(
        [
            "",
            'echo "=== [$(date -Iseconds)] Fin installation (education) ==="',
            _emit_step(100, 100, "Installation terminée"),
            "",
        ]
    )
    return "\n".join(lines)


def generate_missing_apps_script(app_ids: list[str], *, log_to_root: bool = True) -> str:
    """Génère le script qui retente uniquement les applications manquantes."""
    lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
    if log_to_root:
        lines.extend(_build_log_commands())
    lines.append('echo "=== [$(date -Iseconds)] Nouvelle tentative : applications manquantes ==="')
    lines.extend(_build_flatpak_retry_helper())

    for idx, app_id in enumerate(app_ids):
        start = int(98 * idx / len(app_ids))
        end = int(98 * (idx + 1) / len(app_ids))
        lines.append(_emit_step(start, end, f"Installation de {APP_LABELS.get(app_id, app_id)}"))
        if app_id == "libreoffice":
            lines.append(_install_or_report_missing(OFFICE_COMMANDS[app_id][1], app_id))
        else:
            lines.append(f"install_flatpak_with_retry {shlex.quote(app_id)}")

    lines.extend([_emit_step(100, 100, "Installation terminée"), ""])
    return "\n".join(lines)


def _run_install_script(
    script_content: str,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[list[str]], None],
    on_error: Callable[[str], None],
) -> None:
    """Exécute un script généré en arrière-plan et remonte la progression à l'UI GTK."""

    def worker() -> None:
        fd, raw_path = tempfile.mkstemp(prefix="arrera-lynx-install-", suffix=".sh")
        script_path = Path(raw_path)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(script_content)
            os.chmod(script_path, 0o700)

            cmd = [str(script_path)] if os.geteuid() == 0 else ["pkexec", str(script_path)]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )

            step_start = 0
            step_end = 0
            current_msg = "Préparation de l'installation"
            last_error: str | None = None
            missing: list[str] = []

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line.startswith("STEP:"):
                    parts = line.split(":", 3)
                    if len(parts) == 4 and parts[1].isdigit() and parts[2].isdigit():
                        step_start = int(parts[1])
                        step_end = max(step_start, int(parts[2]))
                        current_msg = parts[3]
                        GLib.idle_add(on_progress, step_start / 100.0, current_msg)
                elif line.startswith("MISSING:"):
                    missing.append(line.removeprefix("MISSING:"))
                elif line.startswith("PROGRESS:ERROR:"):
                    last_error = line.removeprefix("PROGRESS:ERROR:").strip()
                elif line.startswith("[ERREUR]") and last_error is None:
                    last_error = line.removeprefix("[ERREUR]").strip()
                elif line.startswith("PROGRESS:"):
                    parts = line.split(":", 2)
                    if len(parts) == 3 and parts[1].isdigit():
                        sub_pct = max(0, min(100, int(parts[1])))
                        mapped_pct = step_start + ((step_end - step_start) * sub_pct) / 100.0
                        sub_msg = parts[2] or current_msg
                        GLib.idle_add(on_progress, mapped_pct / 100.0, sub_msg)

            rc = proc.wait()
            if rc == 0:
                GLib.idle_add(on_progress, 1.0, "Installation terminée")
                GLib.idle_add(on_success, missing)
            else:
                GLib.idle_add(on_error, last_error or f"Échec du script (code {rc}).")
        except (OSError, subprocess.SubprocessError) as exc:
            GLib.idle_add(on_error, str(exc))
        finally:
            script_path.unlink(missing_ok=True)

    threading.Thread(target=worker, daemon=True).start()


def run_missing_apps_install(
    app_ids: list[str],
    on_progress: Callable[[float, str], None],
    on_success: Callable[[list[str]], None],
    on_error: Callable[[str], None],
) -> None:
    """Retente l'installation des applications manquantes."""
    _run_install_script(
        generate_missing_apps_script(app_ids),
        on_progress=on_progress,
        on_success=on_success,
        on_error=on_error,
    )


def run_home_install(
    state: SetupState,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[list[str]], None],
    on_error: Callable[[str], None],
) -> None:
    """Lance le script d'installation pour l'édition Home."""
    _run_install_script(
        generate_home_install_script(state),
        on_progress=on_progress,
        on_success=on_success,
        on_error=on_error,
    )


def run_enterprise_install(
    state: SetupState,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[list[str]], None],
    on_error: Callable[[str], None],
) -> None:
    """Lance le script d'installation pour l'édition Enterprise."""
    _run_install_script(
        generate_enterprise_install_script(state),
        on_progress=on_progress,
        on_success=on_success,
        on_error=on_error,
    )


def run_education_install(
    state: SetupState,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[list[str]], None],
    on_error: Callable[[str], None],
) -> None:
    """Lance le script d'installation pour l'édition Education."""
    _run_install_script(
        generate_education_install_script(state),
        on_progress=on_progress,
        on_success=on_success,
        on_error=on_error,
    )
