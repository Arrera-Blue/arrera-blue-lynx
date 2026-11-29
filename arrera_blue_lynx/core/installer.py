import os
import shlex
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib

from arrera_blue_lynx.core.state import SetupState, UserAccount

CACHYOS_COPR = "bieszczaders/kernel-cachyos"
CACHYOS_COPR_REPO_ID = "copr:copr.fedorainfracloud.org:bieszczaders:kernel-cachyos"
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
    # RPM-Sphere
    "pysycache",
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

CLEANUP_SCRIPT_PATH = "/usr/local/sbin/arrera-cleanup-fedora-kernel.sh"
CLEANUP_SERVICE_NAME = "arrera-cleanup-fedora-kernel.service"
CLEANUP_SERVICE_PATH = f"/etc/systemd/system/{CLEANUP_SERVICE_NAME}"
INSTALL_LOG_PATH = "/root/arrera-blue-lynx-install.log"
CLEANUP_LOG_PATH = "/root/arrera-blue-lynx-kernel-cleanup.log"

_CLEANUP_SCRIPT_CONTENT = f"""#!/usr/bin/env bash
set -euo pipefail

if [ -d /root ] && [ "$(id -u)" -eq 0 ]; then
  touch {CLEANUP_LOG_PATH}
  chmod 600 {CLEANUP_LOG_PATH}
  exec > >(tee -a {CLEANUP_LOG_PATH}) 2>&1
fi
echo "=== [$(date -Iseconds)] Vérification nettoyage noyau Fedora ==="

# Ne supprime le noyau Fedora que si le système a bien démarré sur CachyOS
KVER="$(uname -r)"
case "${{KVER}}" in
  *cachyos*) ;;
  *)
    echo "Noyau actif (${{KVER}}) != cachyos, nettoyage ignoré."
    exit 0
    ;;
esac

FEDORA_PKGS=()
for pkg in kernel kernel-core kernel-modules kernel-modules-core kernel-modules-extra kernel-devel kernel-devel-matched kernel-uki-virt; do
  if rpm -q "${{pkg}}" >/dev/null 2>&1; then
    FEDORA_PKGS+=("${{pkg}}")
  fi
done

if [ "${{#FEDORA_PKGS[@]}}" -gt 0 ]; then
  echo "Suppression des paquets noyau Fedora : ${{FEDORA_PKGS[*]}}"
  abpm remove --dnf -y "${{FEDORA_PKGS[@]}}" || true
  REMAINING_PKGS=()
  for pkg in "${{FEDORA_PKGS[@]}}"; do
    if rpm -q "${{pkg}}" >/dev/null 2>&1; then
      REMAINING_PKGS+=("${{pkg}}")
    fi
  done
  if [ "${{#REMAINING_PKGS[@]}}" -gt 0 ]; then
    echo "Fallback rpm -e --nodeps sur paquets résiduels : ${{REMAINING_PKGS[*]}}"
    rpm -e --nodeps "${{REMAINING_PKGS[@]}}" 2>/dev/null || true
  fi
fi

for bls in /boot/loader/entries/*.conf; do
  [ -f "${{bls}}" ] || continue
  case "$(basename "${{bls}}")" in
    *cachyos*|*rescue*) ;;
    *) rm -f "${{bls}}" ;;
  esac
done

for bfile in /boot/*fc*; do
  [ -e "${{bfile}}" ] || continue
  case "$(basename "${{bfile}}")" in
    *cachyos*|*rescue*) ;;
    *) rm -f "${{bfile}}" ;;
  esac
done

if [ -f "/boot/vmlinuz-${{KVER}}" ]; then
  for rescue_vmlinuz in /boot/vmlinuz-0-rescue-*; do
    [ -e "${{rescue_vmlinuz}}" ] || continue
    cp -f "/boot/vmlinuz-${{KVER}}" "${{rescue_vmlinuz}}"
  done
fi

if [ -f "/boot/initramfs-${{KVER}}.img" ]; then
  for rescue_initramfs in /boot/initramfs-0-rescue-*.img; do
    [ -e "${{rescue_initramfs}}" ] || continue
    cp -f "/boot/initramfs-${{KVER}}.img" "${{rescue_initramfs}}"
  done
fi

if [ -f /boot/grub2/grub.cfg ] && command -v grub2-mkconfig >/dev/null 2>&1; then
  grub2-mkconfig -o /boot/grub2/grub.cfg
  sed -i -E 's/^([[:space:]]*set timeout=)[0-9]+/\\10/g; s/^([[:space:]]*set timeout_style=)[a-z]+/\\1hidden/g' /boot/grub2/grub.cfg
fi

if [ -f /boot/grub2/grubenv ] && [ -d /boot/efi/EFI/fedora ] && [ ! /boot/grub2/grubenv -ef /boot/efi/EFI/fedora/grubenv ]; then
  cp -f /boot/grub2/grubenv /boot/efi/EFI/fedora/grubenv
fi

systemctl disable {CLEANUP_SERVICE_NAME} >/dev/null 2>&1 || true
rm -f {CLEANUP_SERVICE_PATH} {CLEANUP_SCRIPT_PATH}
systemctl daemon-reload >/dev/null 2>&1 || true
echo "=== [$(date -Iseconds)] Nettoyage terminé ==="
"""

_CLEANUP_SERVICE_CONTENT = f"""[Unit]
Description=Nettoyage du noyau Fedora après démarrage sur CachyOS
After=local-fs.target

[Service]
Type=oneshot
ExecStart={CLEANUP_SCRIPT_PATH}

[Install]
WantedBy=multi-user.target
"""


def _emit_step(start_pct: int, end_pct: int, msg: str) -> str:
    return f"echo {shlex.quote(f'STEP:{start_pct}:{end_pct}:{msg}')}"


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
        lines.extend(
            [
                'if [ -d /root ] && [ "$(id -u)" -eq 0 ]; then',
                f"  touch {INSTALL_LOG_PATH}",
                f"  chmod 600 {INSTALL_LOG_PATH}",
                f"  exec > >(tee -a {INSTALL_LOG_PATH}) 2>&1",
                "fi",
            ]
        )

    lines.extend(
        [
            'trap \'echo "[ERREUR] Commande échouée à la ligne ${LINENO} (code $?)"\' ERR',
            f'echo "=== [$(date -Iseconds)] Début installation ({edition}) ==="',
            f"echo {shlex.quote(f'Config: lang={state.language} | users=[{usernames}] | kernel={state.kernel} | office={state.office_suite}')}",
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


def _build_system_update_commands(update_range: tuple[int, int]) -> list[str]:
    """Met à jour le système et les applications via abpm si Internet est disponible."""
    return [
        "",
        _emit_step(*update_range, "Mise à jour du système via abpm"),
        'if ip route show default 2>/dev/null | grep -q . || nmcli -t -f CONNECTIVITY general 2>/dev/null | grep -qiE "^(full|limited|portal)$"; then',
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
    return [
        "",
        _emit_step(*office_range, f"Installation de {label}"),
        " ".join(shlex.quote(arg) for arg in office_cmd),
    ]


def _build_cachyos_commands() -> list[str]:
    """Installe le noyau CachyOS et planifie la suppression du noyau Fedora au reboot suivant."""
    return [
        "",
        _emit_step(40, 48, "Ajout du dépôt CachyOS"),
        f"if [ ! -f {shlex.quote(f'/etc/yum.repos.d/_{CACHYOS_COPR_REPO_ID}.repo')} ]; then",
        f"  abpm repo add {shlex.quote(CACHYOS_COPR)}",
        "fi",
        "abpm clean expire-cache",
        _emit_step(48, 68, "Installation du noyau CachyOS"),
        "abpm install --dnf --progress kernel-cachyos kernel-cachyos-devel-matched",
        # Nécessaire avec SELinux en mode enforcing pour le chargement des modules CachyOS
        "if command -v setsebool >/dev/null 2>&1; then setsebool -P domain_kernel_load_modules on || true; fi",
        _emit_step(68, 75, "Configuration du démarrage sur CachyOS"),
        'CACHYOS_KVER=$(ls -1 /usr/lib/modules 2>/dev/null | grep \'cachyos\' | sort -V | tail -n 1 || true)',
        'if [ -n "${CACHYOS_KVER}" ]; then',
        '  if [ ! -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && [ -f "/usr/lib/modules/${CACHYOS_KVER}/vmlinuz" ]; then',
        '    cp -f "/usr/lib/modules/${CACHYOS_KVER}/vmlinuz" "/boot/vmlinuz-${CACHYOS_KVER}"',
        "  fi",
        '  if [ ! -f "/boot/initramfs-${CACHYOS_KVER}.img" ] && command -v dracut >/dev/null 2>&1; then',
        '    dracut -f --hostonly --no-hostonly-cmdline --add plymouth --kver "${CACHYOS_KVER}" "/boot/initramfs-${CACHYOS_KVER}.img"',
        "  fi",
        '  if [ -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && [ -f "/boot/initramfs-${CACHYOS_KVER}.img" ]; then',
        "    for bls in /boot/loader/entries/*.conf; do",
        '      [ -f "$bls" ] || continue',
        '      case "$(basename "$bls")" in',
        "        *cachyos*|*rescue*) ;;",
        '        *) rm -f "$bls" ;;',
        "      esac",
        "    done",
        "    for kfile in /boot/vmlinuz-* /boot/initramfs-*.img; do",
        '      [ -e "$kfile" ] || continue',
        '      case "$(basename "$kfile")" in',
        "        *cachyos*|*rescue*) ;;",
        '        *) rm -f "$kfile" ;;',
        "      esac",
        "    done",
        "  fi",
        "  if [ -f /etc/default/grub ]; then",
        "    if grep -qE '^GRUB_DEFAULT=' /etc/default/grub; then",
        "      sed -i -E 's/^GRUB_DEFAULT=.*/GRUB_DEFAULT=saved/' /etc/default/grub",
        "    else",
        "      echo 'GRUB_DEFAULT=saved' >> /etc/default/grub",
        "    fi",
        "  fi",
        '  if [ -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && command -v grubby >/dev/null 2>&1; then',
        '    grubby --set-default="/boot/vmlinuz-${CACHYOS_KVER}" || true',
        "  fi",
        "  if [ -f /boot/grub2/grub.cfg ] && command -v grub2-mkconfig >/dev/null 2>&1; then",
        "    grub2-mkconfig -o /boot/grub2/grub.cfg",
        "    sed -i -E 's/^([[:space:]]*set timeout=)[0-9]+/\\10/g; s/^([[:space:]]*set timeout_style=)[a-z]+/\\1hidden/g' /boot/grub2/grub.cfg",
        "  fi",
        '  if [ -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && command -v grubby >/dev/null 2>&1; then',
        '    grubby --set-default="/boot/vmlinuz-${CACHYOS_KVER}" || true',
        "  fi",
        "  if [ -f /boot/grub2/grubenv ] && [ -d /boot/efi/EFI/fedora ] && [ ! /boot/grub2/grubenv -ef /boot/efi/EFI/fedora/grubenv ]; then",
        "    cp -f /boot/grub2/grubenv /boot/efi/EFI/fedora/grubenv",
        "  fi",
        "fi",
        "mkdir -p /usr/local/sbin /etc/systemd/system",
        f"cat <<'EOF_CLEANUP_SCRIPT' > {CLEANUP_SCRIPT_PATH}\n{_CLEANUP_SCRIPT_CONTENT.rstrip()}\nEOF_CLEANUP_SCRIPT",
        f"chmod 755 {CLEANUP_SCRIPT_PATH}",
        f"cat <<'EOF_CLEANUP_SERVICE' > {CLEANUP_SERVICE_PATH}\n{_CLEANUP_SERVICE_CONTENT.rstrip()}\nEOF_CLEANUP_SERVICE",
        f"systemctl enable {CLEANUP_SERVICE_NAME}",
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
    lines.extend(_build_system_update_commands((20, 40)))

    if state.kernel == "cachyos":
        lines.extend(_build_cachyos_commands())

    lines.extend(_build_office_commands(state, (75, 98)))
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
    flatpak_cmd = ["abpm", "install", "--flatpak", "--progress", *EDU_FLATPAK_APPS]

    lines.extend(
        [
            "",
            _emit_step(35, 40, "Activation du dépôt Education Suite"),
            f"if [ ! -f {shlex.quote(f'/etc/yum.repos.d/_{EDU_COPR_REPO_ID}.repo')} ]; then",
            f"  abpm repo add {shlex.quote(EDU_COPR)}",
            "fi",
            "abpm clean expire-cache",
            "",
            _emit_step(40, 70, "Installation des logiciels système Education"),
            " ".join(shlex.quote(arg) for arg in dnf_cmd),
            "",
            _emit_step(70, 98, "Installation des applications Flathub Education"),
            " ".join(shlex.quote(arg) for arg in flatpak_cmd),
            "",
            'echo "=== [$(date -Iseconds)] Fin installation (education) ==="',
            _emit_step(100, 100, "Installation terminée"),
            "",
        ]
    )
    return "\n".join(lines)


def _run_install_script(
    script_content: str,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[], None],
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
                GLib.idle_add(on_success)
            else:
                GLib.idle_add(on_error, last_error or f"Échec du script (code {rc}).")
        except (OSError, subprocess.SubprocessError) as exc:
            GLib.idle_add(on_error, str(exc))
        finally:
            script_path.unlink(missing_ok=True)

    threading.Thread(target=worker, daemon=True).start()


def run_home_install(
    state: SetupState,
    on_progress: Callable[[float, str], None],
    on_success: Callable[[], None],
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
    on_success: Callable[[], None],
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
    on_success: Callable[[], None],
    on_error: Callable[[str], None],
) -> None:
    """Lance le script d'installation pour l'édition Education."""
    _run_install_script(
        generate_education_install_script(state),
        on_progress=on_progress,
        on_success=on_success,
        on_error=on_error,
    )
