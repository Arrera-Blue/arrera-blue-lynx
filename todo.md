# TODO — `arrera-blue-lynx` : Correctif CachyOS sur `x86_64` (Priorité GRUB `7.3.6-200` vs `7.3.6-3.cachyos1`) & Désactivation CachyOS sur ARM64 (`aarch64`)

Ce document détaille les modifications à apporter dans `arrera-blue-lynx` pour corriger :
1. **Sur `x86_64`** : le fait que le système redémarre sur le noyau Fedora mis à jour (`7.3.6-200.fc44`) au lieu du noyau CachyOS (`7.3.6-3.cachyos1.fc44`), ce qui empêche ensuite `arrera-cleanup-fedora-kernel.service` de supprimer le noyau Fedora.
2. **Sur `aarch64` (ARM64)** : l'erreur ligne 35 lors de la sélection de CachyOS (le dépôt Copr `bieszczaders/kernel-cachyos` n'existant que pour `x86_64`).

---

## 1. Analyse des deux problèmes

### A. Pourquoi `x86_64` a démarré sur `7.3.6-200.fc44` au lieu de `7.3.6-3.cachyos1.fc44`
1. Pendant l'OOBE, l'étape `abpm update -y --progress` met d'abord à jour le noyau Fedora (`6.19.10-300.fc44` -> `7.3.6-200.fc44`).
2. Ensuite, `abpm install --dnf --progress kernel-cachyos` installe `7.3.6-3.cachyos1.fc44`.
3. Lors du tri des versions par GRUB2 (`blscfg` et `10_linux`), `7.3.6-200.fc44` est classé **plus récent** que `7.3.6-3.cachyos1.fc44` car le numéro de release **`200` > `3`** ! Le noyau Fedora `7.3.6-200.fc44` prend donc l'**index `0`**.
4. De plus, `/etc/default/grub` contient `GRUB_DEFAULT=0` (et `/boot/efi/EFI/fedora/grubenv` contient `saved_entry=0`), si bien que GRUB démarre toujours l'index `0` (`7.3.6-200.fc44`) en ignorant `grubby --set-default`.
5. Au redémarrage, comme `uname -r` vaut `7.3.6-200.fc44.x86_64` (et non `*cachyos*`), le service `arrera-cleanup-fedora-kernel.service` s'arrête immédiatement (`Noyau actif != cachyos, nettoyage ignoré`) et ne désinstalle pas le noyau Fedora.

### B. Pourquoi `aarch64` (ARM64) échoue à la ligne 35
- Le dépôt Copr `bieszczaders/kernel-cachyos` renvoie `HTTP 200` sur `fedora-44-x86_64` mais **`HTTP 404`** sur `fedora-44-aarch64` (aucun build ARM64 n'existe pour CachyOS).

---

## 2. Modifications à effectuer dans `arrera-blue-lynx`

### [ ] A. Garantir l'amorçage sur CachyOS au redémarrage sur `x86_64` (`arrera_blue_lynx/core/installer.py`)
- **Fichier** : [arrera_blue_lynx/core/installer.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/core/installer.py) (fonctions `_build_cachyos_commands()` et `_CLEANUP_SCRIPT_CONTENT`)
- **Actions dans `_build_cachyos_commands()`** (après installation de `kernel-cachyos` et vérification que `/boot/vmlinuz-${CACHYOS_KVER}` et `/boot/initramfs-${CACHYOS_KVER}.img` sont bien présents) :
  1. **Purger les entrées BLS et images `/boot` des noyaux Fedora avant le reboot** :
     - Dès lors que `/boot/vmlinuz-${CACHYOS_KVER}` et `/boot/initramfs-${CACHYOS_KVER}.img` existent, supprimer de `/boot/loader/entries/*.conf` et de `/boot/{vmlinuz,initramfs}-*` toutes les entrées qui ne sont ni `*cachyos*` ni `*rescue*` :
       ```bash
       if [ -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && [ -f "/boot/initramfs-${CACHYOS_KVER}.img" ]; then
         for bls in /boot/loader/entries/*.conf; do
           [ -f "$bls" ] || continue
           case "$(basename "$bls")" in
             *cachyos*|*rescue*) ;;
             *) rm -f "$bls" ;;
           esac
         done
         for kfile in /boot/vmlinuz-* /boot/initramfs-*.img; do
           [ -e "$kfile" ] || continue
           case "$(basename "$kfile")" in
             *cachyos*|*rescue*) ;;
             *) rm -f "$kfile" ;;
           esac
         done
       fi
       ```
     - Ainsi, `7.3.6-200.fc44` ne peut plus jamais passer devant `7.3.6-3.cachyos1.fc44` à l'index `0` de GRUB (en UEFI BLS comme en BIOS Legacy `grub2-mkconfig`).
  2. **Configurer `GRUB_DEFAULT=saved`, `grubby --set-default` et synchroniser `grubenv`** :
     - Remplacer `GRUB_DEFAULT=0` par `GRUB_DEFAULT=saved` dans `/etc/default/grub`.
     - Appeler `grubby --set-default="/boot/vmlinuz-${CACHYOS_KVER}"`.
     - Régénérer `/boot/grub2/grub.cfg` via `grub2-mkconfig -o /boot/grub2/grub.cfg` (et remettre `set timeout=0` / `set timeout_style=hidden`).
     - Copier `/boot/grub2/grubenv` vers `/boot/efi/EFI/fedora/grubenv` si `/boot/efi/EFI/fedora` existe.
- **Actions dans `_CLEANUP_SCRIPT_CONTENT`** (exécuté au redémarrage sur CachyOS par `arrera-cleanup-fedora-kernel.service`) :
  1. Après `abpm remove --dnf -y "${FEDORA_PKGS[@]}"`, ajouter un fallback `rpm -e --nodeps "${FEDORA_PKGS[@]}" 2>/dev/null || true` si jamais un sous-paquet Fedora résiduel bloquait encore, puis nettoyer tout fichier `/boot/*fc*` non-cachyos / non-rescue restant.

### [ ] B. Sauter automatiquement la page `HomeKernelPage` sur ARM64 (`arrera_blue_lynx/pages/home/kernel.py`)
- **Fichier** : [arrera_blue_lynx/pages/home/kernel.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/pages/home/kernel.py)
- **Actions** :
  1. Importer `platform` et ajouter :
     ```python
     def is_cachyos_supported_arch() -> bool:
         return platform.machine().lower() in ("x86_64", "amd64")
     ```
  2. Ajouter la méthode `should_skip(self) -> bool` dans `HomeKernelPage` :
     ```python
     def should_skip(self) -> bool:
         """Saute le choix du noyau sur les architectures non supportées par CachyOS (ex: aarch64)."""
         if not is_cachyos_supported_arch():
             self._state.kernel = "fedora"
             print(f"[HomeKernelPage] Architecture {platform.machine()} détectée -> noyau Fedora conservé (CachyOS x86_64 uniquement)")
             return True
         return False
     ```
  3. Dans `_build_user_commands()` ([arrera_blue_lynx/core/installer.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/core/installer.py#L147-L157)), rendre `useradd` idempotent (`if ! id -u <user> >/dev/null 2>&1; then useradd ...; fi`).

### [ ] C. Redémarrage automatique de l'OS au clic sur « Commencer » (`arrera_blue_lynx/pages/common/finish.py`)
- **Fichier** : [arrera_blue_lynx/pages/common/finish.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/pages/common/finish.py)
- **Actions** :
  1. Sur les éditions graphiques (`Home`, `Education`, `Enterprise`), lorsque l'utilisateur clique sur le bouton **« Commencer »** de la page finale (`FinishPage`) :
     - Si l'application tourne en mode réel (`not demo_mode` / `os.geteuid() == 0`), planifier un redémarrage différé d'1 à 2 secondes en arrière-plan (`subprocess.Popen(["bash", "-c", "sleep 2 && (systemctl reboot || reboot)"])`) juste avant de fermer la fenêtre (`on_finish()`).
     - Ce délai de 2 secondes laisse `arrera-oobe.sh` désactiver proprement `arrera-oobe.service` et activer `gdm.service` + `graphical.target`, tout en garantissant que la machine redémarre systématiquement (même si `arrera-oobe.sh` sur l'ISO est une version antérieure).

### [ ] D. Packaging RPM (`arrera-blue-lynx.spec`)
- **Fichier** : [arrera-blue-lynx.spec](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera-blue-lynx.spec)
- **Actions** :
  1. Incrémenter `Release` à `4%{?dist}` (`2026.1.0-4`).
  2. Mettre à jour le `%changelog` et builder sur le Copr `arrera-software/arrera-blue`.
